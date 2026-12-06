"""Collect frozen logits from the original EuroSAT split used by TerraScope."""

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path, PurePosixPath
import sys
from zipfile import ZipFile

import numpy as np
from PIL import Image
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.config import MODELS, MODEL_SPECS, PHILIPPINE_MODEL_ID
from backend.model_loader import load_classifier


MANIFEST = ROOT / "results" / "experiment3" / "split_manifest.csv"
MANIFEST_SHA256 = "245acbfc700dac9c6301a85b8802bedc3592ff80120feef253f9d3ec645afd3c"
COUNTS = {"train": 18900, "validation": 4050, "test": 4050}
SOURCE = "https://www.kaggle.com/datasets/apollo2506/eurosat-dataset"


def verified_manifest():
    with MANIFEST.open(newline="", encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    canonical = StringIO(newline="")
    writer = csv.DictWriter(canonical, fieldnames=("split", "relative_image_path", "class"), lineterminator="\n")
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda row: (row["split"], row["relative_image_path"])))
    fingerprint = hashlib.sha256(canonical.getvalue().encode()).hexdigest()
    if fingerprint != MANIFEST_SHA256 or Counter(row["split"] for row in rows) != COUNTS:
        raise ValueError("Manifest does not match the original EuroSAT experiment split.")
    if len({row["relative_image_path"] for row in rows}) != len(rows):
        raise ValueError("The EuroSAT manifest repeats image paths.")
    return rows


def archive_prefix(source, rows):
    member_names = set(source.namelist())
    first = rows[0]["relative_image_path"]
    candidates = sorted({name[:-len(first)] for name in member_names if name.endswith("/" + first) or name == first})
    for prefix in candidates:
        if all(prefix + row["relative_image_path"] in member_names for row in rows):
            return prefix
    raise ValueError("The provided RGB archive is missing original manifest paths.")


def read_image(source, prefix, item):
    with Image.open(BytesIO(source.read(prefix + item))) as photo:
        if photo.format != "JPEG" or photo.size != (64, 64):
            raise ValueError(f"Unexpected EuroSAT image format or size at {item}.")
        return photo.convert("RGB")


def audit_archive(source, prefix, rows):
    fingerprints = defaultdict(list)
    for row in rows:
        image_id = row["relative_image_path"]
        if PurePosixPath(image_id).parent.name != row["class"]:
            raise ValueError(f"Archive class and manifest disagree at {image_id}.")
        digest = hashlib.sha256(read_image(source, prefix, image_id).tobytes()).hexdigest()
        fingerprints[digest].append((row["split"], image_id))
    duplicates = [sorted(samples) for samples in fingerprints.values() if len(samples) > 1]
    cross_split = [samples for samples in duplicates if len({split for split, _ in samples}) > 1]
    return {
        "dataset": "EuroSAT RGB",
        "source": SOURCE,
        "kaggle_dataset_version": 1,
        "manifest_sha256": MANIFEST_SHA256,
        "original_split_counts": COUNTS,
        "original_class_counts": {
            split: dict(sorted(Counter(row["class"] for row in rows if row["split"] == split).items()))
            for split in COUNTS
        },
        "exact_pixel_duplicate_groups": len(duplicates),
        "exact_pixel_cross_split_duplicate_groups": len(cross_split),
        "exact_pixel_cross_split_paths": cross_split,
        "geographic_grouping_verified": False,
        "geographic_limitation": "The archived EuroSAT split contains image identifiers and class labels. Geographic footprints and independent geographic groups are unavailable; similar or overlapping geographic sites may span splits.",
    }


@torch.inference_mode()
def collect(source, prefix, rows, classifier, device, batch_size):
    data = {}
    for split, key in (("validation", "val"), ("test", "test")):
        subset = [row for row in rows if row["split"] == split]
        ids = [row["relative_image_path"] for row in subset]
        labels = [classifier.class_names.index(row["class"]) for row in subset]
        blocks = []
        for start in range(0, len(ids), batch_size):
            batch = ids[start:start + batch_size]
            inputs = torch.stack([classifier.preprocess(read_image(source, prefix, item)) for item in batch]).to(device)
            blocks.append(classifier.model(inputs).float().cpu().numpy())
            if start == 0 or (start // batch_size + 1) % 20 == 0:
                print(f"{split}: {start + len(batch)}/{len(ids)}", flush=True)
        logits = np.concatenate(blocks)
        if logits.shape != (len(ids), len(classifier.class_names)) or not np.isfinite(logits).all():
            raise ValueError(f"Unexpected {split} logit shape or nonfinite scores.")
        data.update({f"{key}_logits": logits, f"{key}_labels": np.asarray(labels), f"{key}_ids": np.asarray(ids)})
    return data


def main():
    specs = {spec.id: spec for spec in MODEL_SPECS if spec.id != PHILIPPINE_MODEL_ID and not spec.flip_tta}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rgb_zip", type=Path, help="Original Kaggle apollo2506/eurosat-dataset RGB ZIP")
    parser.add_argument("--audit", type=Path, required=True, help="Destination for the dataset audit JSON")
    parser.add_argument("--model", choices=tuple(specs), help="Frozen model to score (omit for the audit alone)")
    parser.add_argument("--output", type=Path, help="Destination for frozen validation and test logits (.npz)")
    parser.add_argument("--threads", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=24)
    args = parser.parse_args()
    if bool(args.model) != bool(args.output) or min(args.threads, args.batch_size) < 1:
        parser.error("Specify --model and --output together, with positive thread and batch sizes.")
    with ZipFile(args.rgb_zip) as source:
        rows = verified_manifest()
        prefix = archive_prefix(source, rows)
        audit = audit_archive(source, prefix, rows)
        args.audit.parent.mkdir(parents=True, exist_ok=True)
        args.audit.write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
        print(f"Checked {len(rows)} exact manifest paths; {audit['exact_pixel_cross_split_duplicate_groups']} cross-split exact-pixel duplicate groups.", flush=True)
        if not args.model:
            return
        torch.set_num_threads(args.threads)
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        spec = specs[args.model]
        with (MODELS / spec.checkpoint).open("rb") as file:
            checkpoint_sha256 = hashlib.file_digest(file, "sha256").hexdigest()
        classifier = load_classifier(spec, device)
        classifier.model.requires_grad_(False)
        data = collect(source, prefix, rows, classifier, device, args.batch_size)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("wb") as file:
            np.savez_compressed(file, model_id=args.model, class_names=classifier.class_names, checkpoint_sha256=checkpoint_sha256, **data)
        print(f"Saved {args.output}", flush=True)


if __name__ == "__main__":
    main()
