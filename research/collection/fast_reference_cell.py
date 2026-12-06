from functools import lru_cache
from urllib.parse import urlsplit
from requests.exceptions import HTTPError, RequestException

WORLD_COVER = ee.ImageCollection('ESA/WorldCover/v200').first().select('Map')
GHSL_CHARACTERISTICS = ee.Image('JRC/GHSL/P2023A/GHS_BUILT_C/2018').select('built_characteristics')
GHSL_NONRESIDENTIAL = GHSL_CHARACTERISTICS.gte(21).And(GHSL_CHARACTERISTICS.lte(25))
GHSL_CATALOG = 'https://developers.google.com/earth-engine/datasets/catalog/JRC_GHSL_P2023A_GHS_BUILT_C'
WORLD_COVER_CATALOG = 'https://developers.google.com/earth-engine/datasets/catalog/ESA_WorldCover_v200'
OSM_CATALOG = 'https://www.openstreetmap.org/copyright'
REFERENCE_SESSION = requests.Session()
REFERENCE_SESSION.headers.update({'User-Agent': 'TerraScope-Educational-Candidate-Search/2.0'})

def csv_records(path):
    if path.is_file():
        try:
            return pd.read_csv(path).astype(object).fillna('').to_dict('records')
        except pd.errors.EmptyDataError:
            pass
    return []

ERRORS = csv_records(ERROR_LOG)
SEARCH_LOG = META / 'reference_search_log.csv'
SEARCH_EVENTS = []

def write_rows(path, rows, columns):
    temp = path.with_suffix('.csv.tmp')
    pd.DataFrame(rows, columns=columns).to_csv(temp, index=False)
    temp.replace(path)

def clean_error(error):
    return re.sub(r'https?://\S+', '[URL hidden]', ' '.join(str(error).split()))[:480]

def record_error(stage, cls, site, exc):
    message = clean_error(exc)
    ERRORS.append({'timestamp_utc': datetime.now(timezone.utc).isoformat(), 'stage': stage,
                   'class': cls, 'site': site, 'error': message})
    write_rows(ERROR_LOG, ERRORS, ['timestamp_utc', 'stage', 'class', 'site', 'error'])
    print(f'  {cls} / {site} / {stage}: {message}', flush=True)

def search_event(cls, site, source, status, started, detail=''):
    elapsed = round(time.monotonic() - started, 2)
    row = dict(class_name=cls, site=site, source=source, status=status,
               seconds=elapsed, detail=str(detail))
    SEARCH_EVENTS.append(row)
    write_rows(SEARCH_LOG, SEARCH_EVENTS, ['class_name', 'site', 'source', 'status', 'seconds', 'detail'])
    print(f'  {cls} / {site} / {source}: {status} in {elapsed:.1f}s. {detail}', flush=True)

def uloc(lon, lat):
    zone = max(1, min(60, int((lon + 180) / 6) + 1))
    return f'EPSG:{(32600 if lat >= 0 else 32700) + zone}'

@lru_cache(maxsize=32)
def transformer_to(crs):
    return Transformer.from_crs('EPSG:4326', crs, always_xy=True)

@lru_cache(maxsize=32)
def transformer_back(crs):
    return Transformer.from_crs(crs, 'EPSG:4326', always_xy=True)

def project_geometry(transformer, geometry):
    # Compatible with Shapely 2.0 and newer without shapely.ops.transform warnings.
    from shapely import transform
    def reproject(xy):
        return np.column_stack(transformer.transform(xy[:, 0], xy[:, 1]))
    return transform(geometry, reproject)

def cache_read(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None

def cache_write(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temp.replace(path)

def reference_json(source, method, url, **kwargs):
    timeout = kwargs.pop('timeout', (6, CONFIG['OSM_TIMEOUT_SECONDS']))
    path = None
    if method == 'GET':
        key = hashlib.sha256(json.dumps([url, kwargs.get('params')], sort_keys=True).encode()).hexdigest()[:24]
        path = OSM_CACHE / f'reference-v2-{key}.json'
        cached = cache_read(path)
        if isinstance(cached, dict):
            return cached
    response = REFERENCE_SESSION.request(method, url, timeout=timeout, **kwargs)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError(f'{source} returned an invalid JSON response.')
    if payload.get('error') or payload.get('remark'):
        raise ValueError(f'{source} reported {clean_error(payload.get("error") or payload["remark"])}')
    if path and isinstance(payload.get('features'), list) and not payload.get('exceededTransferLimit'):
        cache_write(path, payload)
    return payload

OSM_OFFLINE_HOSTS = set()

def overpass_elements(cls, site, bbox):
    west, south, east, north = bbox
    bounds = f'{south:.5f},{west:.5f},{north:.5f},{east:.5f}'
    tags = ('["highway"~"^(motorway|trunk|primary|motorway_link|trunk_link)$"]'
            if cls == 'Highway' else '["landuse"="industrial"]')
    query = (f'[out:json][timeout:{CONFIG["OSM_QUERY_TIMEOUT_SECONDS"]}];'
             f'way{tags}({bounds});out geom {CONFIG["OSM_MAX_WAYS_PER_SITE"]};')
    key = hashlib.sha256(query.encode()).hexdigest()[:24]
    cache = OSM_CACHE / f'v2-{key}.json'
    cached = cache_read(cache)
    if isinstance(cached, list):
        search_event(cls, site, 'Overpass', 'cache_hit', time.monotonic(), f'{len(cached)} ways')
        return cached
    for round_number in range(CONFIG['OSM_MAX_ROUNDS']):
        attempted = False
        for endpoint in CONFIG['OSM_ENDPOINTS']:
            host = urlsplit(endpoint).netloc
            if host in OSM_OFFLINE_HOSTS:
                continue
            attempted = True
            started = time.monotonic()
            print(f'  {cls} / {site}: trying {host} (round {round_number + 1}).', flush=True)
            try:
                payload = reference_json('Overpass', 'POST', endpoint, data={'data': query})
                elements = payload.get('elements')
                if not isinstance(elements, list):
                    raise ValueError('Overpass response has no elements list.')
                cache_write(cache, elements)
                search_event(cls, site, host, 'ok' if elements else 'empty', started,
                             f'{len(elements)} ways')
                return elements
            except (RequestException, ValueError) as exc:
                search_event(cls, site, host, 'failed', started, clean_error(exc))
                # Do not pay the same connect/read timeout at every site.
                status = exc.response.status_code if isinstance(exc, HTTPError) and exc.response is not None else None
                if isinstance(exc, (requests.Timeout, requests.ConnectionError)) or status in (403, 429, 502, 503, 504):
                    OSM_OFFLINE_HOSTS.add(host)
        if not attempted:
            break
        if round_number + 1 < CONFIG['OSM_MAX_ROUNDS'] and any(
            urlsplit(url).netloc not in OSM_OFFLINE_HOSTS for url in CONFIG['OSM_ENDPOINTS']
        ):
            time.sleep(2 ** round_number)
    return []

def parse_osm_geometries(cls, elements, bbox):
    features = []
    area = box(*bbox)
    for item in elements:
        coords = [(point['lon'], point['lat']) for point in item.get('geometry', [])
                  if 'lon' in point and 'lat' in point]
        if cls == 'Industrial' and (len(coords) < 4 or coords[0] != coords[-1]):
            continue
        if len(coords) < 2:
            continue
        geom = LineString(coords) if cls == 'Highway' else Polygon(coords)
        if not geom.is_valid:
            geom = geom.buffer(0)
        if geom.is_empty or not geom.intersects(area):
            continue
        features.append(dict(id=f'OSM way {item.get("id")}', geometry=geom,
                             source='OpenStreetMap major-road geometry' if cls == 'Highway'
                                    else 'OpenStreetMap industrial land-use polygon',
                             source_url=OSM_CATALOG, year='OSM snapshot'))
    return features

def make_seed(cls, site, lon, lat, source, source_url, feature_id, kind, **extra):
    return {'class': cls, 'site': site, 'lon': float(lon), 'lat': float(lat), 'seed_source': source,
            'source_url': source_url, 'feature_id': str(feature_id), 'reference_kind': kind, **extra}

def geometry_seeds(cls, site, bbox, features, limit):
    result = []
    area = box(*bbox)
    for feature in features:
        # Clip only for choosing seeds. Store the original geometry for
        # scoring any adjacent patches in the downloaded tile.
        clipped = feature['geometry'].intersection(area)
        parts = list(clipped.geoms) if hasattr(clipped, 'geoms') else [clipped]
        for part in parts:
            if part.is_empty or part.geom_type != ('LineString' if cls == 'Highway' else 'Polygon'):
                continue
            mid = part.representative_point()
            crs = uloc(mid.x, mid.y)
            local = project_geometry(transformer_to(crs), part)
            if cls == 'Highway':
                if local.length < CONFIG['HIGHWAY_MIN_ROAD_LENGTH_M']:
                    continue
                count = max(1, math.ceil(local.length / 1250))
                points = [local.interpolate((i + .5) / count, normalized=True) for i in range(count)]
            else:
                if local.area < 12000:
                    continue
                points = [local.representative_point()]
            for point in points:
                lon, lat = transformer_back(crs).transform(point.x, point.y)
                result.append(make_seed(cls, site, lon, lat, feature['source'], feature['source_url'],
                                        feature['id'], 'geometry', reference_year=feature['year']))
    rng = random.Random(CONFIG['SEED'] + sum(map(ord, site)))
    rng.shuffle(result)
    return result[:limit]

def raster_seeds(cls, site, bbox, limit, source, url, feature_id, kind, year):
    scale = 30 if kind == 'industrial_ghsl' else 100
    mask = (GHSL_NONRESIDENTIAL if kind == 'industrial_ghsl'
            else WORLD_COVER.eq(40 if cls == 'AnnualCrop' else 30))
    key = hashlib.sha256(json.dumps([cls, site, bbox, limit, scale, kind, year, CONFIG['SEED']]).encode()).hexdigest()[:24]
    path = OSM_CACHE / f'raster-v2-{key}.json'
    started = time.monotonic()
    cached = cache_read(path)
    if isinstance(cached, list):
        search_event(cls, site, source, 'cache_hit', started, f'{len(cached)} eligible pixels')
        return cached
    print(f'  {cls} / {site}: sampling eligible raster pixels.', flush=True)
    roi = ee.Geometry.Rectangle(bbox, geodesic=False)
    image = mask.selfMask().rename('candidate').toByte()
    sample = image.stratifiedSample(
        numPoints=0, classBand='candidate', classValues=[1], classPoints=[limit],
        region=roi, scale=scale, seed=CONFIG['SEED'], tileScale=4, geometries=True, dropNulls=True,
    )
    features = sample.getInfo().get('features', [])
    rows = []
    for feature in features:
        lon, lat = feature['geometry']['coordinates']
        rows.append(make_seed(cls, site, lon, lat, source, url, feature_id, kind,
                              reference_year=year, reference_bbox=list(bbox)))
    if kind in ('industrial_ghsl', 'grazing_area'):
        west, south, east, north = bbox
        lon, lat = (west + east)/2, (south + north)/2
        rows.sort(key=lambda seed: (seed['lon']-lon)**2 + (seed['lat']-lat)**2)
    cache_write(path, rows)
    search_event(cls, site, source, 'ok' if rows else 'empty', started, f'{len(rows)} eligible pixels')
    return rows

def read_manual_seeds():
    filename = CONFIG['MANUAL_SEED_FILE']
    if not filename:
        return []
    frame = pd.read_csv(filename).fillna('')
    required = {'class', 'site', 'longitude', 'latitude'}
    if missing := required - set(frame.columns):
        raise ValueError(f'Manual candidate CSV is missing columns: {sorted(missing)}')
    rows = []
    for i, row in frame.iterrows():
        cls, site = str(row['class']).strip(), str(row['site']).strip()
        try:
            lon, lat = float(row['longitude']), float(row['latitude'])
            if cls not in CLASSES or not site or not (116 <= lon <= 127 and 4.5 <= lat <= 22):
                raise ValueError('Use a supported class, site, and numeric longitude and latitude in the Philippine search extent.')
        except (TypeError, ValueError) as exc:
            record_error('manual_csv', cls, f'row {i + 2}', exc)
            continue
        rows.append(make_seed(cls, site, lon, lat, 'User-supplied candidate coordinate',
                              str(row.get('source_url', '')), f'Manual CSV row {i + 2}', 'manual',
                              reference_year='', manual_notes=str(row.get('notes', ''))))
    return rows
