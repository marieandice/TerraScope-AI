import csv
import json
import os
import sys
from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
from shutil import disk_usage

ROOT = Path(sys.executable).resolve().parents[1] / "app" if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
MODELS = ROOT / "models"
METRICS = ROOT / "results" / "model_comparison.csv"
EXPERIMENT_3_METRICS = ROOT / "results" / "experiment3" / "experiment3_test_results.csv"
PHILIPPINE_METRICS = ROOT / "results" / "philippines" / "final_evaluation.json"
PHILIPPINE_MODEL_ID = "philippines_convnext_tiny"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
PROFILE_PHOTO_MAX_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 50_000_000
MAX_MULTIPATCH_TILES = 512
EUROSAT_PATCH_GROUND_M = 640
DEFAULT_PIXEL_TILE = 256
SENTINEL_RGB_PATCH_PIXELS = 64
PATCH_UNCERTAINTY_THRESHOLD = 0.70


def data_home():
    path = Path(os.getenv("TERRASCOPE_DATA_HOME") or ROOT).expanduser().resolve()
    if path.is_relative_to(FRONTEND.resolve()):
        raise ValueError("TerraScope private data must be outside the public frontend directory.")
    return path


def has_write_capacity(path, incoming=0):
    """Reserve disk space for SQLite transactions and interrupted writes."""
    reserve_mib = int(os.getenv("TERRASCOPE_FREE_SPACE_MIB", "256"))
    if not 64 <= reserve_mib <= 65536:
        raise ValueError("Set TERRASCOPE_FREE_SPACE_MIB to 64–65536 MiB.")
    return disk_usage(path).free >= reserve_mib * (1024 ** 2) + incoming


@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    architecture: str
    checkpoint: str
    timm_name: str | None = None
    flip_tta: bool = False
    grouped_checkpoint: bool = False


@dataclass(frozen=True)
class EnsembleSpec:
    id: str
    name: str
    members: tuple[tuple[str, float], ...]

    architecture = "ensemble"


MODEL_SPECS = (
    ModelSpec(
        PHILIPPINE_MODEL_ID, "Philippine ConvNeXt-Tiny", "convnext_tiny", "terrascope_v3_selected.pth",
        timm_name="convnext_tiny.fb_in22k_ft_in1k", grouped_checkpoint=True,
    ),
    ModelSpec("resnet50", "ResNet-50", "resnet50", "terrascope_resnet50_best.pth"),
    ModelSpec("vit_b_16", "ViT-B/16", "vit_b_16", "terrascope_vit_b16_best.pth"),
    ModelSpec("resnet18", "ResNet-18", "resnet18", "terrascope_resnet18_best.pth"),
    ModelSpec("baseline_cnn", "Baseline CNN", "small_cnn", "terrascope_baseline_cnn.pth"),
    ModelSpec(
        "convnext_tiny", "ConvNeXt-Tiny", "convnext_tiny", "terrascope_convnext_tiny_best.pth",
        timm_name="convnext_tiny.fb_in22k_ft_in1k",
    ),
    ModelSpec(
        "efficientnet_b2", "EfficientNet-B2", "efficientnet_b2", "terrascope_efficientnet_b2_best.pth",
        timm_name="efficientnet_b2.ra_in1k", flip_tta=True,
    ),
    ModelSpec(
        "efficientnet_b3", "EfficientNet-B3", "efficientnet_b3", "terrascope_efficientnet_b3_best.pth",
        timm_name="efficientnet_b3.ra2_in1k", flip_tta=True,
    ),
)

ENSEMBLE_SPECS = (
    EnsembleSpec(
        "validation_ensemble",
        "Validation-selected ensemble",
        (("convnext_tiny", 0.5), ("efficientnet_b3", 0.5)),
    ),
)


METRIC_FIELDS = {
    "accuracy": "Accuracy",
    "precision": "Macro Precision",
    "recall": "Macro Recall",
    "f1": "Macro F1",
}


def read_metrics() -> list[dict]:
    specs = {spec.name: spec for spec in (*MODEL_SPECS, *ENSEMBLE_SPECS)}
    metrics = {}
    for path in (METRICS, EXPERIMENT_3_METRICS):
        if not path.is_file():
            continue
        with path.open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                spec = specs.get(row["Model"])
                if spec is None:
                    continue
                metrics[spec.id] = {
                    "id": spec.id,
                    "name": spec.name,
                    **{key: float(row[column]) for key, column in METRIC_FIELDS.items()},
                    "test_images": int(row["Number of test images"]),
                    "source": "Experiment 3" if path == EXPERIMENT_3_METRICS else "Earlier experiments",
                    "source_file": path.name,
                }
    return sorted(metrics.values(), key=lambda model: model["accuracy"], reverse=True)


def read_philippine_metrics(releases: dict[str, str] | None = None) -> list[dict]:
    if not PHILIPPINE_METRICS.is_file():
        return []
    try:
        with PHILIPPINE_METRICS.open("rb") as stream:
            report_digest = file_digest(stream, "sha256").hexdigest()
        summary_path = PHILIPPINE_METRICS.with_name("run_summary.json")
        with summary_path.open("rb") as stream:
            summary_digest = file_digest(stream, "sha256").hexdigest()
        release = json.loads(PHILIPPINE_METRICS.with_name("release.json").read_text(encoding="utf-8"))
        report = json.loads(PHILIPPINE_METRICS.read_text(encoding="utf-8"))
        split_fingerprint = json.loads(summary_path.read_text(encoding="utf-8"))["manifest_sha256"]
    except (OSError, ValueError, TypeError, KeyError):
        return []
    if (report_digest != release.get("final_evaluation_sha256") or summary_digest != release.get("run_summary_sha256")
            or (releases is not None and releases.get(PHILIPPINE_MODEL_ID) != release.get("checkpoint_sha256"))):
        return []
    dataset_split = read_philippine_split(report)
    details = read_evaluation_details(release, split_fingerprint, report["n_test"])
    shared = {
        "test_images": int(report["n_test"]),
        "source": "Philippine eight-class test",
        "source_file": PHILIPPINE_METRICS.name,
        "geographic_groups": int(report["n_geographic_groups"]),
        "release_id": release["id"], "split_sha256": split_fingerprint,
        "evaluation_note": report.get("warning"),
    }
    return [
        {
            **shared, "id": model_id, "name": name,
            "accuracy": scores["accuracy"], "precision": scores["macro_precision"],
            "recall": scores["macro_recall"], "f1": scores["macro_f1"],
            "accuracy_interval": scores.get("accuracy_cluster_bootstrap_95pct"),
            "checkpoint_sha256": release["checkpoint_sha256" if model_id == PHILIPPINE_MODEL_ID else "baseline_checkpoint_sha256"],
            **({"dataset_split": dataset_split} if model_id == PHILIPPINE_MODEL_ID and dataset_split else {}),
            **({"evaluation_details": details} if model_id == PHILIPPINE_MODEL_ID and details else {}),
        }
        for model_id, name, scores in (
            (PHILIPPINE_MODEL_ID, "Philippine ConvNeXt-Tiny", report),
            ("philippines_eurosat_baseline", "Original EuroSAT ConvNeXt-Tiny (8 classes)", report["baseline_8class"]),
        )
    ]


def read_evaluation_details(release, split_fingerprint, test_images):
    try:
        raw = PHILIPPINE_METRICS.with_name("evaluation_details.json").read_bytes()
        if sha256(raw).hexdigest() != release.get("evaluation_details_sha256"):
            return None
        details = json.loads(raw)
        if (details["release_id"] == release["id"] and details["checkpoint_sha256"] == release["checkpoint_sha256"]
                and details["split_sha256"] == split_fingerprint and details["test_images"] == test_images):
            return details
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read_philippine_split(report: dict) -> dict | None:
    try:
        summary = json.loads(PHILIPPINE_METRICS.with_name("run_summary.json").read_text(encoding="utf-8"))
        counts = {name: summary["splits"][name] for name in ("train", "validation", "test")}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if (summary.get("final_test_completed") is not True or summary.get("selected") != report.get("selected_model")
            or counts["test"] != report["n_test"] or any(type(count) is not int or count <= 0 for count in counts.values())):
        return None
    total = sum(counts.values())
    return {**counts, "total": total} if summary.get("eligible") == total else None
