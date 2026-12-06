"""Load validation-fitted temperature profiles for the deployed model."""

from hashlib import sha256
import json
import logging
from math import isfinite
from pathlib import Path

from .config import MODELS, ROOT, MODEL_SPECS
from .model_loader import Classifier

CALIBRATION_DIR = ROOT / "results" / "calibration"
SCHEMA_VERSION = 1
logger = logging.getLogger(__name__)


def checkpoint_digest(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as checkpoint:
        for chunk in iter(lambda: checkpoint.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unavailable(status: str, reason: str) -> dict:
    return {"status": status, "available": False, "recommended": False, "temperature": None, "reason": reason}


def load_calibrations(classifiers: dict) -> dict[str, dict]:
    specs = {spec.id: spec for spec in MODEL_SPECS}
    profiles = {}
    for model_id, classifier in classifiers.items():
        if not isinstance(classifier, Classifier) or classifier.flip_tta or classifier.rotate_tta:
            profiles[model_id] = _unavailable(
                "not_recommended", "This model averages probabilities across views or checkpoints. The deployed predictor needs its own calibration method and evidence.",
            )
            continue
        path = CALIBRATION_DIR / f"{model_id}.json"
        if not path.is_file():
            profiles[model_id] = _unavailable(
                "insufficient_validation_data", "A temperature profile fitted on this model's matching validation split is unavailable.",
            )
            continue
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            temperature = entry["temperature"]
            report = entry["report"]
            if (
                entry["schema_version"] != SCHEMA_VERSION or entry["model_id"] != model_id
                or tuple(entry["class_names"]) != classifier.class_names
                or entry["checkpoint_sha256"] != checkpoint_digest(MODELS / specs[model_id].checkpoint)
                or type(temperature) not in (int, float) or not isfinite(temperature) or temperature <= 0
                or not isinstance(report, dict) or report.get("validation_count", 0) <= 0
            ):
                raise ValueError("Calibration profile does not match the deployed checkpoint and class order.")
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("Unable to use temperature profile for %s", model_id)
            profiles[model_id] = _unavailable(
                "not_recommended", "The saved temperature profile could not be verified against the deployed checkpoint.",
            )
            continue
        recommended = entry.get("recommended") is True and report.get("evaluation_independent") is True
        profiles[model_id] = {
            "status": "available" if recommended else "not_recommended",
            "available": True,
            "recommended": recommended,
            "temperature": temperature,
            "reason": entry.get("reason", "See the validation and evaluation report."),
            "report": report,
        }
    return profiles
