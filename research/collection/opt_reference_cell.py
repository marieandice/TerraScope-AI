from functools import lru_cache

try:
    from shapely import transform as shapely_transform
except ImportError:
    from shapely.ops import transform as project_geometry
else:
    def project_geometry(transform_coordinates, geometry):
        def convert(coordinates):
            x, y = transform_coordinates(coordinates[:, 0], coordinates[:, 1])
            return np.column_stack((x, y))
        return shapely_transform(geometry, convert)


OVERPASS = 'https://overpass-api.de/api/interpreter'
OSM_HEADERS = {'User-Agent': 'TerraScope-Philippine-Research-Collector/2.0'}
HIGHWAY_RE = '^(motorway|trunk|primary|secondary|motorway_link|trunk_link|primary_link|secondary_link)$'
REFERENCE_CACHE = CACHE_ROOT / 'references'
REFERENCE_CACHE.mkdir(parents=True, exist_ok=True)
RASTER_BATCH_SIZE = 2
DIAGNOSTIC_INITIAL_SITES = 3
DIAGNOSTIC_REFERENCE_QUOTA = 8
DIAGNOSTIC_LOCATION_COUNT = 5


def distance_m(a, b):
    lat1 = math.radians(a['latitude'])
    lat2 = math.radians(b['latitude'])
    dlon = math.radians(b['longitude'] - a['longitude'])
    hav = math.sin((lat2 - lat1) / 2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2)**2
    return 12742017.6 * math.asin(min(1.0, math.sqrt(hav)))


def thin(points, limit=None):
    kept = []
    for candidate in points:
        if all(distance_m(candidate, previous) >= MIN_SPACING_M for previous in kept):
            kept.append(candidate)
            if limit is not None and len(kept) >= limit:
                break
    return kept


def interleave_sites(groups):
    for index in range(max(map(len, groups), default=0)):
        for group in groups:
            if index < len(group):
                yield group[index]


def in_search_area(area, lon, lat):
    west, south, east, north = area['bbox']
    return west <= lon <= east and south <= lat <= north


def reference_cache_path(kind, cls, area, settings):
    key = json.dumps([1, kind, cls, area, settings], sort_keys=True, ensure_ascii=True)
    digest = hashlib.sha256(key.encode('utf-8')).hexdigest()[:20]
    return REFERENCE_CACHE / f'{cls}-{area["site"]}-{digest}.json'


def read_reference_cache(path):
    try:
        points = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(points, list) and all(isinstance(point, dict) for point in points):
            return points
    except (OSError, ValueError):
        pass
    return None


def reference_point(cls, area, lon, lat, source, tag, score, notes):
    return {
        'class_name': cls, 'site': area['site'], 'province': area['province'],
        'latitude': float(lat), 'longitude': float(lon),
        'reference_source': source, 'reference_class': tag,
        'reference_score': score, 'notes': notes,
    }


def raster_samples(cls, area, quota, seed):
    roi = ee.Geometry.Rectangle(area['bbox'], proj='EPSG:4326', geodesic=False)
    if cls == 'AnnualCrop':
        # WorldCereal has separate images for its agroecological zones.
        # Restrict the eligible mosaic to images intersecting this search area.
        mosaic = (ee.ImageCollection('ESA/WorldCereal/2021/MODELS/v100')
                  .filter(ee.Filter.eq('product', 'temporarycrops'))
                  .filterBounds(roi).mosaic())
        score = mosaic.select('confidence')
        mask = mosaic.select('classification').eq(100).And(score.gte(WC_CONFIDENCE_MIN))
        scale = 10
    else:
        mask, score, scale = pasture_mask, pasture_prob, 30
    raster = (mask.selfMask().rename('candidate').toByte()
              .addBands(ee.Image.pixelLonLat())
              .addBands(score.rename('reference_score').float()))
    samples = raster.stratifiedSample(
        numPoints=quota, classBand='candidate', region=roi, scale=scale,
        seed=seed, dropNulls=True, geometries=False, tileScale=4,
    )
    site = area['site']
    return samples.map(lambda feature: ee.Feature(feature).set('reference_site', site))


def raster_reference_batch(cls, entries, quota):
    sites = ', '.join(area['site'] for _, area, _ in entries)
    with timed('reference_checks', class_name=cls, site=sites, source='Earth Engine', mode='batch') as timing:
        collection = ee.FeatureCollection([
            raster_samples(cls, area, quota, SEED + index) for index, area, _ in entries
        ]).flatten()
        info = ee_value(collection, f'{cls} reference sampling ({sites})')
        by_site = {area['site']: [] for _, area, _ in entries}
        areas_by_site = {area['site']: area for _, area, _ in entries}
        if cls == 'AnnualCrop':
            source, tag = 'ESA WorldCereal 2021 temporarycrops', 'temporarycrops'
            minimum_score = WC_CONFIDENCE_MIN
        else:
            source, tag = 'Global Pasture Watch 2022 cultivated grassland', 'cultivated_grassland_probability'
            minimum_score = PASTURE_PROB_MIN
        for feature in info['features']:
            props = feature['properties']
            site = props.get('reference_site')
            lat, lon, score = (props.get(key) for key in ('latitude', 'longitude', 'reference_score'))
            if (site not in by_site or props.get('candidate') != 1 or score is None
                    or score < minimum_score or lon is None or lat is None
                    or not in_search_area(areas_by_site[site], lon, lat)):
                continue
            by_site[site].append(reference_point(
                cls, areas_by_site[site], lon, lat, source, tag, score,
                'Reference mask proposes this location. Human visual review is required.',
            ))
        for _, area, cache_path in entries:
            atomic_json(cache_path, by_site[area['site']])
        timing['candidate_count'] = sum(map(len, by_site.values()))
        return by_site


def record_reference_error(cls, site, error):
    message = str(error).splitlines()[0][:300] if str(error) else type(error).__name__
    search_errors.append({'class_name': cls, 'site': site, 'error': message})
    print(f'{cls} / {site}: reference lookup failed: {message}', flush=True)


def load_raster_sites(cls, indexed_areas, quota):
    by_site = {}
    missing = []
    for index, area in indexed_areas:
        path = reference_cache_path('raster', cls, area, [quota, SEED + index, WC_CONFIDENCE_MIN, PASTURE_PROB_MIN])
        cached = read_reference_cache(path)
        if cached is None:
            missing.append((index, area, path))
        else:
            with timed('reference_checks', class_name=cls, site=area['site'], source='Earth Engine', mode='cache') as timing:
                by_site[area['site']] = cached
                timing['candidate_count'] = len(cached)
    batches = [missing[i:i + RASTER_BATCH_SIZE] for i in range(0, len(missing), RASTER_BATCH_SIZE)]
    for batch in batches:
        try:
            by_site.update(raster_reference_batch(cls, batch, quota))
        except (CandidateTimeout, RequestFailed) as error:
            if len(batch) == 1:
                record_reference_error(cls, batch[0][1]['site'], error)
                continue
            print(f'{cls}: batched reference lookup failed. Checking its sites individually.', flush=True)
            for entry in batch:
                try:
                    by_site.update(raster_reference_batch(cls, [entry], quota))
                except (CandidateTimeout, RequestFailed) as site_error:
                    record_reference_error(cls, entry[1]['site'], site_error)
    return by_site


@lru_cache(maxsize=12)
def reference_transformers(zone):
    crs = f'EPSG:{32600 + zone}'
    return (
        Transformer.from_crs('EPSG:4326', crs, always_xy=True).transform,
        Transformer.from_crs(crs, 'EPSG:4326', always_xy=True).transform,
    )


def osm_points(cls, area):
    west, south, east, north = area['bbox']
    bounds = f'{south},{west},{north},{east}'
    if cls == 'Highway':
        selector = f'way["highway"~"{HIGHWAY_RE}"]({bounds});'
    else:
        selector = (f'(way["landuse"="industrial"]({bounds});'
                    f'way["building"~"^(industrial|warehouse|factory)$"]({bounds}););')
    query = f'[out:json][timeout:25];{selector}out geom;'
    path = reference_cache_path('osm', cls, area, [OVERPASS, query, PATCH_M, SEED])
    with timed('reference_checks', class_name=cls, site=area['site'], source='OpenStreetMap') as timing:
        cached = read_reference_cache(path)
        if cached is not None:
            timing.update(mode='cache', candidate_count=len(cached))
            return cached

        def fetch(timeout):
            reply = requests.post(OVERPASS, data={'data': query}, headers=OSM_HEADERS, timeout=timeout)
            reply.raise_for_status()
            data = reply.json()
            if data.get('remark'):
                remark = str(data['remark'])
                if 'timed out' in remark.lower() or 'timeout' in remark.lower():
                    raise TimeoutError(f'Overpass returned a partial result: {remark[:180]}')
                raise ValueError(f'Overpass returned a partial or invalid result: {remark[:180]}')
            return data['elements']

        elements = network_call(f'{cls}/{area["site"]} Overpass', fetch, max_attempts=2)
        timing['mode'] = 'download'
        points = []
        seen = set()
        for item in sorted(elements, key=lambda element: element['id']):
            if item['id'] in seen:
                continue
            seen.add(item['id'])
            points.extend(osm_way_points(cls, area, item))
        random.Random(SEED).shuffle(points)
        atomic_json(path, points)
        timing['candidate_count'] = len(points)
        return points


def osm_way_points(cls, area, item):
    coords = [(node['lon'], node['lat']) for node in item.get('geometry', [])
              if 'lon' in node and 'lat' in node]
    if len(coords) < 2:
        return []
    zone = math.floor((coords[len(coords) // 2][0] + 180) / 6) + 1
    forward, inverse = reference_transformers(zone)
    tags = item.get('tags') or {}
    if cls == 'Highway':
        line = project_geometry(forward, LineString(coords))
        if line.length < 400:
            return []
        distances = np.arange(600, line.length, 1200)
        if not len(distances):
            distances = [line.length / 2]
        positions = (line.interpolate(float(distance)) for distance in distances)
        source = 'OpenStreetMap Overpass major-road way'
        tag = f'highway={tags.get("highway", "unknown")}'
        notes = 'Confirm highway identity and visibility by human review.'
    else:
        if len(coords) < 4 or coords[0] != coords[-1]:
            return []
        poly = Polygon(coords)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or poly.geom_type != 'Polygon':
            return []
        poly = project_geometry(forward, poly)
        if poly.area < 50000:
            return []
        core = poly.buffer(-PATCH_M / 2)
        placement = poly if core.is_empty else core
        minx, miny, maxx, maxy = placement.bounds
        grid = (Point(float(x), float(y)) for x in np.arange(minx + 1, maxx, 1100)
                for y in np.arange(miny + 1, maxy, 1100))
        positions = [point for point in grid if placement.covers(point)] or [placement.representative_point()]
        source = 'OpenStreetMap Overpass industrial way'
        tag = 'landuse=industrial' if tags.get('landuse') == 'industrial' else f'building={tags.get("building", "industrial")}'
        notes = 'Confirm industrial cover by human review.'
    points = []
    for position in positions:
        lon, lat = inverse(position.x, position.y)
        if in_search_area(area, lon, lat):
            points.append(reference_point(cls, area, lon, lat, source, tag, None,
                                          f'{notes} OSM way {item["id"]}.'))
    return points


def discover_reference_points(cls):
    indexed_areas = list(enumerate(AREAS[cls]))
    raster_class = cls in {'AnnualCrop', 'Pasture'}
    diagnostic = RUN_MODE == 'diagnostic'
    quota = DIAGNOSTIC_REFERENCE_QUOTA if diagnostic else max(12, math.ceil(MAX_ATTEMPTS / len(indexed_areas)))
    limit = DIAGNOSTIC_LOCATION_COUNT if diagnostic else MAX_ATTEMPTS
    groups = []
    first_sites = indexed_areas[:DIAGNOSTIC_INITIAL_SITES] if diagnostic else indexed_areas
    if raster_class:
        results = load_raster_sites(cls, first_sites, quota)
        groups.extend(results.get(area['site'], []) for _, area in first_sites)
    else:
        for _, area in first_sites:
            try:
                groups.append(osm_points(cls, area))
            except (CandidateTimeout, RequestFailed) as error:
                record_reference_error(cls, area['site'], error)
    found = thin(interleave_sites(groups), limit=limit)
    if diagnostic and len(found) < limit:
        for index, area in indexed_areas[DIAGNOSTIC_INITIAL_SITES:]:
            if raster_class:
                groups.append(load_raster_sites(cls, [(index, area)], quota).get(area['site'], []))
            else:
                try:
                    groups.append(osm_points(cls, area))
                except (CandidateTimeout, RequestFailed) as error:
                    record_reference_error(cls, area['site'], error)
            found = thin(interleave_sites(groups), limit=limit)
            if len(found) >= limit:
                break
    return found


search_errors = []
candidates = {}
for cls in CLASSES:
    candidates[cls] = discover_reference_points(cls)
    print(f'{cls}: {len(candidates[cls])} eligible locations after reference and spacing checks.', flush=True)
