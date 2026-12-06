def xy_projected(lon, lat, crs):
    return transformer_to(crs).transform(lon, lat)

def far_enough(seed, accepted):
    crs = uloc(seed['lon'], seed['lat'])
    x, y = xy_projected(seed['lon'], seed['lat'], crs)
    minimum = CONFIG['MIN_TILE_CENTER_DISTANCE_M']
    return all(
        math.hypot(x - old_x, y - old_y) >= minimum
        for old_x, old_y in (xy_projected(other['lon'], other['lat'], crs) for other in accepted)
    )

def find_geometry(cls, site, bbox):
    started = time.monotonic()
    try:
        features = parse_osm_geometries(cls, overpass_elements(cls, site, bbox), bbox)
    except (ValueError, TypeError) as exc:
        search_event(cls, site, 'OSM geometry', 'failed', started, clean_error(exc))
        return []
    return features

def try_source(cls, site, source, work):
    started = time.monotonic()
    try:
        features = work()
    except Exception as exc:
        search_event(cls, site, source, 'failed', started, clean_error(exc))
        record_error('reference_search', cls, site, exc)
        return []
    return features

def interleave(seeds):
    by_site = defaultdict(list)
    for seed in seeds:
        by_site[seed['site']].append(seed)
    longest = max((len(group) for group in by_site.values()), default=0)
    return (group[i] for i in range(longest) for group in by_site.values() if i < len(group))

def discover_site(cls, site, bbox, limit):
    if cls == 'AnnualCrop':
        return raster_seeds(cls, site, bbox, limit * 4, 'ESA WorldCover 2021 cropland',
                            WORLD_COVER_CATALOG, 'WC-2021-40', 'annual_crop', '2021')
    if cls == 'Pasture':
        url, evidence = FAST_PASTURE_EVIDENCE[site]
        return raster_seeds(cls, site, bbox, limit * 8, evidence + ' + ESA WorldCover grassland',
                            url, site, 'grazing_area', 'WorldCover 2021; see grazing source')

    refs = find_geometry(cls, site, bbox)
    seeds = geometry_seeds(cls, site, bbox, refs, limit * 4)
    if seeds:
        SITE_REFS[(cls, site)] = refs
        return seeds

    if cls == 'Highway':
        started = time.monotonic()
        try:
            refs = dpwh_features(site, bbox)
        except Exception as exc:
            search_event(cls, site, 'DPWH Expressway', 'failed', started, clean_error(exc))
            return []
        search_event(cls, site, 'DPWH Expressway', 'ok' if refs else 'empty', started, f'{len(refs)} lines')
        SITE_REFS[(cls, site)] = refs
        return geometry_seeds(cls, site, bbox, refs, limit * 4)

    if site == 'Mactan Economic Zone 1':
        refs = try_source(cls, site, 'Mapped Mactan manufacturing lots', lambda: mactan_lot_features(site, bbox))
        seeds = geometry_seeds(cls, site, bbox, refs, limit * 4)
        if seeds:
            SITE_REFS[(cls, site)] = refs
            return seeds
    url, evidence = FAST_INDUSTRIAL_EVIDENCE[site]
    return raster_seeds(cls, site, bbox, limit * 8, evidence + ' + JRC GHSL non-residential',
                        url, site, 'industrial_ghsl', 'GHSL 2018; see PEZA listing')

SITE_REFS = defaultdict(list)
SEEDS_BY_CLASS = {}
AREAS.update(Highway=FAST_HIGHWAY_AREAS, Industrial=FAST_INDUSTRIAL_AREAS, Pasture=FAST_PASTURE_AREAS)
manual_seeds = read_manual_seeds()
quick = CONFIG['MODE'] == 'quick'
per_site = CONFIG['MAX_SEEDS_PER_SITE_QUICK'] if quick else CONFIG['MAX_SEEDS_PER_SITE_FULL']

for cls in CLASSES:
    regions = AREAS[cls]
    if quick:
        regions = regions[:CONFIG['MAX_SITES_QUICK']]
    found = []
    for site, bbox in tqdm(regions, desc=f'Find {cls} reference areas'):
        started = time.monotonic()
        seeds = try_source(cls, site, 'Discovery', lambda: discover_site(cls, site, bbox, per_site))
        found.extend(seeds)
        search_event(cls, site, 'Site result', 'candidate_locations' if seeds else 'no_candidates',
                     started, f'{len(seeds)} candidate coordinates')
    user_seeds = [row for row in manual_seeds if row['class'] == cls]
    if user_seeds:
        search_event(cls, 'Manual CSV', 'Manual CSV', 'ok', time.monotonic(),
                     f'{len(user_seeds)} supplied coordinates')
    primary = user_seeds + found if CONFIG['MANUAL_SEEDS_FIRST'] else found + user_seeds
    grouped = list(interleave(primary))
    preferred = 'manual' if CONFIG['MANUAL_SEEDS_FIRST'] else None
    if preferred:
        grouped.sort(key=lambda row: row['reference_kind'] != preferred)
    else:
        grouped.sort(key=lambda row: row['reference_kind'] == 'manual')
    selected = []
    for seed in grouped:
        if far_enough(seed, selected):
            selected.append(seed)
    SEEDS_BY_CLASS[cls] = selected
    print(f'{cls}: {len(primary)} reference coordinates → {len(selected)} separated tile centers.', flush=True)

seed_rows = [seed for rows in SEEDS_BY_CLASS.values() for seed in rows]
columns = ['class', 'site', 'longitude', 'latitude', 'seed_source', 'source_url',
           'feature_id', 'reference_kind', 'reference_year', 'reference_bbox', 'manual_notes']
write_rows(SEED_LOG, [{**seed, 'longitude': seed['lon'], 'latitude': seed['lat']} for seed in seed_rows], columns)
print('Candidate tile centers:', SEED_LOG)
