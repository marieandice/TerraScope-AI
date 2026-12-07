"""Private contribution queues and administrator decisions for research patches."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .research_notifications import attempt_delivery, enqueue
from .staff_auth import StaffStudioRoute, administrator, staff_store, studio_access
from .studio_api import studio
from .studio_scope import researcher
from .studio_store import ORIGINAL_CLASSES, encode, now

router = APIRouter(prefix="/api/studio/contributions", tags=["Research contributions"],
                   dependencies=[Depends(studio_access)], route_class=StaffStudioRoute)
STATUS = """CASE WHEN c.status='staged' AND p.review_status='Accepted' THEN 'verified'
    WHEN c.status='staged' AND p.review_status IN ('Uncertain','Needs Further Review') THEN 'further_review'
    WHEN c.status='staged' THEN 'pending_verification' ELSE c.status END"""


def contribution_counts(db, owner):
    counts = dict(db.execute(f"""SELECT count(*) AS collected,
        count(*) FILTER(WHERE p.review_status='Accepted') AS verified,
        count(*) FILTER(WHERE {STATUS} IN ('pending_verification','further_review')) AS pending_reviews,
        count(*) FILTER(WHERE c.status='submitted') AS submitted,
        count(*) FILTER(WHERE c.status='approved') AS approved,
        count(*) FILTER(WHERE c.status='rejected') AS declined
        FROM research_contributions c JOIN single_review_patches p USING(patch_id) WHERE c.owner_id=?""",
        (owner,)).fetchone())
    counts.update(dict(db.execute("""SELECT count(*) AS jobs FROM jobs
        WHERE kind='collection' AND json_extract(settings,'$.requested_by')=?""", (owner,)).fetchone()))
    counts.update(dict(db.execute("""SELECT count(*) FILTER(WHERE i.state='rejected') AS quality_rejected,
        count(*) FILTER(WHERE i.state='duplicate') AS duplicates FROM jobs j JOIN items i ON i.job=j.id
        WHERE j.kind='collection' AND json_extract(j.settings,'$.requested_by')=?""",(owner,)).fetchone()))
    counts["exports"] = db.execute("""SELECT count(*) FROM jobs j JOIN job_results r ON r.job=j.id
        WHERE j.kind='export' AND j.status='completed' AND json_extract(j.settings,'$.requested_by')=?
        AND json_type(r.payload,'$.artifact')='object'""",(owner,)).fetchone()[0]
    found = dict(db.execute("""SELECT p.human_verified_label,count(*) FROM research_contributions c
        JOIN single_review_patches p USING(patch_id) WHERE c.owner_id=? AND p.review_status='Accepted' GROUP BY 1""",(owner,)))
    counts["by_class"] = {label:found.get(label,0) for label in ORIGINAL_CLASSES}
    return counts


class Selection(BaseModel):
    ids: list[str] = Field(min_length=1,max_length=100)


class Decision(Selection):
    action: Literal["approved","rejected","further_review"]
    note: str = Field("",max_length=1200)


@router.get("")
def list_contributions(request: Request, status: Literal["pending_verification","verified","submitted","approved","rejected","further_review"] | None = None,
                       offset: int = Query(0,ge=0), search: str = Query("",max_length=160),
                       label: str = Query("", max_length=40), region: str = Query("",max_length=120)):
    owner = researcher(request)
    with studio(request).connect() as db:
        db.execute("BEGIN")
        conditions = f"""FROM research_contributions c JOIN single_review_patches p USING(patch_id)
            WHERE (? IS NULL OR c.owner_id=?) AND (? IS NULL OR ({STATUS})=?)
            AND instr(lower(p.patch_id || ' ' || coalesce(p.filename,'')),lower(?))>0
            AND (?='' OR coalesce(p.human_verified_label,p.candidate_label,'')=?)
            AND instr(lower(coalesce(json_extract(p.metadata,'$.seed_area'),json_extract(p.metadata,'$.site'),'')),lower(?))>0"""
        args = (owner,owner,status,status,search.strip(),label,label,region.strip())
        rows = db.execute(f"""SELECT p.patch_id,p.job,p.latitude,p.longitude,p.created,p.human_verified_label,p.candidate_label,
            json_extract(p.ai,'$.label') AS ai_label,p.review_status,p.reviewer,c.owner_id,c.updated_at,c.decision_note,
            {STATUS} AS status {conditions} ORDER BY c.updated_at DESC,p.patch_id LIMIT 24 OFFSET ?""", (*args,offset))
        return {"rows":[dict(row) for row in rows],"total":db.execute("SELECT count(*) " + conditions,args).fetchone()[0]}


@router.post("/submit")
def submit(selection: Selection, request: Request):
    owner = researcher(request)
    if not owner:
        raise HTTPException(403,"Sign in to the Researcher account that collected these patches.")
    ids = set(selection.ids)
    store = studio(request)
    with store.connect(write=True) as db:
        result = db.execute("""UPDATE research_contributions SET status='submitted',updated_at=?,decision_note=NULL,decided_by=NULL
            WHERE owner_id=? AND status IN ('staged','rejected','further_review')
            AND patch_id IN (SELECT value FROM json_each(?))
            AND patch_id IN (SELECT patch_id FROM single_label_annotations WHERE review_status='Accepted' AND human_verified_label IS NOT NULL)""",
            (now(),owner,encode(sorted(ids))))
        if result.rowcount != len(ids):
            raise HTTPException(409,"Select only your verified patches that are eligible for submission.")
        enqueue(db, "contribution_submitted", request.state.staff, len(ids))
    attempt_delivery(store, staff_store(request))
    return {"updated":len(ids)}


@router.post("/decide")
def decide(decision: Decision, request: Request, actor=Depends(administrator)):
    if decision.action != "approved" and not decision.note.strip():
        raise HTTPException(422,"Enter a decision reason.")
    ids = sorted(set(decision.ids))
    store = studio(request)
    with store.connect(write=True) as db:
        eligible = """WHERE status='submitted' AND patch_id IN (SELECT value FROM json_each(?))
            AND patch_id IN (SELECT patch_id FROM single_label_annotations WHERE review_status='Accepted' AND human_verified_label IS NOT NULL)"""
        rows = db.execute("SELECT owner_id FROM research_contributions " + eligible, (encode(ids),)).fetchall()
        if len(rows) != len(ids):
            raise HTTPException(409,"One or more selected submissions already changed. Refresh the list.")
        db.execute("UPDATE research_contributions SET status=?,updated_at=?,decided_by=?,decision_note=? " + eligible,
                   (decision.action, now(), actor["id"], decision.note.strip(), encode(ids)))
        affected = {}
        for row in rows:
            affected[row["owner_id"]] = affected.get(row["owner_id"],0) + 1
        enqueue(db, "contribution_decided", actor, len(ids), recipients=affected,
                decision=decision.action, note=decision.note.strip())
    attempt_delivery(store, staff_store(request))
    return {"updated":len(rows)}
