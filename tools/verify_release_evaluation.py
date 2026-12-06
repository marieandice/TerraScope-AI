"""Verify the frozen Philippine evaluation archive and publish aggregate details."""

import argparse
import csv
import hashlib
import io
import json
import math
from collections import Counter
from itertools import combinations
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results" / "philippines"
SPLITS = ("train", "validation", "test")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_rows(archive, name):
    return list(csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig"))))


def check_equal(actual, expected, label):
    if actual != expected:
        raise ValueError(f"Verification failed for {label}.")


def same_score(actual, expected, label):
    check_equal(math.isclose(float(actual), float(expected), rel_tol=1e-10, abs_tol=1e-10), True, label)


def verify(archive):
    release = json.loads((RESULTS / "release.json").read_text(encoding="utf-8"))
    for name in ("final_evaluation", "run_summary"):
        content = archive.read(f"reports/{name}.json")
        check_equal(sha256(content), release[name + "_sha256"], name)
    summary = json.loads(archive.read("reports/run_summary.json"))
    evaluation = json.loads(archive.read("reports/final_evaluation.json"))
    config = json.loads((RESULTS / "model_config.json").read_text(encoding="utf-8"))
    check_equal(json.loads(archive.read("deployment/model_config.json")), config, "model configuration")
    for stream in (archive.open("deployment/terrascope_v3_selected.pth"),
                   (ROOT / "models/terrascope_v3_selected.pth").open("rb")):
        with stream:
            check_equal(hashlib.file_digest(stream, "sha256").hexdigest(), release["checkpoint_sha256"], "checkpoint")
    check_equal(sha256(archive.read("manifests/source_dataset_studio_metadata.csv")),
                summary["source_manifest_sha256"], "source manifest")
    classes = config["class_names"]
    partitions = {split: read_rows(archive, f"manifests/{split}.csv") for split in SPLITS}
    check_equal({key: len(rows) for key, rows in partitions.items()}, summary["splits"], "split sizes")
    manifest = read_rows(archive, "manifests/verified_remapped.csv")
    check_equal(len(manifest), summary["eligible"], "verified manifest size")
    combined = sorted((row for rows in partitions.values() for row in rows), key=lambda row: row["patch_id"])
    check_equal(combined, sorted(manifest, key=lambda row: row["patch_id"]), "partition membership")
    check_equal(len({row["patch_id"] for row in combined}), len(combined), "unique patch identifiers")
    fingerprint = io.StringIO()
    writer = csv.writer(fingerprint, lineterminator="\n")
    manifest_keys = ("patch_id", "pixel_sha256", "geo_group", "final_split")
    writer.writerow(manifest_keys)
    writer.writerows([row[key] for key in manifest_keys] for row in combined)
    check_equal(sha256(fingerprint.getvalue().encode()), summary["manifest_sha256"], "split fingerprint")
    for key in ("geo_group", "pixel_sha256", "file_sha256"):
        for first, second in combinations(SPLITS, 2):
            left = {row[key] for row in partitions[first]} - {""}
            right = {row[key] for row in partitions[second]} - {""}
            check_equal(left & right, set(), f"{key} separation between {first} and {second}")
    check_equal({split: len({row["geo_group"] for row in rows}) for split, rows in partitions.items()},
                summary["groups_per_split"], "geographic group counts")
    for split, minimum in zip(SPLITS, (10, 5, 10)):
        counts = Counter(row["remapped_landcover_label"] for row in partitions[split])
        check_equal(all(counts[label] >= minimum for label in classes), True, f"{split} class minimums")
    test = {row["patch_id"]: row for row in partitions["test"]}
    predictions = read_rows(archive, "reports/final_test_predictions.csv")
    check_equal(len(predictions), evaluation["n_test"], "prediction count")
    check_equal({row["patch_id"] for row in predictions}, set(test), "held-out test coverage")
    indexes = {label: index for index, label in enumerate(classes)}
    matrix = [[0 for _ in classes] for _ in classes]
    for row in predictions:
        patch = test[row["patch_id"]]
        truth = row["remapped_landcover_label"]
        predicted = row["predicted_label"]
        check_equal(truth, patch["remapped_landcover_label"], "reference label")
        check_equal(row["geo_group"], patch["geo_group"], "reference geographic group")
        scores = {label: float(row[f"p_{label}"]) for label in classes}
        check_equal(max(scores, key=scores.get), predicted, "top-probability label")
        same_score(row["confidence"], scores[predicted], "archived original confidence")
        matrix[indexes[truth]][indexes[predicted]] += 1

    matrix_rows = read_rows(archive, "reports/confusion_matrix.csv")
    check_equal([row[""] for row in matrix_rows], classes, "archived matrix class ordering")
    check_equal(matrix, [[int(row[label]) for label in classes] for row in matrix_rows], "archived confusion matrix")
    archived = {row[""]: row for row in read_rows(archive, "reports/classification_report.csv")}
    metrics = []
    for index, label in enumerate(classes):
        correct = matrix[index][index]
        support = sum(matrix[index])
        predicted_count = sum(row[index] for row in matrix)
        precision = correct / predicted_count if predicted_count else 0
        recall = correct / support if support else 0
        f1 = 2 * correct / (support + predicted_count) if support + predicted_count else 0
        for name, score in (("precision", precision), ("recall", recall), ("f1-score", f1), ("support", support)):
            same_score(score, archived[label][name], f"{label} {name}")
        metrics.append({"class_name": label, "precision": precision, "recall": recall, "f1": f1, "support": support})
    accuracy = sum(matrix[index][index] for index in range(len(classes))) / len(predictions)
    same_score(accuracy, evaluation["accuracy"], "test accuracy")
    for key in ("precision", "recall", "f1"):
        same_score(sum(row[key] for row in metrics) / len(classes), evaluation[f"macro_{key}"], f"macro {key}")
    data = {"release_id": release["id"], "checkpoint_sha256": release["checkpoint_sha256"],
            "split_sha256": summary["manifest_sha256"], "test_images": len(predictions),
            "class_names": classes, "confusion_matrix": matrix, "per_class": metrics}
    return data, test, predictions


def replay(dataset, test, predictions, classes, platform="cpu"):
    import numpy as np
    import torch
    from PIL import Image

    from backend.config import MODEL_SPECS, PHILIPPINE_MODEL_ID
    from backend.model_loader import load_classifier

    torch.set_num_threads(4)
    if platform == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA is unavailable in this inference environment.")
    device = torch.device(platform)
    spec = next(model for model in MODEL_SPECS if model.id == PHILIPPINE_MODEL_ID)
    model = load_classifier(spec, device)
    check_equal(list(model.class_names), classes, "deployed class order")
    label_matches = 0
    deltas = []
    with ZipFile(dataset) as images, torch.inference_mode():
        for start in range(0, len(predictions), 16):
            batch = predictions[start:start + 16]
            patches = []
            for row in batch:
                patch = test[row["patch_id"]]
                raw = images.read(patch["patch_path"])
                with Image.open(io.BytesIO(raw)) as image:
                    rgb = image.convert("RGB")
                    check_equal(rgb.size, (64, 64), "source patch dimensions")
                    check_equal(sha256(rgb.tobytes()), patch["pixel_sha256"], "source RGB hash")
                    patches.append(rgb)
            for row, actual in zip(batch, model.probabilities_batch(patches, device).tolist()):
                label_matches += classes[max(range(len(classes)), key=actual.__getitem__)] == row["predicted_label"]
                deltas.extend(abs(value - float(row[f"p_{label}"])) for value, label in zip(actual, classes))
    return {"device":platform, "torch_version":str(torch.__version__), "cuda_runtime":torch.version.cuda,
            "batch_size":16, "test_patches":len(predictions), "matched_labels":label_matches,
            "probability_values":len(deltas), "absolute_delta_p95":float(np.percentile(deltas,95)),
            "absolute_delta_max":max(deltas), "absolute_tolerance":1e-4,
            "values_outside_tolerance":sum(delta > 1e-4 for delta in deltas)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--dataset-zip", type=Path, help="Also rerun frozen inference on the original test images.")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu", help="Inference device for the frozen replay.")
    parser.add_argument("--replay-evidence", type=Path, help="Write measured numeric drift before enforcing the tolerance.")
    parser.add_argument("--output", type=Path, help="Write aggregate metrics only.")
    parser.add_argument("--review-index", type=Path, help="Write the private frozen-patch hash and split index for Dataset Studio.")
    args = parser.parse_args()
    with ZipFile(args.archive) as archive:
        data, test, predictions = verify(archive)
        if args.review_index:
            manifest = read_rows(archive, "manifests/verified_remapped.csv")
            index = "".join(f"{row['pixel_sha256']},{row['final_split']}\n" for row in sorted(manifest, key=lambda row: row["pixel_sha256"])).encode("ascii")
            args.review_index.write_bytes(index)
            print("Frozen review index SHA-256", sha256(index))
    print(f"Verified {data['test_images']} archived predictions, class metrics, frozen manifests and checkpoint.")
    if args.dataset_zip:
        evidence = replay(args.dataset_zip, test, predictions, data["class_names"], args.device)
        evidence.update({key:data[key] for key in ("release_id", "checkpoint_sha256", "split_sha256")})
        if args.replay_evidence:
            args.replay_evidence.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(f"{args.device.upper()} replay matched {evidence['matched_labels']}/{evidence['test_patches']} labels. "
              f"Maximum probability delta {evidence['absolute_delta_max']:.8g}.")
        check_equal(evidence["matched_labels"], evidence["test_patches"], "Replay labels")
        check_equal(evidence["values_outside_tolerance"], 0, "Replay probability tolerance")
    if args.output:
        output = json.dumps(data, indent=2).encode() + b"\n"
        args.output.write_bytes(output)
        print("Aggregate SHA-256", sha256(output))


if __name__ == "__main__":
    main()
