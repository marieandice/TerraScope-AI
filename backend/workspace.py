"""Private satellite analysis, imagery, and geographic notes."""

import json
from hashlib import sha256
from io import BytesIO
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field, field_validator

from .analysis_records import AnalysisLocation, analysis_fields, export_science, trusted_analysis
from .config import MAX_UPLOAD_BYTES, has_write_capacity
from .staff_api import NoCacheRoute
from .staff_auth import staff_session, staff_store, timestamp

router = APIRouter(prefix="/api/workspace", tags=["Private workspace"], route_class=NoCacheRoute)
ANALYSIS_LIMIT = 100
SAFE_ID = r"^[A-Za-z0-9_-]{1,80}$"


class AnalysisSave(BaseModel):
    summary: dict
    details: dict = Field(default_factory=dict)
    assets: dict = Field(default_factory=dict)
    location: AnalysisLocation | None = None
    legacy: bool = False


class ExportPresentation(BaseModel):
    location: AnalysisLocation | None = None


class AnalysisIds(BaseModel):
    ids: list[Annotated[str, Field(pattern=SAFE_ID)]] = Field(min_length=1, max_length=ANALYSIS_LIMIT)


class ExplanationSave(BaseModel):
    grad_cam: dict


class Place(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    notes: str = Field(default="", max_length=2000)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    bounds: tuple[float, float, float, float] | None = None

    @field_validator("label")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("Enter a place name.")
        return value.strip()

    @field_validator("bounds")
    @classmethod
    def valid_bounds(cls, value):
        if value is not None:
            south, west, north, east = value
            if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
                raise ValueError("The area bounds must be valid geographic coordinates.")
        return value


def owner(session):
    return session["user"]["id"]


def analysis_row(db, user_id, identifier, columns):
    row = db.execute(f"SELECT {columns} FROM workspace_analyses WHERE owner_id=? AND id=?",
                     (user_id, identifier)).fetchone()
    if row is None:
        raise HTTPException(404, "Analysis not found in your workspace.")
    return row


def require_analysis_receipt(db, user_id, identifier):
    row = db.execute("""SELECT timestamp FROM activity WHERE action='analysis_completed'
        AND user_id=? AND resource=? AND status='success'""", (user_id, identifier)).fetchone()
    if not row:
        raise HTTPException(404, "Analysis not found in your workspace.")
    return row["timestamp"]


@router.get("/analyses")
def list_analyses(request: Request, offset: int = Query(0, ge=0),
                  limit: int = Query(100, ge=1, le=ANALYSIS_LIMIT), session=Depends(staff_session)):
    user_id = owner(session)
    with staff_store(request).connect() as db:
        db.execute("BEGIN")
        total = db.execute("SELECT count(*) FROM workspace_analyses WHERE owner_id=?", (user_id,)).fetchone()[0]
        rows = db.execute("""SELECT summary FROM workspace_analyses WHERE owner_id=?
            ORDER BY saved_at DESC,id DESC LIMIT ? OFFSET ?""", (user_id, limit, offset))
        return {"total": total, "rows": [json.loads(row["summary"]) for row in rows]}


@router.put("/analyses/{identifier}")
def save_analysis(identifier: str, payload: AnalysisSave, request: Request, session=Depends(staff_session)):
    user = session["user"]
    user_id = user["id"]
    store = staff_store(request)
    with store.connect(write=True) as db:
        created = require_analysis_receipt(db, user_id, identifier)
        existing = db.execute("SELECT 1 FROM workspace_analyses WHERE owner_id=? AND id=?",
                              (user_id, identifier)).fetchone()
        if payload.legacy and db.execute("SELECT 1 FROM workspace_legacy_receipts WHERE owner_id=? AND analysis_id=?",
                                         (user_id, identifier)).fetchone():
            return {"saved": bool(existing)}
        if not existing:
            count = db.execute("SELECT count(*) FROM workspace_analyses WHERE owner_id=?", (user_id,)).fetchone()[0]
            if count >= ANALYSIS_LIMIT:
                return {"saved": False}
        if existing:
            return {"saved": True}
        if not has_write_capacity(store.path.parent, 2 * MAX_UPLOAD_BYTES):
            raise HTTPException(507, "Workspace storage is low. Free disk space before saving another analysis.")
        trusted = trusted_analysis(request, db, user_id, identifier)
        if trusted is not None:
            summary, details, assets = analysis_fields(trusted, payload.location)
            recent = getattr(request.app.state, "recent_explanations", None)
            verified = recent.get((user_id, identifier)) if recent else None
            if verified:
                assets["verified_grad_cam"] = verified
            db.execute("UPDATE workspace_inference SET source_sha256=? WHERE owner_id=? AND id=?",
                       (trusted["source_sha256"], user_id, identifier))
        else:
            metadata = {"id": identifier, "analysis_id": identifier, "analysis_owner_id": user_id,
                        "timestamp": created, "inference_provenance": "legacy_browser_record"}
            summary = {**payload.summary, **metadata}
            summary.pop("session_only", None)
            details = {**payload.details, **metadata}
            assets = payload.assets
        db.execute("""INSERT INTO workspace_analyses VALUES(?,?,?,?,?,?)
            ON CONFLICT(owner_id,id) DO NOTHING""",
                   (user_id, identifier, created, json.dumps(summary), json.dumps(details), json.dumps(assets)))
        if payload.legacy:
            db.execute("INSERT OR IGNORE INTO workspace_legacy_receipts VALUES(?,?)", (user_id, identifier))
        else:
            store.notify(db, user_id, "analysis_saved", "Analysis saved", "A satellite analysis was saved to your private workspace.")
    if trusted is not None:
        request.app.state.recent_analyses.discard((user_id, identifier))
        if recent:
            recent.discard((user_id, identifier))
    return {"saved": True}


@router.get("/analyses/{identifier}")
def get_analysis(identifier: str, request: Request, session=Depends(staff_session)):
    user_id = owner(session)
    with staff_store(request).connect() as db:
        row = analysis_row(db, user_id, identifier, "summary,details,assets")
        uploaded = db.execute("SELECT 1 FROM workspace_uploads WHERE owner_id=? AND analysis_id=?",
                              (user_id, identifier)).fetchone()
        return {"summary": json.loads(row["summary"]), "details": json.loads(row["details"]),
                "assets": json.loads(row["assets"]), "has_original": bool(uploaded)}


@router.patch("/analyses/{identifier}/explanation")
def save_explanation(identifier: str, payload: ExplanationSave, request: Request, session=Depends(staff_session)):
    user_id = owner(session)
    with staff_store(request).connect(write=True) as db:
        row = analysis_row(db, user_id, identifier, "assets")
        assets = {**json.loads(row["assets"]), "grad_cam": payload.grad_cam}
        db.execute("UPDATE workspace_analyses SET assets=? WHERE owner_id=? AND id=?",
                   (json.dumps(assets), user_id, identifier))
    return {"saved": True}


@router.put("/analyses/{identifier}/original")
def save_original(identifier: str, request: Request, file: UploadFile = File(), session=Depends(staff_session)):
    user_id = owner(session)
    store = staff_store(request)
    with store.connect() as db:
        analysis_row(db, user_id, identifier, "id")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The original image exceeds the upload limit.")
    if not has_write_capacity(store.path.parent, 2 * len(data)):
        raise HTTPException(507, "Workspace storage is low. Free disk space before saving the original image.")
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format not in {"JPEG", "PNG", "TIFF", "WEBP"}:
                raise ValueError("Unsupported image")
            image.verify()
    except (UnidentifiedImageError, ValueError, OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "The original file is not a supported satellite image.") from error
    with store.connect(write=True) as db:
        analysis_row(db, user_id, identifier, "id")
        receipt = db.execute("SELECT source_sha256 FROM workspace_inference WHERE owner_id=? AND id=?",
                             (user_id, identifier)).fetchone()
        if receipt is not None and receipt["source_sha256"] != sha256(data).hexdigest():
            raise HTTPException(409, "The original file differs from the image used for this analysis.")
        db.execute("INSERT OR IGNORE INTO workspace_uploads VALUES(?,?,?,?)",
                   (user_id, identifier, (file.filename or "satellite-image")[:255], data))
    return {"saved": True}


@router.get("/analyses/{identifier}/original", response_class=Response)
def original_image(identifier: str, request: Request, session=Depends(staff_session)):
    with staff_store(request).connect() as db:
        row = db.execute("SELECT filename,image FROM workspace_uploads WHERE owner_id=? AND analysis_id=?",
                         (owner(session), identifier)).fetchone()
        if not row:
            raise HTTPException(404, "Original image not found in your workspace.")
        return Response(row["image"], media_type="application/octet-stream",
                        headers={"Content-Disposition": "attachment", "Cache-Control": "private, no-store"})


@router.post("/analyses/delete")
def delete_analyses(payload: AnalysisIds, request: Request, session=Depends(staff_session)):
    user_id = owner(session)
    with staff_store(request).connect(write=True) as db:
        for identifier in set(payload.ids):
            analysis_row(db, user_id, identifier, "id")
            db.execute("INSERT OR IGNORE INTO workspace_legacy_receipts VALUES(?,?)", (user_id, identifier))
            db.execute("DELETE FROM workspace_analyses WHERE owner_id=? AND id=?", (user_id, identifier))
            db.execute("UPDATE workspace_inference SET source_sha256=NULL WHERE owner_id=? AND id=?", (user_id, identifier))
    recent = getattr(request.app.state, "recent_analyses", None)
    if recent is not None:
        for identifier in payload.ids:
            recent.discard((user_id, identifier))
    explanations = getattr(request.app.state, "recent_explanations", None)
    if explanations is not None:
        for identifier in payload.ids:
            explanations.discard((user_id, identifier))
    return {"deleted": True}


@router.post("/analyses/{identifier}/exports/{kind}")
def download_analysis(identifier: str, kind: Literal["json", "geojson"], request: Request,
                      presentation: ExportPresentation | None = None, session=Depends(staff_session)):
    user = session["user"]
    store = staff_store(request)
    with store.connect(write=True) as db:
        require_analysis_receipt(db, user["id"], identifier)
        result = trusted_analysis(request, db, user["id"], identifier)
        if result is not None and "id" not in result:
            summary, details, _ = analysis_fields(result, presentation.location if presentation else None)
            result = {**summary, **details}
        if result is None:
            row = db.execute("SELECT summary,details FROM workspace_analyses WHERE owner_id=? AND id=?",
                             (user["id"], identifier)).fetchone()
            if row:
                result = {**json.loads(row["summary"]), **json.loads(row["details"]),
                          "inference_provenance": "legacy_browser_record"}
        store.log(f"analysis_{kind}_exported", user, resource=identifier, db=db)
    if result is None:
        return {"recorded": True}
    return JSONResponse(export_science(result, kind), media_type="application/geo+json" if kind == "geojson" else "application/json")


@router.get("/places")
def places(request: Request, session=Depends(staff_session)):
    with staff_store(request).connect() as db:
        rows = db.execute("""SELECT id,label,notes,latitude,longitude,bounds,updated_at
            FROM workspace_places WHERE owner_id=? ORDER BY updated_at DESC,id DESC""", (owner(session),))
        return [{**dict(row), "bounds": json.loads(row["bounds"])} for row in rows]


@router.post("/places", status_code=201)
def save_place(place: Place, request: Request, session=Depends(staff_session)):
    identifier = uuid4().hex
    stamp = timestamp()
    with staff_store(request).connect(write=True) as db:
        user_id = owner(session)
        count = db.execute("SELECT count(*) FROM workspace_places WHERE owner_id=?", (user_id,)).fetchone()[0]
        if count >= 500:
            raise HTTPException(409, "You have 500 saved places. Remove one before saving another.")
        db.execute("INSERT INTO workspace_places VALUES(?,?,?,?,?,?,?,?)",
                   (user_id, identifier, place.label, place.notes, place.latitude, place.longitude,
                    json.dumps(place.bounds), stamp))
    return {"id": identifier, **place.model_dump(), "updated_at": stamp}


@router.put("/places/{identifier}")
def edit_place(identifier: str, place: Place, request: Request, session=Depends(staff_session)):
    stamp = timestamp()
    with staff_store(request).connect(write=True) as db:
        result = db.execute("""UPDATE workspace_places SET label=?,notes=?,latitude=?,longitude=?,bounds=?,updated_at=?
            WHERE owner_id=? AND id=?""", (place.label, place.notes, place.latitude, place.longitude,
                                          json.dumps(place.bounds), stamp, owner(session), identifier))
        if not result.rowcount:
            raise HTTPException(404, "Place not found in your workspace.")
    return {"id": identifier, **place.model_dump(), "updated_at": stamp}


@router.delete("/places/{identifier}")
def delete_place(identifier: str, request: Request, session=Depends(staff_session)):
    with staff_store(request).connect(write=True) as db:
        if not db.execute("DELETE FROM workspace_places WHERE owner_id=? AND id=?",
                          (owner(session), identifier)).rowcount:
            raise HTTPException(404, "Place not found in your workspace.")
    return {"deleted": True}
