"""Resumable acquisition and inference jobs backed by the Studio database."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import logging
import os
from threading import Event, Lock, Thread
from time import monotonic, perf_counter
from uuid import uuid4

from fastapi import HTTPException
import numpy as np
from PIL import Image
import torch

from .config import PHILIPPINE_MODEL_ID, has_write_capacity
from .inference import _prediction_scores, _probability_batches
from .research_notifications import attempt_delivery
from .runtime import integer_setting
from .sentinel import COLLECTION, RGB_BANDS, SentinelRequest, _earth_engine, _request_pixels
from .studio_geo import geographic_duplicate, selection_at
from .studio_store import REMAP, StudioError, StudioPaused, encode, image_fingerprints, now

logger = logging.getLogger(__name__)
ACTIVE_STATES = ("pending", "working")
DATA_JOBS = ("collection", "suggestions")
MAINTENANCE_JOBS = ("split", "export")


def claim_scheduler(path):
    stream = path.open("a+b")
    try:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        stream.close()
        return None
    return stream


class StudioWorker:
    def __init__(self, store, app_state):
        self.store, self.app_state = store, app_state
        self.stop_event = Event()
        self.wake = Event()
        self.cache_lock = Lock()
        self.cache_stripes = [Lock() for _ in range(16)]
        self.slots = integer_setting("TERRASCOPE_COLLECTION_WORKERS", 4, 1, 4)
        self.pool = ThreadPoolExecutor(max_workers=self.slots, thread_name_prefix="studio-collection")
        self.maintenance = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-maintenance")
        self.thread = Thread(target=self.schedule, name="dataset-studio", daemon=True)
        self.lock_file = None

    def start(self):
        self.lock_file = claim_scheduler(self.store.root / ".scheduler.lock")
        if self.lock_file is None:
            logger.warning("A Dataset Studio scheduler is already operating this directory.")
            return
        with self.store.connect(write=True) as db:
            for table in ("blocks", "items"):
                db.execute(f"""UPDATE {table} SET state=CASE WHEN EXISTS(
                    SELECT 1 FROM jobs WHERE id={table}.job AND status='cancelled') THEN 'cancelled' ELSE 'pending' END
                    WHERE state='working'""")
            db.execute("""UPDATE blocks SET state='done' WHERE state='pending' AND NOT EXISTS(
                SELECT 1 FROM items WHERE items.job=blocks.job AND items.block_number=blocks.number AND items.state='pending')""")
            db.execute("UPDATE jobs SET status='paused',updated=? WHERE kind='import' AND status='running'", (now(),))
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        self.thread.join()
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.maintenance.shutdown(wait=True, cancel_futures=True)
        self.lock_file.close()

    def schedule(self):
        data_futures, maintenance_futures = set(), set()
        next_notification_check = 0
        while not self.stop_event.is_set():
            self.wake.clear()
            try:
                staff = getattr(self.app_state, "staff_store", None)
                if staff is not None and monotonic() >= next_notification_check:
                    attempt_delivery(self.store, staff)
                    next_notification_check = monotonic() + 5
                for pool, kinds, running, limit in ((self.pool, DATA_JOBS, data_futures, self.slots),
                                                     (self.maintenance, MAINTENANCE_JOBS, maintenance_futures, 1)):
                    finished = {future for future in running if future.done()}
                    running.difference_update(finished)
                    for future in finished:
                        future.result()
                    while len(running) < limit and not self.stop_event.is_set():
                        task = self.claim(kinds)
                        if not task:
                            break
                        future = pool.submit(self.run, task)
                        future.add_done_callback(lambda _: self.wake.set())
                        running.add(future)
            except Exception:
                logger.exception("Unable to schedule Dataset Studio jobs")
                self.stop_event.wait(2)
            self.wake.wait(.75)

    def claim(self, kinds):
        with self.store.connect() as db:
            if not db.execute("SELECT 1 FROM jobs WHERE status='running' AND kind IN (?,?) LIMIT 1", kinds).fetchone():
                return None
        with self.store.connect(write=True) as db:
            db.execute("""UPDATE jobs SET status=CASE WHEN EXISTS(SELECT 1 FROM items WHERE job=jobs.id AND state='failed')
                        THEN 'completed_with_errors' ELSE 'completed' END, updated=?
                        WHERE status='running' AND kind IN (?,?)
                        AND NOT EXISTS(SELECT 1 FROM blocks WHERE job=jobs.id AND state IN ('pending','working'))""", (now(), *kinds))
            row = db.execute("""SELECT blocks.*, jobs.kind, jobs.settings
                FROM blocks JOIN jobs ON jobs.id=blocks.job
                WHERE jobs.status='running' AND blocks.state='pending'
                AND jobs.kind IN (?,?)
                AND (SELECT COUNT(*) FROM blocks AS active WHERE active.job=blocks.job AND active.state='working')
                    < CAST(json_extract(jobs.settings,'$.concurrency') AS INTEGER)
                AND (jobs.kind!='suggestions' OR NOT EXISTS(SELECT 1 FROM blocks AS ai JOIN jobs AS owner ON ai.job=owner.id
                    WHERE ai.state='working' AND owner.kind='suggestions'))
                ORDER BY coalesce(json_extract(jobs.settings,'$.priority'),0) DESC,jobs.started,jobs.id,blocks.number LIMIT 1""", kinds).fetchone()
            if row:
                db.execute("UPDATE blocks SET state='working' WHERE job=? AND number=?", (row["job"], row["number"]))
                db.execute("UPDATE items SET state='working',downloaded=0 WHERE job=? AND block_number=? AND state='pending'",
                           (row["job"], row["number"]))
            return row

    def run(self, task):
        job, number = task["job"], task["number"]
        options, block = json.loads(task["settings"]), json.loads(task["spec"])
        fatal = False
        try:
            if task["kind"] == "collection" and not has_write_capacity(self.store.root):
                raise HTTPException(507, "Collection paused because Dataset Studio storage is low. Free disk space before resuming.")
            if task["kind"] == "suggestions":
                self.suggest(job, block, options)
            elif task["kind"] in MAINTENANCE_JOBS:
                self.run_maintenance(job, task["kind"], options)
            else:
                self.collect(job, block, options)
        except StudioPaused:
            with self.store.connect(write=True) as db:
                db.execute("UPDATE items SET state='pending' WHERE job=? AND block_number=? AND state='working'", (job, number))
        except Exception as error:
            fatal, reason = job_error(error)
            logger.warning("Studio job %s block %d: %s", job, number, reason)
            with self.store.connect(write=True) as db:
                storage_pause = isinstance(error, HTTPException) and error.status_code == 507 and task["kind"] == "collection"
                if storage_pause or (self.stop_event.is_set() and task["kind"] in DATA_JOBS):
                    db.execute("UPDATE items SET state='pending',reason=? WHERE job=? AND block_number=? AND state='working'",
                               (reason if storage_pause else None, job, number))
                else:
                    db.execute("UPDATE items SET state='failed',reason=? WHERE job=? AND block_number=? AND state='working'", (reason, job, number))
                if fatal or storage_pause:
                    db.execute("UPDATE jobs SET status='paused',updated=? WHERE id=? AND status='running'", (now(), job))
        finally:
            with self.store.connect(write=True) as db:
                db.execute("""UPDATE blocks SET state=CASE WHEN EXISTS(SELECT 1 FROM items
                    WHERE job=? AND block_number=? AND state IN ('pending','working')) THEN 'pending' ELSE 'done' END
                    WHERE job=? AND number=?""", (job, number, job, number))
                db.execute("UPDATE jobs SET updated=? WHERE id=?", (now(), job))

    def run_maintenance(self, job, kind, options):
        def progress(stage, completed=None, total=None):
            data = {"stage": stage, "processed": completed, "processing_total": total}
            if total:
                data["progress"] = completed / total
            with self.store.connect(write=True) as db:
                current = db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()[0]
                if current == "cancelled":
                    raise StudioError("The operation was cancelled.")
                if current == "paused":
                    raise StudioPaused
                db.execute("INSERT OR REPLACE INTO job_results VALUES (?,?)", (job, encode(data)))
                db.execute("UPDATE jobs SET updated=? WHERE id=?", (now(), job))

        if kind == "split":
            from .studio_split import generate_split
            progress("Reading reviewed patches")
            result = {"result": generate_split(self.store, options["taxonomy"], progress, job=job)}
        else:
            progress("Selecting and validating export records")
            if options.get("offline_review"):
                from .offline_review import export_batch
                path, name, media_type = export_batch(self.store,job,options,progress)
            else:
                from .studio_api import export_artifact
                path, name, media_type = export_artifact(self.store,options["format"],options["taxonomy"],options["filters"],
                                                         options["strict"],progress=progress,owner=options.get("researcher_scope"))
            result = {"artifact": {"stored_filename": path.name, "filename": name, "media_type": media_type}}
        with self.store.connect(write=True) as db:
            status = db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()[0]
            if status in ("cancelled", "paused"):
                if kind == "export":
                    path.unlink(missing_ok=True)
                if status == "paused":
                    raise StudioPaused
                return
            db.execute("INSERT OR REPLACE INTO job_results VALUES (?,?)", (job, encode({**result, "stage": "Finished"})))
            db.execute("UPDATE items SET state='accepted' WHERE job=? AND state='working'", (job,))

    def read_block(self, block, options):
        area = selection_at(block["epsg"], block["left"], block["top"], block["size"])
        cells = [(patch["row"], patch["column"]) for patch in block["patches"]]
        start, end = options["start_date"], options["end_date"]
        digest = sha256(encode(["S2-SR-10m-DN3200-v1", start, end, options["max_cloud"], options["acquisition"], area.crs.to_epsg(),
                               block["left"], block["top"], area.size, cells]).encode()).hexdigest()
        with self.cache_stripes[int(digest[0], 16)]:
            return self.read_cached_pixels(area, block, options, cells, digest)

    def read_cached_pixels(self, area, block, options, cells, digest):
        start, end = options["start_date"], options["end_date"]
        cache = self.store.root / "cache"
        path = cache / (digest + ".npz")
        if path.is_file():
            try:
                with np.load(path, allow_pickle=False) as data:
                    return data["rgb"], data["valid"], json.loads(data["scene"].item())
            except (OSError, ValueError, KeyError):
                logger.warning("Unable to read a cached Studio block")
        center = block["patches"][0]
        request = SentinelRequest(latitude=center["latitude"], longitude=center["longitude"], size=area.size,
                                  start_date=date.fromisoformat(start), end_date=date.fromisoformat(end))
        metrics = getattr(self.app_state, "runtime_metrics", None)
        for attempt in range(3):
            begun = perf_counter()
            try:
                rgb, valid, scene = _request_pixels(_earth_engine(), request, area, cloud_limit=options["max_cloud"],
                    newest_first=options["acquisition"] == "newest", requested_cells=cells)
                if metrics:
                    metrics.record("earth_engine_blocks", perf_counter() - begun, len(cells))
                break
            except Exception as error:
                if metrics:
                    metrics.record("earth_engine_blocks", perf_counter() - begun, 0, failed=True)
                fatal, _ = job_error(error)
                if fatal or attempt == 2 or isinstance(error, HTTPException) and error.status_code in {404, 422}:
                    raise
                if self.stop_event.wait(2 ** (attempt + 1)):
                    raise StudioError("Collection was interrupted.") from error
        cache.mkdir(exist_ok=True)
        temporary = path.with_name(digest + "." + uuid4().hex + ".tmp")
        try:
            with temporary.open("wb") as stream:
                np.savez_compressed(stream, rgb=rgb, valid=valid, scene=encode(scene))
            with self.cache_lock:
                os.replace(temporary, path)
                for previous in sorted(cache.glob("*.npz"), key=lambda item: item.stat().st_mtime, reverse=True)[256:]:
                    previous.unlink(missing_ok=True)
        except OSError:
            logger.warning("Unable to cache a Studio block")
        finally:
            temporary.unlink(missing_ok=True)
        return rgb, valid, scene

    def collect(self, job, block, options):
        requested = [patch["key"] for patch in block["patches"]]
        with self.store.connect() as db:
            active = {row[0] for row in db.execute("""SELECT item FROM items WHERE job=? AND state='working'
                AND item IN (SELECT value FROM json_each(?))""", (job, encode(requested)))}
        if not active:
            return
        rgb, valid, scene = self.read_block(block, options)
        acquisition = datetime.fromtimestamp(scene["system:time_start"] / 1000, timezone.utc).isoformat()
        with self.store.connect(write=True) as db:
            db.executemany("UPDATE items SET downloaded=1 WHERE job=? AND item=? AND state='working'", ((job, patch["key"]) for patch in block["patches"]))
        for patch in block["patches"]:
            if patch["key"] not in active:
                continue
            y, x = patch["row"] * 64, patch["column"] * 64
            tile = np.moveaxis(rgb[:, y:y + 64, x:x + 64], 0, -1)
            invalid = 1 - float(valid[y:y + 64, x:x + 64].mean())
            score, reason = quality_result(tile, invalid, options["min_quality"])
            label = patch["candidate_label"]
            scene_id = scene["system:index"]
            unique = sha256(encode([scene_id, patch["key"]]).encode()).hexdigest()[:22]
            patch_id = f"TS_PH_{unique}"
            if not reason:
                buffer = BytesIO()
                Image.fromarray(tile).save(buffer, format="PNG")
                data = buffer.getvalue()
                fingerprint = image_fingerprints(data)
            with self.store.connect(write=True) as db:
                if db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()[0] == "cancelled":
                    return
                status = db.execute("SELECT state FROM items WHERE job=? AND item=?", (job, patch["key"])).fetchone()[0]
                if status != "working":
                    continue
                if reason:
                    outcome = "rejected"
                else:
                    reason = geographic_duplicate(db, patch, options["max_overlap"], options["duplicate_sensitivity"], fingerprint[2])
                    if not reason:
                        record = {"patch_id": patch_id, "filename": f"{patch_id}.png", "source_filename": scene_id,
                                  "sentinel_item": scene_id, "product_id": scene.get("PRODUCT_ID"), "source_product_id": scene.get("PRODUCT_ID"),
                                  "mgrs_tile": scene.get("MGRS_TILE"), "acquisition_date": acquisition,
                                  "acquisition_utc_ms": scene["system:time_start"], "imagery_provider": "Copernicus Sentinel-2 via Google Earth Engine",
                                  "collection": COLLECTION, "bands": RGB_BANDS, "spatial_resolution": 10, "patch_width": 64, "patch_height": 64,
                                  "latitude": patch["latitude"], "longitude": patch["longitude"], "footprint": patch["footprint"],
                                  "geographic_bounds": patch["bounds"], "utm_crs": f"EPSG:{block['epsg']}", "seed_area": patch["region"],
                                  "candidate_label": label, "reference": patch["reference"], "quality_score": score, "cloud_percentage": scene.get("CLOUDY_PIXEL_PERCENTAGE"),
                                  "invalid_pixel_fraction": invalid, "quality_status": "accepted", "accepted_for_review": True}
                        _, reason = self.store.store_patch(db, job, record, data, fingerprint)
                    outcome = "duplicate" if reason else "accepted"
                db.execute("UPDATE items SET state=?,reason=?,downloaded=1,patch_id=? WHERE job=? AND item=?",
                           (outcome, reason, patch_id if outcome == "accepted" else None, job, patch["key"]))

    @torch.inference_mode()
    def suggest(self, job, block, options):
        classifier = self.app_state.classifiers.get(PHILIPPINE_MODEL_ID)
        if classifier is None:
            raise StudioError("The Philippine eight-class checkpoint is unavailable.")
        with self.store.connect() as db:
            requested = [tile["key"] for tile in block["patches"]]
            active = {row[0] for row in db.execute("""SELECT item FROM items WHERE job=? AND state='working' AND item IN
                (SELECT value FROM json_each(?))""", (job, encode(requested)))}
            keys = [key for key in requested if key in active]
            if not keys:
                return
            found = {row["patch_id"]: row for row in db.execute(
                "SELECT * FROM patches WHERE patch_id IN (SELECT value FROM json_each(?))", (encode(keys),))}
        records = [found[key] for key in keys]
        images = []
        for record in records:
            with Image.open(self.store.patch_path(record)) as image:
                images.append(image.convert("RGB"))
        model = self.app_state.models_by_id[PHILIPPINE_MODEL_ID]
        calibration = model.get("calibration") or {}
        with self.app_state.inference_gate.use(interactive=False):
            begun = perf_counter()
            failed = True
            try:
                original, scaled = _probability_batches(classifier, images, self.app_state.device, calibration.get("temperature"))
                failed = False
            finally:
                self.app_state.runtime_metrics.record("suggestion_inference", perf_counter() - begun, 0 if failed else len(images), failed)
        with self.store.connect(write=True) as db:
            if db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()[0] == "cancelled":
                return
            for index, record in enumerate(records):
                prediction = _prediction_scores(classifier.class_names, original[index], scaled[index] if scaled is not None else None)
                top = prediction["predicted_class"]
                confidence = prediction["original_confidence"]
                broad = [label for label, mapped in REMAP.items() if mapped == top]
                candidate = record["candidate_label"]
                result = {"label": top, "confidence": confidence, "top_three": prediction["probabilities"][:3], "probabilities": prediction["probabilities"],
                          "calibrated_confidence": prediction.get("calibrated_confidence"), "calibrated_probabilities": prediction.get("calibrated_probabilities"),
                          "calibration_status": calibration.get("status"), "model_name": model["name"], "model_id": PHILIPPINE_MODEL_ID,
                          "model_version": self.app_state.studio_model_version, "timestamp": now(), "compatible_labels": broad,
                          "agreement": REMAP[candidate] == top if candidate in REMAP else None,
                          "priority": "High" if confidence >= options["high"] else "Medium" if confidence >= options["medium"] else "Low"}
                db.execute("UPDATE patches SET ai=? WHERE patch_id=?", (encode(result), record["patch_id"]))
                db.execute("UPDATE items SET state='accepted',patch_id=? WHERE job=? AND item=?", (record["patch_id"], job, record["patch_id"]))


def quality_result(tile, invalid, minimum):
    if tile.shape != (64, 64, 3):
        return 0, "Invalid image dimensions."
    if invalid:
        return 0, f"{invalid:.1%} cloud, shadow or missing/defective pixels in the source mask."
    if float((tile == 255).all(axis=2).mean()) >= .985:
        return 0, "Severe RGB saturation."
    confidence = float(np.clip((np.percentile(tile, 99) - np.percentile(tile, 1)) / 120, 0, 1))
    if np.max(np.ptp(tile.astype(np.int16), axis=(0, 1))) < 2:
        return 0, "Nearly uniform RGB source pixels."
    if confidence < minimum:
        return confidence, f"Contrast-based quality score {confidence:.2f} is below the configured minimum."
    return confidence, None


def job_error(error):
    if isinstance(error, HTTPException):
        return error.status_code == 503, str(error.detail)
    message = str(error).lower()
    if any(word in message for word in ("permission", "credential", "unauthorized", "not registered", "certificate_verify_failed")):
        return True, "Earth Engine credentials, project access or certificate trust need attention."
    if any(word in message for word in ("quota", "rate limit", "too many requests", "resource_exhausted")):
        return False, "Earth Engine quota or request limit was reached. Retry this block later."
    if "timed out" in message or "timeout" in message:
        return False, "The imagery request timed out during its bounded retries."
    if isinstance(error, StudioError):
        return False, str(error)
    return False, f"Processing could not finish this block ({type(error).__name__})."
