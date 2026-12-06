"""Read and reconcile TerraScope CSVs and source PNGs without altering inputs."""

import csv
import hashlib
import io
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from PIL import Image


CLASSES = (
    'AnnualCrop', 'Forest', 'HerbaceousVegetation', 'Highway', 'Industrial',
    'Pasture', 'PermanentCrop', 'Residential', 'River', 'SeaLake',
)
REVIEW_FIELDS = ('reviewed_eurosat_label', 'review_status', 'reviewer', 'review_notes', 'is_ground_truth')
STATUSES = {'verified', 'not_reviewed', 'uncertain', 'rejected', 'reject', ''}
TRUE = {'true', '1', 'yes'}
FALSE = {'false', '0', 'no', ''}


def filled(value):
    return str(value or '').strip()


def truthy(value):
    return filled(value).lower() in TRUE


def basename(value):
    return PurePosixPath(filled(value).replace('\\', '/')).name


def csv_table(stream):
    reader = csv.DictReader(stream)
    columns = reader.fieldnames
    if not columns or len(columns) != len(set(columns)) or not all(columns):
        raise ValueError('A CSV input has missing, blank, or repeated column names.')
    rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError('A CSV row does not match the number of header columns.')
    return columns, rows


def csv_file(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        return csv_table(stream)


def matching_member(archive, predicate, name, required=False):
    matches = [item for item in archive.namelist() if predicate(item)]
    if len(matches) > 1 or (required and not matches):
        raise ValueError(f'Expected exactly one {name} in {archive.filename}; found {len(matches)}.')
    return matches[0] if matches else None


def archive_csv(archive, member):
    if member is None:
        return [], []
    with archive.open(member) as stream:
        return csv_table(io.TextIOWrapper(stream, encoding='utf-8-sig', newline=''))


def image_index(archive, dataset_source):
    result = defaultdict(list)
    for member in archive.namelist():
        name = PurePosixPath(member)
        if name.suffix.lower() not in {'.png', '.jpg', '.jpeg', '.tif', '.tiff'} or len(name.parts) < 2:
            continue
        parent = name.parent.name
        wanted = parent == 'images' if dataset_source == 'original' else parent in CLASSES
        if wanted:
            result[name.name].append(member)
    return result


def measure_image(archive, member, output, dataset_source, name):
    data = archive.read(member)
    sha = hashlib.sha256(data).hexdigest()
    with Image.open(io.BytesIO(data)) as image:
        image.verify()
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        width, height = image.size
        image_format, mode = image.format, image.mode
        pixel_sha = hashlib.sha256(image.convert('RGB').tobytes()).hexdigest()
    relative = Path('images') / dataset_source / name
    destination = output / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        if hashlib.sha256(destination.read_bytes()).hexdigest() != sha:
            raise ValueError(f'Output image has different bytes at {relative.as_posix()}.')
    else:
        temporary = destination.with_name(destination.name + '.tmp')
        temporary.write_bytes(data)
        temporary.replace(destination)
    return {
        'image_path': relative.as_posix(), 'archive_image_member': member,
        'sha256': sha, 'pixel_sha256': pixel_sha, 'image_width': width, 'image_height': height,
        'image_format': image_format, 'image_mode': mode,
        'image_valid': width == 64 and height == 64 and image_format == 'PNG' and mode == 'RGB',
    }


def coordinate(value, minimum, maximum):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and minimum <= number <= maximum else None


def scene_metadata(row):
    source_scene = filled(row.get('source_scene_id'))
    product = filled(row.get('source_product_id'))
    match = re.search(r'(?:^|/)(' + r'\d{8}T\d{6}' + r')_', source_scene)
    if not match:
        match = re.search(r'_MSIL2A_(\d{8}T\d{6})_', product)
    milliseconds = ''
    if match:
        instant = datetime.strptime(match[1], '%Y%m%dT%H%M%S').replace(tzinfo=timezone.utc)
        milliseconds = str(int(instant.timestamp()) * 1000)
    tile = re.search(r'_T(\d{2}[A-Z]{3})(?:$|_)', source_scene)
    if not tile:
        tile = re.search(r'_T(\d{2}[A-Z]{3})(?:$|_)', product)
    return milliseconds, tile[1] if tile else ''


def exact_patch_transform(row):
    # The FAST archive writes one affine per 512 x 512 tile. Its row and
    # column locate the 64-pixel patch within the unchanged RGB source tile.
    try:
        a, b, c, d, e, f = json.loads(row.get('crs_transform', ''))
        r, col = int(row['patch_row']), int(row['patch_col'])
        if not (0 <= r < 8 and 0 <= col < 8):
            return ''
        return json.dumps([a, b, c + (col * a + r * b) * 64, d, e, f + (col * d + r * e) * 64])
    except (TypeError, ValueError, KeyError):
        return ''


MAPPING = [
    ('filename', 'filename', 'Basename; exact original Kaggle path retained in Metadata.'),
    ('patch_id', 'patch_id', 'Exact ID; validation flags repeated or missing IDs.'),
    ('seed_area', 'site', 'Use the reported FAST site name without assigning it to an original region.'),
    ('patch_latitude', 'latitude', 'Keep supplied latitude.'),
    ('patch_longitude', 'longitude', 'Keep supplied longitude.'),
    ('utm_crs', 'crs', 'Keep supplied CRS.'),
    ('geographic_split', '(none)', 'Leave blank until a safe split can be made.'),
    ('original_split', '(none)', 'No original split is assigned to expansion rows.'),
    ('product_id', 'source_product_id', 'Keep Sentinel-2 product ID.'),
    ('mgrs_tile', 'source_scene_id / source_product_id', 'Read exact MGRS tile from the source identifier.'),
    ('acquisition_utc_ms', 'source_scene_id / source_product_id', 'Use sensing time encoded in the source ID; precision is seconds.'),
    ('worldcover_label', 'reference_class', 'Map only actual ESA WorldCover cropland or grassland evidence.'),
    ('worldcover_purity', 'reference_purity', 'Copy only when the reference is actually ESA WorldCover.'),
    ('eurosat_review_hint', 'candidate_eurosat_label', 'Suggested class for manual review, kept separate from the final label.'),
    ('quality_flags', 'quality_status', 'Flag rows needing reference review; all raw quality fields stay in Metadata.'),
    ('reviewer', 'reviewer', 'Blank by default; optional explicit manual review CSV is matched by exact patch ID.'),
    ('review_notes', 'review_notes', 'Human notes only; automated collection notes stay in Metadata.'),
    ('is_ground_truth', 'is_ground_truth', 'FALSE by default; export a training label only after explicit verified review.'),
    ('patch_path', 'filename → extracted PNG', 'Use package-relative image path for expansion. Preserve original path in master rows.'),
    ('reviewed_eurosat_label', 'reviewed_eurosat_label', 'Never fill from candidate_eurosat_label.'),
    ('review_status', 'review_status', 'not_reviewed by default; explicit manual review can update.'),
    ('assistant_suggested_eurosat_label', '(none)', 'No assistant class added.'),
    ('assistant_visual_confidence', '(none)', 'No model or visual confidence added.'),
    ('assistant_review_note', '(none)', 'No assistant review generated.'),
    ('assistant_scene_family', '(none)', 'No assistant scene family generated.'),
    ('assistant_status', '(none)', 'No assistant status generated.'),
    ('requires_user_confirmation', 'review_status', 'TRUE for pending expansion candidates; FALSE only for explicit valid verification.'),
]


def map_expansion(row, columns, image):
    milliseconds, mgrs_tile = scene_metadata(row)
    reference = filled(row.get('reference_class')).lower()
    wc_label = ''
    if 'esa worldcover cropland' in reference:
        wc_label = 'Cropland'
    elif 'esa worldcover grassland' in reference:
        wc_label = 'Grassland'
    accepted_reference = row.get('quality_status') == 'accepted_candidate'
    mapped = {
        'filename': basename(row.get('filename')), 'patch_id': row.get('patch_id', ''),
        'seed_area': row.get('site', ''), 'patch_latitude': row.get('latitude', ''),
        'patch_longitude': row.get('longitude', ''), 'utm_crs': row.get('crs', ''),
        'product_id': row.get('source_product_id', ''), 'mgrs_tile': mgrs_tile,
        'acquisition_utc_ms': milliseconds, 'worldcover_label': wc_label,
        'worldcover_purity': row.get('reference_purity', '') if wc_label else '',
        'eurosat_review_hint': row.get('candidate_eurosat_label', ''),
        'quality_flags': '' if accepted_reference else row.get('quality_status', ''),
        'patch_path': image.get('image_path', ''),
        'requires_user_confirmation': 'FALSE' if row.get('review_status') == 'verified' and
        truthy(row.get('is_ground_truth')) else 'TRUE',
    }
    mapped.update({key: row.get(key, '') for key in REVIEW_FIELDS})
    return {column: mapped.get(column, '') for column in columns}


def ensure_columns(rows_columns, required, label):
    if missing := set(required) - set(rows_columns):
        raise ValueError(f'{label} is missing columns: {", ".join(sorted(missing))}.')


def append_issue(issues, row, source, code, details, severity='warning'):
    issues.append(dict(issue=code, severity=severity, dataset_source=source,
                       patch_id=filled(row.get('patch_id')), details=details))


def external_reviews(path, candidate_ids):
    if not path:
        return {}
    if Path(path).suffix.lower() == '.xlsx':
        columns, rows = read_review_workbook(path)
    else:
        columns, rows = csv_file(path)
    ensure_columns(columns, ('patch_id', *REVIEW_FIELDS), 'Reviewed expansion CSV')
    result = {}
    for row in rows:
        uid = filled(row.get('patch_id'))
        if uid not in candidate_ids or uid in result:
            raise ValueError(f'Reviewed expansion CSV has an unknown/duplicate patch ID: {uid!r}.')
        status = filled(row['review_status']).lower().replace(' ', '_')
        label = filled(row['reviewed_eurosat_label'])
        flag = filled(row['is_ground_truth']).lower()
        if status not in STATUSES or (label and label not in CLASSES) or flag not in TRUE | FALSE:
            raise ValueError(f'Invalid label, status, or ground truth flag for {uid}.')
        if status == 'verified':
            if not all((label, filled(row['reviewer']), filled(row['review_notes']), flag in TRUE)):
                raise ValueError(f'Explicit verified review for {uid} needs a reviewer, class, notes and TRUE.')
        elif flag in TRUE:
            raise ValueError(f'Unverified review for {uid} cannot have TRUE ground truth.')
        result[uid] = {**{field: row[field] for field in REVIEW_FIELDS},
                       'review_status': status or 'not_reviewed'}
    return result


def read_review_workbook(path):
    from openpyxl import load_workbook

    required = {'patch_id', *REVIEW_FIELDS}
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        if 'Expansion Review' not in workbook.sheetnames:
            raise ValueError('Review workbook has no Expansion Review sheet.')
        iterator = workbook['Expansion Review'].iter_rows(values_only=True)
        for position, values in enumerate(iterator):
            if position >= 20:
                break
            headers = [filled(value) for value in values]
            if not required.issubset(headers):
                continue
            indexes = {key: headers.index(key) for key in required}
            if any(headers.count(key) != 1 for key in required):
                raise ValueError('Expansion Review has duplicate review headers.')
            return list(indexes), [
                {key: values[index] if values[index] is not None else '' for key, index in indexes.items()}
                for values in iterator if filled(values[indexes['patch_id']])
            ]
        raise ValueError('Expansion Review does not contain the original patch ID and review column headers.')
    finally:
        workbook.close()


def review_checks(issues, row, source):
    status = filled(row.get('review_status')).lower().replace(' ', '_')
    label = filled(row.get('reviewed_eurosat_label'))
    flag = filled(row.get('is_ground_truth')).lower()
    marked_verified = status == 'verified'
    if status not in STATUSES:
        append_issue(issues, row, source, 'unsupported_review_status', f'Status {status!r} is unsupported.', 'error')
    if label and label not in CLASSES:
        append_issue(issues, row, source, 'invalid_eurosat_label', f'Final label {label!r} is outside the canonical classes.', 'error')
    if flag not in TRUE | FALSE or (flag in TRUE) != marked_verified:
        append_issue(issues, row, source, 'inconsistent_ground_truth', 'Verified status and ground truth flag disagree or are invalid.', 'error')
    if marked_verified and not (label and filled(row.get('reviewer')) and filled(row.get('review_notes'))):
        append_issue(issues, row, source, 'incomplete_verification', 'Verified row lacks class, reviewer or review notes.', 'error')
    clean_review = marked_verified and bool(label in CLASSES and flag in TRUE and
                                            filled(row.get('reviewer')) and filled(row.get('review_notes')))
    # A separate, exact match against the supplied user review documents (or
    # an explicit confirmation CSV) is evaluated by the preparation workflow.
    return clean_review


def archive_metadata(archive):
    candidates = {
        'audit': next((name for name in archive.namelist() if name.endswith('/data/audit_base.csv')), None),
        'metadata': next((name for name in archive.namelist() if name == 'metadata.csv' or name.endswith('/data/original/metadata.csv')), None),
        'quality': next((name for name in archive.namelist() if name.endswith('/exports/automated/quality_audit.csv')), None),
        'excluded': next((name for name in archive.namelist() if name.endswith('/exports/automated/excluded_images.csv')), None),
    }
    return {
        tag: {row['filename']: row for row in archive_csv(archive, member)[1] if row.get('filename')}
        for tag, member in candidates.items()
    }


def ingest(master, original_zip, expansion_zip, output_dir, reviewed_expansion=None):
    """Build tables for the original review CSV and a TerraScope FAST export."""
    output = Path(output_dir)
    columns, originals = csv_file(master)
    ensure_columns(columns, ('patch_id', 'filename', *REVIEW_FIELDS), 'Original review CSV')
    issues, metadata, mapped_expansion = [], [], []
    with ZipFile(original_zip) as original_archive, ZipFile(expansion_zip) as expansion_archive:
        manifest_member = matching_member(
            expansion_archive, lambda name: name.endswith('/metadata/philippine_four_class_candidates.csv'),
            'FAST candidate manifest', required=True,
        )
        template_member = matching_member(
            expansion_archive, lambda name: name.endswith('/metadata/philippine_four_class_review_template.csv'),
            'FAST review CSV',
        )
        expansion_columns, expansions = archive_csv(expansion_archive, manifest_member)
        ensure_columns(expansion_columns, ('patch_id', 'filename', 'candidate_eurosat_label', 'quality_status'),
                       'FAST candidate manifest')
        templates = {row['patch_id']: row for row in archive_csv(expansion_archive, template_member)[1]}
        reviewed = external_reviews(reviewed_expansion, {row['patch_id'] for row in expansions})
        originals_supplement = archive_metadata(original_archive)
        id_counts = Counter(filled(row['patch_id']) for row in originals + expansions)
        for source, archive, rows in (
            ('original', original_archive, originals), ('expansion', expansion_archive, expansions)
        ):
            index = image_index(archive, source)
            for position, raw in enumerate(rows, start=2):
                uid, name = filled(raw.get('patch_id')), basename(raw.get('filename'))
                row = {**raw}
                if source == 'expansion':
                    row.update({field: '' for field in REVIEW_FIELDS})
                    row.update({'review_status': 'not_reviewed', 'is_ground_truth': 'FALSE'})
                    row.update(reviewed.get(uid, {}))
                if not uid or id_counts[uid] > 1:
                    append_issue(issues, row, source, 'missing_id' if not uid else 'duplicate_patch_id',
                                 f'Exact ID occurs {id_counts[uid]} time(s).', 'error')
                matches = index.get(name, [])
                image = dict(image_path='', sha256='', pixel_sha256='', image_width='',
                             image_height='', image_valid=False)
                if not matches:
                    append_issue(issues, row, source, 'missing_image', f'No source image matching {name!r}.', 'error')
                elif len(matches) != 1:
                    append_issue(issues, row, source, 'ambiguous_image_path',
                                 f'{len(matches)} archive members match {name!r}.', 'error')
                else:
                    member = matches[0]
                    try:
                        image = measure_image(archive, member, output, source, name)
                    except (OSError, ValueError, BadZipFile) as exc:
                        append_issue(issues, row, source, 'invalid_image', str(exc), 'error')
                    if image.get('sha256') and not image['image_valid']:
                        append_issue(issues, row, source, 'unexpected_image_format',
                                     f"Expected 64 × 64 RGB PNG; found {image['image_width']} × {image['image_height']} "
                                     f"{image['image_mode']} {image['image_format']}.", 'error')
                    archive_class = PurePosixPath(member).parent.name
                    if source == 'expansion' and archive_class != raw.get('candidate_eurosat_label'):
                        append_issue(issues, row, source, 'path_class_mismatch',
                                     f'Archive directory {archive_class!r} differs from candidate class.', 'error')
                lat = coordinate(raw.get('patch_latitude' if source == 'original' else 'latitude'), -90, 90)
                lon = coordinate(raw.get('patch_longitude' if source == 'original' else 'longitude'), -180, 180)
                if lat is None or lon is None:
                    append_issue(issues, row, source, 'missing_or_invalid_coordinates',
                                 'Latitude/longitude is absent or outside its legal range.', 'error')
                elif not (4 <= lat <= 22 and 116 <= lon <= 127):
                    append_issue(issues, row, source, 'outside_philippine_extent',
                                 'Coordinates fall outside the coarse Philippine bounds; review source metadata.', 'error')
                if not filled(raw.get('utm_crs' if source == 'original' else 'crs')):
                    append_issue(issues, row, source, 'missing_crs', 'Coordinate reference system is missing.')
                human_eligible = review_checks(issues, row, source)

                supplement = {}
                if source == 'original':
                    for tag, layer in originals_supplement.items():
                        supplement.update({f'original_{tag}_{key}': value for key, value in layer.get(name, {}).items()
                                           if key != 'filename'})
                    source_audit = originals_supplement['audit'].get(name, {})
                    source_qa = originals_supplement['quality'].get(name, {})
                    archived_hash = source_audit.get('file_sha256') or source_qa.get('current_file_sha256')
                    hash_ok = not archived_hash or archived_hash == image.get('sha256')
                    if not hash_ok:
                        append_issue(issues, row, source, 'original_archive_hash_mismatch',
                                     'Image bytes differ from original audit SHA-256.', 'error')
                    allowed = name not in originals_supplement['excluded']
                    known_bad = (
                        filled(source_audit.get('structurally_valid')).lower() == 'false'
                        or filled(source_qa.get('fresh_decode_valid')).lower() == 'false'
                        or filled(source_qa.get('image_integrity_matches_audit')).lower() == 'false'
                        or truthy(source_qa.get('extreme_information_loss'))
                    )
                    quality_ok = image['image_valid'] and hash_ok and allowed and not known_bad
                    if not allowed or known_bad:
                        append_issue(issues, row, source, 'original_source_qa_exclusion',
                                     'Prior audit flags a hard quality problem or excludes the image.', 'error')
                    scene = filled(raw.get('product_id'))
                    site = filled(raw.get('seed_area'))
                else:
                    candidate = filled(raw.get('candidate_eurosat_label'))
                    if candidate not in CLASSES:
                        append_issue(issues, row, source, 'invalid_candidate_class', f'Suggested label {candidate!r} is invalid.', 'error')
                    # The delivered archive explicitly distinguishes
                    # reference-screened candidates from geographic-only
                    # fallbacks. Never silently promote the latter.
                    quality_ok = image['image_valid'] and raw.get('quality_status') == 'accepted_candidate'
                    if raw.get('quality_status') != 'accepted_candidate':
                        append_issue(issues, row, source, 'requires_independent_class_reference',
                                     f"FAST archive status is {raw.get('quality_status')!r} and its reference is {raw.get('reference_class')!r}.")
                    scene = filled(raw.get('source_product_id') or raw.get('source_scene_id'))
                    site = filled(raw.get('site'))
                    supplement['derived_patch_crs_transform'] = exact_patch_transform(raw)
                    if not supplement['derived_patch_crs_transform']:
                        append_issue(issues, row, source, 'unresolved_patch_affine',
                                     'Could not derive a 64 × 64 patch affine from the archived tile transform.')
                    template = templates.get(uid, {})
                    if template:
                        differences = [field for field, value in template.items() if value != raw.get(field)]
                        supplement.update({f'archive_review_{field}': template[field] for field in differences})
                        if differences:
                            append_issue(issues, row, source, 'manifest_review_csv_difference',
                                         f'Archived candidate and review CSV differ on {", ".join(differences)}.')
                    if uid in reviewed:
                        supplement.update({f'imported_review_{field}': reviewed[uid][field] for field in REVIEW_FIELDS})
                    mapped_expansion.append(map_expansion(row, columns, image))
                if not scene:
                    append_issue(issues, row, source, 'missing_scene', 'No source scene or product ID.')
                if not site:
                    append_issue(issues, row, source, 'missing_site', 'No geographic site group.')
                metadata.append({
                    **raw, **supplement, **image, 'dataset_source': source, 'source_row': position,
                    'canonical_latitude': lat, 'canonical_longitude': lon, 'canonical_scene': scene,
                    'canonical_site': site, 'quality_accepted': quality_ok,
                    'verified_for_training': human_eligible, 'effective_reviewed_eurosat_label': row.get('reviewed_eurosat_label', ''),
                    'effective_review_status': row.get('review_status', ''),
                    'effective_reviewer': row.get('reviewer', ''),
                    'effective_review_notes': row.get('review_notes', ''),
                    'effective_is_ground_truth': row.get('is_ground_truth', ''),
                })
        for key, issue in [('sha256', 'duplicate_image_sha256'), ('pixel_sha256', 'duplicate_rgb_content')]:
            groups = defaultdict(list)
            for row in metadata:
                if row.get(key):
                    groups[row[key]].append(row)
            for row_group in groups.values():
                if len(row_group) > 1:
                    names = ', '.join(f"{row['dataset_source']}:{row['patch_id']}" for row in row_group)
                    for row in row_group:
                        append_issue(issues, row, row['dataset_source'], issue,
                                     f'Identical content in {names}.', 'error')
    return {
        'master_columns': columns, 'original': originals, 'expansion': expansions,
        'mapped_expansion': mapped_expansion, 'metadata': metadata, 'issues': issues,
        'mapping': [dict(master_column=column, expansion_field=field, handling=handling)
                    for column, field, handling in MAPPING],
    }
