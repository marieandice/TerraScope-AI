"""Leakage-safe Section 13–style splitting for either training taxonomy."""

from hashlib import sha256
from itertools import product
import json

import numpy as np
from pyproj import Transformer

from .config import ROOT
from .studio_store import ORIGINAL_CLASSES, TRAINING_CLASSES, StudioError, StudioPaused, encode

SPLITS = ("train", "validation", "test")
MINIMUMS = (10, 5, 10)
GAP_METERS = 5200
GROUP_KEYS = ("geo_group", "geographic_group", "geographic_component", "seed_area", "site", "location_id", "area_id",
              "product_id", "sentinel_item", "source_filename", "source_tile_id", "tile_id", "mgrs_tile",
              "assistant_scene_family", "pixel_sha256", "file_sha256", "current_file_sha256", "patch_sha256")
TRANSFORM = Transformer.from_crs(4326, 4978, always_xy=True)


def taxonomy_for(taxonomy):
    if taxonomy == "original":
        return ORIGINAL_CLASSES, "human_verified_label"
    if taxonomy == "remapped":
        return TRAINING_CLASSES, "remapped_landcover_label"
    raise StudioError("Select the original ten-class or remapped eight-class taxonomy.")


def eligible_records(db):
    return list(db.execute("""SELECT patch_id,human_verified_label,remapped_landcover_label,pixel_sha256,file_sha256,
        review_timestamp,latitude,longitude,metadata,perceptual_hash,footprint
        FROM single_review_patches p WHERE review_status='Accepted' AND human_verified_label IS NOT NULL
        AND NOT EXISTS(SELECT 1 FROM research_contributions c WHERE c.patch_id=p.patch_id) ORDER BY patch_id"""))


def current_revision(db):
    return db.execute("SELECT revision FROM dataset_revision WHERE id=1").fetchone()[0]


def fingerprint(records):
    return sha256(encode([(row["patch_id"], row["human_verified_label"], row["remapped_landcover_label"],
                           row["pixel_sha256"], row["review_timestamp"]) for row in records]).encode()).hexdigest()


def grouping_keys(record):
    missing = {"", "nan", "none", "<na>", "unknown", "n/a", "unassigned"}
    for key in GROUP_KEYS:
        value = str(record.get(key) or "").strip().lower()
        if value not in missing:
            normalized = "product_id" if key in ("product_id", "sentinel_item", "source_filename") else key
            yield normalized, value


def points(longitudes, latitudes):
    return np.column_stack(TRANSFORM.transform(longitudes, latitudes, np.zeros(len(longitudes))))


def protected_records():
    path = ROOT / "results/philippines/studio_heldout.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not data["records"] or not any(source["located_rows"] for source in data["sources"]):
            raise ValueError("No geographically located holdout records")
        return data
    except (OSError, KeyError, ValueError) as error:
        raise StudioError("Restore the archived Philippine holdout reference before generating a strict split.") from error


def studio_test_records(db):
    rows = db.execute("""SELECT p.patch_id,p.metadata,p.file_sha256,p.pixel_sha256,
        p.perceptual_hash,p.latitude,p.longitude,p.footprint FROM patches AS p
        JOIN single_label_test_patches AS holdout USING(patch_id)
        ORDER BY p.patch_id""")
    return [{**json.loads(row["metadata"]), "patch_id":row["patch_id"], "file_sha256":row["file_sha256"],
             "pixel_sha256":row["pixel_sha256"], "patch_latitude":row["latitude"], "patch_longitude":row["longitude"],
             "perceptual_hash":row["perceptual_hash"], "footprint":json.loads(row["footprint"]) if row["footprint"] else None}
            for row in rows]


def preserves_holdouts(rows, assignments, holdouts):
    unassigned_test = [row for row in holdouts if assignments.get(row.get("patch_id"),{}).get("geographic_split")!="test"]
    located = [row for row in rows if row["patch_id"] in assignments]
    if not unassigned_test or not located:
        return True
    groups, fixed = geographic_components(located,unassigned_test)
    return all(group not in fixed or assignments[row["patch_id"]]["geographic_split"]=="test"
               for row,group in zip(located,groups))


def geographic_components(records, protected):
    from scipy.spatial import cKDTree
    from shapely.geometry import shape
    from shapely.strtree import STRtree

    parents = list(range(len(records)))
    keys = {}

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def join(first, second):
        first, second = root(first), root(second)
        if first != second:
            parents[max(first, second)] = min(first, second)

    protected_keys = {key for row in protected for key in grouping_keys(row)}
    protected_ids = {row["patch_id"] for row in protected if row.get("patch_id")}
    protected_locations = [(float(row["patch_longitude"]), float(row["patch_latitude"])) for row in protected
                           if row.get("patch_longitude") and row.get("patch_latitude")]
    matched = set()
    normalized = []
    signatures = {}
    protected_signatures = {}
    for entry in protected:
        if not entry.get("perceptual_hash"):
            continue
        signature = int(entry["perceptual_hash"],16)
        for band in range(4):
            protected_signatures.setdefault((band, (signature >> (band * 16)) & 65535), set()).add(signature)
    for index, row in enumerate(records):
        metadata = {**json.loads(row["metadata"]), "file_sha256": row["file_sha256"], "pixel_sha256": row["pixel_sha256"]}
        row_keys = set(grouping_keys(metadata))
        if row["patch_id"] in protected_ids or row_keys & protected_keys:
            matched.add(index)
        for key in row_keys:
            join(keys.setdefault(key, index), index)
        signature = int(row["perceptual_hash"], 16)
        # Four disjoint 16-bit bands retain every candidate within three differing bits.
        for band in range(4):
            key = band, (signature >> (band * 16)) & 65535
            if any((signature ^ previous).bit_count() <= 3 for previous in protected_signatures.get(key,())):
                matched.add(index)
            matches = signatures.setdefault(key, [])
            for previous_signature, previous_index in matches:
                if (signature ^ previous_signature).bit_count() <= 3:
                    join(previous_index, index)
            if not matches or not any(previous_signature == signature for previous_signature, _ in matches):
                matches.append((signature, index))
        normalized.append((row["longitude"], row["latitude"]))
    xyz = points(*zip(*normalized))
    join_nearby(xyz, join, root, cKDTree)
    footprints = [(index, shape(json.loads(row["footprint"]))) for index, row in enumerate(records)
                  if "footprint" in row.keys() and row["footprint"] not in (None, "null")]
    if footprints:
        tree = STRtree([geometry for _, geometry in footprints])
        for position, (index, geometry) in enumerate(footprints):
            for neighbor in tree.query(geometry, predicate="intersects"):
                if neighbor > position:
                    join(index, footprints[neighbor][0])
        for entry in protected:
            geometry = entry.get("footprint")
            if isinstance(geometry,dict):
                matched.update(footprints[int(position)][0] for position in tree.query(shape(geometry),predicate="intersects"))
    if protected_locations:
        protected_tree = cKDTree(points(*zip(*protected_locations)))
        distance, _ = protected_tree.query(xyz, distance_upper_bound=GAP_METERS)
        matched.update(np.flatnonzero(np.isfinite(distance)).tolist())
    return [root(index) for index in range(len(records))], {root(index) for index in matched}


def join_nearby(xyz, join, root, tree_type):
    # Each cube's diagonal is shorter than the threshold, so its points already form one group.
    bins = {}
    for index, key in enumerate(np.floor(xyz / (GAP_METERS / 1.74)).astype(int)):
        bins.setdefault(tuple(key), []).append(index)
    offsets = [offset for offset in product(range(-2, 3), repeat=3) if offset > (0, 0, 0)]
    trees = {}
    for index_group in bins.values():
        for index in index_group[1:]:
            join(index_group[0], index)
    for cell, group in bins.items():
        for dx, dy, dz in offsets:
            other_key = cell[0] + dx, cell[1] + dy, cell[2] + dz
            other = bins.get(other_key)
            if not other or root(group[0]) == root(other[0]):
                continue
            if other_key not in trees:
                trees[other_key] = tree_type(xyz[other])
            distances, _ = trees[other_key].query(xyz[group], distance_upper_bound=np.nextafter(float(GAP_METERS), np.inf))
            if (distances <= GAP_METERS).any():
                join(group[0], other[0])


def optimize(group_counts, fixed_test, relax=False, *, sample_counts=None, balance=None, seed=None):
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import lil_matrix

    groups, classes = group_counts.shape
    assignment_count = groups * 3
    shortage_count = 3 * classes if relax else 0
    totals = group_counts.sum(axis=1) if sample_counts is None else sample_counts
    features = totals[:, None] if balance is None else np.column_stack((totals, balance))
    feature_count = features.shape[1]
    proportions = np.array([.70, .15, .15])
    desired = proportions[:, None] * features.sum(axis=0)
    total_variables = assignment_count + shortage_count + 3 * feature_count
    cost = np.zeros(total_variables)
    cost[assignment_count + shortage_count:] = np.tile(
        np.r_[1, np.full(feature_count - 1, .35)], 3)
    if seed is not None:
        cost[:assignment_count] = np.random.default_rng(seed).uniform(0, 1e-5 / max(groups,1), assignment_count)
    if relax:
        cost[assignment_count:assignment_count + shortage_count] = 3 * features.sum() + 1
    upper = np.r_[np.ones(assignment_count), np.full(total_variables - assignment_count, np.inf)]
    for group in fixed_test:
        upper[group * 3:group * 3 + 2] = 0
    matrix = lil_matrix((groups + classes * 3 + 6 * feature_count, total_variables))
    low = np.zeros(matrix.shape[0])
    high = np.full(matrix.shape[0], np.inf)
    for group in range(groups):
        matrix[group, group * 3:group * 3 + 3] = 1
        low[group] = high[group] = 1
    row = groups
    for split in range(3):
        columns = np.arange(split, assignment_count, 3)
        for index in range(classes):
            matrix[row, columns] = group_counts[:, index]
            if relax:
                matrix[row, assignment_count + split * classes + index] = 1
            low[row] = MINIMUMS[split]
            row += 1
        for feature in range(feature_count):
            for sign in (-1, 1):
                matrix[row, columns] = sign * features[:,feature]
                matrix[row, assignment_count + shortage_count + split * feature_count + feature] = 1
                low[row] = sign * desired[split,feature]
                row += 1
    result = milp(cost, integrality=np.r_[np.ones(assignment_count), np.zeros(total_variables - assignment_count)],
                  bounds=Bounds(np.zeros(total_variables), upper), constraints=LinearConstraint(matrix.tocsc(), low, high),
                  options={"time_limit": 45 if not relax else 12, "mip_rel_gap": .005})
    if result.x is None:
        return None, result.status
    values = result.x[:assignment_count].reshape(groups, 3)
    assignment = values.round().astype(int)
    if not np.allclose(values, assignment, atol=1e-6) or not np.all(assignment.sum(axis=1) == 1):
        return None, result.status
    return assignment, result.status


def generate_split(store, taxonomy, progress=None, *, job=None):
    try:
        import scipy.optimize
    except ImportError as error:
        raise StudioError("Install requirements-studio.txt to run the geographic split solver.") from error
    classes, field = taxonomy_for(taxonomy)
    with store.connect() as db:
        db.execute("BEGIN")
        revision = current_revision(db)
        records = eligible_records(db)
        studio_holdout = studio_test_records(db)
    snapshot = fingerprint(records)
    excluded = [row["patch_id"] for row in records if row["latitude"] is None or row["longitude"] is None]
    located = [row for row in records if row["latitude"] is not None and row["longitude"] is not None and row[field] in classes]
    holdout = protected_records()
    totals = {name: sum(row[field] == name for row in located) for name in classes}
    summary = {"taxonomy": taxonomy, "feasible": False, "eligible": len(located), "missing_coordinates": excluded,
               "minimums": dict(zip(SPLITS, MINIMUMS)), "counts_by_class": totals, "distance_m": GAP_METERS,
               "holdout_sources": holdout["sources"]}
    if not located:
        return {**summary, "reason": "There are no accepted patches with valid geographic coordinates."}
    if progress:
        progress("Checking geographic groups and protected test locations")
    groups, fixed = geographic_components(located, [*holdout["records"],*studio_holdout])
    unique = sorted(set(groups))
    indices = {value: index for index, value in enumerate(unique)}
    group_counts = np.zeros((len(unique), len(classes)), dtype=int)
    for row, group in zip(located, groups):
        group_counts[indices[group], classes.index(row[field])] += 1
    protected_indexes = [indices[value] for value in fixed]
    summary.update(components=len(unique), protected_test_components=len(fixed),
                   components_by_class={name: int((group_counts[:, index] > 0).sum()) for index, name in enumerate(classes)},
                   protected_test_counts={name: int(group_counts[protected_indexes, index].sum()) for index, name in enumerate(classes)})
    if min(totals.values()) < sum(MINIMUMS) or min(summary["components_by_class"].values()) < 3:
        insufficient = [name for name in classes if totals[name] < sum(MINIMUMS) or summary["components_by_class"][name] < 3]
        return {**summary, "reason": "Some classes lack 25 located patches or three independent geographic components.", "blocked_classes": insufficient}
    if progress:
        progress("Solving strict class and geography constraints")
    assignment, status = optimize(group_counts, protected_indexes)
    if assignment is None:
        diagnostic, _ = optimize(group_counts, protected_indexes, relax=True)
        counts = diagnostic.T @ group_counts if diagnostic is not None else None
        deficits = ({name: {split: int(max(0, MINIMUMS[s] - counts[s, c])) for s, split in enumerate(SPLITS)}
                     for c, name in enumerate(classes)} if counts is not None else {})
        reason = ("No strict assignment was found before the solver time limit." if status == 1
                  else "No assignment satisfies the per-class minimums with whole geographic components and protected test locations.")
        return {**summary, "reason": reason, "example_shortfalls": {name: row for name, row in deficits.items() if any(row.values())}}
    counts = assignment.T @ group_counts
    if (counts < np.array(MINIMUMS)[:, None]).any() or any(assignment[index, 2] != 1 for index in protected_indexes):
        return {**summary, "reason": "The solver's candidate assignment did not pass the strict audit."}
    patches = {row["patch_id"]: {"geographic_split": SPLITS[int(assignment[indices[group]].argmax())], "geographic_component": f"G{indices[group] + 1:05d}"}
               for row, group in zip(located, groups)}
    summary.update(feasible=True, split_counts={split: {name: int(counts[s, c]) for c, name in enumerate(classes)} for s, split in enumerate(SPLITS)},
                   split_total={split: int(counts[s].sum()) for s, split in enumerate(SPLITS)})
    if progress:
        progress("Saving the audited geographic assignment")
    with store.connect(write=True) as db:
        if job:
            status = db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()[0]
            if status == "paused":
                raise StudioPaused
            if status == "cancelled":
                raise StudioError("The operation was cancelled.")
        if current_revision(db) != revision:
            raise StudioError("Review records changed while the split was running. Generate the split again.")
        if studio_holdout != studio_test_records(db):
            raise StudioError("Protected locations changed while the split was running. Generate the split again.")
        db.execute("INSERT OR REPLACE INTO split_runs VALUES (?,?,?,?)", (taxonomy, snapshot, encode(patches), encode(summary)))
        db.execute("INSERT OR REPLACE INTO split_versions VALUES (?,?)", (taxonomy, revision))
        db.execute("DELETE FROM split_members WHERE taxonomy=?", (taxonomy,))
        db.executemany("INSERT INTO split_members VALUES (?,?,?)",
                       ((taxonomy, key, assignment["geographic_split"]) for key, assignment in patches.items()))
        db.executemany("INSERT OR IGNORE INTO single_label_test_patches VALUES(?)",
                       ((key,) for key, value in patches.items() if value["geographic_split"]=="test"))
    return summary


def split_details(db, taxonomy, strict=False):
    record = db.execute("SELECT * FROM split_runs WHERE taxonomy=?", (taxonomy,)).fetchone()
    if record:
        version = db.execute("SELECT revision FROM split_versions WHERE taxonomy=?", (taxonomy,)).fetchone()
        if version and version[0] == current_revision(db) or version is None and record["fingerprint"] == fingerprint(eligible_records(db)):
            assignments = json.loads(record["assignments"])
            heldout = studio_test_records(db)
            if all(assignments.get(row["patch_id"],{}).get("geographic_split")=="test" for row in heldout) or preserves_holdouts(eligible_records(db),assignments,heldout):
                return assignments, json.loads(record["report"])
    if strict:
        raise StudioError("Generate a current strict geographic split for this taxonomy before exporting.")
    return {}, None
