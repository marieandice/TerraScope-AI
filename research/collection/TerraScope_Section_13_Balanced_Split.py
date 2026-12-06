# Paste this entire file into the Section 13 code cell. Run Sections 8–10 first.
import numpy as np
import pandas as pd
from IPython.display import display
from pyproj import Transformer
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.spatial import cKDTree


# Use the existing notebook's location, scene, tile, and duplicate rules.
GROUP_COLUMNS = (
    "geographic_group", "seed_area", "site", "location_id", "area_id",
    "product_id", "sentinel_item", "source_filename", "tile_id", "mgrs_tile",
    "pixel_sha256", "file_sha256", "current_file_sha256", "patch_sha256",
)
SPLITS = ["train", "validation", "test"]
MINIMUMS = np.array([10, 5, 10])


def build_geographic_components(frame):
    parents = list(range(len(frame)))

    def find(position):
        while parents[position] != position:
            parents[position] = parents[parents[position]]
            position = parents[position]
        return position

    def join(first, second):
        parents[find(second)] = find(first)

    source_keys = {}
    columns = [column for column in GROUP_COLUMNS if column in frame.columns]
    for position, values in enumerate(frame[columns].itertuples(index=False, name=None)):
        for column, value in zip(columns, values):
            value = str(value).strip()
            if value.lower() in {"", "nan", "none", "<na>"}:
                continue
            key = (column, value)
            join(source_keys.setdefault(key, position), position)

    coordinate_columns = ["patch_latitude", "patch_longitude"]
    if set(coordinate_columns).issubset(frame.columns):
        coords = frame[coordinate_columns].apply(pd.to_numeric, errors="coerce").to_numpy()
        valid = np.isfinite(coords).all(axis=1)
        valid &= (np.abs(coords[:, 0]) < 90) & (np.abs(coords[:, 1]) <= 180)
        positions = np.flatnonzero(valid)
        if len(positions) > 1:
            projection = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True)
            east, north = projection.transform(coords[valid, 1], coords[valid, 0])
            for first, second in cKDTree(np.column_stack([east, north])).query_pairs(
                5200.0, output_type="ndarray"
            ):
                join(positions[first], positions[second])

    return np.array([str(find(i)) for i in range(len(frame))], dtype=str)


def find_balanced_assignment(group_counts):
    """Minimize missing required patches, then aim for 70/15/15 overall."""
    group_count, class_count = group_counts.shape
    split_count = len(SPLITS)
    assignments = group_count * split_count
    shortages = class_count * split_count
    variable_count = assignments + shortages + split_count

    # Variables are group assignments (0 or 1), missing patches, and
    # absolute deviations from the preferred overall split sizes.
    totals = group_counts.sum(axis=1)
    target_sizes = totals.sum() * np.array([0.70, 0.15, 0.15])
    cost = np.zeros(variable_count)
    cost[assignments:assignments + shortages] = 3 * totals.sum() + 1
    cost[-split_count:] = 1
    upper_bounds = np.full(variable_count, np.inf)
    upper_bounds[:assignments] = 1
    integrality = np.zeros(variable_count, dtype=int)
    integrality[:assignments] = 1

    constraint_rows, lower, upper = [], [], []

    def add_constraint(row, minimum, maximum=np.inf):
        constraint_rows.append(row)
        lower.append(minimum)
        upper.append(maximum)

    for group_index in range(group_count):
        row = np.zeros(variable_count)
        start = group_index * split_count
        row[start:start + split_count] = 1
        add_constraint(row, 1, 1)

    for split_index, minimum in enumerate(MINIMUMS):
        columns = np.arange(split_index, assignments, split_count)
        for class_index in range(class_count):
            row = np.zeros(variable_count)
            row[columns] = group_counts[:, class_index]
            row[assignments + split_index * class_count + class_index] = 1
            add_constraint(row, minimum)

        # Two inequalities measure the absolute difference from the target.
        for sign in (-1, 1):
            row = np.zeros(variable_count)
            row[columns] = sign * totals
            row[assignments + shortages + split_index] = 1
            add_constraint(row, sign * target_sizes[split_index])

    result = milp(
        cost,
        integrality=integrality,
        bounds=Bounds(np.zeros(variable_count), upper_bounds),
        constraints=LinearConstraint(np.array(constraint_rows), lower, upper),
        options={"time_limit": 60, "mip_rel_gap": 0},
    )

    if result.x is None:
        return result, None
    assignment = result.x[:assignments].reshape(group_count, split_count)
    rounded = np.rint(assignment)
    if not np.allclose(assignment, rounded, atol=1e-6) or not np.all(rounded.sum(axis=1) == 1):
        return result, None
    return result, rounded.astype(int)


# Section 10 derives human_verified_label from the reviewed labels and flags.
split_ok = False
patch_manifest = patch_manifest.reset_index(drop=True)
patch_manifest["geographic_component"] = ""
patch_manifest["geographic_split"] = "excluded_quality"

if patch_manifest.empty:
    print("No patches found. Run the data preparation cells before Section 13.")
else:
    required = {"accepted_for_review", "human_verified_label"}
    if not required.issubset(patch_manifest.columns):
        raise RuntimeError("Run Section 9 (quality checks) and Section 10 (verified labels) before Section 13.")
    eligible = patch_manifest.loc[patch_manifest["accepted_for_review"].eq(True)].copy()
    eligible["geographic_component"] = build_geographic_components(eligible)
    patch_manifest.loc[eligible.index, "geographic_component"] = eligible["geographic_component"]
    patch_manifest.loc[eligible.index, "geographic_split"] = "unassigned"
    verified = eligible.loc[eligible["human_verified_label"].isin(CLASS_NAMES)]

    print("Quality-accepted patches:", len(eligible))
    print("Human-verified, quality-accepted patches:", len(verified))
    print("Geographic groups:", eligible["geographic_component"].nunique())

    if verified.empty:
        print("No verified patches are available. Check the reviewed CSV and Section 10.")
    else:
        counts_by_group = pd.crosstab(
            verified["geographic_component"], verified["human_verified_label"]
        ).reindex(columns=CLASS_NAMES, fill_value=0)
        result, assignment = find_balanced_assignment(counts_by_group.to_numpy())

        if assignment is None:
            print("The optimizer did not return a usable assignment:", result.message)
        else:
            counts = pd.DataFrame(
                assignment.T @ counts_by_group.to_numpy(), index=SPLITS, columns=CLASS_NAMES
            )
            counts.index.name = "geographic_split"
            targets = pd.Series(MINIMUMS, index=SPLITS)
            deficits = counts.rsub(targets, axis="index").clip(lower=0)

            print("Verified patch counts by split and class:")
            display(counts)
            split_ok = bool((deficits == 0).to_numpy().all())

            if split_ok:
                group_to_split = dict(zip(counts_by_group.index, np.array(SPLITS)[assignment.argmax(axis=1)]))
                # Groups without verified labels do not feed the supervised loaders.
                patch_manifest.loc[eligible.index, "geographic_split"] = (
                    eligible["geographic_component"].map(group_to_split).fillna("train")
                )
                print("All ten classes meet the 10 train / 5 validation / 10 test minimums.")
            else:
                if result.status == 0:
                    print("No assignment of whole geographic groups can meet all minimums.")
                else:
                    print("No passing split was found in the time allowed:", result.message)
                print("Missing verified patches in the proposed split:")
                for split_name in SPLITS:
                    for name, missing in deficits.loc[split_name].items():
                        if missing > 0:
                            print(f"  {split_name} / {name}: {int(missing)} more")

            print("Verified geographic groups per class:")
            display(counts_by_group.gt(0).sum().rename("groups").to_frame())

print("Geographic split available:", split_ok)
manifest_columns = [
    column for column in (
        "patch_id", "source_filename", "filename", "seed_area", "site", "product_id",
        "geographic_group", "geographic_component", "geographic_split",
        "patch_latitude", "patch_longitude",
    )
    if column in patch_manifest.columns
]
patch_manifest[manifest_columns].to_csv(OUTPUT_DIR / "philippine_split_manifest.csv", index=False)
patch_manifest.to_csv(OUTPUT_DIR / "philippine_patch_manifest.csv", index=False)
