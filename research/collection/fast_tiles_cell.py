HTTP = requests.Session()

def tile_grid(seed):
    crs = uloc(seed['lon'], seed['lat'])
    cx, cy = xy_projected(seed['lon'], seed['lat'], crs)
    size = CONFIG['TILE_PIXELS'] * CONFIG['METERS_PER_PIXEL']
    step = CONFIG['METERS_PER_PIXEL']
    x0 = math.floor((cx - size / 2) / step) * step
    y0 = math.ceil((cy + size / 2) / step) * step
    affine = Affine(step, 0, x0, 0, -step, y0)
    identity = f'{seed["class"]}|{seed["site"]}|{crs}|{x0}|{y0}'
    if seed['reference_kind'] == 'industrial_ghsl':
        # Older five-band tiles have no GHSL reference layer.
        identity += '|ghsl2018'
    if seed['reference_kind'] == 'manual':
        identity += '|manual'
    return dict(crs=crs, affine=affine, tile_id=hashlib.sha1(identity.encode()).hexdigest()[:14],
                center_x=cx, center_y=cy)

def validate_tile(dataset, grid, band_count):
    pixels = CONFIG['TILE_PIXELS']
    if (dataset.count, dataset.width, dataset.height) != (band_count, pixels, pixels):
        raise ValueError(f'Expected {band_count} bands and {pixels} × {pixels} pixels.')
    expected_crs = rasterio.crs.CRS.from_string(grid['crs'])
    if dataset.crs != expected_crs or not dataset.transform.almost_equals(grid['affine'], precision=1e-6):
        raise ValueError('GeoTIFF CRS or pixel grid differs from the requested tile.')

def earth_engine_tile_download(seed, grid, filename):
    started = time.monotonic()
    center = ee.Geometry.Point([seed['lon'], seed['lat']])
    # Restrict to the same UTM zone as the 10 m export grid. This keeps RGB
    # on its native Sentinel-2 grid. SCL and reference bands use nearest
    # neighbor alignment to the RGB grid.
    zone = grid['crs'][-2:]
    collection = (
        ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED')
        .filterBounds(center)
        .filterDate(CONFIG['START_DATE'], CONFIG['END_DATE_EXCLUSIVE'])
        .filter(ee.Filter.stringStartsWith('MGRS_TILE', zone))
        .filter(ee.Filter.lte('CLOUDY_PIXEL_PERCENTAGE', CONFIG['MAX_SCENE_CLOUD_PERCENT']))
        .sort('CLOUDY_PIXEL_PERCENTAGE')
    )
    scene = ee.Image(collection.first())
    imagery = scene.select(['B4', 'B3', 'B2', 'SCL']).addBands(WORLD_COVER.rename('WorldCover'))
    use_ghsl = seed['reference_kind'] == 'industrial_ghsl'
    if use_ghsl:
        imagery = imagery.addBands(GHSL_CHARACTERISTICS.rename('GHSL'))
    size = CONFIG['TILE_PIXELS']
    url = imagery.unmask(0).toUint16().getDownloadURL({
        'crs': grid['crs'], 'crs_transform': list(grid['affine'])[:6],
        'dimensions': [size, size], 'format': 'GEO_TIFF',
    })
    selected = time.monotonic()
    response = HTTP.get(url, timeout=(10, CONFIG['EE_DOWNLOAD_TIMEOUT_SECONDS']))
    response.raise_for_status()
    content = response.content
    if content[:4] not in (b'II*\x00', b'MM\x00*'):
        raise ValueError('Earth Engine returned a response other than a TIFF.')
    with MemoryFile(content) as memory, memory.open() as raster:
        validate_tile(raster, grid, 6 if use_ghsl else 5)
    info = ee.Dictionary({
        'system_id': scene.get('system:id'), 'product_id': scene.get('PRODUCT_ID'),
        'acquisition': scene.date().format('YYYY-MM-dd'),
    }).getInfo()
    temporary = filename.with_suffix('.tif.tmp')
    temporary.write_bytes(content)
    temporary.replace(filename)
    cache_write(filename.with_suffix('.scene.json'), info)
    print(f"  {seed['site']}: scene/export setup {selected-started:.1f}s, "
          f"download, validation and metadata {time.monotonic()-selected:.1f}s.", flush=True)
    return info

def download_with_limited_retries(seed, grid, filename):
    scene_path = filename.with_suffix('.scene.json')
    scene_info = cache_read(scene_path)
    if filename.is_file() and isinstance(scene_info, dict):
        try:
            with rasterio.open(filename) as raster:
                validate_tile(raster, grid, 6 if seed['reference_kind'] == 'industrial_ghsl' else 5)
        except (ValueError, rasterio.errors.RasterioError):
            print(f"  Replacing an invalid cached tile for {seed['site']}.", flush=True)
        else:
            return scene_info
    for attempt in range(CONFIG['MAX_RETRIES'] + 1):
        try:
            return earth_engine_tile_download(seed, grid, filename)
        except Exception as exc:
            permanent = any(token in str(exc).lower() for token in (
                'not found', 'image.load', 'permission denied', 'no bands',
                'collection is empty', 'does not exist', 'parameter \'input\' is required',
            ))
            if permanent or attempt == CONFIG['MAX_RETRIES']:
                raise
            print(f"  Retrying tile for {seed['site']}: {clean_error(exc)}", flush=True)
            time.sleep(min(2 ** attempt, 8))
