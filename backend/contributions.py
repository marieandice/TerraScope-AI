"""Read-only personal aggregates over staff audit and Dataset Studio records."""

import sqlite3
from contextlib import closing, contextmanager
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

from .staff_api import NoCacheRoute
from .staff_auth import PHOTO_VERSION, administrator, staff_session, staff_store
from .research_studio import contribution_counts

router = APIRouter(prefix="/api/staff/contributions", tags=["Staff"], route_class=NoCacheRoute)
monitoring_router = APIRouter(prefix="/api/staff/researchers", tags=["Researcher monitoring"], route_class=NoCacheRoute,
                              dependencies=[Depends(administrator)])

STUDIO_EVENTS = """
, owned_jobs AS (
    SELECT j.id,j.kind,j.status,j.updated
    FROM studio_source.jobs j
    WHERE :shared_counts AND j.kind IN ('collection','export') AND
      coalesce(json_extract(j.settings,'$.requested_by'),
        (SELECT a.user_id FROM activity a
         WHERE a.resource=j.id AND a.status='success'
           AND a.action IN ('collection_started','dataset_exported','offline_review_exported')
         ORDER BY a.id LIMIT 1))=:owner
), personal_reviews AS (
    SELECT r.id,r.logged AS stamp,
           json_extract(c.value,'$.patch_id') AS patch,
           json_extract(c.value,'$.before.human_verified_label') AS previous,
           json_extract(c.value,'$.after.human_verified_label') AS label,
           json_extract(c.value,'$.before.review_status') AS previous_status
    FROM studio_source.review_events r JOIN json_each(r.changes) c
    WHERE r.actor_id=:owner AND r.undone=0
      AND json_extract(c.value,'$.after.review_status')='Accepted'
      AND json_extract(c.value,'$.after.human_verified_label') IS NOT NULL
), first_reviews AS (
    SELECT patch,min(id) AS verified,
           min(id) FILTER(WHERE previous IS NOT NULL AND previous<>label) AS corrected
    FROM personal_reviews
    WHERE previous_status IS NOT 'Accepted' OR previous IS NOT label
    GROUP BY patch
), review_activity AS (
    SELECT p.id,p.stamp,
           count(DISTINCT p.patch) AS amount,
           count(*) FILTER(WHERE p.id=f.verified) AS verified,
           count(*) FILTER(WHERE p.id=f.corrected) AS corrected
    FROM personal_reviews p JOIN first_reviews f ON f.patch=p.patch AND p.id IN (f.verified,f.corrected)
    GROUP BY p.id,p.stamp
), studio_activity AS (
    SELECT 'collection' AS kind, 'patches_collected' AS action, max(p.created) AS stamp,
           count(*) AS amount, 0 AS verified, 0 AS corrected, 0 AS priority
    FROM owned_jobs j JOIN studio_source.patches p ON p.job=j.id AND j.kind='collection'
    GROUP BY j.id,substr(p.created,1,10)
    UNION ALL
    SELECT 'exports','dataset_exported',j.updated,1,0,0,0
    FROM owned_jobs j JOIN studio_source.job_results o ON o.job=j.id
    WHERE j.kind='export' AND j.status='completed' AND json_type(o.payload,'$.artifact')='object'
    UNION ALL
    SELECT 'verification',CASE WHEN corrected>0 THEN 'labels_corrected' ELSE 'patches_verified' END,
           stamp,amount,verified,corrected,id
    FROM review_activity
)
"""

STAFF_EVENTS = """
WITH staff_activity AS (
    SELECT CASE
            WHEN action='analysis_completed' THEN 'analysis'
            WHEN action IN ('contribution_submitted','contribution_decided') THEN 'verification'
            WHEN action IN ('analysis_report_exported','analysis_json_exported','analysis_geojson_exported','dataset_exported') THEN 'exports'
            ELSE 'account' END AS kind,
           action,timestamp AS stamp,
           CASE WHEN action IN ('analysis_completed','contribution_submitted','contribution_decided') THEN CAST(details AS INTEGER)
                WHEN action IN ('analysis_report_exported','analysis_json_exported','analysis_geojson_exported','dataset_exported') THEN 1 ELSE NULL END AS amount,
           0 AS verified,0 AS corrected,id AS priority
    FROM activity
    WHERE user_id=:owner AND status='success' AND
      (action IN ('analysis_completed','analysis_report_exported','analysis_json_exported','analysis_geojson_exported','login','logout',
                  'contribution_submitted','contribution_decided',
                  'profile_updated','profile_photo_saved','profile_photo_removed','password_changed')
       OR (:shared_counts AND action='dataset_exported' AND resource LIKE '/api/studio/export/%'))
    UNION ALL
    SELECT 'account','reviewer_approved',min(recorded_at),1,0,0,min(id)
    FROM reviewer_status_history
    WHERE :admin AND actor_id=:owner AND action='approve' AND status='APPROVED'
    GROUP BY user_id
)
"""

METRICS = {
    "analyses": "count(*) FILTER (WHERE action='analysis_completed')",
    "collected": "coalesce(sum(amount) FILTER (WHERE action='patches_collected'),0)",
    "verified": "coalesce(sum(verified),0)",
    "corrected": "coalesce(sum(corrected),0)",
    "dataset_exports": "count(*) FILTER (WHERE action='dataset_exported')",
    "reports": "count(*) FILTER (WHERE action='analysis_report_exported')",
    "approved": "count(*) FILTER (WHERE action='reviewer_approved')",
}


@contextmanager
def contribution_connection(staff, studio):
    if staff.mysql:
        with staff.connect() as db:
            yield db, bool(studio and studio.mysql)
        return
    with closing(sqlite3.connect(staff.path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        have_studio = bool(studio and studio.db.is_file())
        if have_studio:
            db.execute("ATTACH DATABASE ? AS studio_source", (studio.db.as_uri() + "?mode=ro",))
        yield db, have_studio


def contribution_data(request, user, offset=None, *, summary_only=False, start=None, end=None, kind=None, monitoring=False):
    staff = staff_store(request)
    studio = getattr(request.app.state, "studio_store", None)
    admin = user["role"] == "administrator"
    arguments = {"owner": user["id"], "admin": admin, "limit": 5 if offset is None else 25, "offset": offset or 0,
                 "start": start.isoformat() if start else None, "end": end.isoformat() if end else None, "kind": kind,
                 "shared_counts": True}
    with contribution_connection(staff, studio) as (db, have_studio):
        source = STAFF_EVENTS
        union = ""
        if have_studio:
            source += STUDIO_EVENTS
            union = " UNION ALL SELECT * FROM studio_activity"
        source += f""", events AS (SELECT * FROM staff_activity{union}),
            personal AS (SELECT * FROM events WHERE (:start IS NULL OR substr(stamp,1,10)>=:start)
                AND (:end IS NULL OR substr(stamp,1,10)<=:end) AND (:kind IS NULL OR kind=:kind)) """
        db.execute("BEGIN")
        result = {}
        if not summary_only:
            recent = db.execute(source + """SELECT kind,action,stamp,amount,verified,corrected FROM personal
                ORDER BY stamp DESC,priority DESC,action LIMIT :limit OFFSET :offset""", arguments)
            result["rows"] = [dict(row) for row in recent]
        if offset is not None:
            result["total"] = db.execute(source + "SELECT count(*) FROM personal", arguments).fetchone()[0]
            return result
        fields = [key for key in METRICS if admin or key != "approved"]
        columns = ",".join(f"{METRICS[key]} AS {key}" for key in fields)
        running = "EXISTS(SELECT 1 FROM owned_jobs WHERE status='running')" if have_studio else "0"
        result["stats"] = dict(db.execute(source + f"SELECT {columns},{running} AS running FROM personal", arguments).fetchone())
        result["running_jobs"] = bool(result["stats"].pop("running"))
        if not have_studio:
            for key in ("verified", "corrected", "collected", "dataset_exports"):
                if key in result["stats"]:
                    result["stats"][key] = None
        if summary_only:
            return result
        result["series"] = [dict(row) for row in db.execute(source + """SELECT substr(stamp,1,10) AS day,kind,
            sum(CASE WHEN kind='analysis' THEN 1 ELSE amount END) AS amount
            FROM personal WHERE kind<>'account' GROUP BY day,kind ORDER BY day""", arguments)]
        return result


@router.get("")
def contributions(request: Request, session=Depends(staff_session)):
    return contribution_data(request, session["user"])


@router.get("/history")
def personal_history(request: Request, offset: int = Query(0, ge=0), session=Depends(staff_session)):
    return contribution_data(request, session["user"], offset)


def researcher_row(db, user_id):
    row = db.execute("""SELECT id,role FROM users WHERE id=? AND role='reviewer'""", (user_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Researcher account not found.")
    return dict(row)


@monitoring_router.get("")
def researchers(request: Request, search: str = Query("", max_length=120), offset: int = Query(0, ge=0),
                status: Literal["PENDING", "APPROVED", "REJECTED", "SUSPENDED"] | None = None):
    with staff_store(request).connect() as db:
        where = """WHERE u.role='reviewer' AND (? IS NULL OR u.account_status=?)
            AND (instr(lower(u.full_name),lower(?)) OR instr(lower(u.username),lower(?)))"""
        args = (status, status, search.strip(), search.strip())
        total = db.execute("SELECT count(*) FROM users u " + where, args).fetchone()[0]
        rows = db.execute(f"""SELECT u.id,u.role,u.username,u.full_name,u.created_at,u.account_status,{PHOTO_VERSION},
            coalesce((SELECT max(a.timestamp) FROM activity a WHERE a.user_id=u.id AND a.status='success'),u.last_login) AS last_active,
            (SELECT count(*) FROM workspace_analyses w WHERE w.owner_id=u.id) AS saved
            FROM users u {where} ORDER BY u.full_name COLLATE NOCASE,u.id LIMIT 15 OFFSET ?""", (*args, offset)).fetchall()
    dataset = getattr(request.app.state,"studio_store",None)
    data = [{**dict(user),"stats":contribution_data(request,user,summary_only=True,monitoring=True)["stats"]} for user in rows]
    if dataset:
        with dataset.connect() as db:
            for user in data:
                user["dataset"] = contribution_counts(db,user["id"])
    return {"total": total, "users":data}


@monitoring_router.get("/{user_id}/photo", response_class=Response)
def researcher_photo(user_id: str, request: Request):
    with staff_store(request).connect() as db:
        researcher_row(db, user_id)
        row = db.execute("SELECT image FROM staff_profile_photos WHERE user_id=?", (user_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Profile photo unavailable.")
        return Response(row["image"], media_type="image/webp", headers={"Cache-Control": "private, no-store"})


@monitoring_router.get("/{user_id}/contributions")
def researcher_contributions(user_id: str, request: Request, start: date | None = None, end: date | None = None,
                             kind: Literal["analysis", "collection", "verification", "exports", "account"] | None = None):
    if start and end and start > end:
        raise HTTPException(422, "The end date must be on or after the start date.")
    with staff_store(request).connect() as db:
        user = researcher_row(db, user_id)
        saved = db.execute("SELECT count(*) FROM workspace_analyses WHERE owner_id=?", (user_id,)).fetchone()[0]
    result = contribution_data(request, user, start=start, end=end, kind=kind, monitoring=True)
    result["saved"] = saved
    studio = getattr(request.app.state, "studio_store", None)
    result["shared_revisions"] = []
    if studio and kind in (None, "verification"):
        with studio.connect() as db:
            rows = db.execute("""SELECT r.logged AS stamp, json_extract(c.value,'$.patch_id') AS patch_id,
                json_extract(c.value,'$.before.human_verified_label') AS previous_label,
                json_extract(c.value,'$.after.human_verified_label') AS label,
                json_extract(c.value,'$.after.review_status') AS status
                FROM review_events r JOIN json_each(r.changes) c
                WHERE r.actor_id=? AND r.undone=0 AND (? IS NULL OR substr(r.logged,1,10)>=?)
                AND (? IS NULL OR substr(r.logged,1,10)<=?)
                ORDER BY r.id DESC LIMIT 25""", (user_id, start, start, end, end))
            result["shared_revisions"] = [dict(row) for row in rows]
    return result
