"""Validate Studio imports and produce audited, taxonomy-specific exports."""

import csv
import io
import json
import math
from pathlib import PurePosixPath
from stat import S_ISLNK
from uuid import uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from PIL import Image, UnidentifiedImageError
from pyproj import Transformer

from .studio_geo import selection_at
from .studio_split import MINIMUMS, SPLITS, split_details, taxonomy_for
from .studio_store import ORIGINAL_CLASSES, REMAP, StudioError, encode, image_fingerprints, image_metadata, now, safe_id

ATTRIBUTION = "Contains modified Copernicus Sentinel data. New imagery is Sentinel-2 L2A SR Harmonized (B4, B3, B2) via Google Earth Engine. Sources and acquisition dates are in metadata.csv. Imported images retain their recorded attribution. Esri/OSM are navigation basemaps only.\nhttps://cds.climate.copernicus.eu/licences/ec-sentinel\n"
EXPORT_FIELDS = ("filename", "patch_id", "seed_area", "patch_latitude", "patch_longitude", "utm_crs", "geographic_split", "original_split", "product_id",
                 "mgrs_tile", "acquisition_utc_ms", "worldcover_label", "worldcover_purity", "eurosat_review_hint", "quality_flags", "reviewer", "review_notes",
                 "is_ground_truth", "patch_path", "reviewed_eurosat_label", "review_status", "assistant_suggested_eurosat_label", "assistant_visual_confidence",
                 "assistant_review_note", "assistant_scene_family", "assistant_status", "requires_user_confirmation", "dataset_source", "candidate_eurosat_label",
                 "candidate_label", "human_verified_label", "remapped_landcover_label", "training_label", "class_index", "relative_image_path", "source_filename",
                 "collection_id", "collection_date", "acquisition_date", "imagery_provider", "source_product_id", "geographic_group", "geographic_component",
                 "site", "latitude", "longitude", "geographic_bounds", "footprint", "coordinate_reference_system", "spatial_resolution", "patch_width", "patch_height",
                 "cloud_percentage", "quality_status", "accepted_for_review", "ai_predicted_label", "ai_confidence", "ai_calibrated_confidence", "ai_top_three",
                 "ai_probabilities", "ai_calibration_status", "ai_agreement", "ai_inference_timestamp", "human_confidence", "review_timestamp", "model_version", "file_sha256", "pixel_sha256")


def value(row, *keys):
    return next((row[key] for key in keys if row.get(key) not in (None, "")), None)


def numeric(data):
    try:
        number = float(data)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def manifest_rows(content, name):
    if name.lower().endswith(".xlsx"):
        try:
            from openpyxl import load_workbook
        except ImportError as error:
            raise StudioError("Install requirements-studio.txt to import Excel files.") from error
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in workbook:
                iterator = sheet.values
                headers = [str(column or "").strip().lstrip("\ufeff") for column in next(iterator, ())]
                if "patch_id" in headers:
                    yield from (dict(zip(headers, row)) for row in iterator if any(cell is not None for cell in row))
                    return
            raise StudioError("The Excel workbook needs a worksheet with a patch_id column.")
        finally:
            workbook.close()
    elif name.lower().endswith(".csv"):
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
        if not reader.fieldnames or "patch_id" not in reader.fieldnames:
            raise StudioError("The CSV manifest needs a patch_id column.")
        yield from reader
    else:
        raise StudioError("Choose a CSV or .xlsx manifest.")


def validated_import(row, archive, filenames, identifiers):
    identifier = safe_id(row.get("patch_id"))
    expected = value(row, "relative_image_path", "patch_path", "filename")
    if not expected:
        raise StudioError("The manifest needs the original filename or image path.")
    path = str(expected).replace("\\", "/").lstrip("./")
    name = PurePosixPath(path).name
    if PurePosixPath(name).stem != identifier:
        raise StudioError("The image filename stem does not match the manifest patch ID.")
    if path in filenames and filenames[path] is not None:
        member = filenames[path]
    elif len(identifiers.get(name, [])) == 1:
        member = identifiers[name][0]
    else:
        raise StudioError("The matching image is missing or ambiguous in the ZIP.")
    if member.file_size > 2 * 1024 * 1024:
        raise StudioError("The patch image exceeds the import size limit.")
    image = archive.read(member)
    try:
        fingerprints = image_fingerprints(image)
    except OSError as error:
        raise StudioError("The matched image could not be decoded.") from error
    declared = value(row, "pixel_sha256")
    if declared and str(declared).lower() != fingerprints[1]:
        raise StudioError("Decoded RGB pixels do not match the manifest hash.")
    candidate = value(row, "candidate_eurosat_label", "candidate_label")
    label = value(row, "human_verified_label", "reviewed_eurosat_label", "original_eurosat_label")
    status = str(value(row, "studio_review_status", "review_status", "verification_status") or "").strip().lower().replace("_", " ")
    raw_truth = value(row, "is_ground_truth")
    verified_flag = raw_truth is None or str(raw_truth).strip().lower() in {"true", "yes", "1", "1.0"}
    accepted = status in {"verified", "human verified", "accepted"} and verified_flag and label in ORIGINAL_CLASSES
    normalized = "Accepted" if accepted else {
        "uncertain": "Uncertain", "rejected": "Rejected", "reject": "Rejected", "needs further review": "Needs Further Review",
    }.get(status, "Pending")
    confidence = numeric(value(row, "human_confidence"))
    if confidence is not None and 1 < confidence <= 100:
        confidence /= 100
    review = {"human_verified_label": label if accepted else None, "remapped_landcover_label": REMAP[label] if accepted else None,
              "review_status": normalized, "reviewer": value(row, "reviewer", "reviewed_by"),
              "human_confidence": confidence if confidence is not None and 0 <= confidence <= 1 else None,
              "review_notes": str(value(row, "review_notes") or ""), "review_timestamp": value(row, "review_timestamp")}
    lat = numeric(value(row, "patch_latitude", "latitude"))
    lon = numeric(value(row, "patch_longitude", "longitude"))
    footprint, bounds, footprint_source = None, None, None
    original_footprint = value(row, "footprint", "geographic_footprint")
    if lat is not None and lon is not None and 4 <= lat <= 23 and 115 <= lon <= 128:
        epsg = 32601 + int((lon + 180) // 6)
        x, y = Transformer.from_crs(4326, epsg, always_xy=True).transform(lon, lat)
        assumed = selection_at(epsg, x - 320, y + 320, 64)
        footprint, bounds = assumed.footprint, assumed.bbox
        footprint_source = "nominal 640 m outline reconstructed from reported center"
        if original_footprint:
            try:
                from shapely.geometry import shape
                geo = json.loads(original_footprint) if isinstance(original_footprint, str) else original_footprint
                geometry = shape(geo)
                if geometry.geom_type == "Polygon" and geometry.is_valid and geometry.area > 0:
                    west, south, east, north = geometry.bounds
                    if 0 < east - west < .02 and 0 < north - south < .02 and west <= lon <= east and south <= lat <= north:
                        footprint, bounds = geo, list(geometry.bounds)
                        footprint_source = "source manifest"
            except (ImportError, ValueError, TypeError, AttributeError):
                pass
    else:
        lat = lon = None
    metadata = {str(key): data.isoformat() if hasattr(data, "isoformat") else data for key, data in row.items() if key}
    metadata.update(patch_id=identifier, filename=name, import_member=member.filename, latitude=lat, longitude=lon,
                    candidate_label=candidate if candidate in ORIGINAL_CLASSES else None,
                    footprint=footprint, geographic_bounds=bounds, footprint_source=footprint_source,
                    source_geographic_split=value(row, "source_geographic_split", "geographic_split"), original_footprint=original_footprint,
                    quality_status="accepted", accepted_for_review=True, patch_width=64, patch_height=64)
    return metadata, image, fingerprints, review


def import_archive(store, archive_file, name, manifest=None, *, preview=False):
    try:
        zip_file = ZipFile(archive_file)
    except (BadZipFile, OSError) as error:
        raise StudioError("The uploaded image archive is not a readable ZIP.") from error
    with zip_file as archive:
        entries = archive.infolist()
        if len(entries) > 60_000:
            raise StudioError("The archive has more than 60,000 entries. Import it in portions.")
        for entry in entries:
            member = PurePosixPath(entry.filename.replace("\\", "/"))
            if (member.is_absolute() or ".." in member.parts or any(":" in part for part in member.parts)
                    or S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1):
                raise StudioError("Use a ZIP with relative paths and regular, unencrypted files.")
        if manifest:
            manifest_name, manifest_bytes = manifest
        else:
            choices = [entry for entry in entries if PurePosixPath(entry.filename).name.lower() == "metadata.csv"]
            if not choices:
                choices = [entry for entry in entries if entry.filename.lower().endswith((".csv", ".xlsx"))]
            if len(choices) != 1 or choices[0].file_size > 32 * 1024 * 1024:
                raise StudioError("The archive needs one metadata.csv or an explicitly uploaded manifest.")
            manifest_name, manifest_bytes = choices[0].filename, archive.read(choices[0])
        data = list(manifest_rows(manifest_bytes, manifest_name))
        if not data or len(data) > 50_000:
            raise StudioError("Import between one and 50,000 manifest records at once.")
        filenames, identifiers = {}, {}
        for entry in entries:
            path = entry.filename.replace("\\", "/").lstrip("./")
            file = PurePosixPath(path)
            if file.suffix.lower() in (".png", ".jpg", ".jpeg", ".tiff", ".tif"):
                filenames[path] = entry if path not in filenames else None
                identifiers.setdefault(file.name, []).append(entry)
        def read_batch(offset):
            for index, row in enumerate(data[offset:offset + 64], offset):
                try:
                    yield index, validated_import(row, archive, filenames, identifiers), None
                except (StudioError, ValueError, UnidentifiedImageError, BadZipFile, RuntimeError) as error:
                    yield index, None, str(error)[:180]

        if preview:
            counts = {"ready": 0, "duplicate": 0, "rejected": 0, "warnings": 0}
            rows, seen_ids, seen_pixels = [], {}, {}
            with store.connect() as db:
                known = list(db.execute("SELECT patch_id,pixel_sha256 FROM patches"))
            known_ids = {row["patch_id"] for row in known}
            known_pixels = {row["pixel_sha256"]: row["patch_id"] for row in known}
            for offset in range(0, len(data), 64):
                for index, source, problem in read_batch(offset):
                    identifier = str(value(data[index], "patch_id") or "")
                    status, notes = "rejected", [problem] if problem else []
                    if source:
                        metadata, _, hashes, review = source
                        identifier, pixels = metadata["patch_id"], hashes[1]
                        duplicate = (identifier if identifier in known_ids else None) or known_pixels.get(pixels) or seen_ids.get(identifier) or seen_pixels.get(pixels)
                        status = "duplicate" if duplicate else "ready"
                        if duplicate:
                            notes.append(f"Matches patch {duplicate} by ID or decoded pixels.")
                        else:
                            seen_ids[identifier] = seen_pixels[pixels] = identifier
                            raw_label = value(data[index], "human_verified_label", "reviewed_eurosat_label", "original_eurosat_label")
                            if raw_label and review["review_status"] != "Accepted":
                                notes.append("Label will not be imported as verified. Check the class and review status.")
                            raw_confidence = value(data[index], "human_confidence")
                            if raw_confidence not in (None, ""):
                                confidence = numeric(raw_confidence)
                                if confidence is None or not 0 <= confidence <= 100:
                                    notes.append("Invalid human confidence will be blank.")
                                elif confidence == 1:
                                    notes.append("Human confidence 1 is interpreted as 100%; use 0.01 for 1%.")
                            if notes:
                                counts["warnings"] += 1
                    counts[status] += 1
                    rows.append({"row": index + 2, "patch_id": identifier, "status": status, "detail": " ".join(notes)})
            return {"counts": counts, "rows": rows}

        job = store.create_job(name, "import", {"manifest": PurePosixPath(manifest_name).name, "requested": len(data)})
        for offset in range(0, len(data), 64):
            prepared = list(read_batch(offset))
            with store.connect(write=True) as db:
                for index, source, message in prepared:
                    identifier, geo, outcome = None, None, "rejected"
                    if source:
                        metadata, content, hashes, review = source
                        identifier, geo = metadata["patch_id"], metadata["footprint"]
                        try:
                            inserted, message = store.store_patch(db, job, metadata, content, hashes, review)
                            outcome = "accepted" if inserted else "duplicate"
                        except StudioError as error:
                            message = str(error)[:180]
                    db.execute("INSERT INTO items(job,item,geometry,state,reason,downloaded,patch_id) VALUES(?,?,?,?,?,?,?)",
                               (job, f"row-{index + 2}", encode(geo), outcome, message, int(outcome != "rejected"), identifier))
                db.execute("UPDATE jobs SET updated=? WHERE id=?", (now(), job))
        with store.connect(write=True) as db:
            db.execute("UPDATE jobs SET status='completed',updated=? WHERE id=?", (now(), job))
    return job


def export_rows(store, taxonomy, filters, *, with_split=False, supervised=False, owner=None):
    from .studio_scope import patch_scope

    classes, field = taxonomy_for(taxonomy)
    scope,args = patch_scope(owner, own_only=bool(owner), official=owner is None)
    conditions = [scope]
    if filters.collection:
        conditions.append("job=?")
        args.append(filters.collection)
    if filters.status:
        conditions.append("review_status=?")
        args.append(filters.status)
    if supervised:
        conditions.append("review_status='Accepted' AND human_verified_label IS NOT NULL")
    with store.connect() as db:
        db.execute("BEGIN")
        clause = " WHERE " + " AND ".join(conditions) if conditions else ""
        rows = db.execute("""SELECT p.*,(SELECT c.status FROM research_contributions c WHERE c.patch_id=p.patch_id)
            AS contribution_status FROM single_review_patches p""" + clause + " ORDER BY patch_id", args).fetchall()
        assignments, audit = split_details(db, taxonomy, strict=with_split)
    selected = []
    for row in rows:
        original = row["human_verified_label"]
        data = image_metadata(json.loads(row["metadata"]))
        status = row["review_status"]
        ground_truth = status == "Accepted" and original in ORIGINAL_CLASSES and row[field] in classes
        label = row[field] if ground_truth else None
        assignment = assignments.get(row["patch_id"], {})
        if with_split and not assignment or supervised and not ground_truth:
            continue
        if filters.status and status != filters.status or filters.collection and row["job"] != filters.collection:
            continue
        if filters.label and (label or row["candidate_label"]) != filters.label:
            continue
        if filters.reviewer and str(row["reviewer"] or "").casefold() != filters.reviewer.casefold():
            continue
        if filters.region and filters.region.casefold() not in str(value(data, "seed_area", "site") or "").casefold():
            continue
        if filters.split and assignment.get("geographic_split") != filters.split:
            continue
        if filters.min_confidence is not None and (row["human_confidence"] is None or row["human_confidence"] < filters.min_confidence):
            continue
        collection_date = str(data.get("collection_date") or row["created"])[:10]
        if filters.from_date and collection_date < filters.from_date or filters.to_date and collection_date > filters.to_date:
            continue
        ai = json.loads(row["ai"]) if row["ai"] else {}
        images_dir = "images/" + (label or "excluded/" + status.replace(" ", "_"))
        if with_split and ground_truth:
            images_dir = f"{assignment['geographic_split']}/{images_dir}"
        image = f"{images_dir}/{row['filename']}"
        data.update(filename=row["filename"], patch_id=row["patch_id"], patch_path=image, relative_image_path=image,
                    candidate_label=row["candidate_label"], candidate_eurosat_label=row["candidate_label"],
                    human_verified_label=original, reviewed_eurosat_label=original, reviewer=row["reviewer"],
                    review_timestamp=row["review_timestamp"], review_notes=row["review_notes"], human_confidence=row["human_confidence"],
                    remapped_landcover_label=row["remapped_landcover_label"], training_label=label, class_index=classes.index(label) if label in classes else None,
                    studio_review_status=status, review_status="Verified" if ground_truth else status, is_ground_truth=ground_truth,
                    patch_latitude=row["latitude"], patch_longitude=row["longitude"], latitude=row["latitude"], longitude=row["longitude"],
                    collection_id=row["job"], collection_date=collection_date, ai_predicted_label=ai.get("label"), ai_confidence=ai.get("confidence"),
                    ai_calibrated_confidence=ai.get("calibrated_confidence"), ai_top_three=ai.get("top_three"), ai_probabilities=ai.get("probabilities"),
                    ai_calibration_status=ai.get("calibration_status"), ai_agreement=ai.get("agreement"), ai_inference_timestamp=ai.get("timestamp"), model_version=ai.get("model_version"),
                    file_sha256=row["file_sha256"], pixel_sha256=row["pixel_sha256"], geographic_component=assignment.get("geographic_component"),
                    geographic_split=assignment.get("geographic_split"), coordinate_reference_system=value(data, "coordinate_reference_system", "utm_crs"))
        if owner:
            data["contribution_status"] = row["contribution_status"]
        selected.append((row, data))
    if with_split and supervised:
        if any(sum(data.get("geographic_split") == split and data["training_label"] == label for _, data in selected) < minimum
               for split, minimum in zip(SPLITS, MINIMUMS) for label in classes):
            raise StudioError("The export filters would drop a class below the strict split minimums. Clear filters or export a report instead.")
    return selected, audit


def csv_bytes(rows, fields=None):
    output = io.StringIO(newline="")
    write_csv(output, rows, fields)
    return output.getvalue().encode("utf-8-sig")


def write_csv(output, rows, fields=None):
    fieldnames = dict.fromkeys(fields or EXPORT_FIELDS)
    for row in rows:
        fieldnames.update(dict.fromkeys(row))
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows({key: encode(value) if isinstance(value, (dict, list, tuple)) else value for key, value in row.items()} for row in rows)


def export_zip(store, selected, taxonomy, audit, quality, *, progress=None):
    classes, _ = taxonomy_for(taxonomy)
    rows = [data for _, data in selected]
    if not rows:
        raise StudioError("No images match this export.")
    output = store.root / "exports"
    output.mkdir(exist_ok=True)
    path = output / ("dataset-" + uuid4().hex + ".zip")
    temporary = path.with_suffix(".tmp")
    seen = set()
    try:
        with ZipFile(temporary, "w", ZIP_DEFLATED) as archive:
            for index, (record, data) in enumerate(selected, 1):
                if data["patch_path"].casefold() in seen:
                    raise StudioError("Two manifest items have the same output path.")
                seen.add(data["patch_path"].casefold())
                try:
                    content = store.patch_path(record).read_bytes()
                except OSError as error:
                    raise StudioError(f"Stored image missing for {data['patch_id']}.") from error
                if image_fingerprints(content)[:2] != (data["file_sha256"], data["pixel_sha256"]):
                    raise StudioError(f"Stored image hash mismatch for {data['patch_id']}.")
                # Source PNG and JPEG files are already compressed.
                archive.writestr(data["patch_path"], content, compress_type=ZIP_STORED)
                if progress and (index % 128 == 0 or index == len(rows)):
                    progress("Validating and packaging patch images", index, len(rows))
            with archive.open("metadata.csv", "w", force_zip64=True) as target:
                with io.TextIOWrapper(target, encoding="utf-8-sig", newline="") as csv_target:
                    write_csv(csv_target, rows)
            if audit:
                archive.writestr("geographic_split.csv", csv_bytes([{key: row.get(key) for key in ("patch_id", "training_label", "geographic_split", "geographic_component", "patch_latitude", "patch_longitude")} for row in rows], ("patch_id",)))
                archive.writestr("geographic_split_audit.json", encode(audit))
            archive.writestr("quality_control.csv", csv_bytes(quality, ("collection_id", "patch_id", "state", "reason")))
            archive.writestr("dataset_version.json", encode({"version": path.stem, "created": now(), "taxonomy": taxonomy, "classes": classes,
                                                             "rows": len(rows), "strict_split": audit is not None, "remapping": REMAP}))
            archive.writestr("dataset_statistics.json", encode({"training_counts": {label: sum(row["training_label"] == label for row in rows) for label in classes}}))
            archive.writestr("SOURCE_AND_LICENSE.txt", ATTRIBUTION)
        if progress:
            progress("Verifying the completed ZIP")
        with ZipFile(temporary) as archive:
            if archive.testzip() is not None or len(seen) != len(rows):
                raise StudioError("The export did not pass ZIP integrity verification.")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def excel_report(rows, output=None, progress=None):
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
    except ImportError as error:
        raise StudioError("Install requirements-studio.txt to export Excel reports.") from error
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Master Dataset")
    columns = dict.fromkeys(EXPORT_FIELDS)
    for row in rows:
        columns.update(dict.fromkeys(row))
    sheet.append(list(columns))
    for index, row in enumerate(rows, 1):
        cells = []
        for name in columns:
            value = row.get(name)
            if isinstance(value, (dict, tuple, list)):
                value = encode(value)
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)
        if progress and (index % 256 == 0 or index == len(rows)):
            progress("Writing workbook rows", index, len(rows))
    if output is not None:
        book.save(output)
        return
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def word_report(store, selected, output=None, progress=None):
    try:
        from docx import Document
        from docx.shared import Inches
    except ImportError as error:
        raise StudioError("Install requirements-studio.txt to export Word reports.") from error
    if len(selected) > 600:
        raise StudioError("Filter large Word reports by class or batch to at most 600 images.")
    document = Document()
    document.add_heading("TerraScope Dataset Review", 0)
    for index, (record, row) in enumerate(selected, 1):
        document.add_heading(f"{index}. {row['patch_id']}", level=2)
        thumbnail = io.BytesIO()
        with Image.open(store.patch_path(record)) as image:
            image.convert("RGB").resize((192, 192), Image.Resampling.NEAREST).save(thumbnail, format="PNG")
        thumbnail.seek(0)
        document.add_picture(thumbnail, width=Inches(1.5))
        for label, key in (("Candidate", "candidate_label"), ("AI suggestion", "ai_predicted_label"), ("AI confidence", "ai_confidence"),
                           ("Human review", "human_verified_label"), ("Human confidence", "human_confidence"), ("Reviewer", "reviewer"),
                           ("Notes", "review_notes"), ("Status", "studio_review_status"), ("Latitude", "patch_latitude"), ("Longitude", "patch_longitude")):
            text = row.get(key)
            if key.endswith("confidence") and isinstance(text, (int, float)):
                text = f"{text:.1%}"
            document.add_paragraph(f"{label} · {text if text is not None else '—'}")
        if progress and (index % 32 == 0 or index == len(selected)):
            progress("Writing review report", index, len(selected))
    if output is not None:
        document.save(output)
        return
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
