from collections import defaultdict
from functools import lru_cache
import hashlib
import json
import math


SENTINEL_COLLECTION = 'COPERNICUS/S2_SR_HARMONIZED'
PATCH_GRID_SIZE = 64
SCENE_CACHE = CACHE_ROOT / 'scene_shortlists_v1'
GRID_CACHE = CACHE_ROOT / 'scene_grids_v1'
QUALITY_CACHE = CACHE_ROOT / 'patch_quality_v1'
for folder in (SCENE_CACHE, GRID_CACHE, QUALITY_CACHE):
    folder.mkdir(parents=True, exist_ok=True)


def _cache_file(directory, identity):
    payload = json.dumps(identity, sort_keys=True, separators=(',', ':'))
    return directory / (hashlib.sha256(payload.encode()).hexdigest() + '.json')


def _read_cached_json(path):
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
    return None


@lru_cache(maxsize=64)
def _coordinate_transforms(crs):
    return (
        Transformer.from_crs('EPSG:4326', crs, always_xy=True),
        Transformer.from_crs(crs, 'EPSG:4326', always_xy=True),
    )


def _native_grid(description):
    if not isinstance(description, dict):
        return None
    crs = description.get('crs')
    raw = description.get('transform')
    if not crs or not isinstance(raw, (list, tuple)) or len(raw) != 6:
        return None
    transform = [float(value) for value in raw]
    if not all(math.isfinite(value) for value in transform):
        return None
    a, b, _, d, e, _ = transform
    if not all(math.isclose(size, 10.0, rel_tol=0, abs_tol=1e-6)
               for size in (math.hypot(a, d), math.hypot(b, e))):
        return None
    return {'crs': crs, 'transform': transform}


def _aligned_grid(point, source_grid):
    crs = source_grid['crs']
    a, b, c, d, e, f = source_grid['transform']
    to_utm, to_geo = _coordinate_transforms(crs)
    x, y = to_utm.transform(point['longitude'], point['latitude'])
    determinant = a * e - b * d
    if not math.isfinite(x) or not math.isfinite(y) or abs(determinant) < 1e-12:
        raise ValueError('Cannot place a patch on the native B4 grid.')
    col = math.floor((e * (x - c) - b * (y - f)) / determinant) - PATCH_GRID_SIZE // 2
    row = math.floor((a * (y - f) - d * (x - c)) / determinant) - PATCH_GRID_SIZE // 2
    transform = [a, b, c + a * col + b * row, d, e, f + d * col + e * row]
    ring = _footprint_ring(transform)
    coordinates = [to_geo.transform(*xy) for xy in ring[:-1]]
    longitudes, latitudes = zip(*coordinates)
    return {
        'crs': crs, 'transform': transform,
        'bounds': [min(longitudes), min(latitudes), max(longitudes), max(latitudes)],
    }


def _footprint_ring(transform):
    a, b, c, d, e, f = transform
    n = PATCH_GRID_SIZE
    return [[a * col + b * row + c, d * col + e * row + f]
            for col, row in [(0, 0), (n, 0), (n, n), (0, n), (0, 0)]]


def _scene_query(points, include_projection):
    collection = ee.ImageCollection(SENTINEL_COLLECTION).filterDate(DATE_START, DATE_END)
    collection = collection.filter(ee.Filter.lte('CLOUDY_PIXEL_PERCENTAGE', MAX_SCENE_CLOUD))

    def shortlist(point):
        location = ee.Geometry.Point([point['longitude'], point['latitude']])
        preferred_year = PREFERRED_YEAR[point['class_name']]

        def rank(image):
            cloud = ee.Number(image.get('CLOUDY_PIXEL_PERCENTAGE'))
            year_offset = ee.Number(image.date().get('year')).subtract(preferred_year).abs()
            return image.set('terrascope_rank', cloud.add(year_offset.multiply(1.5)))

        def describe(item):
            image = ee.Image(item)
            metadata = {
                'scene_index': image.get('system:index'),
                'date': image.date().format('YYYY-MM-dd'),
                'scene_cloud': image.get('CLOUDY_PIXEL_PERCENTAGE'),
                'mgrs_tile': image.get('MGRS_TILE'),
            }
            if include_projection:
                # Describe emits the JSON form of the projection and its affine.
                metadata['native_grid'] = ee.Algorithms.Describe(image.select('B4').projection())
            return ee.Dictionary(metadata)

        ranked = collection.filterBounds(location).map(rank).sort('terrascope_rank')
        return ranked.toList(SCENES_TO_CHECK).map(describe)

    # One computation returns a list in the same order as the location batch.
    return ee.List([shortlist(point) for point in points])


def select_scene_batch(points, *, deadline=None):
    """Return an ordered list of scene-option lists, one list per point."""
    results = [None] * len(points)
    missing = []
    for index, point in enumerate(points):
        identity = {
            'collection': SENTINEL_COLLECTION, 'coordinates': [point['longitude'], point['latitude']],
            'dates': [DATE_START, DATE_END], 'scene_cloud_max': MAX_SCENE_CLOUD,
            'count': SCENES_TO_CHECK, 'preferred_year': PREFERRED_YEAR[point['class_name']],
        }
        cache_path = _cache_file(SCENE_CACHE, identity)
        data = _read_cached_json(cache_path)
        if isinstance(data, list):
            results[index] = data
        else:
            missing.append((index, point, cache_path))

    with timed('scene_selection', candidates=len(points), cache_hits=len(points) - len(missing)):
        if missing:
            requested_points = [point for _, point, _ in missing]
            try:
                batches = ee_value(_scene_query(requested_points, True), 'Select Sentinel-2 scenes',
                                   deadline=deadline)
            except RequestFailed as exc:
                message = safe_error(exc).lower()
                if 'describe' not in message and 'projection' not in message:
                    raise
                # Fallback for a server that cannot describe a projection inside a list.
                batches = ee_value(_scene_query(requested_points, False), 'Select Sentinel-2 scenes and dates',
                                   deadline=deadline)
            if not isinstance(batches, list) or len(batches) != len(missing):
                raise RequestFailed('Earth Engine returned an incomplete scene shortlist batch.')
            for (index, _, cache_path), rows in zip(missing, batches):
                if not isinstance(rows, list):
                    raise RequestFailed('Earth Engine returned an invalid scene shortlist.')
                results[index] = rows
                atomic_json(cache_path, rows)

        output = []
        for point, rows in zip(points, results):
            options = []
            for row in rows:
                scene_index = row.get('scene_index')
                if not scene_index:
                    continue
                scene_id = f'{SENTINEL_COLLECTION}/{scene_index}'
                scene = {key: value for key, value in row.items() if key not in ('native_grid', 'scene_index')}
                scene['scene_id'] = scene_id
                if known_bad_scene(scene_id):
                    options.append({**scene, 'error': 'Scene is known to be unavailable.'})
                    continue
                cache_path = _cache_file(GRID_CACHE, scene_id)
                source_grid = _native_grid(_read_cached_json(cache_path))
                if source_grid is None:
                    source_grid = _native_grid(row.get('native_grid'))
                    if source_grid is None:
                        try:
                            details = ee_value(ee.Image(scene_id).select('B4').projection(),
                                               'Read native B4 grid', deadline=deadline, scene_id=scene_id)
                        except SceneUnavailable as exc:
                            options.append({**scene, 'error': safe_error(exc)})
                            continue
                        source_grid = _native_grid(details)
                    if source_grid is not None:
                        atomic_json(cache_path, source_grid)
                if source_grid is None:
                    options.append({**scene, 'error': 'Missing or non-10 m native B4 grid.'})
                    continue
                try:
                    scene.update(_aligned_grid(point, source_grid))
                except (ValueError, ArithmeticError) as exc:
                    scene['error'] = safe_error(exc)
                options.append(scene)
            output.append(options)
        return output
