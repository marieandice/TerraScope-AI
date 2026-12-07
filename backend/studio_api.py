"""API for isolated dataset collection, review, remapping and export."""

import csv
from collections.abc import AsyncIterator
from datetime import date, datetime, timezone
from functools import lru_cache
import gzip
import io
import json
from hashlib import sha256
from math import sqrt
from time import time
from typing import Annotated, Literal
from uuid import uuid4
from urllib.parse import urlencode
from urllib.request import Request as WebRequest, urlopen
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from anyio import sleep
from pydantic import BaseModel, Field, model_validator

from .config import PHILIPPINE_MODEL_ID, has_write_capacity
from .staff_auth import COOKIE, StaffStudioRoute, staff_store, studio_access
from .studio_collections import ACTIVE, collection_job, collection_totals, history_query, history_row
from .studio_geo import BOUNDED_PATCHES, build_plan
from .studio_queue import (
    ASSIGNMENT, FOLLOWUP, Filters, QueueFilters, ReviewTargets, basic_filters, build_review_queue, review_group_sql,
    current_prediction, invalidate_review_statistics, review_statistics, split_predicate,
)
from .studio_split import generate_split, split_details
from .studio_scope import job_scope, patch_scope, require_job, researcher, visible_patch
from .studio_store import ORIGINAL_CLASSES, REMAP, STATUSES, TAXONOMY, TRAINING_CLASSES, ReviewConflict, StudioError, encode, now, public_patch
from .studio_transfer import excel_report, export_rows, export_zip, import_archive, word_report, write_csv

router = APIRouter(prefix="/api/studio", tags=["Dataset Studio"], dependencies=[Depends(studio_access)], route_class=StaffStudioRoute)
Taxonomy = Literal["original", "remapped"]
ExportKind = Literal["zip", "excluded", "csv", "reviewed", "xlsx", "docx", "split", "quality"]


class Area(BaseModel):
    geometry: dict
    candidate_label: str | None = None
    region: str = Field(default="", max_length=150)
    reference: str = Field(default="", max_length=250)


class Collection(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    areas: list[Area] = Field(min_length=1, max_length=500)
    candidate_label: str | None = None
    rows: int = Field(default=4, ge=1, le=64)
    columns: int = Field(default=4, ge=1, le=64)
    max_patches: int = Field(default=16, ge=1, le=10000)
    spacing_m: int = Field(default=640, ge=640, le=5120)
    corridor_width_m: int = Field(default=320, ge=40, le=4000)
    minimum_coverage: float = Field(default=.85, gt=0, le=1)
    start_date: date
    end_date: date
    max_cloud: float = Field(default=35, ge=0, le=95)
    min_quality: float = Field(default=.08, ge=0, le=1)
    max_overlap: float = Field(default=0, ge=0, le=.5)
    duplicate_sensitivity: int = Field(default=3, ge=0, le=8)
    acquisition: Literal["clearest", "newest"] = "clearest"
    concurrency: int = Field(default=2, ge=1, le=4)
    priority: int = Field(default=0, ge=-5, le=5)
    sampling: Literal["queued","diverse","shortages"] = "queued"

    @model_validator(mode="after")
    def validate_collection(self):
        if self.start_date > self.end_date or self.end_date > datetime.now(timezone.utc).date() or (self.end_date - self.start_date).days > 366:
            raise ValueError("Use an ordered date range of up to one year, ending today or earlier.")
        if any(label is not None and label not in ORIGINAL_CLASSES for label in [self.candidate_label, *(area.candidate_label for area in self.areas)]):
            raise ValueError("Candidate labels must use the original ten EuroSAT classes.")
        if not self.name.strip():
            raise ValueError("Enter a dataset name.")
        return self


class Suggestions(BaseModel):
    collection: str | None = None
    ids: list[str] = Field(default_factory=list, max_length=10000)
    high: float = Field(default=.9, ge=0, le=1)
    medium: float = Field(default=.7, ge=0, le=1)
    rescore: bool = False
    priority: int = Field(default=0, ge=-5, le=5)


class Review(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    action: Literal["accept_ai", "review", "edit"] = "review"
    review_status: str | None = None
    human_verified_label: str | None = None
    human_confidence: float | None = None
    review_notes: str | None = None
    confirmed: bool = False
    pending_only: bool = False
    expected_reviews: dict[str, str | None] | None = Field(default=None, max_length=500)


class ExportJob(BaseModel):
    format: ExportKind
    taxonomy: Taxonomy = "original"
    filters: Filters = Field(default_factory=Filters)
    strict: bool = False
    priority: int = Field(default=0, ge=-5, le=5)


class SplitJob(BaseModel):
    taxonomy: Taxonomy = "original"
    priority: int = Field(default=0, ge=-5, le=5)


def studio(request: Request):
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "Open Dataset Studio from the TerraScope server to use its storage.")
    store = getattr(request.app.state, "studio_store", None)
    if not store:
        raise HTTPException(503, "Dataset Studio storage is unavailable. Check the server log or TERRASCOPE_DATASET_DIR.")
    return store


def invalid(error):
    return HTTPException(422, str(error))


def display_footprint(footprint):
    return {"type": "Polygon", "coordinates": [[[round(lon, 7), round(lat, 7)] for lon, lat in ring] for ring in footprint["coordinates"]]}


def map_response(payload, request):
    response = JSONResponse(payload, headers={"Vary": "Accept-Encoding"})
    encodings = [encoding.strip().split(";") for encoding in request.headers.get("accept-encoding", "").lower().split(",")]
    if len(response.body) >= 4096 and any(parts[0] == "gzip" and "q=0" not in [value.strip() for value in parts[1:]] for parts in encodings):
        return Response(gzip.compress(response.body, compresslevel=4), media_type="application/json",
                        headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
    return response


def job_output(db, row, with_grid=False, *, live=False):
    job = dict(row)
    options = json.loads(job.pop("settings"))
    job["requested"] = options.get("max_patches") or options.get("requested")
    job["settings"] = {key: value for key, value in options.items() if key not in ("areas", "request_key")}
    states = {"pending": 0, "working": 0, "accepted": 0, "rejected": 0, "duplicate": 0, "failed": 0, "cancelled": 0}
    downloaded, total = 0, 0
    for item in db.execute("SELECT state,count(*) AS count,sum(downloaded) AS downloaded FROM items WHERE job=? GROUP BY state", (row["id"],)):
        states[item["state"]] = item["count"]
        total += item["count"]
        downloaded += item["downloaded"] or 0
    done = total - states["pending"] - states["working"]
    if row["kind"] == "collection":
        done -= states["cancelled"]
    elapsed = max(0, ((datetime.now(timezone.utc) if job["status"] == "running" else datetime.fromisoformat(row["updated"])) - datetime.fromisoformat(row["started"])).total_seconds())
    job.update(counts=states, total=total, downloaded=downloaded, progress=done / total if total else 0,
               downloads_per_second=round(downloaded / elapsed, 2) if elapsed and downloaded and row["kind"] == "collection" else None,
               elapsed_seconds=round(elapsed), estimated_seconds=round(elapsed / done * (total - done)) if done and job["status"] == "running" else None)
    if states["working"]:
        if not live:
            active = [json.loads(block["spec"])["patches"][0] for block in db.execute("SELECT spec FROM blocks WHERE job=? AND state='working' ORDER BY number", (row["id"],))]
            job["active_locations"] = list(dict.fromkeys(
                patch.get("region") or f"{patch['latitude']:.4f}, {patch['longitude']:.4f}" for patch in active if "latitude" in patch
            ))
        prepared = db.execute("SELECT count(*) FROM items WHERE job=? AND state='working' AND downloaded=1", (row["id"],)).fetchone()[0]
        if row["kind"] in ("collection", "suggestions"):
            job["stage"] = "Generating AI suggestions" if row["kind"] == "suggestions" else "Checking downloaded imagery" if prepared else "Requesting Sentinel-2 imagery"
    if with_grid:
        job["grid"] = [
            {"type": "Feature", "geometry": display_footprint(json.loads(item["geometry"])),
             "properties": {"item_id": item["item"], "state": "downloaded" if item["state"] == "working" and item["downloaded"] else item["state"],
                            "patch_id": item["patch_id"], "reason": item["reason"]}}
            for item in db.execute("SELECT * FROM items WHERE job=? AND geometry IS NOT NULL AND geometry!='null' ORDER BY item", (row["id"],))
        ]
        if row["kind"] == "collection":
            job["grid_cursor"] = db.execute("SELECT coalesce(max(sequence),0) FROM collection_progress_events WHERE job=?", (row["id"],)).fetchone()[0]
    if not live:
        job["errors"] = [dict(item) for item in db.execute("SELECT reason,count(*) AS count FROM items WHERE job=? AND reason IS NOT NULL GROUP BY reason ORDER BY count DESC LIMIT 15", (row["id"],))]
    if row["kind"] in ("split", "export"):
        result = db.execute("SELECT payload FROM job_results WHERE job=?", (row["id"],)).fetchone()
        if result:
            job.update(json.loads(result[0]))
    return job


@router.get("/overview")
def overview(request: Request, hide_archived_collections: bool = False,
             scope: Literal["dashboard", "options", "labels", "history"] = "dashboard"):
    store = studio(request)
    with store.connect() as db:
        db.execute("BEGIN")
        def collection_options():
            return [tuple(row) for row in db.execute(
                "SELECT id,name FROM jobs WHERE kind IN ('collection','import') ORDER BY started DESC,id DESC")]

        owner = researcher(request)
        if owner:
            from .research_studio import contribution_counts
            condition, args = job_scope(owner)
            options = [tuple(row) for row in db.execute(f"""SELECT id,name FROM jobs
                WHERE kind='collection' AND {condition} ORDER BY started DESC,id DESC LIMIT 100""", args)]
            own = db.execute(f"""SELECT * FROM jobs WHERE {condition}
                AND (? NOT IN ('options','labels') OR (kind='suggestions' AND status='running'))
                ORDER BY started DESC LIMIT 15""", (*args,scope))
            counts = contribution_counts(db,owner)
            return {"taxonomy": TAXONOMY, "collection_options": options, "researcher": True,
                "personal": counts, "target": 500, "by_original": counts["by_class"],
                "jobs": [job_output(db, row) for row in own]}
        if scope == "options":
            active = db.execute("SELECT * FROM jobs WHERE kind='suggestions' AND status='running' ORDER BY started DESC LIMIT 5")
            return {"taxonomy": TAXONOMY, "collection_options": collection_options(), "jobs": [job_output(db, row) for row in active]}
        if scope == "labels":
            target_row = db.execute("SELECT value FROM studio_settings WHERE key='class_target'").fetchone()
            verified = list(db.execute("""SELECT human_verified_label, remapped_landcover_label, count(*)
                FROM single_label_annotations WHERE review_status='Accepted' GROUP BY 1,2"""))
            original = dict.fromkeys(ORIGINAL_CLASSES, 0)
            remapped = dict.fromkeys(TRAINING_CLASSES, 0)
            for label, mapped, count in verified:
                if label in original:
                    original[label] += count
                if mapped in remapped:
                    remapped[mapped] += count
            return {"taxonomy": TAXONOMY, "target": int(target_row[0]) if target_row else 1000,
                    "by_original": original, "by_remapped": remapped}
        jobs = list(db.execute("""SELECT * FROM jobs
            WHERE NOT ? OR NOT EXISTS (SELECT 1 FROM collection_job_archive WHERE job=jobs.id)
            ORDER BY started DESC LIMIT 30""", (hide_archived_collections,)))
        if scope == "history":
            return {"jobs": [job_output(db, row) for row in jobs]}
        failures = list(db.execute("""SELECT count(*) AS count, state, reason FROM items JOIN jobs ON jobs.id=items.job
            WHERE jobs.kind!='suggestions' AND items.state IN('rejected','duplicate','failed') GROUP BY state,reason ORDER BY count DESC"""))
        target_row = db.execute("SELECT value FROM studio_settings WHERE key='class_target'").fetchone()
        target = int(target_row["value"]) if target_row else 1000
        def counts(expression, keys, where=""):
            found = dict(db.execute(f"SELECT {expression},count(*) FROM single_review_patches {where} GROUP BY 1"))
            return {key: found.get(key, 0) for key in keys}

        totals = dict(db.execute("""SELECT count(*) AS stored, coalesce(sum(review_status!='Pending'),0) AS reviewed,
            coalesce(sum(byte_count),0) AS image_bytes,
            count(DISTINCT CASE WHEN latitude IS NOT NULL THEN coalesce(nullif(json_extract(metadata,'$.seed_area'),''),
                json_array(round(latitude,1),round(longitude,1))) END) AS geographic_locations,
            coalesce(sum(CASE WHEN ai IS NOT NULL AND review_status='Accepted' AND remapped_landcover_label IS NOT NULL THEN 1 ELSE 0 END),0) AS compared,
            coalesce(sum(CASE WHEN review_status='Accepted' AND json_extract(ai,'$.label')=remapped_landcover_label THEN 1 ELSE 0 END),0) AS matches
            FROM single_review_patches""").fetchone())
        matches, comparisons = totals.pop("matches"), totals.pop("compared")
        reviewers = dict(db.execute("SELECT reviewer,count(*) FROM single_review_patches WHERE reviewer IS NOT NULL AND reviewer!='' GROUP BY reviewer"))
        accepted = "WHERE review_status='Accepted'"
        return {"taxonomy": TAXONOMY, "totals": {**totals, "collections": db.execute("SELECT count(*) FROM jobs WHERE kind IN ('collection','import')").fetchone()[0],
                 "generated": db.execute("SELECT count(*) FROM items JOIN jobs ON jobs.id=items.job WHERE jobs.kind IN ('collection','import')").fetchone()[0]},
                "review_counts": counts("review_status", STATUSES), "by_original": counts("human_verified_label", ORIGINAL_CLASSES, accepted),
                "by_remapped": counts("remapped_landcover_label", TRAINING_CLASSES, accepted),
                "candidate_counts": counts("candidate_label", ORIGINAL_CLASSES),
                "collection_options": collection_options(),
                "target": target, "reviewer_activity": reviewers, "agreement": {"matches": matches, "compared": comparisons},
                "confidence_buckets": counts("json_extract(ai,'$.priority')", ("High", "Medium", "Low"), "WHERE ai IS NOT NULL"),
                "quality_outcomes": [dict(row) for row in failures], "jobs": [job_output(db, row) for row in jobs]}


@router.put("/target/{count}")
def set_target(count: Annotated[int, Field(ge=1, le=100000)], request: Request):
    with studio(request).connect(write=True) as db:
        db.execute("INSERT OR REPLACE INTO studio_settings VALUES('class_target',?)", (str(count),))
    return {"target": count}


@router.post("/plan")
def plan(options: Collection, request: Request, grid: bool = True):
    try:
        blocks = collection_plan(options,request)
    except StudioError as error:
        raise invalid(error) from error
    return map_response({"patches": sum(len(block["patches"]) for block in blocks), "blocks": len(blocks),
            "effective_spacing_m": ((options.spacing_m + 639) // 640) * 640,
            "grid": [{"type": "Feature", "geometry": display_footprint(patch["footprint"]), "properties": {"item_id": patch["key"], "state": "pending"}}
                     for block in blocks for patch in block["patches"]] if grid else []}, request)


def collection_plan(options,request):
    if researcher(request) and (options.max_patches > 256 or len(options.areas) > 32):
        raise HTTPException(422, "Researcher collections allow up to 256 patches and 32 areas per job.")
    if options.sampling=="queued":
        return build_plan(options)
    with studio(request).connect() as db:
        by_label = dict(db.execute("SELECT human_verified_label,count(*) FROM single_label_annotations WHERE review_status='Accepted' GROUP BY human_verified_label"))
        by_region = dict(db.execute("""SELECT coalesce(json_extract(metadata,'$.seed_area'),json_extract(metadata,'$.site'),''),count(*)
            FROM single_review_patches WHERE review_status='Accepted' GROUP BY 1"""))
    def rank(area):
        label = area.candidate_label or options.candidate_label
        by_class = by_label.get(label,0) if label else float("inf")
        location_count = by_region.get(area.region,0)
        return (location_count,by_class) if options.sampling=="diverse" else (by_class,location_count)
    ordered = options.model_copy(update={"areas":sorted(options.areas,key=rank)})
    return build_plan(ordered,diversify=True)


@router.post("/jobs", status_code=202)
def start_job(options: Collection, request: Request):
    store = studio(request)
    try:
        blocks = collection_plan(options,request)
    except StudioError as error:
        raise invalid(error) from error
    settings = options.model_dump(mode="json")
    signature = {key: value for key, value in settings.items() if key not in ("name", "priority", "concurrency")}
    owner = researcher(request)
    if owner:
        settings.update(research_contribution=True, concurrency=min(options.concurrency,2), priority=0)
    request_signature = [owner,signature] if owner else signature
    settings["request_key"] = sha256(json.dumps(request_signature, sort_keys=True).encode()).hexdigest()
    return enqueue(request, store, options.name.strip(), "collection", settings, blocks)


def enqueue(request, store, name, kind, settings, blocks):
    if kind in ("collection", "export"):
        if not has_write_capacity(store.root):
            raise HTTPException(507, "Dataset Studio storage is low. Free disk space before queuing more work.")
        settings = {**settings, "requested_by": request.state.staff["id"]}
    job = store.create_job(name, kind, settings, blocks, active_limit=12,
                           owner_limit=(2 if kind == "collection" else 1) if researcher(request) else None)
    if not job:
        raise HTTPException(429, "Pause or finish another dataset job before starting a new one.")
    request.state.audit_resource = job
    worker = getattr(request.app.state, "studio_worker", None)
    if worker:
        worker.wake.set()
    return {"id": job}


@router.get("/jobs")
def jobs(request: Request, kind: Literal["collection","suggestions","export","import","split"] | None = None,
         limit: int = Query(200,ge=1,le=200), offset: int = Query(0,ge=0)):
    with studio(request).connect() as db:
        condition,args = job_scope(researcher(request))
        return [job_output(db,row) for row in db.execute(f"""SELECT * FROM jobs WHERE {condition}
            AND (? IS NULL OR kind=?) ORDER BY started DESC,id DESC LIMIT ? OFFSET ?""",(*args,kind,kind,limit,offset))]


@router.get("/collection-progress")
def collection_progress(request: Request, tracked: Annotated[str, Query(max_length=1024)] = "", active_only: bool = False,
                        overview: bool = True, grid_job: Annotated[str, Query(max_length=128)] = "",
                        after: Annotated[int, Query(ge=0)] = 0):
    identifiers = tracked.split(",") if tracked else []
    owner = researcher(request)
    condition, args = job_scope(owner)
    with studio(request).connect() as db:
        db.execute("BEGIN")
        rows = db.execute(f"""SELECT * FROM jobs WHERE kind='collection' AND {condition}
            AND (status IN {ACTIVE} OR id IN (SELECT value FROM json_each(?))
                OR (NOT ? AND id=(SELECT id FROM jobs WHERE kind='collection' AND {condition} ORDER BY started DESC,id DESC LIMIT 1)))
            ORDER BY started DESC,id DESC""", (*args, encode(identifiers), active_only,*args))
        summaries = [collection_job(row, job_output(db, row, live=active_only and not overview)) for row in rows]
        if not active_only:
            return {"jobs": summaries}
        active = [job for job in summaries if job["status"] in ("running", "paused")]
        result = {"jobs": active}
        if grid_job:
            require_job(db,grid_job,owner)
            events = [dict(event) for event in db.execute("""SELECT sequence,job AS job_id,item AS item_id,state,patch_id
                FROM collection_progress_events WHERE job=? AND sequence>? ORDER BY sequence""", (grid_job, after))]
            result["grid_updates"] = {"job_id": grid_job, "cursor": events[-1]["sequence"] if events else after, "events": events}
        if overview:
            summary, revision = collection_totals(db, active, owner)
            last = db.execute(f"""SELECT * FROM jobs
                WHERE kind='collection' AND {condition} AND status NOT IN {ACTIVE}
                AND NOT EXISTS (SELECT 1 FROM collection_job_archive WHERE job=jobs.id)
                ORDER BY updated DESC,id DESC LIMIT 1""",args).fetchone()
            latest_result = None
            if last:
                finished = collection_job(last, job_output(db, last, live=True))
                latest_result = {key: finished[key] for key in ("id", "name", "sites", "area_count", "status", "started",
                                                              "progress", "requested", "total", "downloaded", "counts",
                                                              "elapsed_seconds", "downloads_per_second")}
            result.update(summary=summary, history_revision=revision, latest_result=latest_result)
        response = map_response(result, request)
        response.headers["Cache-Control"] = "no-store"
        return response


class CollectionHistoryFilters(BaseModel):
    search: str = Field(default="", max_length=150)
    group: str = Field(default="", max_length=150)
    batch: str = Field(default="", max_length=150)
    target: str = Field(default="", max_length=40)
    status: Literal["all", "active", "completed", "failed", "cancelled"] = "all"
    sort: Literal["newest", "oldest", "accepted", "duration"] = "newest"
    start: date | None = None
    end: date | None = None
    archived: bool = False


class CollectionHistoryPage(CollectionHistoryFilters):
    page: int = Field(default=1, ge=1)
    page_size: Literal["10", "25", "50", "100"] = "10"


class CollectionArchive(BaseModel):
    action: Literal["archive", "restore"] = "archive"
    ids: list[str] = Field(default_factory=list, max_length=100)
    all_completed: bool = False


@router.get("/collection-history")
def collection_history(request: Request, filters: Annotated[CollectionHistoryPage, Query()]):
    source, query, args = history_query(filters,researcher(request))
    size = int(filters.page_size)
    with studio(request).connect() as db:
        db.execute("BEGIN")
        total = db.execute(f"SELECT count(*) {source}", args).fetchone()[0]
        page = min(filters.page, max(1, (total + size - 1) // size))
        rows = db.execute(query + " LIMIT ? OFFSET ?", (*args, size, (page - 1) * size))
        return {"jobs": [history_row(row) for row in rows], "total": total, "page": page, "page_size": size}


@router.post("/collection-history/archive")
def archive_collections(request: Request, options: CollectionArchive):
    if options.all_completed and (options.ids or options.action != "archive"):
        raise HTTPException(422, "Choose specific jobs or archive all completed jobs.")
    if not options.ids and not options.all_completed:
        raise HTTPException(422, "Select at least one collection job.")
    with studio(request).connect(write=True) as db:
        if options.action == "restore":
            result = db.execute("DELETE FROM collection_job_archive WHERE job IN (SELECT value FROM json_each(?))", (encode(options.ids),))
        elif options.all_completed:
            result = db.execute("""INSERT OR IGNORE INTO collection_job_archive
                SELECT id,? FROM jobs WHERE kind='collection' AND status='completed'""", (now(),))
        else:
            result = db.execute(f"""INSERT OR IGNORE INTO collection_job_archive
                SELECT id,? FROM jobs WHERE kind='collection' AND status NOT IN {ACTIVE}
                AND id IN (SELECT value FROM json_each(?))""", (now(), encode(options.ids)))
        return {"changed": result.rowcount}


@router.get("/collection-history.csv")
def collection_history_csv(request: Request, filters: Annotated[CollectionHistoryFilters, Query()]):
    store = studio(request)
    _, query, args = history_query(filters,researcher(request))

    def cell(value):
        return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value

    def report():
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(("job_id", "batch", "locations", "status", "started_utc", "duration_seconds", "accepted_patches", "archived_utc"))
        yield "\ufeff" + buffer.getvalue()
        with store.connect() as db:
            rows = db.execute(query, args)
            while batch := rows.fetchmany(100):
                buffer.seek(0)
                buffer.truncate()
                for row in batch:
                    job = history_row(row)
                    writer.writerow(map(cell, (job["id"], job["name"], " | ".join(job["sites"]), job["status"],
                                                job["started"], job["elapsed_seconds"], job["accepted"], job["archived_at"])))
                yield buffer.getvalue()

    return StreamingResponse(report(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="collection-history.csv"'})


@router.get("/jobs/{job}")
def job_detail(job: str, request: Request, grid: bool = False):
    user = request.state.staff
    owner = user["id"] if user["role"] == "reviewer" else None
    return map_response(read_job(studio(request), job, grid, owner), request)


def read_job(store, job, grid=False, owner=None):
    with store.connect() as db:
        db.execute("BEGIN")
        row = require_job(db,job,owner)
        result = job_output(db, row, grid)
        return collection_job(row, result) if row["kind"] == "collection" else result


@router.get("/jobs/{job}/events")
async def job_events(job: str, request: Request, once: bool = False):
    store = studio(request)
    user = request.state.staff
    owner = user["id"] if user["role"] == "reviewer" else None
    initial = await run_in_threadpool(read_job, store, job, False, owner)

    async def events() -> AsyncIterator[str]:
        status = initial
        while True:
            yield f"data: {encode(status)}\n\n"
            if once or status["status"] != "running" or await request.is_disconnected():
                return
            await sleep(1.5)
            session = await run_in_threadpool(staff_store(request).session, request.cookies.get(COOKIE))
            if not session or session["user"]["role"] != user["role"]:
                return
            status = await run_in_threadpool(read_job, store, job, False, owner)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/jobs/{job}/artifact")
def job_artifact(job: str, request: Request):
    store = studio(request)
    details = read_job(store, job, owner=researcher(request))
    artifact = details.get("artifact")
    if details["status"] != "completed" or not artifact:
        raise HTTPException(404, "This job has no finished export.")
    path = (store.root / "exports" / artifact["stored_filename"]).resolve()
    if path.parent != store.root / "exports" or not path.is_file():
        raise HTTPException(404, "The saved export file is unavailable.")
    check_strict_zip(store,path,details["settings"])
    return FileResponse(path, filename=artifact["filename"], media_type=artifact["media_type"])


def check_strict_zip(store, path, settings):
    if not settings.get("strict") or settings.get("format")!="zip":
        return
    taxonomy = settings["taxonomy"]
    try:
        with store.connect() as db:
            db.execute("BEGIN")
            assignments, _ = split_details(db,taxonomy,strict=True)
        with ZipFile(path) as zipped, zipped.open("metadata.csv") as member:
            rows = csv.DictReader(io.TextIOWrapper(member,encoding="utf-8-sig",newline=""))
            if any(assignments.get(row["patch_id"],{}).get("geographic_split")!=row["geographic_split"] for row in rows):
                raise StudioError("The saved ZIP uses an outdated geographic assignment.")
    except (StudioError, BadZipFile, KeyError, OSError) as error:
        raise HTTPException(409,"This strict ZIP needs a fresh geographic audit. Generate a current split and export it again.") from error


def maintenance_job(request, name, kind, payload):
    settings = {**payload, "concurrency": 1, "requested": 1}
    signature = {key: value for key, value in payload.items() if key != "priority"}
    owner = researcher(request)
    if owner:
        settings["researcher_scope"] = owner
    settings["request_key"] = sha256(encode([kind, signature, owner]).encode()).hexdigest()
    return enqueue(request, studio(request), name, kind, settings, [{"patches": [{"key": kind}]}])


@router.post("/split-jobs", status_code=202)
def start_split(options: SplitJob, request: Request):
    return maintenance_job(request, "Geographic split", "split", options.model_dump(mode="json"))


@router.post("/export-jobs", status_code=202)
def start_export(options: ExportJob, request: Request):
    if researcher(request) and (options.strict or options.filters.split or options.format == "split"):
        raise HTTPException(403, "Official geographic splits and training exports require administrator access.")
    return maintenance_job(request, "Dataset export", "export", options.model_dump(mode="json"))


@router.get("/coverage")
def coverage(request: Request, filters: Annotated[Filters, Depends()], candidate: str = "", ai_class: str = "", search: str = "", disagreement: bool = False,
             west: float = 115, south: float = 4, east: float = 128, north: float = 23, zoom: Annotated[int, Query(ge=0, le=24)] = 5):
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise HTTPException(422, "The coverage map bounds are invalid.")
    store = studio(request)
    filters_sql, filters_args = patch_filters(filters, candidate, ai_class, search, disagreement)
    scope,args = patch_scope(researcher(request),alias="single_review_patches")
    filters_sql += (" AND " if filters_sql else " WHERE ") + scope
    filters_args += args
    with store.connect() as db:
        db.execute("BEGIN")
        filters_sql += " AND " if filters_sql else " WHERE "
        filters_sql += BOUNDED_PATCHES
        arguments = [*filters_args, west, east, south, north, west, east, south, north]
        filters_sql, arguments = match_split(db, filters.split, filters_sql, arguments)
        total = db.execute("SELECT count(*) FROM single_review_patches" + filters_sql, arguments).fetchone()[0]
        if zoom < 12 or total > 2000:
            size = max(360 / (2 ** (zoom + 5)), (east - west) / 55, (north - south) / 55)
            bins = [dict(row) for row in db.execute("""SELECT avg(latitude) AS latitude,avg(longitude) AS longitude,count(*) AS count
                FROM single_review_patches""" + filters_sql + " GROUP BY CAST(latitude/? AS INTEGER),CAST(longitude/? AS INTEGER)",
                (*arguments, size, size))]
            return map_response({"total": total, "points": bins, "grid": []}, request)
        matched = list(db.execute("SELECT patch_id,footprint,review_status FROM single_review_patches" + filters_sql + " ORDER BY patch_id", arguments))
    return map_response({"total": total, "points": [], "grid": [
        {"type": "Feature", "geometry": display_footprint(json.loads(row["footprint"])),
         "properties": {"patch_id": row["patch_id"], "state": row["review_status"].lower()}}
        for row in matched if row["footprint"] not in (None,"null") ]}, request)


@lru_cache(maxsize=24)
def osm_ways(latitude, longitude, kind, day):
    bbox = f"({latitude-.055:.5f},{longitude-.055:.5f},{latitude+.055:.5f},{longitude+.055:.5f})"
    tag = '["highway"~"^(motorway|trunk|primary)$"]' if kind == "highway" else '["waterway"="river"]'
    query = f'[out:json][timeout:8];way{tag}{bbox};out geom{bbox} 60;'
    body = urlencode({"data": query}).encode()
    for endpoint in ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter"):
        try:
            with urlopen(WebRequest(endpoint, data=body, headers={"User-Agent": "TerraScopeDatasetStudio/1.0"}), timeout=12) as response:
                payload = json.loads(response.read(3 * 1024 ** 2))
            if "elements" not in payload or payload.get("remark"):
                continue
            candidates = []
            for way in payload["elements"]:
                coordinates = [[point["lon"], point["lat"]] for point in way.get("geometry", []) if point is not None]
                if len(coordinates) < 2:
                    continue
                name = way.get("tags", {}).get("name") or way.get("tags", {}).get("ref") or f"OSM way {way['id']}"
                candidates.append({"geometry": {"type": "LineString", "coordinates": coordinates}, "candidate_label": "Highway" if kind == "highway" else "River",
                                   "region": str(name)[:150], "reference": f"OpenStreetMap way {way['id']} · © OpenStreetMap contributors · ODbL"})
            return candidates
        except (OSError, ValueError, KeyError, TypeError):
            continue
    raise HTTPException(503, "OpenStreetMap lookup is temporarily unavailable. Draw the route or import a corridor file.")


@router.get("/corridors")
def corridors(latitude: Annotated[float, Query(ge=4, le=23)], longitude: Annotated[float, Query(ge=115, le=128)], kind: Literal["highway", "river"]):
    return {"areas": osm_ways(round(latitude,4),round(longitude,4),kind,int(time()/86400))}


@router.post("/jobs/{job}/{action}")
def job_control(job: str, action: Literal["pause", "resume", "cancel", "retry"], request: Request):
    with studio(request).connect(write=True) as db:
        owner = researcher(request)
        row = require_job(db,job,owner)
        if not row or row["kind"] == "import":
            raise HTTPException(404, "A controllable background job was not found.")
        state = row["status"]
        if owner and (action in ("resume","retry")):
            limit = 2 if row["kind"] == "collection" else 1
            if db.execute("""SELECT count(*) FROM jobs WHERE kind=? AND status='running' AND id<>?
                AND json_extract(settings,'$.requested_by')=?""",(row["kind"],job,owner)).fetchone()[0] >= limit:
                raise HTTPException(429, "Finish one of your active jobs before resuming this job.")
        if action == "pause" and state == "running":
            status = "paused"
        elif action == "resume" and state == "paused":
            status = "running"
        elif action == "cancel" and state in ("running", "paused"):
            status = "cancelled"
            db.execute("UPDATE items SET state='cancelled',reason=NULL WHERE job=? AND state IN('pending','working')", (job,))
            db.execute("UPDATE blocks SET state='cancelled' WHERE job=? AND state='pending'", (job,))
        elif action == "retry" and state in ("paused", "completed_with_errors"):
            found = db.execute("UPDATE blocks SET state='pending' WHERE job=? AND state='done' AND number IN(SELECT block_number FROM items WHERE job=? AND state='failed')", (job, job))
            if not found.rowcount:
                raise HTTPException(409, "There are no failed blocks ready to retry.")
            db.execute("UPDATE items SET state='pending',reason=NULL WHERE job=? AND state='failed'", (job,))
            db.execute("DELETE FROM collection_job_archive WHERE job=?", (job,))
            status = "running"
        else:
            raise HTTPException(409, "This action is unavailable for the current job status.")
        db.execute("UPDATE jobs SET status=?,updated=? WHERE id=?", (status, now(), job))
    worker = getattr(request.app.state, "studio_worker", None)
    if worker:
        worker.wake.set()
    return {"status": status}


@router.post("/suggestions", status_code=202)
def start_suggestions(options: Suggestions, request: Request):
    store = studio(request)
    if not getattr(request.app.state, "classifiers", {}).get(PHILIPPINE_MODEL_ID):
        raise HTTPException(503, "The Philippine eight-class model is unavailable.")
    if options.medium >= options.high:
        raise HTTPException(422, "The medium-confidence threshold must be below the high threshold.")
    owner = researcher(request)
    scope, arguments = patch_scope(owner, alias="single_review_patches", editable=True)
    conditions = [scope]
    if options.ids:
        conditions.append("patch_id IN (SELECT value FROM json_each(?))")
        arguments.append(encode(options.ids))
    if options.collection:
        conditions.append("job=?")
        arguments.append(options.collection)
    if not options.rescore:
        current,current_args = current_prediction(getattr(request.app.state,"studio_model_version",None))
        conditions.append(f"NOT coalesce(({current}),0)")
        arguments.extend(current_args)
    clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    with store.connect() as db:
        eligible = db.execute("SELECT patch_id,footprint FROM single_review_patches" + clause + " ORDER BY created,patch_id LIMIT ?",
                              (*arguments,500 if owner else 10000)).fetchall()
    if not eligible:
        raise HTTPException(422, "There are no matching patches waiting for AI suggestions.")
    batch = getattr(request.app.state, "suggestion_batch", 16)
    blocks = [{"patches": [{"key": row["patch_id"], "footprint": json.loads(row["footprint"]) if row["footprint"] else None} for row in eligible[index:index + batch]]}
              for index in range(0, len(eligible), batch)]
    owner = request.state.staff["id"]
    settings = {"high": options.high, "medium": options.medium, "priority": options.priority, "requested_by": owner,
                "concurrency": 1, "requested": len(eligible)}
    settings["request_key"] = sha256(encode(["suggestions", owner, options.high, options.medium, [row["patch_id"] for row in eligible]]).encode()).hexdigest()
    return enqueue(request, store, "Eight-class AI suggestions", "suggestions", settings, blocks)


def patch_filters(filters, candidate, ai_class, search, disagreement):
    try:
        clauses,args = basic_filters(filters,candidate,ai_class,search,disagreement)
    except StudioError as error:
        raise invalid(error) from error
    return (" WHERE " + " AND ".join(clauses) if clauses else ""),args


def match_split(db, split, query, arguments):
    if not split:
        return query,arguments
    clause,args = split_predicate(db,split)
    return query+(" AND " if query else " WHERE ")+clause,[*arguments,*args]


@router.get("/review-availability")
def class_availability(request: Request, refresh: bool = False):
    store = studio(request)
    version = getattr(request.app.state,"studio_model_version",None)
    with store.connect() as db:
        db.execute("BEGIN")
        return review_statistics(db,store,version,refresh,owner=researcher(request))


@router.put("/review-targets")
def set_review_targets(payload: ReviewTargets, request: Request):
    store = studio(request)
    with store.connect(write=True) as db:
        db.execute("INSERT OR REPLACE INTO studio_settings VALUES('review_targets',?)",(payload.model_dump_json(),))
    invalidate_review_statistics(store)
    return payload


@router.get("/patches")
def list_patches(request: Request, filters: Annotated[QueueFilters, Query()],
                 page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=96)] = 24,
                 anchor: Annotated[str | None, Query(max_length=160)] = None):
    version = getattr(request.app.state,"studio_model_version",None)
    with studio(request).connect() as db:
        db.execute("BEGIN")
        owner = researcher(request)
        scope,scope_args = patch_scope(owner)
        edit_scope, edit_args = patch_scope(owner,editable=True)
        queue = build_review_queue(db,filters,version,extra=(scope,),extra_arguments=scope_args)
        group = review_group_sql(db)
        totals = db.execute(f"""SELECT count(*) AS count,count(*) FILTER (WHERE review_status='Pending') AS pending,
            count(DISTINCT ({group})) AS groups FROM {queue.source}""",queue.arguments).fetchone()
        if anchor:
            index = db.execute(f"""WITH ordered AS MATERIALIZED (
                SELECT patch_id FROM {queue.source} ORDER BY {queue.ordering})
                SELECT queue_position FROM (SELECT patch_id,row_number() OVER () AS queue_position FROM ordered)
                WHERE patch_id=?""",(*queue.arguments,*queue.order_arguments,anchor)).fetchone()
            if index:
                page = (index[0]-1)//size+1
        rows = db.execute(f"""SELECT p.*,NOT ({edit_scope}) AS researcher_readonly,
            (SELECT status FROM research_contributions c WHERE c.patch_id=p.patch_id) AS contribution_status,
            {FOLLOWUP} AS review_followup,{ASSIGNMENT} AS offline_assigned,
            ({group}) AS review_group FROM {queue.source} ORDER BY {queue.ordering} LIMIT ? OFFSET ?""",
            (*edit_args,*queue.arguments,*queue.order_arguments,size,(page-1)*size))
        output = []
        for row in rows:
            patch = public_patch(row)
            patch["researcher_readonly"] = bool(row["researcher_readonly"])
            patch["contribution_status"] = row["contribution_status"]
            ai = patch["ai"]
            if ai:
                patch["ai_current"] = ai.get("model_id")==PHILIPPINE_MODEL_ID and bool(version) and ai.get("model_version")==version
            output.append(patch)
        return {"rows":output,**dict(totals),"page":page,"size":size}


@router.get("/patches/{patch_id}/image")
def image(patch_id: str, request: Request):
    store = studio(request)
    with store.connect() as db:
        row = visible_patch(db,patch_id,researcher(request))
    if row and store.patch_path(row).is_file():
        return FileResponse(store.patch_path(row), headers={"Cache-Control": "private, max-age=3600"})
    raise HTTPException(404, "Patch image not found.")


@router.get("/patches/{patch_id}/reviews")
def patch_reviews(patch_id: str, request: Request):
    with studio(request).connect() as db:
        owner = researcher(request)
        if not visible_patch(db,patch_id,owner):
            raise HTTPException(404, "Patch not found.")
        events = db.execute("""SELECT id,actor,actor_id,logged,undone,changes,
            EXISTS(SELECT 1 FROM review_abandoned WHERE review_abandoned.event=review_events.id) AS superseded
            FROM review_members JOIN review_events
            ON review_events.id=review_members.event WHERE review_members.patch_id=? AND (? IS NULL OR actor_id=?)
            ORDER BY review_members.event DESC LIMIT 100""", (patch_id,owner,owner))
        return [{"sequence": row["id"], "reviewer": row["actor"], "reviewer_user_id": row["actor_id"], "timestamp": row["logged"], "undone": bool(row["undone"]),
                 "superseded": bool(row["superseded"]),
                 "change": next(change for change in json.loads(row["changes"]) if change["patch_id"] == patch_id)} for row in events]


@router.post("/review")
def review(payload: Review, request: Request):
    if len(payload.ids) > 1 and not payload.confirmed:
        raise HTTPException(409, "Confirm the number of patches before applying a bulk review.")
    try:
        actor = request.state.staff
        changes = studio(request).change_reviews(payload.ids, actor["full_name"], payload.action,
                                                 {**payload.model_dump(exclude_unset=True),
                                                  "require_review_version": actor["role"] == "reviewer"}, actor_id=actor["id"],
                                                 private_owner=researcher(request))
    except ReviewConflict as error:
        raise HTTPException(409, str(error)) from error
    except StudioError as error:
        raise invalid(error) from error
    invalidate_review_statistics(studio(request))
    relabeled = any(change["before"]["human_verified_label"] is not None and
                    change["before"]["human_verified_label"] != change["after"]["human_verified_label"] for change in changes)
    request.state.audit_action = "label_changed" if relabeled else "review_updated" if payload.action == "edit" else "image_verified"
    request.state.audit_patch = payload.ids[0] if len(payload.ids) == 1 else None
    count = len(changes)
    request.state.audit_details = f"{count} patches · {payload.action}"
    return {"updated": count}


@router.post("/review/{action}")
def undo_redo(action: Literal["undo", "redo"], request: Request):
    try:
        store = studio(request)
        count = store.undo_redo(action == "redo", actor_id=request.state.staff["id"], private_owner=researcher(request))
        invalidate_review_statistics(store)
        return {"updated": count}
    except StudioError as error:
        raise invalid(error) from error


@router.get("/split/{taxonomy}")
def current_split(taxonomy: Taxonomy, request: Request):
    with studio(request).connect() as db:
        _, status = split_details(db, taxonomy)
    return {"result": status}


@router.post("/split/{taxonomy}")
def split(taxonomy: Taxonomy, request: Request):
    try:
        return generate_split(studio(request), taxonomy)
    except StudioError as error:
        raise invalid(error) from error


@router.post("/import", status_code=201)
def import_files(request: Request, archive: Annotated[UploadFile, File()], name: Annotated[str, Form(min_length=1, max_length=100)],
                 manifest: Annotated[UploadFile | None, File()] = None, preview: Annotated[bool, Form()] = False):
    if archive.size is not None and archive.size > 2 * 1024 ** 3:
        raise HTTPException(413, "The import ZIP must be smaller than 2 GiB.")
    try:
        provided = None
        if manifest:
            content = manifest.file.read(32 * 1024 * 1024 + 1)
            if len(content) > 32 * 1024 * 1024:
                raise StudioError("The manifest must be less than 32 MiB.")
            provided = manifest.filename or "manifest.csv", content
        result = import_archive(studio(request), archive.file, name.strip() or "Imported dataset", provided, preview=preview)
    except (StudioError, ValueError) as error:
        raise invalid(error) from error
    return result if preview else {"id": result}


def suggestions_quality_rows(db, collection, owner=None):
    sql = "SELECT items.job AS collection_id, items.item AS item_id,items.patch_id,items.state,items.reason FROM items JOIN jobs ON jobs.id=items.job WHERE jobs.kind IN ('collection','import')"
    scope,args = job_scope(owner)
    sql += " AND " + scope
    if collection:
        sql += " AND jobs.id=?"
        args.append(collection)
    return [dict(row) for row in db.execute(sql,args)]


@router.get("/export/{kind}")
def export(kind: ExportKind, request: Request,
           filters: Annotated[Filters, Depends()], taxonomy: Taxonomy = "original", strict: bool = False):
    store = studio(request)
    owner = researcher(request)
    if owner and (strict or filters.split or kind == "split"):
        raise HTTPException(403, "Official geographic splits and training exports require administrator access.")
    try:
        path, filename, mime = export_artifact(store, kind, taxonomy, filters, strict, owner=owner)
    except StudioError as error:
        raise invalid(error) from error
    try:
        check_strict_zip(store,path,{"format":kind,"taxonomy":taxonomy,"strict":strict})
    except (OSError, HTTPException, StudioError):
        path.unlink(missing_ok=True)
        raise
    return FileResponse(path, filename=filename, media_type=mime, background=BackgroundTask(path.unlink, missing_ok=True))


def export_artifact(store, kind, taxonomy, filters, strict, *, progress=None, owner=None):
    if not has_write_capacity(store.root):
        raise HTTPException(507, "Dataset Studio storage is low. Free disk space before exporting.")
    filters = Filters.model_validate(filters)
    name = f"TerraScope_{'Contributions_' if owner else ''}{'10_Class' if taxonomy == 'original' else '8_Class'}"
    output = store.root / "exports"
    output.mkdir(exist_ok=True)
    quality, selected, audit = [], [], None
    if kind in ("zip", "excluded", "quality"):
        with store.connect() as db:
            quality = suggestions_quality_rows(db, filters.collection, owner)
    if kind != "quality":
        require_split = (strict and kind != "excluded") or kind == "split"
        selected, audit = export_rows(store, taxonomy, filters, with_split=require_split,
                                      supervised=kind in ("zip", "reviewed"), owner=owner)
    if kind in ("zip", "excluded"):
        if kind == "excluded":
            selected = [(record, row) for record, row in selected if not row["is_ground_truth"] and row["studio_review_status"] != "Accepted"]
        path = export_zip(store, selected, taxonomy, audit if strict and kind == "zip" else None, quality, progress=progress)
        return path, name + ("_Excluded.zip" if kind == "excluded" else "_Kaggle.zip"), "application/zip"
    rows = [row for _, row in selected]
    suffix, mime, tail = {
        "xlsx": (".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "_Review"),
        "docx": (".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "_Review"),
        "reviewed": (".csv", "text/csv", "_Reviewed"),
        "split": (".csv", "text/csv", "_Geographic_Split"),
        "quality": (".csv", "text/csv", "_Quality"),
        "csv": (".csv", "text/csv", "_Manifest"),
    }[kind]
    path = output / ("report-" + uuid4().hex + suffix)
    temporary = path.with_suffix(".tmp")
    try:
        if kind == "xlsx":
            excel_report(rows, temporary, progress)
        elif kind == "docx":
            word_report(store, selected, temporary, progress)
        else:
            keys = None
            if kind == "quality":
                rows, keys = quality, ("collection_id", "patch_id", "state", "reason")
            elif kind == "split":
                keys = ("patch_id", "training_label", "geographic_split", "geographic_component", "patch_latitude", "patch_longitude")
                rows = [{key: row[key] for key in keys} for row in rows if row["geographic_split"]]
            if progress:
                progress("Writing CSV manifest")
            with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
                write_csv(stream, rows, keys)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path, name + tail + suffix, mime


@router.post("/areas/import")
def import_areas(file: Annotated[UploadFile, File()]):
    filename = (file.filename or "").lower()
    raw = file.file.read(4 * 1024 ** 2 + 1)
    if len(raw) > 4 * 1024 ** 2:
        raise HTTPException(413, "Area files must be under 4 MiB.")
    try:
        if filename.endswith(".kml"):
            from defusedxml.ElementTree import fromstring
            root = fromstring(raw)
            features = []
            for node in root.iter():
                kind = node.tag.rsplit("}", 1)[-1]
                if kind in {"Point", "LineString", "Polygon"}:
                    parts = [[list(map(float, value.split(",")[:2])) for value in (coordinates.text or "").split()]
                             for coordinates in node.iter() if coordinates.tag.rsplit("}", 1)[-1] == "coordinates"]
                    if parts and parts[0]:
                        data = parts if kind == "Polygon" else parts[0][0] if kind == "Point" else parts[0]
                        features.append({"geometry": {"type": kind, "coordinates": data}, "reference": "Imported KML geometry"})
        elif filename.endswith(".csv"):
            features = [{"geometry": {"type": "Point", "coordinates": [float(row["longitude"]), float(row["latitude"])]},
                         "candidate_label": row.get("candidate_label") or None, "region": row.get("region", ""),
                         "reference": row.get("reference", "Imported CSV coordinates")}
                        for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))]
        else:
            source = json.loads(raw)
            items = source["features"] if source.get("type") == "FeatureCollection" else [source]
            features = [{"geometry": item.get("geometry", item), "region": (item.get("properties") or {}).get("name", ""),
                         "reference": (item.get("properties") or {}).get("reference", "Imported GeoJSON geometry")}
                        for item in items]
        if not features or len(features) > 500:
            raise ValueError("Area files must contain between one and 500 usable positions or shapes.")
        return {"areas": [Area.model_validate(feature).model_dump() for feature in features]}
    except Exception as error:
        raise HTTPException(422, "Could not read the shapes. Use GeoJSON, KML or CSV with latitude and longitude headings.") from error
