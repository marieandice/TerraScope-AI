"""Dataset Studio endpoints for offline Word review."""

from functools import partial
import json
from pathlib import PurePosixPath
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool

from .offline_review import Confirmation, ExportOptions, assess, get_import, live_annotations, preview_new, review_batch, tally, undo_batch
from .offline_word import MAX_UPLOAD, read_submission
from .studio_api import invalid, maintenance_job, studio
from .studio_queue import invalidate_review_statistics
from .studio_store import StudioError
from .staff_auth import StaffStudioRoute, studio_access
from .studio_scope import require_job, researcher

router = APIRouter(prefix="/api/studio/offline", tags=["Offline Review"], dependencies=[Depends(studio_access)], route_class=StaffStudioRoute)


def require_import(db, batch, owner):
    if owner and not db.execute("SELECT 1 FROM offline_review_imports WHERE id=? AND owner_id=?",(batch,owner)).fetchone():
        raise HTTPException(404,"Offline import not found.")


@router.get("/review-batches")
def review_batches(request: Request):
    owner = researcher(request)
    with studio(request).connect() as db:
        rows = db.execute("""WITH reviews AS (
            SELECT w.batch,min(w.event) AS first_event,
                   count(*) FILTER (WHERE r.undone=0 AND abandoned.event IS NULL) AS patch_count
            FROM word_review_events AS w JOIN review_events AS r ON r.id=w.event
            LEFT JOIN review_abandoned AS abandoned ON abandoned.event=w.event GROUP BY w.batch
        ), numbered AS (
            SELECT i.id,i.filename,i.reviewer,i.created,r.patch_count,
                   row_number() OVER (ORDER BY r.first_event) AS batch_number
            FROM reviews AS r JOIN offline_review_imports AS i ON i.id=r.batch
            WHERE ? IS NULL OR i.owner_id=?
        )
        SELECT * FROM numbered WHERE patch_count>0 ORDER BY batch_number DESC""",(owner,owner)).fetchall()
    return {"batches":[dict(row) for row in rows]}


@router.post("/exports",status_code=202)
def start_export(payload: ExportOptions, request: Request):
    with studio(request).connect() as db:
        if payload.reexport:
            require_job(db,payload.reexport,researcher(request))
        if payload.reexport and not db.execute("SELECT 1 FROM offline_review_exports WHERE id=?",(payload.reexport,)).fetchone():
            raise HTTPException(404,"The original export batch is unavailable.")
    return maintenance_job(request,"Offline Word review","export",{"offline_review":True,"primary_review":True,
        "model_version":getattr(request.app.state,"studio_model_version",None),**payload.model_dump(),
        **({"reviewer":request.state.staff["full_name"]} if researcher(request) else {})})


@router.post("/exports/{batch}/release")
def release_export(batch: str, request: Request):
    with studio(request).connect(write=True) as db:
        require_job(db,batch,researcher(request))
        if not db.execute("UPDATE offline_review_exports SET assigned=0 WHERE id=?",(batch,)).rowcount:
            raise HTTPException(404,"The export batch is unavailable.")
    return {"released":True}


@router.get("/exports/{batch}/manifest")
def export_manifest(batch: str, request: Request):
    with studio(request).connect() as db:
        require_job(db,batch,researcher(request))
        rows = db.execute("SELECT patch_id,version FROM offline_review_patches WHERE batch=? ORDER BY patch_id",(batch,)).fetchall()
    if not rows:
        raise HTTPException(404,"The export batch is unavailable.")
    return {"batch":batch,"patches":{row["patch_id"]:row["version"] for row in rows}}


@router.get("/history")
def history(request: Request):
    owner = researcher(request)
    with studio(request).connect() as db:
        exports = db.execute("""SELECT j.id,j.status,j.started,
            json_extract(j.settings,'$.reviewer') AS reviewer,
            coalesce(e.filename,json_extract(j.settings,'$.filename')) AS filename,
            e.patch_count,e.assigned,o.payload,
            (SELECT reason FROM items WHERE job=j.id AND state='failed' LIMIT 1) AS error
            FROM jobs AS j LEFT JOIN offline_review_exports AS e ON e.id=j.id
            LEFT JOIN job_results AS o ON o.job=j.id
            WHERE j.kind='export' AND json_extract(j.settings,'$.primary_review')=1
            AND (? IS NULL OR json_extract(j.settings,'$.requested_by')=?) ORDER BY j.started DESC LIMIT 100""",(owner,owner))
        imports = db.execute("""SELECT id,filename,reviewer,created,state,counts FROM offline_review_imports
            WHERE ? IS NULL OR owner_id=? ORDER BY created DESC LIMIT 100""",(owner,owner)).fetchall()
        return {"exports":[{**dict(row),"payload": json.loads(row["payload"]) if row["payload"] else None} for row in exports],
                "imports":[{**dict(row),"counts":json.loads(row["counts"])} for row in imports]}


def parse_preview(store, raw, filename, reviewer, owner=None):
    reviewer = reviewer.strip()
    if not reviewer:
        raise StudioError("Enter the reviewer name.")
    rows = read_submission(raw,filename)
    with store.connect(write=True) as db:
        return preview_new(db,rows,filename,reviewer,owner=owner)


@router.post("/imports",status_code=201)
async def upload_import(request: Request, file: Annotated[UploadFile, File()],
                        reviewer: Annotated[str, Form(min_length=1,max_length=80)]):
    filename = PurePosixPath((file.filename or "").replace("\\","/")).name
    if len(filename)>220:
        raise HTTPException(422,"Use a shorter filename.")
    raw = await file.read(MAX_UPLOAD+1)
    owner = researcher(request)
    if owner:
        reviewer = request.state.staff["full_name"]
    try:
        identifier = await run_in_threadpool(partial(parse_preview,studio(request),raw,filename,reviewer,owner))
    except StudioError as error:
        raise invalid(error) from error
    request.state.audit_resource = identifier
    return {"id":identifier}


@router.get("/imports/{batch}")
def import_page(batch: str, request: Request, page: Annotated[int, Query(ge=1)]=1,
                size: Annotated[int, Query(ge=1,le=100)]=25,
                show: Literal["all","ready","issues","pending"]="all"):
    with studio(request).connect() as db:
        db.execute("BEGIN")
        require_import(db,batch,researcher(request))
        try:
            record = get_import(db,batch)
        except StudioError as error:
            raise HTTPException(404,str(error)) from error
        raw = record.pop("rows")
        if record["state"]!="preview":
            return {**record,"rows":[],"total":0}
        current = live_annotations(db,{row["raw"]["patch_id"] for row in raw})
        rows = [assess(row,current,record["reviewer"]) for row in raw]
        record["counts"] = tally(rows)
    if show=="ready":
        rows = [row for row in rows if row["valid"]]
    elif show=="issues":
        rows = [row for row in rows if row["conflict"] or row["problems"]]
    elif show=="pending":
        rows = [row for row in rows if row["proposed"] in ("Pending","Skipped") and not (row["conflict"] or row["problems"])]
    subset = rows[(page-1)*size:page*size]
    return {**record,"total":len(rows),"rows":[{key:value for key,value in row.items() if key!="annotation"} for row in subset]}


@router.post("/imports/{batch}/confirm")
def confirm_import(batch: str, payload: Confirmation, request: Request):
    try:
        store = studio(request)
        with store.connect(write=True) as db:
            owner = researcher(request)
            require_import(db,batch,owner)
            result = review_batch(db,batch,payload,actor_id=request.state.staff["id"],owner=owner)
        request.state.audit_resource = batch
        invalidate_review_statistics(store)
        return result
    except StudioError as error:
        raise invalid(error) from error


@router.post("/imports/{batch}/cancel")
def cancel_import(batch: str, request: Request):
    with studio(request).connect(write=True) as db:
        require_import(db,batch,researcher(request))
        if not db.execute("UPDATE offline_review_imports SET state='cancelled' WHERE id=? AND state='preview'",(batch,)).rowcount:
            raise HTTPException(409,"This preview has already been closed.")
    return {"cancelled":True}


@router.post("/imports/{batch}/undo")
def undo_import(batch: str, request: Request):
    try:
        store = studio(request)
        with store.connect(write=True) as db:
            owner = researcher(request)
            require_import(db,batch,owner)
            result = undo_batch(db,batch,owner=owner)
        invalidate_review_statistics(store)
        return result
    except StudioError as error:
        raise invalid(error) from error
