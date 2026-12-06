"""Reviewer account applications and decisions on an isolated staff database."""

from contextlib import closing
from io import BytesIO
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from time import time
import unittest

from fastapi.testclient import TestClient
from PIL import Image

from backend.main import app
from backend.staff_auth import HASHER, SCHEMA, StaffStore, digest, timestamp
from backend.studio_store import StudioStore, image_fingerprints
from staff_fixture import add_account, sign_in

STAFF = "/api/staff"
APPLICATIONS = STAFF + "/reviewer-applications"
REGISTER = STAFF + "/reviewer-registration"
PUBLIC = {"X-TerraScope-Auth":"1"}


class ReviewerRegistrationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "staff.sqlite3"
        self.store = app.state.staff_store = StaffStore(self.path)
        self.studio = app.state.studio_store = StudioStore(self.root / "studio")
        self.admin_user, self.admin_password = add_account(self.store, "test-admin", "Test Administrator", "administrator")
        self.admin = TestClient(app)
        self.guest = TestClient(app)
        self.addCleanup(self.guest.close)
        self.addCleanup(self.admin.close)
        self.assertEqual(sign_in(self.admin,self.admin_user,self.admin_password).status_code,200)

    def payload(self, name="who-applies"):
        password = secrets.token_urlsafe(24)
        return {"full_name":"Field Reviewer", "username":name, "email":name+"@example.test", "password":password,
                "confirm_password":password, "reason":"Help review Philippine land cover", "organization":"Field School",
                "experience":"Mapping class", "agreed":True}

    def submitted(self, fields):
        response = self.guest.post(REGISTER,headers=PUBLIC,json=fields)
        self.assertEqual(response.status_code,201,response.text)
        return response.json()["id"]

    def login(self, client, fields, access):
        login = sign_in(client,{"username":fields["username"]},fields["password"])
        self.assertEqual(login.status_code,200,login.text)
        self.assertEqual(login.json()["access"],access)
        return login.json()["user"]

    def test_registration_validation_duplicates_and_limited_session(self):
        fields = self.payload()
        for delta in ({"agreed":False}, {"confirm_password":"another-password"}, {"reason":"   "}, {"email":"bad"}):
            response = self.guest.post(REGISTER,headers=PUBLIC,json={**fields, **delta})
            self.assertEqual(response.status_code,422,response.text)
            self.assertNotIn(fields["password"],response.text)
        self.assertEqual(self.guest.post(REGISTER,json=fields).status_code,403)
        reference = self.submitted({**fields,"role":"administrator","is_active":True,"account_status":"APPROVED"})
        self.assertTrue(reference.startswith("TR-"))
        self.assertIsNone(self.guest.get(STAFF+"/session").json()["user"])
        for extra in ({"email":"other@example.test","username":fields["username"].upper()},
                      {"username":"different-username","email":fields["email"].upper()}):
            self.assertEqual(self.guest.post(REGISTER,headers=PUBLIC,json={**fields,**extra}).status_code,409)
        user = self.login(self.guest,fields,"application")
        self.assertEqual((user["role"],user["account_status"],user["is_active"]),("reviewer","PENDING",0))
        with self.store.connect() as db:
            saved = db.execute("SELECT password_hash FROM users WHERE id=?", (user["id"],)).fetchone()[0]
            self.assertTrue(saved.startswith("$argon2id$"))
            self.assertEqual(db.execute("SELECT count(*) FROM reviewer_applications").fetchone()[0],1)
        status = self.guest.get(STAFF+"/reviewer-status").json()
        self.assertEqual(status["id"],reference)
        self.assertEqual(status["account_status"],"PENDING")
        for route in ("/api/studio/overview","/api/studio/patches","/api/studio/export/zip",APPLICATIONS,APPLICATIONS+"/"+reference):
            self.assertEqual(self.guest.get(route).status_code,403,route)
        self.assertEqual(self.guest.post(APPLICATIONS+"/"+reference+"/approve",json={}).status_code,403)
        self.assertEqual(self.guest.post(STAFF+"/logout",json={}).status_code,200)
        self.assertEqual(self.guest.get(STAFF+"/reviewer-status").status_code,401)

    def test_persistent_notifications_scoped_to_recipient_and_approval(self):
        fields = self.payload()
        other = self.payload("another-reviewer")
        reference = self.submitted(fields)
        other_reference = self.submitted(other)
        self.store = app.state.staff_store = StaffStore(self.path)
        inbox = self.admin.get(STAFF+"/notifications").json()
        self.assertEqual(inbox["unread"],2)
        note = next(row for row in inbox["rows"] if row["application_id"]==reference)
        self.assertEqual(note["applicant_name"],fields["full_name"])
        self.assertIsNone(note["read_at"])
        self.login(self.guest,fields,"application")
        self.assertEqual(self.guest.post(f"{STAFF}/notifications/{note['id']}/read",json={}).status_code,404)
        with closing(TestClient(app)) as approved_peer:
            existing, password = add_account(self.store,"approved-reviewer","Approved Peer","reviewer")
            self.assertEqual(sign_in(approved_peer,existing,password).status_code,200)
            self.assertEqual(approved_peer.get(APPLICATIONS+"/"+other_reference).status_code,403)
            self.assertEqual(approved_peer.post(APPLICATIONS+"/"+reference+"/approve",json={}).status_code,403)
        self.assertEqual(self.admin.post(f"{STAFF}/notifications/{note['id']}/read",json={}).status_code,200)
        self.assertEqual(self.admin.get(STAFF+"/notifications/count").json()["unread"],1)
        detail = self.admin.get(APPLICATIONS+"/"+reference).json()
        self.assertEqual(detail["experience"],fields["experience"])
        self.assertNotIn("password",detail)
        self.assertNotIn("password_hash",detail)
        approval = self.admin.post(APPLICATIONS+"/"+reference+"/approve",json={"note":"Private admin note"})
        self.assertEqual(approval.status_code,200,approval.text)
        self.assertEqual(self.admin.post(APPLICATIONS+"/"+reference+"/approve",json={}).status_code,409)
        self.assertEqual(self.guest.get("/api/studio/overview").status_code,403)
        self.assertEqual(self.guest.get(STAFF+"/reviewer-status").json()["account_status"],"APPROVED")
        notice = self.guest.get(STAFF+"/notifications").json()
        self.assertEqual(notice["unread"],1)
        self.assertIn("approved",notice["rows"][0]["message"])
        self.assertNotIn("Private admin note",str(notice))
        self.login(self.guest,fields,"staff")
        self.assertEqual(self.guest.get("/api/studio/overview").status_code,200)
        outcomes = self.admin.get(APPLICATIONS+"?status=APPROVED&search=Field&sort=name").json()
        self.assertEqual(outcomes["counts"],{"total":2,"PENDING":1,"APPROVED":1,"REJECTED":0,"SUSPENDED":0})
        self.assertEqual([row["id"] for row in outcomes["rows"]],[reference])
        decisions = self.admin.get(APPLICATIONS+"/"+reference).json()["history"]
        self.assertEqual((decisions[0]["actor_id"],decisions[0]["note"]),(self.admin_user["id"],"Private admin note"))
        self.assertEqual(len(decisions),2)

    def test_rejection_reconsideration_and_suspend_reactivate(self):
        fields = self.payload()
        reference = self.submitted(fields)
        uri = APPLICATIONS+"/"+reference
        self.assertEqual(self.admin.post(uri+"/reject",json={}).status_code,422)
        self.assertEqual(self.admin.post(uri+"/reject",json={"reason":"More field background required","note":"Private"}).status_code,200)
        user = self.login(self.guest,fields,"application")
        self.assertEqual(self.guest.get(STAFF+"/reviewer-status").json()["reason"],"More field background required")
        denied = self.admin.get(APPLICATIONS).json()["counts"]
        self.assertEqual(denied["REJECTED"],1)
        self.assertEqual(self.admin.post(uri+"/approve",json={}).status_code,409)
        self.assertEqual(self.admin.post(uri+"/reconsider",json={}).status_code,200)
        self.assertEqual(self.guest.get(STAFF+"/reviewer-status").json()["account_status"],"PENDING")
        self.assertEqual(self.admin.post(uri+"/approve",json={}).status_code,200)
        self.login(self.guest,fields,"staff")

        out = BytesIO()
        Image.new("RGB",(64,64),"green").save(out,"PNG")
        png = out.getvalue()
        job = self.studio.create_job("Reviewer fixture","import",{})
        with self.studio.connect(write=True) as db:
            self.studio.store_patch(db,job,{"patch_id":"fixture","filename":"fixture.png"},png,image_fingerprints(png))
        review = self.guest.post("/api/studio/review",json={"ids":["fixture"],"review_status":"Accepted","human_verified_label":"Forest"})
        self.assertEqual(review.status_code,200,review.text)
        self.assertEqual(self.admin.post(uri+"/suspend",json={}).status_code,422)
        self.assertEqual(self.admin.post(uri+"/suspend",json={"reason":"Review access paused"}).status_code,200)
        self.assertEqual(self.guest.get("/api/studio/patches/fixture/image").status_code,401)
        self.login(self.guest,fields,"application")
        self.assertEqual(self.guest.get("/api/studio/patches/fixture/image").status_code,403)
        self.assertEqual(self.guest.get(STAFF+"/reviewer-status").json()["account_status"],"SUSPENDED")
        self.assertEqual(self.admin.get(APPLICATIONS).json()["counts"]["SUSPENDED"],1)
        saved = self.admin.get("/api/studio/patches/fixture/reviews").json()[0]
        self.assertEqual(saved["reviewer_user_id"],user["id"])
        self.assertEqual(saved["reviewer"],fields["full_name"])
        self.assertEqual(self.admin.post(uri+"/reactivate",json={}).status_code,200)
        self.assertEqual(self.guest.get("/api/studio/overview").status_code,403)
        self.login(self.guest,fields,"staff")
        self.assertEqual(self.guest.get("/api/studio/patches/fixture/image").status_code,200)
        history = self.admin.get(uri).json()["history"]
        self.assertEqual([row["action"] for row in history],["reactivate","suspend","approve","reconsider","reject","submit"])

    def test_staff_migration_preserves_existing_roles_and_sessions(self):
        path = self.root / "legacy.sqlite3"
        token = secrets.token_urlsafe(32)
        password_hash = HASHER.hash(secrets.token_urlsafe(24))
        with closing(sqlite3.connect(path)) as db:
            db.executescript(SCHEMA.split("CREATE TABLE IF NOT EXISTS reviewer_applications",1)[0])
            for identity, role, active in (("admin","administrator",1),("reviewer","reviewer",1),("disabled","reviewer",0)):
                db.execute("INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?,?)", (identity, identity, identity+"@example.test",
                           identity, role, active, password_hash, timestamp(), timestamp(), None))
            db.execute("INSERT INTO sessions VALUES(?,?,?,?)", (digest(token),"reviewer","csrf",int(time())+60))
            db.commit()
        upgraded = StaffStore(path)
        self.assertEqual(upgraded.session(token)["access"],"staff")
        with upgraded.connect() as db:
            self.assertEqual(upgraded.account(db,"admin")["account_status"],"APPROVED")
            self.assertEqual(upgraded.account(db,"disabled")["account_status"],"SUSPENDED")

    def test_registration_before_first_admin_and_rate_limit(self):
        self.store = app.state.staff_store = StaffStore(self.root/"no-admin.sqlite3")
        fields = self.payload()
        reference = self.submitted(fields)
        for _ in range(3):
            self.assertEqual(self.guest.post(REGISTER,headers=PUBLIC,json=fields).status_code,409)
        self.assertEqual(self.guest.post(REGISTER,headers=PUBLIC,json=fields).status_code,429)
        admin,password=add_account(self.store,"late-admin","Late Admin","administrator")
        self.assertEqual(sign_in(self.admin,admin,password).status_code,200)
        self.assertEqual(self.admin.get(STAFF+"/notifications").json()["rows"][0]["application_id"],reference)
