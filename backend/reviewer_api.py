"""Researcher applications, administrator decisions, and private notifications."""

import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, StringConstraints, model_validator

from .staff_api import DisplayName, Email, NoCacheRoute, Password, Username, public_form
from .staff_auth import (
    HASHER, NEW_APPLICATION_MESSAGE, NEW_APPLICATION_TITLE, administrator, signed_session, staff_store, timestamp,
)

router = APIRouter(prefix="/api/staff", tags=["Researcher applications"], route_class=NoCacheRoute)
AGREEMENT_VERSION = "reviewer-guidelines-1"
Status = Literal["PENDING", "APPROVED", "REJECTED", "SUSPENDED"]
DecisionName = Literal["approve", "reject", "reconsider", "suspend", "reactivate"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=150)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]

TRANSITIONS = {
    "approve": ("PENDING", "APPROVED", "Researcher application approved",
                "Your researcher application has been approved. You now have access to the TerraScope AI Dataset Studio."),
    "reject": ("PENDING", "REJECTED", "Researcher application rejected",
               "An administrator declined your researcher application. Sign in to view the decision."),
    "reconsider": ("REJECTED", "PENDING", "Researcher application reopened",
                   "An administrator has reopened your researcher application for review."),
    "suspend": ("APPROVED", "SUSPENDED", "Researcher access suspended",
                "Your researcher access has been suspended. Sign in to view your account status."),
    "reactivate": ("SUSPENDED", "APPROVED", "Researcher access reactivated",
                   "Your researcher access has been restored. Sign in to use Dataset Studio."),
}


class Registration(BaseModel):
    full_name: DisplayName
    username: Username
    email: Email
    password: Password
    confirm_password: Password
    organization: ShortText = ""
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    experience: LongText = ""
    agreed: Literal[True]

    @model_validator(mode="after")
    def matching_passwords(self):
        if self.password != self.confirm_password:
            raise ValueError("The passwords must match.")
        return self


class Decision(BaseModel):
    note: LongText = ""
    reason: LongText = ""


def record_history(db, user_id, actor, action, previous, status, stamp, *, note="", reason=""):
    db.execute("""INSERT INTO reviewer_status_history
        (user_id,actor_id,actor_name,action,previous_status,status,recorded_at,note,reason)
        VALUES(?,?,?,?,?,?,?,?,?)""", (user_id, actor["id"], actor["full_name"], action, previous, status, stamp, note, reason))


@router.post("/reviewer-registration", status_code=201, dependencies=[Depends(public_form)])
def register(payload: Registration, request: Request):
    store = staff_store(request)
    store.admit(request, payload.email, "register")
    hashed = HASHER.hash(payload.password)
    reference, stamp = "TR-" + secrets.token_hex(8).upper(), timestamp()
    with store.connect(write=True) as db:
        user = store.create_account(db, payload, hashed, pending=True)
        db.execute("""INSERT INTO reviewer_applications (id,user_id,organization,reason,experience,submitted_at,agreement_version)
            VALUES(?,?,?,?,?,?,?)""", (reference, user["id"], payload.organization, payload.reason,
                                      payload.experience, stamp, AGREEMENT_VERSION))
        record_history(db, user["id"], user, "submit", None, "PENDING", stamp)
        db.execute("""INSERT INTO staff_notifications (recipient_user_id,type,title,message,application_id,created_at)
            SELECT id,'application_received',?,?,?,? FROM users WHERE role='administrator'
            AND account_status='APPROVED' AND is_active=1""", (NEW_APPLICATION_TITLE, NEW_APPLICATION_MESSAGE, reference, stamp))
        store.log("reviewer_application_submitted", user, resource=reference, db=db)
    return {"id": reference, "submitted_at": stamp, "account_status": "PENDING"}


APPLICATION_COLUMNS = "a.id,a.user_id,u.full_name,u.username,u.email,a.organization,a.submitted_at,u.account_status"
APPLICATION_JOIN = " FROM reviewer_applications a JOIN users u ON u.id=a.user_id"


@router.get("/reviewer-applications")
def applications(request: Request, status: Status | None = None, search: str = Query("", max_length=254),
                 sort: Literal["recent", "oldest", "name"] = "recent", offset: int = Query(0, ge=0),
                 _actor=Depends(administrator)):
    clauses, args = [], []
    if status:
        clauses.append("u.account_status=?")
        args.append(status)
    if search.strip():
        term = search.strip().lower()
        clauses.append("(" + " OR ".join(f"instr(lower({name}),?)>0" for name in
                                         ("a.id", "u.full_name", "u.username", "u.email", "a.organization")) + ")")
        args.extend([term] * 5)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    order = {"recent": "a.submitted_at DESC,a.id DESC", "oldest": "a.submitted_at,a.id",
             "name": "u.full_name COLLATE NOCASE,a.id"}[sort]
    with staff_store(request).connect() as db:
        db.execute("BEGIN")
        counts = dict.fromkeys(("PENDING", "APPROVED", "REJECTED", "SUSPENDED"), 0)
        counts.update(dict(db.execute("SELECT u.account_status,count(*)" + APPLICATION_JOIN + " GROUP BY u.account_status")))
        counts["total"] = sum(counts.values())
        total = db.execute("SELECT count(*)" + APPLICATION_JOIN + where, args).fetchone()[0]
        rows = db.execute("SELECT " + APPLICATION_COLUMNS + APPLICATION_JOIN + where +
                          f" ORDER BY {order} LIMIT 25 OFFSET ?", (*args, offset))
        return {"counts": counts, "total": total, "rows": [dict(row) for row in rows]}


@router.get("/reviewer-applications/{reference}")
def application_details(reference: str, request: Request, _actor=Depends(administrator)):
    with staff_store(request).connect() as db:
        db.execute("BEGIN")
        row = db.execute("SELECT " + APPLICATION_COLUMNS + ",a.reason,a.experience,a.agreement_version" +
                         APPLICATION_JOIN + " WHERE a.id=?", (reference,)).fetchone()
        if row is None:
            raise HTTPException(404, "Researcher application not found.")
        history = db.execute("""SELECT actor_id,actor_name,action,previous_status,status,recorded_at,note,reason
            FROM reviewer_status_history WHERE user_id=? ORDER BY id DESC""", (row["user_id"],))
        return {**dict(row), "history": [dict(event) for event in history]}


def apply_decision(store, db, user_id, reference, action, decision, actor):
    user = store.account(db, user_id)
    if user["role"] != "reviewer" or user_id == actor["id"]:
        raise HTTPException(403, "This decision can only be made for another researcher account.")
    previous, status, title, message = TRANSITIONS[action]
    if user["account_status"] != previous:
        raise HTTPException(409, "The researcher's status has changed. Refresh and try again.")
    if action in {"reject", "suspend"} and not decision.reason:
        raise HTTPException(422, "Enter a reason for this decision.")
    stamp = timestamp()
    db.execute("UPDATE users SET account_status=?,is_active=?,updated_at=? WHERE id=?",
               (status, int(status == "APPROVED"), stamp, user_id))
    if status == "SUSPENDED":
        db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        db.execute("DELETE FROM resets WHERE user_id=?", (user_id,))
    if action in {"approve", "reject"}:
        db.execute("""UPDATE staff_notifications SET read_at=coalesce(read_at,?)
            WHERE recipient_user_id=? AND application_id=? AND type='application_received'""",
                   (stamp, actor["id"], reference))
    record_history(db, user_id, actor, action, previous, status, stamp, note=decision.note, reason=decision.reason)
    db.execute("""INSERT INTO staff_notifications (recipient_user_id,type,title,message,application_id,created_at)
        VALUES(?,?,?,?,?,?)""", (user_id, "reviewer_" + action, title, message, reference, stamp))
    store.log("reviewer_" + action, actor, resource=reference or user_id, details=f"{previous} to {status}", db=db)
    return {"id": reference, "account_status": status, "reviewed_at": stamp}


@router.post("/reviewer-applications/{reference}/{action}")
def decide_application(reference: str, action: DecisionName, decision: Decision, request: Request, actor=Depends(administrator)):
    store = staff_store(request)
    with store.connect(write=True) as db:
        row = db.execute("SELECT user_id FROM reviewer_applications WHERE id=?", (reference,)).fetchone()
        if row is None:
            raise HTTPException(404, "Researcher application not found.")
        return apply_decision(store, db, row["user_id"], reference, action, decision, actor)


@router.post("/users/{user_id}/reviewer-access/{action}")
def reviewer_access(user_id: str, action: Literal["suspend", "reactivate"], decision: Decision, request: Request,
                    actor=Depends(administrator)):
    store = staff_store(request)
    with store.connect(write=True) as db:
        application = db.execute("SELECT id FROM reviewer_applications WHERE user_id=?", (user_id,)).fetchone()
        return apply_decision(store, db, user_id, application["id"] if application else None, action, decision, actor)


@router.get("/reviewer-status")
def reviewer_status(request: Request, session=Depends(signed_session)):
    user = session["user"]
    if user["role"] != "reviewer":
        raise HTTPException(403, "Only researchers have a researcher application status.")
    store = staff_store(request)
    with store.connect() as db:
        db.execute("BEGIN")
        account = store.account(db, user["id"])
        application = db.execute("SELECT id,submitted_at FROM reviewer_applications WHERE user_id=?", (user["id"],)).fetchone()
        decision = db.execute("""SELECT status,recorded_at,reason FROM reviewer_status_history
            WHERE user_id=? AND action<>'submit' ORDER BY id DESC LIMIT 1""", (user["id"],)).fetchone()
        result = {**(dict(application) if application else {"id":None, "submitted_at":None}),
                  "account_status": account["account_status"]}
        matching = decision and decision["status"] == account["account_status"]
        if matching:
            result["reviewed_at"] = decision["recorded_at"]
        if matching and account["account_status"] in {"REJECTED", "SUSPENDED"}:
            result["reason"] = decision["reason"]
        return result


@router.get("/notifications")
def notifications(request: Request, offset: int = Query(0, ge=0), unread_only: bool = False,
                  session=Depends(signed_session)):
    user = session["user"]
    where = " WHERE n.recipient_user_id=?" + (" AND n.read_at IS NULL" if unread_only else "")
    with staff_store(request).connect() as db:
        db.execute("BEGIN")
        unread = db.execute("SELECT count(*) FROM staff_notifications n WHERE n.recipient_user_id=? AND n.read_at IS NULL",
                            (user["id"],)).fetchone()[0]
        total = db.execute("SELECT count(*) FROM staff_notifications n" + where, (user["id"],)).fetchone()[0]
        rows = db.execute("""SELECT n.id,n.type,n.title,n.message,n.application_id,n.created_at,n.read_at,
            CASE WHEN n.type='application_received' THEN applicant.full_name END AS applicant_name
            FROM staff_notifications n LEFT JOIN reviewer_applications a ON a.id=n.application_id
            LEFT JOIN users applicant ON applicant.id=a.user_id""" + where + " ORDER BY n.id DESC LIMIT 25 OFFSET ?",
                          (user["id"], offset))
        notices = [dict(row) for row in rows]
        for notice in notices:
            if notice["type"] == "application_received" or notice["type"].startswith("reviewer_"):
                for field in ("title", "message"):
                    notice[field] = notice[field].replace("Reviewer", "Researcher").replace("reviewer", "researcher")
        return {"unread": unread, "total": total, "rows": notices}


@router.get("/notifications/count")
def unread_notifications(request: Request, session=Depends(signed_session)):
    with staff_store(request).connect() as db:
        count = db.execute("SELECT count(*) FROM staff_notifications WHERE recipient_user_id=? AND read_at IS NULL",
                           (session["user"]["id"],)).fetchone()[0]
        return {"unread": count}


@router.post("/notifications/{notification_id}/read")
def read_notification(notification_id: int, request: Request, session=Depends(signed_session)):
    user_id = session["user"]["id"]
    with staff_store(request).connect(write=True) as db:
        result = db.execute("UPDATE staff_notifications SET read_at=coalesce(read_at,?) WHERE id=? AND recipient_user_id=?",
                            (timestamp(), notification_id, user_id))
        if not result.rowcount:
            raise HTTPException(404, "Notification not found.")
    return {"read": True}


@router.delete("/notifications/{notification_id}")
def delete_notification(notification_id: int, request: Request, session=Depends(signed_session)):
    with staff_store(request).connect(write=True) as db:
        result = db.execute("DELETE FROM staff_notifications WHERE id=? AND recipient_user_id=?",
                            (notification_id, session["user"]["id"]))
        if not result.rowcount:
            raise HTTPException(404, "Notification not found.")
    return {"deleted": True}
