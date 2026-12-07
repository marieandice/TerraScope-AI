"""Local staff identities, password verification and revocable sessions."""

import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from time import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.routing import APIRoute

from .config import FRONTEND, data_home
from .mysql_store import mysql_config, mysql_connection

COOKIE = "terrascope_staff"
HASHER = PasswordHasher()
DUMMY_HASH = HASHER.hash(secrets.token_urlsafe(32))
READ_METHODS = {"GET", "HEAD", "OPTIONS"}
PUBLIC_USER = "id,username,email,full_name,role,is_active,created_at,updated_at,last_login,account_status"
PHOTO_VERSION = "(SELECT version FROM staff_profile_photos WHERE user_id=u.id) AS photo_version"
NEW_APPLICATION_TITLE = "New Researcher Application"
NEW_APPLICATION_MESSAGE = "An applicant has requested researcher access to TerraScope AI."
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
 id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
 email TEXT NOT NULL UNIQUE COLLATE NOCASE, full_name TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('administrator','reviewer')),
 is_active INTEGER NOT NULL CHECK(is_active IN (0,1)),
 password_hash TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_login TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
 token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 csrf TEXT NOT NULL, expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS staff_profile_photos (
 user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 image BLOB NOT NULL, version TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS staff_session_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS resets (
 code_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
 expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
 id INTEGER PRIMARY KEY, user_id TEXT, username TEXT, action TEXT NOT NULL,
 resource TEXT, patch_id TEXT, status TEXT NOT NULL, timestamp TEXT NOT NULL, details TEXT
);
CREATE INDEX IF NOT EXISTS staff_activity_user ON activity(user_id,id DESC);
CREATE INDEX IF NOT EXISTS staff_activity_resource ON activity(resource,id)
 WHERE action IN ('collection_started','dataset_exported','offline_review_exported');
CREATE UNIQUE INDEX IF NOT EXISTS staff_activity_analysis_unique ON activity(user_id,action,resource)
 WHERE action IN ('analysis_completed','analysis_report_exported');
CREATE UNIQUE INDEX IF NOT EXISTS staff_activity_workspace_exports_unique ON activity(user_id,action,resource)
 WHERE action IN ('analysis_json_exported','analysis_geojson_exported');
CREATE INDEX IF NOT EXISTS staff_analysis_activity_resource ON activity(resource,user_id)
 WHERE action='analysis_completed';
CREATE TABLE IF NOT EXISTS workspace_analyses (
 owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, id TEXT NOT NULL,
 saved_at TEXT NOT NULL, summary TEXT NOT NULL, details TEXT NOT NULL, assets TEXT NOT NULL,
 PRIMARY KEY(owner_id,id)
);
CREATE INDEX IF NOT EXISTS workspace_analyses_latest ON workspace_analyses(owner_id,saved_at DESC,id);
CREATE TABLE IF NOT EXISTS workspace_inference (
 owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, id TEXT NOT NULL,
 source_sha256 TEXT, PRIMARY KEY(owner_id,id)
);
CREATE TABLE IF NOT EXISTS workspace_legacy_receipts (
 owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 analysis_id TEXT NOT NULL, PRIMARY KEY(owner_id,analysis_id)
);
CREATE TABLE IF NOT EXISTS workspace_uploads (
 owner_id TEXT NOT NULL, analysis_id TEXT NOT NULL, filename TEXT NOT NULL, image BLOB NOT NULL,
 PRIMARY KEY(owner_id,analysis_id),
 FOREIGN KEY(owner_id,analysis_id) REFERENCES workspace_analyses(owner_id,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS workspace_places (
 owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, id TEXT NOT NULL,
 label TEXT NOT NULL, notes TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL,
 bounds TEXT, updated_at TEXT NOT NULL, PRIMARY KEY(owner_id,id)
);
CREATE INDEX IF NOT EXISTS workspace_places_latest ON workspace_places(owner_id,updated_at DESC,id);
CREATE TABLE IF NOT EXISTS attempts (
 bucket TEXT NOT NULL, attempted_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS staff_attempt_bucket ON attempts(bucket,attempted_at);
CREATE INDEX IF NOT EXISTS staff_attempt_time ON attempts(attempted_at);
CREATE TABLE IF NOT EXISTS reviewer_applications (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE REFERENCES users(id),
 organization TEXT NOT NULL, reason TEXT NOT NULL, experience TEXT NOT NULL,
 submitted_at TEXT NOT NULL, agreement_version TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS reviewer_application_submitted ON reviewer_applications(submitted_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS reviewer_status_history (
 id INTEGER PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
 actor_id TEXT NOT NULL REFERENCES users(id), actor_name TEXT NOT NULL,
 action TEXT NOT NULL, previous_status TEXT, status TEXT NOT NULL,
 recorded_at TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS reviewer_status_by_user ON reviewer_status_history(user_id,id DESC);
CREATE TABLE IF NOT EXISTS staff_notifications (
 id INTEGER PRIMARY KEY, recipient_user_id TEXT NOT NULL REFERENCES users(id),
 type TEXT NOT NULL, title TEXT NOT NULL, message TEXT NOT NULL,
 application_id TEXT REFERENCES reviewer_applications(id), created_at TEXT NOT NULL, read_at TEXT
);
CREATE INDEX IF NOT EXISTS staff_notifications_recipient ON staff_notifications(recipient_user_id,id DESC);
CREATE INDEX IF NOT EXISTS staff_notifications_unread ON staff_notifications(recipient_user_id) WHERE read_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS staff_notifications_new_application
 ON staff_notifications(recipient_user_id,application_id) WHERE type='application_received';
CREATE TABLE IF NOT EXISTS delivered_contribution_events (id TEXT PRIMARY KEY);
"""


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(value):
    return sha256(value.encode()).hexdigest()


def verify_password(password, password_hash):
    try:
        return HASHER.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


class StaffStore:
    def __init__(self, path=None):
        self.mysql = mysql_config() if path is None else None
        self.path = Path(path or os.getenv("TERRASCOPE_AUTH_DB") or data_home() / "staff" / "auth.sqlite3").expanduser().resolve()
        if self.path.is_relative_to(FRONTEND.resolve()):
            raise ValueError("Place the staff database outside the public frontend directory.")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.session_seconds = int(os.getenv("TERRASCOPE_SESSION_HOURS", "12")) * 3600
        self.remember_seconds = int(os.getenv("TERRASCOPE_REMEMBER_DAYS", "14")) * 86400
        if not 3600 <= self.session_seconds <= 86400 or not 86400 <= self.remember_seconds <= 30 * 86400:
            raise ValueError("Set session hours to 1–24 and remember days to 1–30.")
        if self.mysql:
            with self.connect() as db:
                db.execute("SELECT id FROM write_lock WHERE id=1").fetchone()
            return
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        with self.connect(write=True) as db:
            if "account_status" not in {row["name"] for row in db.execute("PRAGMA table_info(users)")}:
                db.execute("""ALTER TABLE users ADD COLUMN account_status TEXT NOT NULL DEFAULT 'APPROVED'
                    CHECK(account_status IN ('PENDING','APPROVED','REJECTED','SUSPENDED'))""")
                db.execute("UPDATE users SET account_status='SUSPENDED' WHERE role='reviewer' AND is_active=0")
            if "access" not in {row["name"] for row in db.execute("PRAGMA table_info(sessions)")}:
                db.execute("""ALTER TABLE sessions ADD COLUMN access TEXT NOT NULL DEFAULT 'staff'
                    CHECK(access IN ('staff','application'))""")

    @contextmanager
    def connect(self, write=False):
        if self.mysql:
            with mysql_connection(self.mysql, "staff", write=write) as db:
                yield db
            return
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def admit(self, request, identifier, purpose):
        address = request.client.host if request.client else "unknown"
        address_limit, identifier_limit = (8, 4) if purpose == "register" else (30, 8)
        buckets = ((digest(f"{purpose}:ip:{address}"), address_limit),
                   (digest(f"{purpose}:account:{identifier.casefold()}"), identifier_limit))
        current = int(time())
        with self.connect(write=True) as db:
            db.execute("DELETE FROM attempts WHERE attempted_at <= ?", (current - 900,))
            if any(db.execute("SELECT count(*) FROM attempts WHERE bucket=?", (bucket,)).fetchone()[0] >= limit
                   for bucket, limit in buckets):
                raise HTTPException(429, "Too many attempts. Try again in 15 minutes.", headers={"Retry-After": "900"})
            db.executemany("INSERT INTO attempts VALUES(?,?)", [(bucket, current) for bucket, _ in buckets])
        return buckets[-1][0]

    def account(self, db, user_id):
        row = db.execute(f"SELECT {PUBLIC_USER},{PHOTO_VERSION} FROM users u WHERE u.id=?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Staff account not found.")
        return dict(row)

    def create_account(self, db, fields, password_hash, *, pending=False):
        user_id, stamp = secrets.token_hex(16), timestamp()
        role, status = ("reviewer", "PENDING") if pending else (fields.role, "APPROVED")
        try:
            db.execute("""INSERT INTO users(id,username,email,full_name,role,is_active,password_hash,created_at,updated_at,account_status)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (user_id, fields.username, fields.email, fields.full_name, role, int(not pending), password_hash, stamp, stamp, status))
        except sqlite3.IntegrityError as error:
            raise HTTPException(409, "That username or email is already in use.") from error
        if role == "administrator":
            self.backfill_application_notifications(db, user_id)
        return self.account(db, user_id)

    def backfill_application_notifications(self, db, administrator_id):
        db.execute("""INSERT OR IGNORE INTO staff_notifications(recipient_user_id,type,title,message,application_id,created_at)
            SELECT ?,'application_received',?,?,a.id,a.submitted_at FROM reviewer_applications a JOIN users u ON u.id=a.user_id
            WHERE u.account_status='PENDING'""", (administrator_id, NEW_APPLICATION_TITLE, NEW_APPLICATION_MESSAGE))

    def session(self, token):
        if not token or len(token) != 43 or not token.isascii():
            return None
        with self.connect() as db:
            columns = ",".join(f"u.{name}" for name in PUBLIC_USER.split(","))
            row = db.execute(f"""SELECT {columns},{PHOTO_VERSION},s.csrf,s.expires_at,s.access FROM sessions s
                JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?
                AND ((s.access='staff' AND u.is_active=1 AND u.account_status='APPROVED')
                     OR (s.access='application' AND u.role='reviewer'))""",
                             (digest(token), int(time()))).fetchone()
        if row:
            user = dict(row)
            return {"csrf": user.pop("csrf"), "expires_at": user.pop("expires_at"), "access": user.pop("access"), "user": user}
        return None

    def log(self, action, actor=None, *, resource=None, patch_id=None, status="success", details=None, db=None):
        data = (actor.get("id") if actor else None, actor.get("username") if actor else None,
                action, resource, patch_id, status, timestamp(), details)
        query = """INSERT INTO activity(user_id,username,action,resource,patch_id,status,timestamp,details)
                   VALUES(?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING"""
        if db is not None:
            return db.execute(query, data).rowcount
        else:
            with self.connect(write=True) as connection:
                return connection.execute(query, data).rowcount

    @staticmethod
    def notify(db, user_id, kind, title, message, application_id=None):
        db.execute("""INSERT INTO staff_notifications(recipient_user_id,type,title,message,application_id,created_at)
            VALUES(?,?,?,?,?,?)""", (user_id, kind, title, message, application_id, timestamp()))


def staff_store(request):
    return request.app.state.staff_store


def optional_staff(request: Request):
    token = request.cookies.get(COOKIE)
    store = getattr(request.app.state, "staff_store", None)
    session = store.session(token) if token and store else None
    check_account_context(request, session)
    if session and session["access"] == "staff":
        return session["user"]
    return None


def check_account_context(request, session):
    expected = request.headers.get("X-TerraScope-Account")
    actual = session["user"]["id"] if session else "guest"
    if expected is not None and expected != actual:
        raise HTTPException(409, "The active account changed. Reload TerraScope to continue.")


def private_cache_scope(request, actor):
    if actor:
        return "account", actor["id"]
    nonce = request.headers.get("X-TerraScope-Tab", "")
    return "guest", nonce[:64]


def set_session_cookie(response, request, token, lifetime=None):
    secure = request.url.scheme == "https" or os.getenv("TERRASCOPE_AUTH_SECURE_COOKIE") == "1"
    response.set_cookie(COOKIE, token, max_age=lifetime, httponly=True, secure=secure, samesite="strict", path="/")


def clear_session_cookie(response, request):
    set_session_cookie(response, request, "", 0)


def same_origin(request):
    origin = request.headers.get("origin")
    if (origin is not None and origin != f"{request.url.scheme}://{request.headers.get('host', '')}") or request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
        raise HTTPException(403, "Submit changes from the TerraScope site.")


def signed_session(request: Request):
    session = staff_store(request).session(request.cookies.get(COOKIE))
    if not session:
        raise HTTPException(401, "Your staff session has expired. Sign in to continue.")
    check_account_context(request, session)
    if request.method not in READ_METHODS:
        same_origin(request)
        provided = request.headers.get("x-terrascope-csrf", "")
        if not compare_digest(session["csrf"].encode(), provided.encode()):
            raise HTTPException(403, "The session could not verify this request. Refresh and try again.")
    return session


def staff_session(request: Request, session=Depends(signed_session)):
    user = session["user"]
    if session["access"] != "staff" or user["account_status"] != "APPROVED" or not user["is_active"]:
        raise HTTPException(403, "Approved staff access is required. Check your researcher application status.")
    request.state.staff = user
    return session


def administrator(session=Depends(staff_session)):
    if session["user"]["role"] != "administrator":
        raise HTTPException(403, "Administrator access is required.")
    return session["user"]


REVIEWER_ROUTES = {
    ("GET", "/api/studio/overview"), ("GET", "/api/studio/patches"),
    ("GET", "/api/studio/patches/{patch_id}/image"), ("GET", "/api/studio/patches/{patch_id}/reviews"),
    ("GET", "/api/studio/review-availability"), ("POST", "/api/studio/review"),
    ("POST", "/api/studio/review/{action}"), ("POST", "/api/studio/suggestions"),
    ("GET", "/api/studio/jobs/{job}"), ("GET", "/api/studio/jobs/{job}/events"),
    ("POST", "/api/studio/plan"), ("POST", "/api/studio/jobs"), ("GET", "/api/studio/jobs"),
    ("GET", "/api/studio/collection-progress"), ("GET", "/api/studio/collection-history"),
    ("GET", "/api/studio/collection-history.csv"), ("GET", "/api/studio/coverage"),
    ("GET", "/api/studio/corridors"), ("POST", "/api/studio/areas/import"),
    ("POST", "/api/studio/jobs/{job}/{action}"), ("GET", "/api/studio/jobs/{job}/artifact"),
    ("POST", "/api/studio/export-jobs"), ("GET", "/api/studio/export/{kind}"),
    ("GET", "/api/studio/offline/review-batches"), ("GET", "/api/studio/offline/history"),
    ("POST", "/api/studio/offline/exports"), ("POST", "/api/studio/offline/exports/{batch}/release"),
    ("GET", "/api/studio/offline/exports/{batch}/manifest"), ("POST", "/api/studio/offline/imports"),
    ("GET", "/api/studio/offline/imports/{batch}"), ("POST", "/api/studio/offline/imports/{batch}/confirm"),
    ("POST", "/api/studio/offline/imports/{batch}/cancel"), ("POST", "/api/studio/offline/imports/{batch}/undo"),
    ("GET", "/api/studio/contributions"), ("POST", "/api/studio/contributions/submit"),
}


def studio_access(request: Request, session=Depends(staff_session)):
    user = session["user"]
    if user["role"] == "administrator":
        return
    if (request.method, request.scope["route"].path) not in REVIEWER_ROUTES:
        raise HTTPException(403, "Administrator access is required.")


STUDIO_ACTIONS = {
    "/api/studio/jobs": "collection_started",
    "/api/studio/jobs/{job}/{action}": "job_updated",
    "/api/studio/collection-history/archive": "collection_history_changed",
    "/api/studio/review": "image_verified",
    "/api/studio/review/{action}": "review_undone_or_redone",
    "/api/studio/suggestions": "ai_suggestions_started",
    "/api/studio/target/{count}": "studio_settings_changed",
    "/api/studio/review-targets": "studio_settings_changed",
    "/api/studio/export-jobs": "dataset_exported",
    "/api/studio/export/{kind}": "dataset_exported",
    "/api/studio/jobs/{job}/artifact": "dataset_downloaded",
    "/api/studio/offline/exports": "offline_review_exported",
    "/api/studio/offline/exports/{batch}/release": "offline_assignment_released",
    "/api/studio/offline/imports": "offline_review_imported",
    "/api/studio/offline/imports/{batch}/confirm": "offline_review_applied",
    "/api/studio/offline/imports/{batch}/undo": "offline_review_undone",
    "/api/studio/import": "dataset_imported",
    "/api/studio/split-jobs": "geographic_split_started",
    "/api/studio/split/{taxonomy}": "geographic_split_created",
}


class StaffStudioRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        action = STUDIO_ACTIONS.get(self.path)

        async def route(request):
            response = await handler(request)
            response.headers["Cache-Control"] = "private, no-store"
            if action and (request.method not in READ_METHODS or action in {"dataset_downloaded", "dataset_exported"}):
                await run_in_threadpool(
                    staff_store(request).log, getattr(request.state, "audit_action", action), request.state.staff,
                    resource=getattr(request.state, "audit_resource", request.url.path),
                    patch_id=getattr(request.state, "audit_patch", None),
                    details=getattr(request.state, "audit_details", None),
                )
            return response
        return route
