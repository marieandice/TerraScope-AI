from pathlib import PurePosixPath
import shutil
import stat


def previous_output_source():
    """Prefer an explicit archive or exported folder. Skip discovery on a live resume."""
    configured = CONFIG.get('PREVIOUS_OUTPUT_PATH')
    if configured:
        source = Path(configured)
        if not source.exists():
            raise FileNotFoundError(f'PREVIOUS_OUTPUT_PATH does not exist: {source}')
        return source
    if MANIFEST.is_file():
        return None
    kaggle_input = Path('/kaggle/input')
    archives = sorted(kaggle_input.rglob('TerraScope_PH_4Classes_FAST*.zip'))
    manifests = sorted(kaggle_input.rglob(MANIFEST.name))
    choices = archives + manifests
    if len(choices) > 1:
        print('Multiple prior outputs found. Set CONFIG["PREVIOUS_OUTPUT_PATH"] to the one to restore.')
        return None
    return choices[0] if choices else None


def safe_resume_name(name):
    """Return a relative output path for recognized FAST files."""
    name = str(name).replace('\\', '/')
    parts = tuple(name.split('/'))
    if not parts or any(part in ('', '.', '..') or ':' in part for part in parts):
        return None
    if ROOT.name in parts:
        parts = parts[parts.index(ROOT.name) + 1:]
    if len(parts) < 2:
        return None
    bucket = parts[0]
    suffix = PurePosixPath(parts[-1]).suffix.lower()
    if bucket in CLASSES and (len(parts) != 2 or suffix != '.png'):
        return None
    if bucket == TILES.name and (len(parts) != 2 or suffix not in ('.tif', '.json')):
        return None
    if bucket in ('metadata', 'reports', 'review_sheets') and suffix not in ('.csv', '.json', '.png'):
        return None
    if bucket not in (*CLASSES, TILES.name, 'metadata', 'reports', 'review_sheets'):
        return None
    relative = Path(*parts)
    destination = (ROOT / relative).resolve()
    if not destination.is_relative_to(ROOT.resolve()):
        return None
    return relative


def copy_if_missing(relative, open_source):
    destination = ROOT / relative
    if destination.exists():
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + '.resume-tmp')
    try:
        with open_source() as source, temporary.open('wb') as target:
            shutil.copyfileobj(source, target)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def restore_manifest(previous):
    required = {'patch_id', 'candidate_eurosat_label', 'filename', 'tile_id'}
    if not required.issubset(previous.columns):
        raise ValueError('Previous FAST manifest lacks patch_id, candidate_eurosat_label or filename.')
    existing = pd.read_csv(MANIFEST).fillna('') if MANIFEST.is_file() else previous.iloc[:0].copy()
    if not required.issubset(existing.columns):
        raise ValueError('Working manifest is not a FAST manifest. Preserve it and choose another output folder first.')
    known_ids = set(existing['patch_id'].astype(str))
    restored = []
    for row in previous.fillna('').to_dict('records'):
        patch_id = str(row['patch_id'])
        cls = row['candidate_eurosat_label']
        if not patch_id or patch_id in known_ids or cls not in CLASSES:
            continue
        filename = PurePosixPath(str(row['filename']).replace('\\', '/')).name
        relative = safe_resume_name(f'{cls}/{filename}')
        if relative is None or not (ROOT / relative).is_file():
            continue
        row['filename'] = str(ROOT / relative)
        if row.get('tile_geotiff'):
            tile = PurePosixPath(str(row['tile_geotiff']).replace('\\', '/')).name
            if safe_resume_name(f'{TILES.name}/{tile}') is not None:
                row['tile_geotiff'] = str(TILES / tile)
        restored.append(row)
        known_ids.add(patch_id)
    if restored:
        merged = pd.concat([existing, pd.DataFrame(restored)], ignore_index=True)
        temporary = MANIFEST.with_suffix('.resume-tmp')
        merged.to_csv(temporary, index=False)
        temporary.replace(MANIFEST)
    return len(restored)


def restore_previous_output(source):
    restored_files = 0
    manifest_suffix = Path('metadata') / MANIFEST.name
    manifest = None
    if source.is_file() and source.suffix.lower() == '.zip':
        with zipfile.ZipFile(source) as archive:
            names = []
            for item in archive.infolist():
                if item.is_dir() or stat.S_ISLNK(item.external_attr >> 16):
                    continue
                relative = safe_resume_name(item.filename)
                if relative is None:
                    continue
                if relative == manifest_suffix:
                    if manifest is not None:
                        raise ValueError('The archive contains multiple FAST manifests.')
                    with archive.open(item) as stream:
                        manifest = pd.read_csv(stream)
                else:
                    names.append((relative, item))
            if manifest is None:
                raise ValueError('The ZIP does not contain the FAST manifest under metadata/.')
            for relative, item in names:
                restored_files += copy_if_missing(relative, lambda item=item: archive.open(item))
    else:
        if source.is_file():
            manifest_paths = [source] if source.name == MANIFEST.name else []
        else:
            manifest_paths = sorted(source.rglob(MANIFEST.name))
        if len(manifest_paths) != 1:
            raise ValueError('Point PREVIOUS_OUTPUT_PATH at a FAST ZIP, manifest, or folder with exactly one FAST manifest.')
        manifest_path = manifest_paths[0]
        if manifest_path.parent.name != 'metadata':
            raise ValueError('Keep the original folder structure with the manifest under metadata/.')
        source_root = manifest_path.parent.parent
        manifest = pd.read_csv(manifest_path)
        for item in source_root.rglob('*'):
            if not item.is_file() or item.is_symlink() or item == manifest_path:
                continue
            if not item.resolve().is_relative_to(source_root.resolve()):
                continue
            relative = safe_resume_name(item.relative_to(source_root).as_posix())
            if relative is not None:
                restored_files += copy_if_missing(relative, lambda item=item: item.open('rb'))
    restored_rows = restore_manifest(manifest)
    print(f'Resume import: {restored_rows} prior patch rows and {restored_files} files restored.')
    return restored_rows


prior_output = previous_output_source()
if prior_output is not None:
    restore_previous_output(prior_output)
if MANIFEST.is_file():
    resume_rows = pd.read_csv(MANIFEST).fillna('')
    if {'candidate_eurosat_label', 'filename'}.issubset(resume_rows.columns):
        available = resume_rows[resume_rows['filename'].map(lambda name: bool(name) and Path(str(name)).is_file())]
        print('Saved candidate PNGs available:', available['candidate_eurosat_label'].value_counts().to_dict())
else:
    print('No previous FAST outputs found. Set PREVIOUS_OUTPUT_PATH to an attached prior export to restore saved PNGs.')
