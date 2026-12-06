"""Verify the frozen Philippine splits and collect logits with the deployed checkpoint."""

import argparse
from collections import Counter
import csv
import hashlib
from io import BytesIO, StringIO
from itertools import combinations
import json
from pathlib import Path, PurePosixPath
import sys
from zipfile import ZipFile

import numpy as np
from PIL import Image
from pyproj import Geod
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.config import MODEL_SPECS, MODELS, PHILIPPINE_MODEL_ID
from backend.model_loader import load_classifier


SPLITS = ("train", "validation", "test")
KEYS = ("geo_group", "seed_area", "source_tile_id", "product_id", "mgrs_tile",
        "assistant_scene_family", "pixel_sha256", "patch_id")
FINGERPRINT_FIELDS = ("patch_id", "pixel_sha256", "geo_group", "final_split")


def rows_from_csv(archive, name):
    return list(csv.DictReader(StringIO(archive.read(name).decode("utf-8-sig"))))


def file_digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_frozen_run(result_zip, checkpoint):
    with ZipFile(result_zip) as archive:
        splits = {split: rows_from_csv(archive, f"manifests/{split}.csv") for split in SPLITS}
        summary = json.loads(archive.read("reports/run_summary.json"))
        config = json.loads(archive.read("deployment/model_config.json"))
        geographic = rows_from_csv(archive, "reports/geographic_leakage_audit.csv")
        with archive.open(f"deployment/{checkpoint.name}") as stream:
            checkpoint_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if checkpoint_digest != file_digest(checkpoint):
        raise ValueError("The export contains a different checkpoint from the deployed model.")
    if {split: len(rows) for split, rows in splits.items()} != summary["splits"]:
        raise ValueError("Frozen split counts differ from the recorded run.")
    canon = StringIO(newline="")
    writer = csv.DictWriter(canon, fieldnames=FINGERPRINT_FIELDS, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(sorted((row for rows in splits.values() for row in rows), key=lambda row: row["patch_id"]))
    if hashlib.sha256(canon.getvalue().encode()).hexdigest() != summary["manifest_sha256"]:
        raise ValueError("Frozen split fingerprint differs from the recorded run.")
    if config["mode"] != "grouped" or config["tta"]:
        raise ValueError("The deployed Philippine calibration collector requires grouped logits without TTA.")
    return splits, summary, config, checkpoint_digest, geographic


def verified_images(image_zip, splits, classes, workbook_digest):
    images = {}
    hashes = set()
    with ZipFile(image_zip) as source:
        workbooks = [name for name in source.namelist() if name.lower().endswith(".xlsx")]
        if not any(hashlib.sha256(source.read(name)).hexdigest() == workbook_digest for name in workbooks):
            raise ValueError("Image ZIP does not contain the exact workbook from the exported run.")
        for split, rows in splits.items():
            for row in rows:
                identifier, relative = row["patch_id"], row["patch_path"]
                label_index = int(row["class_index"])
                if (identifier in images or row["pixel_sha256"] in hashes
                        or row["final_split"] != split or row["review_status"].lower() != "verified"
                        or row["is_ground_truth"].lower() not in {"true", "1", "yes"}
                        or not 0 <= label_index < len(classes)
                        or classes[label_index] != row["remapped_landcover_label"]
                        or PurePosixPath(relative).name != f"{identifier}.png"):
                    raise ValueError(f"Duplicate image or inconsistent frozen manifest at {identifier}.")
                with Image.open(BytesIO(source.read(relative))) as image:
                    if image.size != (64, 64) or image.mode != "RGB" or image.format != "PNG":
                        raise ValueError(f"Unexpected feature image at {relative}.")
                    if hashlib.sha256(image.tobytes()).hexdigest() != row["pixel_sha256"]:
                        raise ValueError(f"RGB pixels do not match the frozen split at {relative}.")
                    images[identifier] = image.copy()
                    hashes.add(row["pixel_sha256"])
    return images


def cross_split_checks(splits):
    geod = Geod(ellps="WGS84")
    coordinates = {
        name: np.asarray([[float(row["patch_longitude"]), float(row["patch_latitude"])] for row in rows])
        for name, rows in splits.items()
    }
    checks = []
    for first, second in combinations(splits, 2):
        left, right = coordinates[first], coordinates[second]
        left_lon, left_lat = np.repeat(left, len(right), axis=0).T
        right_lon, right_lat = np.tile(right, (len(left), 1)).T
        _, _, distances = geod.inv(left_lon, left_lat, right_lon, right_lat)
        shared = {
            key: len({row[key] for row in splits[first] if row[key]}
                     & {row[key] for row in splits[second] if row[key]})
            for key in KEYS
        }
        checks.append({
            "splits": [first, second],
            "minimum_center_distance_m": round(float(distances.min()), 1),
            "center_pairs_within_5200m": int(np.count_nonzero(distances < 5200)),
            # The diagonal of a nominal 640 m patch is 905.1 m; include a buffer for rounding.
            "potential_640m_footprint_overlap_pairs": int(np.count_nonzero(distances < 915)),
            "shared_manifest_keys": shared,
        })
    return checks


def prior_run_check(path, splits):
    with ZipFile(path) as archive:
        previous = {name: rows_from_csv(archive, f"manifests/{name}.csv") for name in SPLITS}
        original = "manifests/original_review_29_columns.csv"
        reference = {row["patch_id"]: row for row in rows_from_csv(archive, original)} if original in archive.namelist() else {}
    current_ids = {name: {row["patch_id"] for row in rows} for name, rows in splits.items()}
    earlier_ids = {name: {row["patch_id"] for row in rows} for name, rows in previous.items()}
    earlier_test = {row["patch_id"]: row.get("remapped_landcover_label") for row in previous["test"]}
    revised_remaps = sum(
        bool(earlier_test.get(row["patch_id"]) and earlier_test[row["patch_id"]] != row["remapped_landcover_label"])
        for row in splits["test"]
    )
    fields = ("reviewed_eurosat_label", "review_status", "is_ground_truth")
    revised = {
        row["patch_id"] for rows in splits.values() for row in rows if row["patch_id"] in reference
        and any(row[key].lower() != reference[row["patch_id"]].get(key, "").lower() for key in fields)
    }
    return {
        "archive": path.name,
        "shared_patch_ids_current_vs_earlier": {
            name: {old: len(ids & earlier) for old, earlier in earlier_ids.items()} for name, ids in current_ids.items()
        },
        "shared_test_ids_with_changed_remapped_label": revised_remaps,
        "earlier_test_ids_with_review_updates_in_current_eligible_set": len(revised & earlier_ids["test"]),
        "earlier_test_ids_with_review_updates_in_current_test_set": len(revised & earlier_ids["test"] & current_ids["test"]),
    }


@torch.inference_mode()
def collect(splits, images, classifier, device, batch_size):
    data = {}
    for split, key in (("validation", "val"), ("test", "test")):
        rows = splits[split]
        ids = [row["patch_id"] for row in rows]
        scores = []
        for index in range(0, len(ids), batch_size):
            batch = [images[item] for item in ids[index:index + batch_size]]
            scores.append(classifier.logits_batch(batch, device).float().cpu().numpy())
        logits = np.concatenate(scores)
        if logits.shape != (len(ids), len(classifier.class_names)) or not np.isfinite(logits).all():
            raise ValueError(f"The deployed classifier returned invalid {split} logits.")
        labels = np.array([int(row["class_index"]) for row in rows])
        data.update({
            f"{key}_logits": logits, f"{key}_labels": labels, f"{key}_ids": np.array(ids),
            f"{key}_groups": np.array([row["geo_group"] for row in rows]),
        })
        print(f"{split}: {len(ids)} frozen logits, original accuracy {(logits.argmax(axis=1)==labels).mean():.4f}", flush=True)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_zip", type=Path, help="The result ZIP matching the deployed checkpoint")
    parser.add_argument("image_zip", type=Path, help="The exact reviewed image ZIP with the original workbook")
    parser.add_argument("--audit", type=Path, required=True, help="Destination for the audit JSON")
    parser.add_argument("--output", type=Path, help="Optional destination for frozen validation and test logits (.npz)")
    parser.add_argument("--earlier-run", action="append", type=Path, default=[], help="Earlier result ZIP to compare for historical exposure")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=8)
    options = parser.parse_args()
    if min(options.threads, options.batch_size) < 1:
        parser.error("Thread and batch sizes must be positive.")
    spec = next(spec for spec in MODEL_SPECS if spec.id == PHILIPPINE_MODEL_ID)
    checkpoint = MODELS / spec.checkpoint
    splits, summary, configuration, checkpoint_digest, geographic = load_frozen_run(options.run_zip, checkpoint)
    classes = configuration["class_names"]
    images = verified_images(options.image_zip, splits, classes, summary["workbook_sha256"])
    audit = {
        "model_id": spec.id, "training_domain": "Philippine Sentinel-2 RGB",
        "checkpoint": checkpoint.name, "checkpoint_sha256": checkpoint_digest,
        "workbook_sha256": summary["workbook_sha256"], "frozen_manifest_sha256": summary["manifest_sha256"],
        "run_archive": options.run_zip.name, "image_archive": options.image_zip.name,
        "class_order": classes, "mode": "grouped logits via logsumexp over ten-head outputs",
        "tta": configuration["tta"],
        "preprocessing": {
            "input_pixels": configuration["image_size"], "resize": configuration["interpolation"],
            "mean": configuration["mean"], "std": configuration["std"],
        },
        "counts": {name: dict(Counter(row["remapped_landcover_label"] for row in rows)) for name, rows in splits.items()},
        "geo_groups_by_split": {name: len({row["geo_group"] for row in rows}) for name, rows in splits.items()},
        "geo_groups_by_split_class": {
            name: {
                land_cover: len({row["geo_group"] for row in rows if row["remapped_landcover_label"] == land_cover})
                for land_cover in classes
            } for name, rows in splits.items()
        },
        "matched_rgb_pixel_hashes": len(images), "cross_split_checks": cross_split_checks(splits),
        "original_notebook_cross_split_checks": geographic,
        "previous_run_overlap": [prior_run_check(path, splits) for path in options.earlier_run],
        "evaluation_independent": False,
        "recommendation_reason": "The 73 validation images cover only two geographic groups, with each class represented in one group. Earlier test results informed Philippine label reviews, so the saved test is a retrospective comparison.",
        "audit_limits": [
            "Footprint check uses geodesic center distance with a conservative 915 m buffer for nominal 640 m square patches.",
            "Validation labels were used in historical model selection.",
            "Earlier test disagreements informed Philippine label review. The final exported test supports retrospective comparison.",
            "Similarity beyond exact decoded RGB pixel hashes is unaudited.",
        ],
    }
    options.audit.parent.mkdir(parents=True, exist_ok=True)
    options.audit.write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(images)} frozen RGB pixel hashes and audited all split pairs.", flush=True)
    if options.output:
        torch.set_num_threads(options.threads)
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        classifier = load_classifier(spec, device)
        classifier.model.requires_grad_(False)
        if list(classifier.class_names) != classes:
            raise ValueError("Manifest classes differ from the deployed model's output order.")
        data = collect(splits, images, classifier, device, options.batch_size)
        options.output.parent.mkdir(parents=True, exist_ok=True)
        with options.output.open("wb") as stream:
            np.savez_compressed(stream, model_id=spec.id, class_names=classifier.class_names, **data)
        print(f"Saved {options.output}", flush=True)


if __name__ == "__main__":
    main()
