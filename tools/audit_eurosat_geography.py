"""Check cross-split footprints from the exact EuroSAT multispectral counterparts."""

import argparse
from collections import Counter, defaultdict
from itertools import chain
import json
from math import floor, hypot
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from pyproj import Transformer
from rasterio.io import MemoryFile

from collect_eurosat_logits import verified_manifest


def projected_footprint(data, transformers):
    with MemoryFile(data) as source, source.open() as image:
        if image.crs is None or image.width != 64 or image.height != 64:
            raise ValueError("Expected a georeferenced 64 × 64 EuroSAT counterpart.")
        crs = image.crs.to_string()
        if crs not in transformers:
            transformers[crs] = Transformer.from_crs(crs, "EPSG:3035", always_xy=True)
        transformer = transformers[crs]
        corners = [(0, 0), (image.width, 0), (image.width, image.height), (0, image.height)]
        return tuple(transformer.transform(*(image.transform * corner), errcheck=True) for corner in corners)


def grid_cells(polygon):
    xs, ys = zip(*polygon)
    for x in range(floor(min(xs) / 1024), floor(max(xs) / 1024) + 1):
        for y in range(floor(min(ys) / 1024), floor(max(ys) / 1024) + 1):
            yield (x, y)


def overlaps(first, second):
    # Separating-axis test for the projected quadrilaterals. Shared edges do not count.
    for polygon in (first, second):
        for index, (x, y) in enumerate(polygon):
            next_x, next_y = polygon[(index + 1) % len(polygon)]
            dx, dy = next_y - y, x - next_x
            magnitude = hypot(dx, dy)
            projected_first = [x * dx + y * dy for x, y in first]
            projected_second = [x * dx + y * dy for x, y in second]
            intersection = min(max(projected_first), max(projected_second)) - max(min(projected_first), min(projected_second))
            if intersection <= 0.1 * magnitude:
                return False
    return True


def audit(source, rows):
    members = set(source.namelist())
    grid = defaultdict(list)
    transformers = {}
    split_pairs = Counter()
    affected = defaultdict(set)
    for index, row in enumerate(rows, start=1):
        path = row["relative_image_path"]
        member = "EuroSATallBands/" + PurePosixPath(path).with_suffix(".tif").as_posix()
        if member not in members:
            raise ValueError(f"Original multispectral member is missing for {path}.")
        polygon = projected_footprint(source.read(member), transformers)
        split = row["split"]
        buckets = [grid[key] for key in grid_cells(polygon)]
        seen = set()
        for other_split, other_path, other_polygon in chain.from_iterable(buckets):
            if other_split == split or other_path in seen:
                continue
            seen.add(other_path)
            if overlaps(polygon, other_polygon):
                split_pairs["/".join(sorted((split, other_split)))] += 1
                affected[split].add(path)
                affected[other_split].add(other_path)
        for bucket in buckets:
            bucket.append((split, path, polygon))
        if index % 5000 == 0:
            print(f"Checked {index} / {len(rows)} footprints", flush=True)
    return {
        "counterpart_source": "Kaggle apollo2506/eurosat-dataset multispectral counterparts by exact class and filename stem",
        "footprints_checked": len(rows),
        "projection": "EPSG:3035",
        "projected_edge_tolerance_meters": 0.1,
        "overlapping_pair_counts": dict(sorted(split_pairs.items())),
        "affected_image_counts": {split: len(affected[split]) for split in ("train", "validation", "test")},
        "spatial_limitation": "Footprint overlaps measure direct spatial reuse. Nearby nonoverlapping images may still share acquisition or geographic context.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_zip", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with ZipFile(args.source_zip) as source:
        report = audit(source, verified_manifest())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {args.output}", flush=True)


if __name__ == "__main__":
    main()
