"""Fit on frozen validation logits and compare on separately held-out examples."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import torch

from backend.calibration import CALIBRATION_DIR, SCHEMA_VERSION, checkpoint_digest
from backend.config import MODEL_SPECS, MODELS


MIN_INVERSE_TEMPERATURE = 0.02
MAX_INVERSE_TEMPERATURE = 50.0
ECE_BINS = 10


def log_probabilities(logits, temperature):
    scaled = (logits - logits.max(axis=1, keepdims=True)) / temperature
    return scaled - np.log(np.exp(scaled).sum(axis=1, keepdims=True))


def fit_temperature(logits, labels):
    # Validation NLL is convex in inverse temperature. Bisect its derivative.
    logits = logits - logits.max(axis=1, keepdims=True)
    targets = logits[np.arange(len(labels)), labels]

    def gradient(inverse):
        probabilities = np.exp(logits * inverse)
        probabilities /= probabilities.sum(axis=1, keepdims=True)
        return np.mean((probabilities * logits).sum(axis=1) - targets)

    lower, upper = MIN_INVERSE_TEMPERATURE, MAX_INVERSE_TEMPERATURE
    if gradient(1.0) == 0.0:
        return 1.0, False
    if gradient(lower) >= 0:
        return 1 / lower, True
    if gradient(upper) <= 0:
        return 1 / upper, True
    for _ in range(48):
        middle = (lower + upper) / 2
        if gradient(middle) < 0:
            lower = middle
        else:
            upper = middle
    return 2 / (lower + upper), False


def metrics(logits, labels, temperature, classes):
    logp = log_probabilities(logits, temperature)
    probabilities = np.exp(logp)
    predicted = logits.argmax(axis=1)
    indices = np.arange(len(labels))
    confidence = probabilities[indices, predicted]
    correct = predicted == labels
    nll = -logp[indices, labels]
    target = np.eye(len(classes))[labels]
    brier = ((probabilities - target) ** 2).sum(axis=1)
    memberships = np.minimum((confidence * ECE_BINS).astype(int), ECE_BINS - 1)
    bins = []
    ece = 0.0
    for index in range(ECE_BINS):
        mask = memberships == index
        count = int(mask.sum())
        mean = float(confidence[mask].mean()) if count else None
        accuracy = float(correct[mask].mean()) if count else None
        if count:
            ece += count / len(labels) * abs(accuracy - mean)
        bins.append({"lower": index / ECE_BINS, "upper": (index + 1) / ECE_BINS,
                     "count": count, "mean_confidence": mean, "accuracy": accuracy})
    per_class = []
    for index, name in enumerate(classes):
        mask = labels == index
        per_class.append({"class_name": name, "support": int(mask.sum()),
                          "mean_confidence": float(confidence[mask].mean()) if mask.any() else None,
                          "accuracy": float(correct[mask].mean()) if mask.any() else None})
    return ({"accuracy": float(correct.mean()), "nll": float(nll.mean()), "ece": ece,
             "brier": float(brier.mean()), "mean_confidence": float(confidence.mean()),
             "confidence_gap": float((confidence - correct).mean()), "bins": bins, "per_class": per_class},
            nll, confidence - correct)


def class_counts(labels, classes):
    return {name: int((labels == index).sum()) for index, name in enumerate(classes)}


def validation_sensitivity(logits, labels, groups):
    if groups is not None and len(np.unique(groups)) >= 2:
        unit = "geographic group"
        folds = groups
    else:
        unit = "stratified image fold; geographic dependence unaccounted for"
        folds = np.empty(len(labels), dtype=int)
        random = np.random.default_rng(21)
        for index in np.unique(labels):
            rows = random.permutation(np.flatnonzero(labels == index))
            folds[rows] = np.arange(len(rows)) % 5
    trials = []
    for fold in np.unique(folds):
        keep = folds != fold
        if keep.any():
            temperature, bounded = fit_temperature(logits[keep], labels[keep])
            trials.append({"validation_fit_count": int(keep.sum()), "held_out_count": int((~keep).sum()),
                           "temperature": temperature, "optimizer_boundary": bounded})
    return {"unit": unit, "trials": trials}


def bootstrap_interval(values, groups):
    random = np.random.default_rng(73)
    units = ([np.flatnonzero(groups == group) for group in np.unique(groups)] if groups is not None
             else np.arange(len(values)).reshape(-1, 1))
    if len(units) < 2:
        return None
    totals = np.array([values[unit].sum() for unit in units])
    counts = np.array([len(unit) for unit in units])
    selected = random.integers(len(units), size=(800, len(units)))
    means = totals[selected].sum(axis=1) / counts[selected].sum(axis=1)
    return np.quantile(means, [0.025, 0.975]).tolist()


def read_split(data, prefix, classes):
    logits = np.asarray(data[f"{prefix}_logits"], dtype=np.float64)
    labels = np.asarray(data[f"{prefix}_labels"])
    if (logits.shape != (len(labels), len(classes)) or labels.ndim != 1 or not len(labels)
            or not np.issubdtype(labels.dtype, np.integer) or not np.isfinite(logits).all()
            or labels.min() < 0 or labels.max() >= len(classes)):
        raise ValueError(f"Invalid {prefix} logits or class indices")
    group_key = f"{prefix}_groups"
    groups = data[group_key].astype(str) if group_key in data else None
    if groups is not None and (groups.shape != labels.shape or (groups == "").any()):
        raise ValueError(f"Invalid {prefix} groups")
    return logits, labels, groups


def chart(path, report):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.ticker import PercentFormatter

    fig, ax = plt.subplots(figsize=(6.7, 4.6), layout="constrained")
    ax.plot([0, 1], [0, 1], linestyle="--", color="#64748b", label="Perfect calibration")
    for key, name, color, marker in [("original", "Original confidence", "#136d79", "o"),
                                     ("calibrated", "Temperature-scaled confidence", "#a45924", "s")]:
        populated = [row for row in report[key]["bins"] if row["count"]]
        ax.scatter([row["mean_confidence"] for row in populated], [row["accuracy"] for row in populated],
                   s=[24 + 180 * row["count"] / report["evaluation_count"] for row in populated],
                   marker=marker, color=color, edgecolors="white", linewidths=0.65, alpha=0.85,
                   label=f"{name} · ECE {report[key]['ece']:.2%}")
    note = "Independent evaluation" if report["evaluation_independent"] else "Historical comparison"
    ax.set(xlim=(0, 1.025), ylim=(0, 1.045), xlabel="Mean predicted confidence", ylabel="Observed accuracy in bin",
           title=f"Reliability diagram · {note} ({report['evaluation_count']:,} patches)")
    ax.xaxis.set_major_formatter(PercentFormatter(1))
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    ax.legend(loc="upper left", frameon=False, fontsize=9)
    ax.grid(alpha=0.18)
    fig.savefig(path, dpi=156)
    plt.close(fig)


def main():
    specs = {spec.id: spec for spec in MODEL_SPECS if not spec.flip_tta}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=tuple(specs))
    parser.add_argument("logits", type=Path)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=CALIBRATION_DIR)
    args = parser.parse_args()
    spec = specs[args.model]
    path = MODELS / spec.checkpoint
    digest = checkpoint_digest(path)
    checkpoint = torch.load(path, map_location="cpu", weights_only=True, mmap=True)
    classes = tuple(checkpoint["class_names"])
    if spec.grouped_checkpoint and checkpoint.get("tta"):
        parser.error("The deployed model pools probabilities from multiple views.")
    audit_bytes = args.audit.read_bytes()
    audit = json.loads(audit_bytes)
    if audit.get("checkpoint_sha256", digest) != digest:
        parser.error("The audit refers to a different checkpoint.")
    with np.load(args.logits, allow_pickle=False) as data:
        if "class_names" in data and tuple(data["class_names"]) != classes:
            parser.error("Logit class order differs from the checkpoint.")
        if "model_id" in data and data["model_id"].item() != args.model:
            parser.error("Logits belong to a different checkpoint ID.")
        val_logits, val_labels, val_groups = read_split(data, "val", classes)
        test_logits, test_labels, test_groups = read_split(data, "test", classes)
        if "val_ids" in data and "test_ids" in data and np.intersect1d(data["val_ids"], data["test_ids"]).size:
            parser.error("Validation and evaluation share patch identifiers.")
    temperature, bounded = fit_temperature(val_logits, val_labels)
    sensitivity = validation_sensitivity(val_logits, val_labels, val_groups)
    original, old_losses, gap = metrics(test_logits, test_labels, 1.0, classes)
    calibrated, new_losses, _ = metrics(test_logits, test_labels, temperature, classes)
    nll_interval = bootstrap_interval(new_losses - old_losses, test_groups)
    gap_interval = bootstrap_interval(gap, test_groups)
    independent = audit.get("evaluation_independent") is True
    recommended = bool(independent and not bounded and nll_interval and nll_interval[1] < 0
                       and calibrated["brier"] <= original["brier"]
                       and all(not trial["optimizer_boundary"] for trial in sensitivity["trials"]))
    reason = ("This profile improved held-out NLL and met the documented stability checks." if recommended
              else audit.get("recommendation_reason") or audit.get("geographic_limitation")
              or "Independent evaluation and stable improvement are needed before recommending this temperature.")
    direction = "No clear overall confidence bias"
    if gap_interval and gap_interval[1] < 0:
        direction = "Underconfident on the evaluated split"
    elif gap_interval and gap_interval[0] > 0:
        direction = "Overconfident on the evaluated split"
    report = {
        "validation_count": len(val_labels), "evaluation_count": len(test_labels),
        "validation_class_counts": class_counts(val_labels, classes), "evaluation_class_counts": class_counts(test_labels, classes),
        "evaluation_independent": independent, "optimizer_boundary": bounded,
        "validation_geographic_groups": len(np.unique(val_groups)) if val_groups is not None else None,
        "evaluation_geographic_groups": len(np.unique(test_groups)) if test_groups is not None else None,
        "original": original, "calibrated": calibrated, "confidence_interpretation": direction,
        "validation_sensitivity": sensitivity, "evaluation_nll_change_95_interval": nll_interval,
        "original_confidence_gap_95_interval": gap_interval, "ece_bins": ECE_BINS,
        "uncertainty_basis": "Geographic-group bootstrap sensitivity" if test_groups is not None else "Image bootstrap; geographic dependence unaccounted for",
        "audit_source": args.audit.name, "audit_sha256": sha256(audit_bytes).hexdigest(),
        "reliability_url": f"/api/calibration/{args.model}/reliability.png",
    }
    result = {"schema_version": SCHEMA_VERSION, "model_id": args.model, "checkpoint_sha256": digest,
              "class_names": classes, "method": "temperature_scaling", "temperature": temperature,
              "recommended": recommended, "reason": reason, "report": report}
    args.output_dir.mkdir(parents=True, exist_ok=True)
    chart(args.output_dir / f"{args.model}-reliability.png", report)
    destination = args.output_dir / f"{args.model}.json"
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(destination)
    print(f"{spec.name}: T={temperature:.6f}, test NLL {original['nll']:.5f} -> {calibrated['nll']:.5f}, recommended={recommended}")


if __name__ == "__main__":
    main()
