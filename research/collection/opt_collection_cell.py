from collections import Counter
from itertools import islice
from rasterio.io import MemoryFile

MANIFEST = ROOT / 'metadata' / 'philippine_four_class_candidates.csv'
QUALITY = ROOT / 'metadata' / 'philippine_four_class_quality_report.csv'
DUPES = ROOT / 'metadata' / 'philippine_four_class_duplicates.csv'
OUTCOMES = ROOT / 'metadata' / 'candidate_outcomes.csv'
TIMINGS = ROOT / 'reports' / 'stage_timings.csv'
STATE_FILE = ROOT / 'metadata' / 'collection_checkpoint.json'

M_COLS = [
    'patch_id', 'filename', 'site', 'province', 'latitude', 'longitude',
    'sentinel_item', 'acquisition_date', 'candidate_eurosat_label',
    'reviewed_eurosat_label', 'review_status', 'reviewer', 'is_ground_truth',
    'quality_status', 'quality_score', 'reference_source', 'reference_class',
    'reference_score', 'notes', 'geotiff_filename', 'relative_path',
    'geotiff_relative_path', 'crs', 'crs_transform', 'footprint_wgs84',
    'rgb_valid_fraction', 'scl_valid_fraction', 'local_bad_scl_fraction',
    'aot_mean', 'scene_cloud_percent', 'sha256', 'pixel_sha256', 'source_bands',
    'source_resolution_m', 'patch_width', 'patch_height',
]
Q_COLS = [
    'candidate_id', 'candidate_eurosat_label', 'site', 'province', 'latitude',
    'longitude', 'sentinel_item', 'acquisition_date', 'scene_cloud_percent',
    'rgb_valid_fraction', 'scl_valid_fraction', 'local_bad_scl_fraction',
    'aot_mean', 'quality_score', 'quality_status', 'reason', 'reference_source',
    'reference_class',
]
D_COLS = ['candidate_id', 'candidate_eurosat_label', 'site', 'latitude',
          'longitude', 'duplicate_of', 'reason']
O_COLS = ['candidate_id', 'candidate_eurosat_label', 'site', 'province',
          'latitude', 'longitude', 'outcome', 'passed_quality', 'saved', 'seconds', 'reason']
T_COLS = ['timestamp_utc', 'stage', 'seconds', 'status']

def atomic_write(path, data):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)

def atomic_csv(path, rows, columns):
    table = pd.DataFrame.from_records(rows)
    ordered = columns + [column for column in table if column not in columns]
    atomic_write(path, table.reindex(columns=ordered).to_csv(index=False).encode('utf-8'))

def within(base, relative_path):
    path = (base / relative_path).resolve()
    if not path.is_relative_to(base.resolve()):
        raise ValueError(f'Path is outside the dataset folder: {relative_path}')
    return path

def record_has_images(row):
    for column in ('relative_path', 'geotiff_relative_path'):
        relative_path = row.get(column)
        if not isinstance(relative_path, str):
            return False
        if not within(ROOT, relative_path).is_file():
            return False
    return True

def import_prior_records():
    if RESUME_MANIFEST_PATH is None:
        return []
    manifest_path = Path(RESUME_MANIFEST_PATH)
    if not manifest_path.is_file():
        raise FileNotFoundError(f'Resume manifest not found: {manifest_path}')
    source_root = manifest_path.parent.parent
    rows = pd.read_csv(manifest_path).replace({np.nan: None}).to_dict('records')
    imported = []
    for row in rows:
        if row.get('quality_status') != 'accepted' or row.get('candidate_eurosat_label') not in CLASSES:
            continue
        paths = [row.get(name) for name in ('relative_path', 'geotiff_relative_path')]
        if not all(isinstance(path, str) for path in paths):
            continue
        sources = [within(source_root, path) for path in paths]
        if not all(path.is_file() for path in sources):
            print(f"Resume skipped {row.get('patch_id')}: PNG or GeoTIFF is missing.", flush=True)
            continue
        for relative_path, source in zip(paths, sources):
            destination = within(ROOT, relative_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                atomic_write(destination, source.read_bytes())
        imported.append(row)
    return imported

if STATE_FILE.exists():
    state = json.loads(STATE_FILE.read_text(encoding='utf-8'))
    if state.get('mode') != RUN_MODE:
        raise RuntimeError('The checkpoint belongs to another run mode.')
else:
    state = {'mode': RUN_MODE, 'prior_records': import_prior_records(), 'locations': {}}

def checkpoint_state():
    atomic_write(STATE_FILE, json.dumps(state, ensure_ascii=False, allow_nan=False).encode('utf-8'))

# Resume only entries whose output files still exist. An interrupted file write
# can be retried under the same deterministic ID.
state['prior_records'] = [row for row in state['prior_records'] if record_has_images(row)]
for key, entry in list(state['locations'].items()):
    if entry.get('record') and not record_has_images(entry['record']):
        del state['locations'][key]

timing_history = (
    pd.read_csv(TIMINGS).replace({np.nan: None}).to_dict('records') if TIMINGS.exists() else []
)

def all_saved_records():
    return state['prior_records'] + [
        entry['record'] for entry in state['locations'].values() if entry.get('record')
    ]

def export_checkpoints():
    entries = list(state['locations'].values())
    atomic_csv(MANIFEST, all_saved_records(), M_COLS)
    atomic_csv(QUALITY, [row for entry in entries for row in entry['quality']], Q_COLS)
    atomic_csv(DUPES, [row for entry in entries for row in entry['duplicates']], D_COLS)
    atomic_csv(OUTCOMES, [entry['outcome'] for entry in entries], O_COLS)
    atomic_csv(TIMINGS, timing_history + timing_rows, T_COLS)

def load_existing_centers():
    if EXISTING_MANIFEST_PATH is None:
        matches = sorted(Path('/kaggle/input').rglob('philippine_patch_manifest.csv'))
        if len(matches) > 1:
            raise RuntimeError('Set EXISTING_MANIFEST_PATH to the original manifest you want to check.')
        if not matches:
            return []
        source = matches[0]
    else:
        source = Path(EXISTING_MANIFEST_PATH)
    table = pd.read_csv(source)
    lat_col = next((column for column in ('latitude', 'patch_latitude', 'lat') if column in table), None)
    lon_col = next((column for column in ('longitude', 'patch_longitude', 'lon') if column in table), None)
    if not lat_col or not lon_col:
        raise ValueError(f'Existing manifest has no supported latitude and longitude columns: {source.name}')
    coords = table[[lat_col, lon_col]].apply(pd.to_numeric, errors='coerce').dropna()
    return [
        {'latitude': float(lat), 'longitude': float(lon), 'patch_id': 'existing dataset'}
        for lat, lon in coords.itertuples(index=False, name=None)
        if -90 <= lat <= 90 and -180 <= lon <= 180
    ]

existing_centers = load_existing_centers()
saved_records = all_saved_records()
known_hashes = {row['sha256'] for row in saved_records if row.get('sha256')}
known_pixel_hashes = {row['pixel_sha256'] for row in saved_records if row.get('pixel_sha256')}
print(f'Resume: {len(saved_records)} saved patches and {len(state["locations"])} recorded outcomes.')
print(f'Original dataset locations available for overlap checks: {len(existing_centers)}.')

def candidate_id(point):
    identity = f'{point["class_name"]}:{point["latitude"]:.7f}:{point["longitude"]:.7f}'
    return hashlib.sha256(identity.encode()).hexdigest()[:20]

def candidate_fields(point):
    return dict(
        candidate_id=candidate_id(point), candidate_eurosat_label=point['class_name'],
        site=point['site'], province=point['province'], latitude=point['latitude'],
        longitude=point['longitude'], reference_source=point['reference_source'],
        reference_class=point['reference_class'],
    )

def clashes_with_center(point):
    for previous in existing_centers + saved_records:
        if distance_m(point, previous) < MIN_SPACING_M:
            return previous.get('patch_id', 'previous sample')
    return None

def clashes_with_footprint(bounds):
    west, south, east, north = bounds
    for row in saved_records:
        try:
            prev_w, prev_s, prev_e, prev_n = json.loads(row['footprint_wgs84'])
        except (KeyError, ValueError, TypeError):
            continue
        if west < prev_e and east > prev_w and south < prev_n and north > prev_s:
            return row['patch_id']
    return None

def duplicate_row(point, target, reason):
    return {**candidate_fields(point), 'duplicate_of': target, 'reason': reason}

def finish(point, started, outcome, reason, checks, duplicates, *, passed=False, record=None):
    cid = candidate_id(point)
    result = {
        **candidate_fields(point), 'outcome': outcome, 'reason': reason,
        'passed_quality': passed, 'saved': record is not None,
        'seconds': round(time.monotonic() - started, 3),
    }
    state['locations'][cid] = {
        'outcome': result, 'record': record, 'quality': checks, 'duplicates': duplicates,
    }
    checkpoint_state()
    if record is not None:
        saved_records.append(record)
        known_hashes.add(record['sha256'])
        known_pixel_hashes.add(record['pixel_sha256'])
    if RUN_MODE == 'diagnostic' or outcome == 'failed':
        print(f"{point['class_name']} / {point['site']} - {outcome} ({result['seconds']:.1f}s): {reason}", flush=True)
    return outcome

def store_patch(point, scene, data, raster_hash, pixel_hash, rgb):
    cls = point['class_name']
    pid = f'PHX_{cls}_{candidate_id(point)}'
    png = ROOT / cls / f'{pid}.png'
    tif = ROOT / cls / f'{pid}.tif'
    fields = candidate_fields(point)
    row = {
        **fields, 'patch_id': pid, 'filename': png.name, 'geotiff_filename': tif.name,
        'relative_path': str(png.relative_to(ROOT)), 'geotiff_relative_path': str(tif.relative_to(ROOT)),
        'sentinel_item': scene['scene_id'], 'acquisition_date': scene['date'],
        'reference_score': point.get('reference_score'), 'notes': point.get('notes', ''),
        'crs': scene['crs'], 'crs_transform': json.dumps(scene['transform']),
        'footprint_wgs84': json.dumps(scene['bounds']), 'quality_status': 'accepted',
        'quality_score': scene['quality_score'], 'rgb_valid_fraction': scene['rgb_valid'],
        'scl_valid_fraction': scene['scl_valid'], 'local_bad_scl_fraction': scene['bad_scl'],
        'aot_mean': scene['aot_mean'], 'scene_cloud_percent': scene['scene_cloud'],
        'sha256': raster_hash, 'pixel_sha256': pixel_hash, 'source_bands': 'B4,B3,B2',
        'source_resolution_m': PIXEL_M, 'patch_width': PIXELS, 'patch_height': PIXELS,
        'reviewed_eurosat_label': '', 'review_status': 'not_reviewed',
        'reviewer': '', 'is_ground_truth': False,
    }
    with timed('file_saving', candidate_id=fields['candidate_id'], class_name=cls,
               site=point['site'], scene_id=scene['scene_id']):
        atomic_write(tif, data)
        pixels = np.moveaxis(rgb.astype(np.float32), 0, -1)
        pixels = (np.power(np.clip(pixels / RGB_MAX, 0, 1), 1 / RGB_GAMMA) * 255).round().astype(np.uint8)
        png_metadata = PngImagePlugin.PngInfo()
        for name in ('patch_id', 'site', 'latitude', 'longitude', 'sentinel_item', 'acquisition_date',
                     'crs', 'crs_transform', 'footprint_wgs84', 'candidate_eurosat_label', 'source_resolution_m'):
            png_metadata.add_text(name, str(row[name]))
        png_metadata.add_text('review_status', 'not_reviewed')
        tmp = png.with_name(png.name + '.tmp')
        Image.fromarray(pixels).save(tmp, format='PNG', pnginfo=png_metadata)
        tmp.replace(png)
    return row

def scene_fields(point, scene):
    return {
        **candidate_fields(point), 'sentinel_item': scene.get('scene_id'),
        'acquisition_date': scene.get('date'), 'scene_cloud_percent': scene.get('scene_cloud'),
        'rgb_valid_fraction': scene.get('rgb_valid'), 'scl_valid_fraction': scene.get('scl_valid'),
        'local_bad_scl_fraction': scene.get('bad_scl'), 'aot_mean': scene.get('aot_mean'),
        'quality_score': scene.get('quality_score'),
    }

def failure_row(fields, status, message):
    return {**fields, 'quality_status': status, 'reason': message}

def collect_candidate(point, scene_options):
    started = time.monotonic()
    deadline = started + CANDIDATE_BUDGET_SECONDS
    duplicate = clashes_with_center(point)
    if duplicate:
        reason = f'Location within {MIN_SPACING_M} m of a previous sample.'
        return finish(point, started, 'skipped', reason, [], [duplicate_row(point, duplicate, reason)])
    if not scene_options:
        reason = 'No Sentinel-2 scene passed the date and scene cloud filters.'
        return finish(point, started, 'rejected', reason, [
            failure_row(candidate_fields(point), 'rejected', reason)
        ], [])

    checks = []
    duplicates = []
    passed = False
    failures = []
    for start in range(0, len(scene_options), QUALITY_CHOICES_PER_CALL):
        group = []
        for scene in scene_options[start:start + QUALITY_CHOICES_PER_CALL]:
            if known_bad_scene(scene['scene_id']):
                reason = 'Previously unavailable Sentinel-2 scene.'
                checks.append(failure_row(scene_fields(point, scene), 'scene_unavailable', reason))
                failures.append(reason)
            else:
                group.append(scene)
        if not group:
            continue
        if time.monotonic() >= deadline:
            failures.append('Candidate time budget reached.')
            break
        try:
            assessed = check_scene_batch(group, deadline=deadline)
        except (RequestFailed, CandidateTimeout, SceneUnavailable) as exc:
            reason = safe_error(exc)
            checks.extend(failure_row(scene_fields(point, scene), 'quality_check_failed', reason)
                          for scene in group)
            failures.append(reason)
            if isinstance(exc, CandidateTimeout):
                break
            continue

        # Both calls retain scene order. A later eligible scene can rescue
        # this location if the preferred scene fails a check or download.
        for scene in assessed:
            fields = scene_fields(point, scene)
            if scene.get('error'):
                reason = str(scene['error'])
                failures.append(reason)
                checks.append(failure_row(fields, 'quality_check_failed', reason))
                continue
            if not scene['quality_pass']:
                reason = 'RGB coverage, SCL coverage, cloud/shadow or haze check failed.'
                checks.append(failure_row(fields, 'rejected', reason))
                continue
            passed = True
            overlap = clashes_with_footprint(scene['bounds'])
            if overlap:
                reason = 'Patch footprint overlaps a saved chip.'
                duplicates.append(duplicate_row(point, overlap, reason))
                checks.append(failure_row(fields, 'duplicate', reason))
                continue
            try:
                data = collect_download(scene['scene_id'], scene['crs'], scene['transform'],
                                        deadline=deadline)
                raster_hash = hashlib.sha256(data).hexdigest()
                with MemoryFile(data) as memory, memory.open() as source:
                    rgb = source.read()
                pixel_hash = hashlib.sha256(rgb.tobytes()).hexdigest()
            except (RequestFailed, CandidateTimeout, SceneUnavailable, rasterio.errors.RasterioError,
                    ValueError) as exc:
                reason = safe_error(exc)
                failures.append(reason)
                checks.append(failure_row(fields, 'download_or_validation_failed', reason))
                if isinstance(exc, CandidateTimeout):
                    break
                continue
            if raster_hash in known_hashes or pixel_hash in known_pixel_hashes:
                reason = 'Identical GeoTIFF or RGB pixels already saved.'
                duplicates.append(duplicate_row(point, 'SHA-256 match', reason))
                checks.append(failure_row(fields, 'duplicate', reason))
                continue
            try:
                record = store_patch(point, scene, data, raster_hash, pixel_hash, rgb)
            except OSError as exc:
                reason = safe_error(exc)
                checks.append(failure_row(fields, 'save_failed', reason))
                return finish(point, started, 'failed', reason, checks, duplicates, passed=True)
            checks.append(failure_row(fields, 'accepted', 'Quality checks passed and files saved.'))
            return finish(point, started, 'saved', 'Saved PNG and GeoTIFF.', checks, duplicates,
                          passed=True, record=record)

    if failures:
        return finish(point, started, 'failed', failures[-1], checks, duplicates, passed=passed)
    if duplicates:
        return finish(point, started, 'skipped', duplicates[-1]['reason'], checks, duplicates, passed=passed)
    return finish(point, started, 'rejected', 'All checked scenes failed the local quality checks.',
                  checks, duplicates)

def chunks(items, size):
    iterator = iter(items)
    while group := list(islice(iterator, size)):
        yield group

def class_totals(class_name):
    rows = [entry['outcome'] for entry in state['locations'].values()
            if entry['outcome']['candidate_eurosat_label'] == class_name]
    counts = Counter(row['outcome'] for row in rows)
    prior = sum(row['candidate_eurosat_label'] == class_name for row in state['prior_records'])
    return {
        'Class': class_name,
        'Candidate Limit': DIAGNOSTIC_LOCATIONS if RUN_MODE == 'diagnostic' else MAX_ATTEMPTS,
        'Processed': len(rows), 'Quality Accepted': prior + sum(row['passed_quality'] for row in rows),
        'Rejected': counts['rejected'], 'Failed': counts['failed'], 'Skipped': counts['skipped'],
        'Saved': prior + counts['saved'], 'Previously Saved': prior,
    }

def still_pending(point):
    prior = state['locations'].get(candidate_id(point))
    return prior is None or (RETRY_FAILED_ON_RESUME and prior['outcome']['outcome'] == 'failed')

def collect_class(cls):
    locations = candidates[cls][:DIAGNOSTIC_LOCATIONS if RUN_MODE == 'diagnostic' else MAX_ATTEMPTS]
    pending = [point for point in locations if still_pending(point)]
    sites = Counter(row['site'] for row in saved_records if row['candidate_eurosat_label'] == cls)
    saved = sum(sites.values())
    print(f'{cls}: {len(locations)} locations selected, {len(pending)} pending, {saved} saved.', flush=True)
    with tqdm(total=len(pending), desc=f'Collect {cls}', unit='location') as progress:
        for group in chunks(pending, SCENE_BATCH_SIZE):
            if RUN_MODE == 'full' and saved >= TARGET:
                break
            ready = []
            for point in group:
                duplicate = clashes_with_center(point)
                if duplicate:
                    reason = f'Location within {MIN_SPACING_M} m of a previous sample.'
                    finish(point, time.monotonic(), 'skipped', reason, [],
                           [duplicate_row(point, duplicate, reason)])
                elif sites[point['site']] >= MAX_PER_SITE:
                    # A batch may cross a site cap while it is being processed.
                    finish(point, time.monotonic(), 'skipped', 'Site cap reached.', [], [])
                else:
                    ready.append(point)
                    continue
                progress.update()
            if not ready:
                continue
            progress.set_postfix_str(f'looking up {len(ready)} locations | saved {saved}')
            batch_start = time.monotonic()
            try:
                options = select_scene_batch(ready, deadline=batch_start + SCENE_LOOKUP_BUDGET_SECONDS)
            except (RequestFailed, CandidateTimeout, SceneUnavailable) as exc:
                reason = safe_error(exc)
                for point in ready:
                    finish(point, batch_start, 'failed', reason, [
                        failure_row(candidate_fields(point), 'scene_selection_failed', reason)
                    ], [])
                    progress.update()
                continue
            for point, scene_options in zip(ready, options, strict=True):
                if RUN_MODE == 'full' and saved >= TARGET:
                    break
                progress.set_postfix_str(f"{point['site']} | checking imagery | saved {saved}")
                if sites[point['site']] >= MAX_PER_SITE:
                    finish(point, time.monotonic(), 'skipped', 'Site cap reached.', [], [])
                elif collect_candidate(point, scene_options) == 'saved':
                    sites[point['site']] += 1
                    saved += 1
                progress.update()
            export_checkpoints()
    print(class_totals(cls), flush=True)

try:
    for class_name in CLASSES:
        collect_class(class_name)
except KeyboardInterrupt:
    print('Collection interrupted. Exporting completed checkpoints.', flush=True)
finally:
    checkpoint_state()
    export_checkpoints()
