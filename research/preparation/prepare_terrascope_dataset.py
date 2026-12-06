"""Build the TerraScope review workbooks, provenance checks and training manifest."""
import argparse
import csv
import json
import math
import os
import re
import subprocess
import tempfile
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

from terrascope_ingest import ingest

CLASSES = (
    "AnnualCrop", "Forest", "HerbaceousVegetation", "Highway", "Industrial",
    "Pasture", "PermanentCrop", "Residential", "River", "SeaLake",
)
EXPANSION_CLASSES = {"AnnualCrop", "Highway", "Industrial", "Pasture"}
MINIMUMS = {"train": 10, "validation": 5, "test": 10}
NEARBY_METERS = 1000
STATUSES = ("verified", "not_reviewed", "rejected", "uncertain")
REVIEWED = "reviewed_eurosat_label"


def truth(value):
    return str(value).strip().casefold() in {"1", "true", "yes"}


def text(value):
    return "" if value is None else str(value).strip()


def review_status(value):
    raw = text(value).casefold()
    return {"reject": "rejected", "unreviewed": "not_reviewed", "im not sure": "uncertain"}.get(raw, raw)


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def value_from(row, *fields):
    for field in fields:
        value = row.get(field)
        if text(value):
            return value
    return ""


def coordinate(row):
    latitude = number(value_from(row, "patch_latitude", "latitude"))
    longitude = number(value_from(row, "patch_longitude", "longitude"))
    if latitude is None or longitude is None or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return latitude, longitude


def distance(point_a, point_b):
    lat_a, lon_a = map(math.radians, point_a)
    lat_b, lon_b = map(math.radians, point_b)
    h = math.sin((lat_b - lat_a) / 2)**2
    h += math.cos(lat_a) * math.cos(lat_b) * math.sin((lon_b - lon_a) / 2)**2
    return 12742017.6 * math.asin(min(1, math.sqrt(h)))


def write_csv(path, headers, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def confirmation_index(path):
    if path is None:
        return {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = {"patch_id", REVIEWED, "reviewer", "confirmation_notes"}
        if not fields.issubset(reader.fieldnames or []):
            raise ValueError(f"Original confirmation CSV needs columns {sorted(fields)}.")
        result = {}
        for row in reader:
            patch_id = text(row.get("patch_id"))
            if not patch_id or patch_id in result or not all(text(row.get(key)) for key in fields):
                raise ValueError(f"Missing data or repeated confirmation ID: {patch_id!r}")
            result[patch_id] = row
        return result


def add_issue(issues, issue, severity, record, details):
    issues.append(dict(issue=issue, severity=severity, dataset_source=record["dataset_source"],
                       patch_id=record["patch_id"], details=details))


def compare_review_document(path, originals, issues):
    """Cross-check a numbered user review document and return matched labels.

    Matching a supplied review document records the prior human review as
    documented; it is not an independent audit of the label.
    """
    with zipfile.ZipFile(path) as archive:
        document = ET.fromstring(archive.read("word/document.xml"))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    matched = 0
    seen = set()
    confirmations = {}
    class_pattern = "|".join(re.escape(name) for name in sorted((*CLASSES, "Uncertain"), key=len, reverse=True))
    decision_pattern = re.compile(rf"({class_pattern})\s*(High|Medium|Low)\s+confidence", re.IGNORECASE)
    for table in document.findall("./w:body/w:tbl", ns):
        for line in table.findall("./w:tr", ns)[1:]:
            cells = ["".join(node.text or "" for node in cell.findall(".//w:t", ns)).strip()
                     for cell in line.findall("./w:tc", ns)]
            if len(cells) != 3:
                continue
            position = re.fullmatch(r"#(\d+)", cells[0])
            decision = decision_pattern.match(cells[1])
            if not position or not decision or not 1 <= int(position[1]) <= len(originals):
                raise ValueError("Could not match a numbered review document row to the original CSV.")
            index = int(position[1])
            if index in seen:
                raise ValueError(f"Repeated original review document row #{index}.")
            seen.add(index)
            row = originals[index - 1]
            label, confidence = decision.groups()
            label = next(name for name in (*CLASSES, "Uncertain") if name.casefold() == label.casefold())
            expected_label, status = ("", "uncertain") if label == "Uncertain" else (label, "verified")
            note = f"{cells[2]} (Review confidence in supplied document: {confidence.lower()}.)"
            if expected_label == row[REVIEWED] and status == review_status(row["review_status"]) and note == row["review_notes"]:
                matched += 1
                if status == "verified" and truth(row.get("is_ground_truth")):
                    confirmations[row["patch_id"]] = {
                        "patch_id": row["patch_id"], REVIEWED: expected_label,
                        "reviewer": row.get("reviewer", ""), "confirmation_notes": note,
                        "confirmation_source": path.name,
                    }
            else:
                add_issue(issues, "review_document_difference", "review", {**row, "dataset_source": "Original"},
                          f"Document row #{index} differs from the CSV decision or note.")
    return (f"{matched} of {len(seen)} numbered rows match the original CSV decision and notes; "
            "only matching verified rows count as documented confirmations."), confirmations


def classify_records(data, confirms):
    originals = data["original"]
    expansion = data["mapped_expansion"]
    combined = [{**row, "dataset_source": label} for label, rows in
                (("Original", originals), ("Expansion", expansion)) for row in rows]
    index = {(text(row["dataset_source"]).casefold(), text(row["patch_id"])): row
             for row in data["metadata"]}
    records = []
    known_originals = {str(row["patch_id"]) for row in originals}
    if unknown := confirms.keys() - known_originals:
        raise ValueError(f"Original confirmation file contains {len(unknown)} unknown patch IDs.")
    for row in combined:
        source = row["dataset_source"]
        pid = text(row["patch_id"])
        meta = index.get((source.casefold(), pid), {})
        original = source == "Original"
        label = text(row.get(REVIEWED))
        candidate = "" if original else text(value_from(row, "candidate_eurosat_label") or meta.get("candidate_eurosat_label"))
        status = review_status(row.get("review_status"))
        raw = {**meta, **{key: val for key, val in row.items() if text(val)}}
        raw.update(patch_id=pid, dataset_source=source, candidate_eurosat_label=candidate)
        raw["source_filename"] = meta.get("filename", row.get("filename", ""))
        raw["source_patch_path"] = meta.get("patch_path", "")
        raw["review_source"] = text((confirms.get(pid) or {}).get("confirmation_source")) if original else ""
        raw["recorded_status"] = status
        raw["verified_label"] = label
        raw["point"] = coordinate(raw)
        raw["site"] = text(value_from(raw, "seed_area", "site"))
        raw["scene"] = text(value_from(raw, "canonical_scene", "product_id", "source_product_id", "source_scene_id"))
        raw["row"] = row
        raw["confirmation"] = confirms.get(pid) if original else None
        records.append(raw)
    return records


def audit_records(records, issues):
    id_count = Counter(row["patch_id"] for row in records if row["patch_id"])
    hashes = defaultdict(list)
    pixel_hashes = Counter(text(row.get("pixel_sha256")) for row in records)
    for row in records:
        if value := text(value_from(row, "sha256", "image_sha256")):
            hashes[value].append(row["patch_id"])
    for row in records:
        pid = row["patch_id"]
        label = row["verified_label"]
        original = row["dataset_source"] == "Original"
        status = row["recorded_status"]
        ground_truth = truth(row.get("is_ground_truth"))
        hold = []

        def issue(code, message, severity="blocker", block=False):
            add_issue(issues, code, severity, row, message)
            if block:
                hold.append(code)

        if not pid:
            issue("missing_patch_id", "Patch ID is blank.", block=True)
        elif id_count[pid] > 1:
            issue("duplicate_patch_id", f"Patch ID appears {id_count[pid]} times.", block=True)
        hashed = text(value_from(row, "sha256", "image_sha256"))
        if hashed and len(hashes[hashed]) > 1:
            others = ", ".join(other for other in hashes[hashed] if other != pid)
            issue("duplicate_image_bytes", f"Identical SHA-256 image bytes: {others or pid}.", block=True)
        pixel_hash = text(row.get("pixel_sha256"))
        if pixel_hash and pixel_hashes[pixel_hash] > 1:
            issue("coincident_rgb_pixels", "Another patch has identical decoded RGB pixels.", block=True)
        if not text(row.get("image_path")) or not hashed:
            issue("missing_or_invalid_image", "No verified-readable image bytes are linked.", block=True)
        elif (number(value_from(row, "image_width", "width")), number(value_from(row, "image_height", "height"))) != (64, 64):
            issue("incorrect_patch_size", "Expected exactly 64 × 64 source pixels.", block=True)
        if (not row["point"] or not row["site"] or not row["scene"]
                or not text(value_from(row, "utm_crs", "crs"))):
            issue("missing_geographic_metadata", "A usable coordinate, locality and source scene are required.", block=True)
        if label and label not in CLASSES:
            issue("invalid_reviewed_label", f"Unknown EuroSAT class: {label}.", block=True)
        if not original and row["candidate_eurosat_label"] not in EXPANSION_CLASSES:
            issue("invalid_candidate_label", "Candidate class is outside the four expansion classes.", block=True)
        if status not in STATUSES:
            issue("invalid_review_status", f"Unrecognized review status: {status or '(blank)'}.", block=True)
        if ground_truth and status != "verified":
            issue("unverified_ground_truth", "Ground truth is TRUE while review status is not verified.", block=True)
        if status == "verified" and (not ground_truth or not label or not text(row.get("reviewer"))):
            issue("incomplete_verification", "A verified decision needs a class, named reviewer and TRUE ground truth.", block=True)
        if not original and status == "verified" and not text(row.get("review_notes")):
            issue("missing_review_evidence", "Add a specific note explaining the human review decision.", block=True)
        confirmation_hold = truth(row.get("requires_user_confirmation")) or (
            "human confirmation required" in text(row.get("assistant_status")).casefold()
        )
        if original and status == "verified" and confirmation_hold:
            confirmed = row["confirmation"]
            if not confirmed or text(confirmed[REVIEWED]) != label:
                issue("unresolved_original_confirmation",
                      "A source confirmation flag has no matching user review-document confirmation. Record is preserved and held for training.",
                      block=True)
        if original and text(row.get("quality_flags")):
            issue("original_quality_review_flag", f"Original flag: {text(row['quality_flags'])}.",
                  severity="review")
        quality = text(value_from(row, "quality_status", "quality_gate")).casefold()
        if original:
            audit_ok = (truth(row.get("quality_accepted"))
                        and truth(row.get("original_quality_fresh_decode_valid"))
                        and truth(row.get("original_quality_image_integrity_matches_audit"))
                        and text(row.get("original_quality_extreme_information_loss")).casefold() in {"false", "0", "no"}
                        and truth(row.get("original_quality_metadata_internal_consistency_ok")))
            expected = text(value_from(row, "original_quality_current_file_sha256", "original_audit_file_sha256"))
            audit_ok = audit_ok and bool(expected and expected == hashed)
            if not audit_ok:
                issue("no_passing_original_quality_audit",
                      "A passing original quality audit and matching image hash are required.", block=True)
        elif quality != "accepted_candidate":
            issue("expansion_reference_review_required",
                  f"Archive quality status: {quality or '(blank)'}. Reference screening is unresolved.",
                  severity="review", block=True)
        if status != "verified" or not ground_truth:
            hold.append("human_review_pending")
        row["training_hold"] = list(dict.fromkeys(hold))
        row["eligible_verified"] = not hold
    return records


def assign_geographic_groups(records, issues):
    parent = list(range(len(records)))

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def join(left, right):
        a, b = root(left), root(right)
        if a != b:
            parent[max(a, b)] = min(a, b)

    keys = {}
    nearby = defaultdict(list)
    positions = [(index, row["point"]) for index, row in enumerate(records) if row["point"]]
    for index, row in enumerate(records):
        site = re.sub(r"[^a-z0-9]+", "", row["site"].casefold())
        group = text(value_from(row, "original_audit_geographic_group", "geographic_group"))
        tile = text(value_from(row, "tile_id", "original_audit_tile_id"))
        keys_for_row = [("site", site), ("scene", row["scene"]), ("tile", tile), ("source-group", group)]
        for key in keys_for_row:
            if key[1]:
                join(index, keys.setdefault(key, index))
    for index, point in positions:
        lat, lon = point
        # At Philippine latitudes one hundredth of a degree is about 1 km.
        # A 5 × 5 bucket search includes every pair up to 1,000 m apart.
        y, x = math.floor(lat*100), math.floor(lon*100)
        for yy in range(y-2, y+3):
            for xx in range(x-2, x+3):
                for other, old_point in nearby[(yy, xx)]:
                    if distance(point, old_point) <= NEARBY_METERS:
                        join(index, other)
        nearby[(y, x)].append((index, point))
    groups = defaultdict(list)
    for index, row in enumerate(records):
        groups[root(index)].append(row)
    sorted_groups = sorted(groups.values(), key=lambda rows: min(row["patch_id"] for row in rows))
    for number, rows in enumerate(sorted_groups, 1):
        group = f"PH-G{number:03d}"
        splits = {text(row.get("geographic_split")) for row in rows if text(row.get("geographic_split"))}
        for row in rows:
            row["training_geo_group"] = group
        if len(splits) > 1:
            add_issue(issues, "historical_split_leakage_risk", "review", rows[0],
                      f"{group} joins {len(rows)} records by locality, scene, tile or proximity and spans historical splits {', '.join(sorted(splits))}.")
    return sorted_groups


def safe_split(records, groups):
    """Find a feasible three-way group assignment, or return a documented hold."""
    eligible = [row for row in records if row["eligible_verified"]]
    eligible_groups = [[row for row in group if row["eligible_verified"]] for group in groups]
    eligible_groups = [group for group in eligible_groups if group]
    totals = Counter(row["verified_label"] for row in eligible)
    group_counts = Counter(label for group in eligible_groups for label in {row["verified_label"] for row in group})
    needed = sum(MINIMUMS.values())
    shortages = [label for label in CLASSES if totals[label] < needed or group_counts[label] < 3]
    if shortages:
        return {}, f"Split withheld: insufficient eligible patches or independent groups for {', '.join(shortages)}."
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp

    n = len(eligible_groups)
    split_names = list(MINIMUMS)
    matrix, lower, upper = [], [], []
    for group in range(n):
        constraint = np.zeros(n*3)
        constraint[group*3:group*3+3] = 1
        matrix.append(constraint)
        lower.append(1)
        upper.append(1)
    recipe = [Counter(row["verified_label"] for row in group) for group in eligible_groups]
    for label in CLASSES:
        for split, name in enumerate(split_names):
            constraint = np.zeros(n*3)
            constraint[split::3] = [counts[label] for counts in recipe]
            matrix.append(constraint)
            lower.append(MINIMUMS[name])
            upper.append(np.inf)
    # Subject to the fixed minimums, reserve the remaining rows for training.
    objective = np.array([cost for group in eligible_groups for cost in (0, len(group), len(group))])
    result = milp(c=objective, integrality=np.ones(n*3), bounds=Bounds(0, 1),
                  constraints=LinearConstraint(matrix, lower, upper), options={"time_limit": 25})
    if result.x is None:
        return {}, f"Split withheld: no feasible group assignment was found. {result.message}"
    chosen = np.rint(result.x).reshape(n, 3).astype(int)
    split_map = {}
    for flags, group in zip(chosen, eligible_groups):
        if flags.sum() != 1:
            return {}, "Split withheld: solver did not produce a complete assignment."
        name = split_names[int(np.argmax(flags))]
        for row in group:
            split_map[row["patch_id"]] = name
    check = Counter((row["verified_label"], split_map[row["patch_id"]]) for row in eligible)
    if any(check[label, name] < threshold for label in CLASSES for name, threshold in MINIMUMS.items()):
        return {}, "Split withheld: final assignment failed the class minimums."
    return split_map, "Split meets all class minimums and keeps geographic groups intact."


def class_distribution(records, split_map):
    result = []
    for index, label in enumerate(CLASSES):
        original = [row for row in records if row["dataset_source"] == "Original"
                    and row["verified_label"] == label and row["recorded_status"] == "verified"]
        expansion = [row for row in records if row["candidate_eurosat_label"] == label]
        eligible = [row for row in records if row["eligible_verified"] and row["verified_label"] == label]
        groups = {row["training_geo_group"] for row in eligible}
        splits = Counter(split_map.get(row["patch_id"]) for row in eligible)
        result.append({
            "class_index": index, "eurosat_class": label,
            "original_marked_verified": len(original),
            "expansion_candidates": len(expansion),
            "expansion_reference_screened": sum(text(row.get("quality_status")) == "accepted_candidate"
                                                  for row in expansion),
            "expansion_needs_reference": sum(text(row.get("quality_status")) != "accepted_candidate"
                                              for row in expansion),
            "verified_quality_eligible": len(eligible), "eligible_geo_groups": len(groups),
            "eligible_patch_shortfall": max(0, sum(MINIMUMS.values()) - len(eligible)),
            "geo_group_shortfall": max(0, 3 - len(groups)),
            **{f"{name}_assigned": splits[name] for name in MINIMUMS},
            **{f"{name}_remaining": max(0, threshold - splits[name]) for name, threshold in MINIMUMS.items()},
            "split_feasible": bool(split_map),
        })
    return result


def manifest_rows(records, splits):
    rows = []
    for record in records:
        if not record["eligible_verified"]:
            continue
        lat, lon = record["point"]
        confirmation = record.get("confirmation") or {}
        split = splits.get(record["patch_id"], "")
        label = record["verified_label"]
        rows.append({
            "patch_id": record["patch_id"], "filename": Path(record["image_path"]).name,
            "patch_path": record["image_path"], "dataset_source": record["dataset_source"],
            "reviewed_eurosat_label": label, "human_verified_label": label,
            "class_index": CLASSES.index(label), "review_status": "verified",
            "reviewer": value_from(confirmation, "reviewer") or record.get("reviewer", ""),
            "review_notes": value_from(confirmation, "confirmation_notes") or record.get("review_notes", ""),
            "verification_source": value_from(confirmation, "confirmation_source") or record.get("review_source", ""),
            "is_ground_truth": True, "quality_status": "accepted", "accepted_for_review": True,
            "seed_area": record["site"], "patch_latitude": lat, "patch_longitude": lon,
            "utm_crs": value_from(record, "utm_crs", "crs"), "product_id": record["scene"],
            "source_scene_id": value_from(record, "source_scene_id", "canonical_scene"),
            "acquisition_utc_ms": record.get("acquisition_utc_ms", ""),
            "geographic_group": record["training_geo_group"], "geographic_split": split,
            "original_split": record.get("original_split", ""),
            "split_status": "assigned" if split else "held_for_class_coverage",
            "sha256": record["sha256"],
        })
    return sorted(rows, key=lambda row: (row["class_index"], row["patch_id"]))


MANIFEST_HEADERS = [
    "patch_id", "filename", "patch_path", "dataset_source", "reviewed_eurosat_label",
    "human_verified_label", "class_index", "review_status", "reviewer", "review_notes",
    "is_ground_truth", "quality_status", "accepted_for_review", "seed_area",
    "patch_latitude", "patch_longitude", "utm_crs", "product_id", "source_scene_id",
    "acquisition_utc_ms", "geographic_group", "geographic_split", "original_split", "split_status", "sha256",
    "verification_source",
]
ISSUE_HEADERS = ["issue", "severity", "dataset_source", "patch_id", "details"]


def ordered_columns(rows, first):
    return list(dict.fromkeys([*first, *(key for row in rows for key in row)]))


def spreadsheet_value(key, value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float, bool)):
        return value
    lower = key.casefold()
    if lower in ("is_ground_truth", "requires_user_confirmation") and text(value).casefold() in ("true", "false"):
        return truth(value)
    if any(lower.endswith(name) for name in (
        "_latitude", "_longitude", "_fraction", "_purity", "_easting_m", "_northing_m",
        "_utc_ms", "_width", "_height",
    )) or lower in {
        "latitude", "longitude", "patch_row", "patch_col", "width", "height", "source_row",
        "quality_score",
    }:
        n = number(value)
        if n is not None:
            return int(n) if n.is_integer() else n
    return str(value)


def sheet(name, headers, rows, *, review=False, links=False):
    return {"name": name, "headers": headers, "review": review, "links": links,
            "rows": [[spreadsheet_value(key, row.get(key)) for key in headers] for row in rows]}


def review_book_payload(data, records, issues, distribution, split_message, args, document_summaries):
    cols = data["master_columns"] + ["dataset_source", "candidate_eurosat_label"]
    master = [
        {**row["row"], "dataset_source": row["dataset_source"],
         "candidate_eurosat_label": row["candidate_eurosat_label"]}
        for row in records
    ]
    expansion = [row for row in master if row["dataset_source"] == "Expansion"]
    verification = []
    for source in ("Original", "Expansion"):
        selected = [record for record in records if record["dataset_source"] == source]
        counts = Counter(row["recorded_status"] for row in selected)
        verification.append({
            "dataset_source": source, "records": len(selected),
            "records_marked_verified": counts["verified"], "not_reviewed": counts["not_reviewed"],
            "rejected": counts["rejected"], "uncertain": counts["uncertain"],
            "other_status": sum(count for status, count in counts.items() if status not in STATUSES),
            "marked_verified_held": sum(row["recorded_status"] == "verified" and not row["eligible_verified"]
                                        for row in selected),
            "verified_quality_eligible": sum(row["eligible_verified"] for row in selected),
        })
    locations = Counter()
    for row in records:
        label = row["candidate_eurosat_label"] or row["verified_label"] or "Unassigned"
        locations[(row["dataset_source"], row["site"] or "Missing", label)] += 1
    location_rows = [
        {"dataset_source": source, "site": site, "record_class": label, "patches": count}
        for (source, site, label), count in sorted(locations.items())
    ]
    meta = [{**{key: value for key, value in row.items()
                if key not in ("point", "row", "confirmation", "training_hold")},
             "dataset_source": row["dataset_source"], "training_hold": ", ".join(row["training_hold"]),
             "stage": "reviewed record" if row["dataset_source"] == "Original" else "candidate"}
            for row in records]
    meta_cols = ordered_columns(meta, [
        "patch_id", "dataset_source", "filename", "image_path", "site", "sha256", "image_width",
        "image_height", "quality_status", "quality_accepted", "eligible_verified", "training_hold",
        "candidate_eurosat_label", "canonical_latitude", "canonical_longitude", "canonical_scene",
        "training_geo_group",
    ])
    images = [
        {"patch_id": row["patch_id"], "dataset_source": row["dataset_source"],
         "suggested_class": row["candidate_eurosat_label"], "site": row["site"],
         "quality_status": row.get("quality_status", ""), "image_path": row.get("image_path", ""),
         "open_image": "Open PNG" if row.get("image_path") else None}
        for row in records
    ]
    image_columns = list(images[0]) if images else ["patch_id", "image_path", "open_image"]
    notes = [
        ("Original template", args.master.name, "Original CSV headers and order are retained in both review tables."),
        ("Original image and quality evidence", args.original_zip.name, "Patch IDs match archived image filenames. The workbook retains the original review decisions."),
        ("Expansion source", args.expansion_zip.name, "Suggested classes are separate from the human review columns."),
        ("Review workflow", "Expansion Review", "Review the image by patch ID, then enter the exact reviewed class, review status, reviewer, notes and ground-truth decision."),
        ("Training provenance", "Original review documents", "Original labels and review fields are preserved. Matching user-supplied review documents provide evidence of the prior human review; this workflow does not claim an independent label audit."),
        ("Expansion reference status", "Metadata", "Highway and Industrial geographic-only fallbacks need independent reference evidence. Quality and reference flags are retained."),
        ("Geographic groups", f"{NEARBY_METERS} m proximity", "Shared locality, scene, original group, tile, or nearby coordinates are kept together."),
        ("Training split", "Class Summary", split_message),
        ("Rerun", "prepare_terrascope_dataset.py", "Import a completed Expansion Review workbook with --reviewed-expansion. Supply each original review document with a repeated --review-docx option, or use --original-confirmations."),
    ]
    for source_name, summary in reversed(document_summaries):
        notes.insert(2, ("Review document cross-check", source_name, summary))
    note_rows = [{"topic": a, "source_or_sheet": b, "details": c} for a, b, c in notes]
    readme = sheet("ReadMe", ["topic", "source_or_sheet", "details"], note_rows)
    expansion_sheet = sheet("Expansion Review", cols, expansion, review=True)
    mapping = sheet("Column Mapping", ["master_column", "expansion_field", "handling"], data["mapping"])
    expanded_meta = [row for row in meta if row["dataset_source"] == "Expansion"]
    expansion_files = [row for row in images if row["dataset_source"] == "Expansion"]
    return {
        "classes": list(CLASSES),
        "sheets": [
            sheet("Master Dataset", cols, master),
            expansion_sheet,
            sheet("Class Summary", list(distribution[0]), distribution),
            sheet("Verification Summary", list(verification[0]), verification),
            sheet("Location Summary", ["dataset_source", "site", "record_class", "patches"], location_rows),
            sheet("Image Index", image_columns, images, links=True),
            sheet("Metadata", meta_cols, meta),
            sheet("Data Validation", ISSUE_HEADERS, issues),
            mapping, readme,
        ],
        "expansion_sheets": [
            expansion_sheet,
            sheet("Image Index", image_columns, expansion_files, links=True),
            sheet("Metadata", meta_cols, expanded_meta),
            mapping, readme,
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", type=Path, required=True, help="Original 353-row review CSV")
    parser.add_argument("--original-zip", type=Path, required=True, help="Original review dataset ZIP with images and audit metadata")
    parser.add_argument("--expansion-zip", type=Path, required=True, help="FAST four-class export ZIP")
    parser.add_argument("--reviewed-expansion", type=Path, help="Reviewed Expansion Review workbook or CSV")
    parser.add_argument("--original-confirmations", type=Path, help="Explicit confirmations indexed by patch_id")
    parser.add_argument("--review-docx", type=Path, action="append", default=[],
                        help="Numbered original user review document; repeat for each document")
    parser.add_argument("--output", type=Path, default=Path.cwd() / "TerraScope_PH_Results")
    parser.add_argument("--node", default=os.environ.get("TERRASCOPE_NODE", "node"))
    parser.add_argument("--preview", type=Path, help="Optional workbook render folder")
    parser.add_argument("--bundle", type=Path, help="Optional portable ZIP of outputs and matched PNGs")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    ingested = ingest(args.master, args.original_zip, args.expansion_zip, output, args.reviewed_expansion)
    issues = ingested["issues"]
    document_summaries = []
    document_confirmations = {}
    for review_document in args.review_docx:
        summary, confirmed = compare_review_document(review_document, ingested["original"], issues)
        document_summaries.append((review_document.name, summary))
        print(f"{review_document.name}: {summary}", flush=True)
        for patch_id, confirmation in confirmed.items():
            previous = document_confirmations.get(patch_id)
            if previous and previous[REVIEWED] != confirmation[REVIEWED]:
                raise ValueError(f"Conflicting review documents for patch {patch_id}.")
            document_confirmations[patch_id] = confirmation
    confirmations = confirmation_index(args.original_confirmations)
    for patch_id, confirmation in document_confirmations.items():
        previous = confirmations.get(patch_id)
        if previous and text(previous.get(REVIEWED)) != text(confirmation.get(REVIEWED)):
            raise ValueError(f"Review document and confirmation CSV disagree for patch {patch_id}.")
        confirmations.setdefault(patch_id, confirmation)
    records = audit_records(classify_records(ingested, confirmations), issues)
    groups = assign_geographic_groups(records, issues)
    split_map, split_message = safe_split(records, groups)
    distribution = class_distribution(records, split_map)
    training = manifest_rows(records, split_map)
    if not split_map:
        issues.append(dict(issue="split_withheld", severity="blocker", dataset_source="Combined", patch_id="",
                           details=split_message))

    # Ingestion verifies the source and training audit evaluates the same
    # warning against admission. Keep one entry per underlying issue.
    normalized = [{**issue, "dataset_source": issue["dataset_source"].capitalize()} for issue in issues]
    superseded = {
        "verification_confirmation_conflict": "unresolved_original_confirmation",
        "requires_independent_class_reference": "expansion_reference_review_required",
    }
    issue_keys = {(row["dataset_source"], row["patch_id"], row["issue"]) for row in normalized}
    normalized = [
        row for row in normalized
        if (row["dataset_source"], row["patch_id"], superseded.get(row["issue"])) not in issue_keys
    ]
    issues = list({tuple(row.get(column, "") for column in ISSUE_HEADERS): row for row in normalized}.values())
    issues.sort(key=lambda row: (row["dataset_source"], row["patch_id"], row["issue"]))
    output_names = ["TerraScope_PH_Verified_Training_Manifest.csv",
                    "TerraScope_PH_Dataset_Validation_Report.csv", "TerraScope_PH_Class_Distribution.csv"]
    write_csv(output / output_names[0], MANIFEST_HEADERS, training)
    write_csv(output / output_names[1], ISSUE_HEADERS, issues)
    write_csv(output / output_names[2], list(distribution[0]), distribution)
    payload = review_book_payload(ingested, records, issues, distribution, split_message, args, document_summaries)
    script_dir = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="terrascope_review_") as temp:
        json_path = Path(temp) / "workbook_data.json"
        json_path.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        command = [args.node, str(script_dir / "terrascope_workbooks.mjs"), str(json_path), str(output)]
        if args.preview:
            command.append(str(args.preview.resolve()))
        subprocess.run(command, check=True)
    output_names.extend(["TerraScope_PH_Combined_Master.xlsx", "TerraScope_PH_Expansion_Review.xlsx"])
    if args.bundle:
        args.bundle.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(args.bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name in output_names:
                archive.write(output / name, name)
            for relative in sorted({row["image_path"] for row in records if row.get("image_path")}):
                archive.write(output / relative, relative)
            for name in ("prepare_terrascope_dataset.py", "terrascope_ingest.py", "terrascope_workbooks.mjs", "README.md"):
                if (script_dir / name).exists():
                    archive.write(script_dir / name, f"workflow/{name}")
    print(json.dumps({"original": len(ingested["original"]), "expansion": len(ingested["expansion"]),
                      "matched_images": sum(bool(row.get("image_path")) for row in records),
                      "eligible_training_rows": len(training), "issues": len(issues),
                      "geo_groups": len(groups), "split": split_message}, ensure_ascii=False))


if __name__ == "__main__":
    main()
