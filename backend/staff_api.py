"""FastAPI endpoints for staff login, account administration and audit history."""

import json
import secrets
import sqlite3
from datetime import date
from io import BytesIO
from time import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, StringConstraints

from .config import MAX_IMAGE_PIXELS, PROFILE_PHOTO_MAX_BYTES
from .staff_auth import (
    COOKIE, DUMMY_HASH, HASHER, PUBLIC_USER, administrator, clear_session_cookie, digest,
    same_origin, set_session_cookie, signed_session, staff_session, staff_store, timestamp, verify_password,
)


class NoCacheRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def route(request):
            try:
                response = await handler(request)
            except RequestValidationError as error:
                detail = [{key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()]
                raise HTTPException(422, detail) from None
            response.headers["Cache-Control"] = "private, no-store"
            return response
        return route


router = APIRouter(prefix="/api/staff", tags=["Staff"], route_class=NoCacheRoute)
Role = Literal["administrator", "reviewer"]
Password = Annotated[str, StringConstraints(min_length=12, max_length=128)]
Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=48, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]+$")]
Email = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00-\x1f\x7f]+$")]


class Login(BaseModel):
    identifier: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)
    role: Role | None = None
    remember: bool = False


class Account(BaseModel):
    username: Username
    email: Email
    full_name: DisplayName
    role: Role = "reviewer"


class NewAccount(Account):
    password: Password


class UpdateAccount(Account):
    is_active: bool


class Profile(BaseModel):
    full_name: DisplayName


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: Password
    confirm_password: Password | None = None


class PasswordReset(BaseModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")]
    new_password: Password


def public_form(request: Request):
    same_origin(request)
    if request.headers.get("x-terrascope-auth") != "1":
        raise HTTPException(403, "Submit this form from the TerraScope site.")


def invalid_login():
    return HTTPException(401, "The email, username or password is incorrect.")


@router.get("/session")
def current_session(request: Request, response: Response):
    session = staff_store(request).session(request.cookies.get(COOKIE))
    if session is None and request.cookies.get(COOKIE):
        clear_session_cookie(response, request)
    return session or {"user": None}


@router.post("/login", dependencies=[Depends(public_form)])
def login(payload: Login, request: Request, response: Response):
    store = staff_store(request)
    identifier = payload.identifier.strip()
    try:
        bucket = store.admit(request, identifier, "login")
    except HTTPException:
        store.log("login", status="rate_limited")
        raise
    with store.connect() as db:
        row = db.execute("SELECT * FROM users WHERE email=? OR username=?", (identifier, identifier)).fetchone()
    account = dict(row) if row else None
    valid = verify_password(payload.password, account["password_hash"] if account else DUMMY_HASH)
    if not account or not valid:
        store.log("login", account, status="invalid_credentials")
        raise invalid_login()
    if account["role"] == "administrator" and not account["is_active"]:
        store.log("login", account, status="disabled")
        raise HTTPException(403, "This staff account is disabled. Contact an administrator.")
    if payload.role is not None and account["role"] != payload.role:
        store.log("login", account, status="role_mismatch")
        raise HTTPException(403, "Sign in with your email or username and password.")

    access = "staff" if account["is_active"] and account["account_status"] == "APPROVED" else "application"
    duration = store.remember_seconds if payload.remember else store.session_seconds
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    ends = int(time()) + duration
    upgraded = HASHER.hash(payload.password) if HASHER.check_needs_rehash(account["password_hash"]) else account["password_hash"]
    with store.connect(write=True) as db:
        unchanged = db.execute("""SELECT 1 FROM users WHERE id=? AND is_active=? AND role=?
            AND password_hash=? AND account_status=?""",
                               (account["id"], account["is_active"], account["role"], account["password_hash"], account["account_status"])).fetchone()
        if not unchanged:
            raise invalid_login()
        db.execute("DELETE FROM sessions WHERE expires_at <= ? OR token_hash=?", (int(time()), digest(request.cookies.get(COOKIE, ""))))
        db.execute("DELETE FROM attempts WHERE bucket=?", (bucket,))
        db.execute("UPDATE users SET last_login=?,password_hash=? WHERE id=?", (timestamp(), upgraded, account["id"]))
        db.execute("INSERT INTO sessions(token_hash,user_id,csrf,expires_at,access) VALUES(?,?,?,?,?)",
                   (digest(token), account["id"], csrf, ends, access))
        store.log("login", account, details=access, db=db)
        user = store.account(db, account["id"])
    set_session_cookie(response, request, token, duration if payload.remember else None)
    return {"user": user, "csrf": csrf, "expires_at": ends, "access": access}


@router.post("/logout")
def logout(request: Request, response: Response, session=Depends(signed_session)):
    store = staff_store(request)
    with store.connect(write=True) as db:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(request.cookies[COOKIE]),))
        store.log("logout", session["user"], db=db)
    clear_session_cookie(response, request)
    return {"user": None}


@router.patch("/profile")
def profile(payload: Profile, request: Request, session=Depends(staff_session)):
    store, user = staff_store(request), session["user"]
    with store.connect(write=True) as db:
        db.execute("UPDATE users SET full_name=?,updated_at=? WHERE id=?", (payload.full_name, timestamp(), user["id"]))
        store.log("profile_updated", user, db=db)
        return store.account(db, user["id"])


@router.get("/profile/photo", response_class=Response, responses={200: {"content": {"image/webp": {}}}})
def get_profile_photo(request: Request, session=Depends(staff_session)):
    with staff_store(request).connect() as db:
        row = db.execute("SELECT image FROM staff_profile_photos WHERE user_id=?", (session["user"]["id"],)).fetchone()
    if row is None:
        raise HTTPException(404, "No profile photo has been saved.", headers={"Cache-Control": "private, no-store"})
    return Response(row["image"], media_type="image/webp")


def prepare_profile_photo(photo, center_x, center_y, zoom):
    contents = photo.file.read(PROFILE_PHOTO_MAX_BYTES + 1)
    if len(contents) > PROFILE_PHOTO_MAX_BYTES:
        raise HTTPException(413, "Choose a profile photo of 5 MB or less.")
    output = BytesIO()
    try:
        with Image.open(BytesIO(contents), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise HTTPException(422, "Choose a profile photo of 50 megapixels or less.")
            image = ImageOps.exif_transpose(source)
            width, height = image.size
            side = max(1, int(min(width, height) / zoom + 0.5))
            left = max(0, min(width - side, int(width * center_x - side / 2 + 0.5)))
            top = max(0, min(height - side, int(height * center_y - side / 2 + 0.5)))
            crop = image.crop((left, top, left + side, top + side))
            mode = "RGBA" if crop.has_transparency_data else "RGB"
            crop.convert(mode).resize((256, 256), Image.Resampling.LANCZOS).save(output, "WEBP", quality=85)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "Choose a readable JPG, PNG or WebP image.") from error
    return output.getvalue()


@router.put("/profile/photo")
def save_profile_photo(
    request: Request,
    photo: Annotated[UploadFile, File()],
    center_x: Annotated[float, Form(ge=0, le=1)] = 0.5,
    center_y: Annotated[float, Form(ge=0, le=1)] = 0.5,
    zoom: Annotated[float, Form(ge=1, le=4)] = 1,
    session=Depends(staff_session),
):
    image = prepare_profile_photo(photo, center_x, center_y, zoom)
    store, user = staff_store(request), session["user"]
    with store.connect(write=True) as db:
        if not store.mysql:
            db.execute("PRAGMA secure_delete=ON")
        db.execute("""INSERT INTO staff_profile_photos(user_id,image,version) VALUES(?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET image=excluded.image,version=excluded.version""",
                   (user["id"], image, secrets.token_hex(16)))
        store.log("profile_photo_saved", user, db=db)
        return store.account(db, user["id"])


@router.delete("/profile/photo")
def remove_profile_photo(request: Request, session=Depends(staff_session)):
    store, user = staff_store(request), session["user"]
    with store.connect(write=True) as db:
        if not store.mysql:
            db.execute("PRAGMA secure_delete=ON")
        if db.execute("DELETE FROM staff_profile_photos WHERE user_id=?", (user["id"],)).rowcount:
            store.log("profile_photo_removed", user, db=db)
        return store.account(db, user["id"])


def replace_password(db, user_id, password_hash):
    db.execute("UPDATE users SET password_hash=?,updated_at=? WHERE id=?", (password_hash, timestamp(), user_id))
    db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    db.execute("DELETE FROM resets WHERE user_id=?", (user_id,))


@router.post("/password")
def change_password(payload: PasswordChange, request: Request, response: Response, session=Depends(staff_session)):
    if payload.confirm_password is not None and payload.confirm_password != payload.new_password:
        raise HTTPException(422, "The new passwords must match.")
    store, user = staff_store(request), session["user"]
    bucket = store.admit(request, user["id"], "change_password")
    with store.connect() as db:
        old_hash = db.execute("SELECT password_hash FROM users WHERE id=?", (user["id"],)).fetchone()[0]
    if not verify_password(payload.current_password, old_hash):
        raise HTTPException(400, "The current password is incorrect.")
    password_hash = HASHER.hash(payload.new_password)
    with store.connect(write=True) as db:
        if not db.execute("SELECT 1 FROM users WHERE id=? AND password_hash=? AND is_active=1", (user["id"], old_hash)).fetchone():
            raise HTTPException(409, "The account changed. Sign in again.")
        replace_password(db, user["id"], password_hash)
        db.execute("DELETE FROM attempts WHERE bucket=?", (bucket,))
        store.log("password_changed", user, db=db)
    clear_session_cookie(response, request)
    return {"user": None}


@router.post("/reset", dependencies=[Depends(public_form)])
def redeem_reset(payload: PasswordReset, request: Request, response: Response):
    store = staff_store(request)
    store.admit(request, payload.code, "reset")
    hashed_code = digest(payload.code)
    query = """SELECT user_id FROM resets JOIN users ON users.id=resets.user_id
        WHERE code_hash=? AND expires_at>? AND (is_active=1 OR role='reviewer')"""
    with store.connect() as db:
        exists = db.execute(query, (hashed_code, int(time()))).fetchone()
    if not exists:
        raise HTTPException(400, "This reset code is invalid or expired. Ask your administrator for a new one.")
    password_hash = HASHER.hash(payload.new_password)
    with store.connect(write=True) as db:
        record = db.execute(query, (hashed_code, int(time()))).fetchone()
        if not record:
            raise HTTPException(400, "This reset code is invalid or expired. Ask your administrator for a new one.")
        user = store.account(db, record["user_id"])
        replace_password(db, user["id"], password_hash)
        store.log("password_reset_completed", user, db=db)
    clear_session_cookie(response, request)
    return {"updated": True}


class ImagerySetting(BaseModel):
    action: Literal["saved", "removed"]


@router.post("/imagery-settings")
def imagery_settings(payload: ImagerySetting, request: Request, actor=Depends(administrator)):
    staff_store(request).log("system_settings_changed", actor, resource="imagery settings", details=payload.action)
    return {"logged": True}


@router.get("/users")
def users(request: Request, search: str = Query("", max_length=254), role: Role | None = None,
          status: Literal["active", "inactive"] | None = None, offset: int = Query(0, ge=0), _actor=Depends(administrator)):
    store = staff_store(request)
    clauses, args = [], []
    if search.strip():
        term = search.strip().casefold()
        clauses.append("(instr(lower(username),?) OR instr(lower(email),?) OR instr(lower(full_name),?))")
        args.extend((term, term, term))
    if role:
        clauses.append("role=?")
        args.append(role)
    if status:
        clauses.append("is_active=?")
        args.append(int(status == "active"))
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with store.connect() as db:
        counts = dict(db.execute("""SELECT count(*) AS total,
            count(*) FILTER(WHERE role='administrator' AND is_active=1) AS administrators,
            count(*) FILTER(WHERE role='reviewer' AND is_active=1) AS reviewers,
            count(*) FILTER(WHERE is_active=0) AS inactive FROM users""").fetchone())
        total = db.execute("SELECT count(*) FROM users" + where, args).fetchone()[0]
        rows = db.execute(f"""SELECT {PUBLIC_USER},
            EXISTS(SELECT 1 FROM reviewer_applications a WHERE a.user_id=users.id) AS has_application
            FROM users{where} ORDER BY username,id LIMIT 50 OFFSET ?""", (*args, offset))
        return {"counts": counts, "total": total, "users": [dict(row) for row in rows]}


@router.post("/users", status_code=201)
def add_user(payload: NewAccount, request: Request, actor=Depends(administrator)):
    store, password_hash = staff_store(request), HASHER.hash(payload.password)
    with store.connect(write=True) as db:
        user = store.create_account(db, payload, password_hash)
        store.log("account_created", actor, resource=user["id"], details=user["role"], db=db)
    return user


@router.put("/users/{user_id}")
def edit_user(user_id: str, payload: UpdateAccount, request: Request, actor=Depends(administrator)):
    store = staff_store(request)
    with store.connect(write=True) as db:
        before = store.account(db, user_id)
        security_changed = before["role"] != payload.role or bool(before["is_active"]) != payload.is_active
        if before["role"] == "reviewer" and security_changed:
            applied = db.execute("SELECT 1 FROM reviewer_applications WHERE user_id=?", (user_id,)).fetchone()
            if applied or before["account_status"] != "APPROVED" or not payload.is_active:
                raise HTTPException(409, "Use the researcher approval or access controls to change this account.")
        if payload.role == "reviewer" and not payload.is_active and before["role"] != "reviewer":
            raise HTTPException(409, "Activate the account before assigning the Researcher role.")
        if before["role"] == "administrator" and before["is_active"] and (payload.role != "administrator" or not payload.is_active):
            if db.execute("SELECT count(*) FROM users WHERE role='administrator' AND is_active=1").fetchone()[0] <= 1:
                raise HTTPException(409, "At least one administrator must stay active.")
        try:
            db.execute("""UPDATE users SET username=?,email=?,full_name=?,role=?,is_active=?,updated_at=? WHERE id=?""",
                       (payload.username, payload.email, payload.full_name, payload.role, payload.is_active, timestamp(), user_id))
        except sqlite3.IntegrityError as error:
            raise HTTPException(409, "That username or email is already in use.") from error
        if security_changed:
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            db.execute("DELETE FROM resets WHERE user_id=?", (user_id,))
            if payload.role == "administrator" and payload.is_active:
                store.backfill_application_notifications(db, user_id)
        change = json.dumps({"role": payload.role, "active": payload.is_active})
        store.log("permissions_changed" if security_changed else "account_updated", actor, resource=user_id, details=change, db=db)
        return store.account(db, user_id)


@router.post("/users/{user_id}/reset")
def issue_reset(user_id: str, request: Request, actor=Depends(administrator)):
    store = staff_store(request)
    code = secrets.token_urlsafe(32)
    expires = int(time()) + 1800
    with store.connect(write=True) as db:
        user = store.account(db, user_id)
        if not user["is_active"] and user["role"] != "reviewer":
            raise HTTPException(409, "Activate this account before issuing a reset code.")
        db.execute("DELETE FROM resets WHERE user_id=? OR expires_at<=?", (user_id, int(time())))
        db.execute("INSERT INTO resets VALUES(?,?,?)", (digest(code), user_id, expires))
        store.log("password_reset_issued", actor, resource=user_id, db=db)
    return {"code": code, "expires_at": expires}


@router.get("/activity")
def activity(request: Request, user_id: str | None = Query(None, max_length=64),
             action: str | None = Query(None, max_length=80), status: str | None = Query(None, max_length=80),
             date_from: date | None = None, date_to: date | None = None, offset: int = Query(0, ge=0),
             session=Depends(staff_session)):
    user = session["user"]
    if user["role"] != "administrator":
        user_id = user["id"]
    clauses, args = [], []
    for field, value in (("user_id", user_id), ("action", action), ("status", status)):
        if value:
            clauses.append(field + "=?")
            args.append(value)
    if date_from:
        clauses.append("substr(timestamp,1,10)>=?")
        args.append(date_from.isoformat())
    if date_to:
        clauses.append("substr(timestamp,1,10)<=?")
        args.append(date_to.isoformat())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with staff_store(request).connect() as db:
        total = db.execute("SELECT count(*) FROM activity" + where, args).fetchone()[0]
        rows = db.execute("SELECT * FROM activity" + where + " ORDER BY id DESC LIMIT 50 OFFSET ?", (*args, offset))
        return {"total": total, "rows": [dict(row) for row in rows]}


@router.get("/review-stats")
def review_stats(request: Request, session=Depends(staff_session)):
    store = getattr(request.app.state, "studio_store", None)
    if store is None:
        raise HTTPException(503, "Dataset Studio storage is unavailable.")
    with store.connect() as db:
        stats = db.execute("""SELECT count(DISTINCT m.patch_id) AS patches, count(DISTINCT e.id) AS review_actions
            FROM review_events e JOIN review_members m ON m.event=e.id
            WHERE e.actor_id=? AND e.undone=0""", (session["user"]["id"],)).fetchone()
    return dict(stats)
