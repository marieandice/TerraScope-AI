MANIFEST_COLUMNS = [
    'patch_id', 'filename', 'site', 'candidate_eurosat_label', 'reviewed_eurosat_label',
    'review_status', 'reviewer', 'is_ground_truth', 'quality_status', 'clear_fraction',
    'valid_fraction', 'reference_purity', 'reference_source', 'reference_class',
    'reference_year', 'reference_feature_id', 'latitude', 'longitude', 'bounds_wgs84',
    'crs', 'crs_transform', 'source_scene_id', 'source_product_id', 'acquisition_date',
    'tile_id', 'tile_geotiff', 'patch_row', 'patch_col', 'notes', 'reference_kind',
    'reference_metric', 'reference_source_url', 'reference_validation',
]

def read_csv_or_empty(path, columns):
    if path.exists():
        try:
            return pd.read_csv(path, dtype={'patch_id': str, 'tile_id': str}).astype(object).fillna('')
        except pd.errors.EmptyDataError:
            pass
    return pd.DataFrame(columns=columns)

def save_atomic_csv(frame, destination):
    temporary = destination.with_suffix('.csv.tmp')
    frame.to_csv(temporary, index=False)
    temporary.replace(destination)

manifest_df = read_csv_or_empty(MANIFEST, MANIFEST_COLUMNS)
if not {'patch_id', 'filename', 'candidate_eurosat_label', 'tile_id'}.issubset(manifest_df.columns):
    raise ValueError('The working manifest does not match the FAST notebook format.')
tile_log_df = read_csv_or_empty(TILE_LOG, ['tile_id', 'class', 'site', 'status', 'saved', 'checked',
                                         'elapsed_seconds', 'reason', 'reference_kind', 'mode', 'plan_version'])

@lru_cache(maxsize=100)
def projected_references(cls, site, crs):
    transformer = transformer_to(crs)
    return [(feature, project_geometry(transformer, feature['geometry']))
            for feature in SITE_REFS.get((cls, site), [])]

def geographic_patch(tile, r, c):
    size = CONFIG['PATCH_PIXELS']
    affine = window_transform(Window(c * size, r * size, size, size), tile['affine'])
    xmin, ymax = affine * (0, 0)
    xmax, ymin = affine * (size, size)
    back = transformer_back(tile['crs'])
    lon, lat = back.transform((xmin+xmax)/2, (ymin+ymax)/2)
    corners = [back.transform(x, y) for x, y in (
        (xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax)
    )]
    return box(xmin, ymin, xmax, ymax), lon, lat, corners, affine

def reference_check(cls, seed, grid, footprint, lon, lat, world, ghsl):
    kind = seed['reference_kind']
    base = (seed['seed_source'], seed['source_url'], seed['feature_id'], seed['reference_year'])
    if kind == 'manual':
        # This case is reached only for the single patch containing the
        # supplied coordinate. Quality is still checked at the full 64×64.
        return True, None, 'manual_coordinate', base, 'manual_location_needs_review'
    if kind in ('grazing_area', 'industrial_ghsl'):
        west, south, east, north = seed['reference_bbox']
        if not (west <= lon <= east and south <= lat <= north):
            return False, None, 'site_window', base, 'outside_documented_search_window'
    if cls == 'AnnualCrop':
        score = float((world == 40).mean())
        return score >= CONFIG['ANNUAL_CROP_REFERENCE_PURITY'], score, 'worldcover_cropland_fraction', base, 'reference_screened'
    if cls == 'Pasture':
        score = float((world == 30).mean())
        return score >= CONFIG['PASTURE_GRASS_REFERENCE_PURITY'], score, 'worldcover_grass_fraction', base, 'reference_screened'
    if kind == 'industrial_ghsl':
        score = float(np.isin(ghsl, [21, 22, 23, 24, 25]).mean())
        return score >= CONFIG['INDUSTRIAL_MIN_POLYGON_FRACTION'], score, 'ghsl_nonresidential_fraction', base, 'reference_screened'
    values = []
    for feature, geometry in projected_references(cls, seed['site'], grid['crs']):
        if not geometry.intersects(footprint):
            continue
        intersection = geometry.intersection(footprint)
        amount = intersection.length if cls == 'Highway' else intersection.area / footprint.area
        values.append((float(amount), feature))
    score, strongest = max(values, key=lambda value: value[0], default=(0.0, None))
    if strongest:
        base = (strongest['source'], strongest['source_url'], strongest['id'], strongest['year'])
    if cls == 'Highway':
        return score >= CONFIG['HIGHWAY_MIN_ROAD_LENGTH_M'], score, 'mapped_road_length_m', base, 'reference_screened'
    return score >= CONFIG['INDUSTRIAL_MIN_POLYGON_FRACTION'], score, 'industrial_polygon_fraction', base, 'reference_screened'

def save_tile_patches(cls, seed, grid, tif_path, scene_info, current_count, target, existing_ids):
    accepted, rejected = [], Counter()
    examined = 0
    patch_size = CONFIG['PATCH_PIXELS']
    side = CONFIG['TILE_PIXELS'] // patch_size
    use_ghsl = seed['reference_kind'] == 'industrial_ghsl'
    with rasterio.open(tif_path) as data:
        validate_tile(data, grid, 6 if use_ghsl else 5)
        array = data.read()
    rgb, scl, world = array[:3].astype('float32'), array[3], array[4]
    ghsl = array[5] if use_ghsl else None
    low, high = CONFIG['RGB_MIN_REFLECTANCE'], CONFIG['RGB_MAX_REFLECTANCE']
    rgb8 = np.moveaxis(np.clip((rgb-low)/(high-low)*255, 0, 255).astype('uint8'), 0, -1)
    if seed['reference_kind'] == 'manual':
        col, row = (~grid['affine']) * (grid['center_x'], grid['center_y'])
        cells = [(int(row // patch_size), int(col // patch_size))]
    else:
        cells = [(r, c) for r in range(side) for c in range(side)]
    for r, c in cells:
        if current_count + len(accepted) >= target:
            break
        patch_id = f'ph4_{grid["tile_id"]}_r{r}c{c}'
        if patch_id in existing_ids:
            continue
        examined += 1
        ys = slice(r * patch_size, (r + 1) * patch_size)
        xs = slice(c * patch_size, (c + 1) * patch_size)
        rgb_patch, scl_patch = rgb[:, ys, xs], scl[ys, xs]
        valid = (rgb_patch != 0).all(axis=0) & np.isin(scl_patch, [2,3,4,5,6,7,8,9,10,11])
        clear = valid & ~np.isin(scl_patch, [3,8,9,10,11])
        valid_fraction, clear_fraction = float(valid.mean()), float(clear.mean())
        if valid_fraction < CONFIG['MIN_VALID_FRACTION']:
            rejected['nodata_or_invalid'] += 1
            continue
        if clear_fraction < CONFIG['MIN_CLEAR_FRACTION']:
            rejected['cloud_shadow_or_haze'] += 1
            continue
        patch, lon, lat, bounds, affine = geographic_patch(grid, r, c)
        passes, score, metric, reference, validation = reference_check(
            cls, seed, grid, patch, lon, lat, world[ys, xs],
            ghsl[ys, xs] if use_ghsl else None,
        )
        if not passes:
            rejected['weak_reference_match'] += 1
            continue
        source, source_url, feature_id, year = reference
        path = ROOT / cls / f'{patch_id}.png'
        if not path.exists():
            temp = path.with_suffix('.png.tmp')
            Image.fromarray(rgb8[ys, xs]).save(temp, format='PNG')
            temp.replace(path)
        notes = ('Human review of land use and image date is required. '
                 + seed.get('manual_notes', ''))
        accepted.append({
            'patch_id': patch_id, 'filename': str(path), 'site': seed['site'],
            'candidate_eurosat_label': cls, 'reviewed_eurosat_label': '',
            'review_status': 'not_reviewed', 'reviewer': '', 'is_ground_truth': False,
            'quality_status': 'accepted_candidate', 'clear_fraction': round(clear_fraction, 5),
            'valid_fraction': round(valid_fraction, 5),
            'reference_purity': round(score, 5) if score is not None else '',
            'reference_source': source, 'reference_class': metric, 'reference_year': year,
            'reference_feature_id': feature_id, 'latitude': round(lat, 7),
            'longitude': round(lon, 7), 'bounds_wgs84': json.dumps(bounds),
            'crs': grid['crs'], 'crs_transform': json.dumps(list(affine)[:6]),
            'source_scene_id': scene_info.get('system_id', ''),
            'source_product_id': scene_info.get('product_id', ''),
            'acquisition_date': scene_info.get('acquisition', ''), 'tile_id': grid['tile_id'],
            'tile_geotiff': str(tif_path), 'patch_row': r, 'patch_col': c, 'notes': notes,
            'reference_kind': seed['reference_kind'], 'reference_metric': metric,
            'reference_source_url': source_url, 'reference_validation': validation,
        })
    return accepted, examined, rejected
