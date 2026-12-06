"""Role, session and review identity checks against isolated local data."""

from io import BytesIO
from contextlib import closing, contextmanager
from base64 import b64encode
from hashlib import sha256
import os
import secrets
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from backend.main import app
from backend.analysis_records import RecentAnalyses, record_inference, save_verified_explanation
from backend.research_notifications import deliver_pending, enqueue
from backend.runtime import RequestGuard
from backend.staff_auth import COOKIE, StaffStore, digest
from backend.studio_store import StudioStore, encode, image_fingerprints
from staff_fixture import add_account, sign_in
from tools.backup_instance import backup, restore


class StaffAccessTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.store = StudioStore(root / "dataset")
        self.staff = StaffStore(root / "staff.sqlite3")
        app.state.studio_store = self.store
        app.state.staff_store = self.staff
        app.state.studio_worker = None
        self.admin, self.admin_password = add_account(self.staff, "test-admin", "Test Administrator", "administrator")
        self.reviewer, self.reviewer_password = add_account(self.staff, "test-reviewer", "Verified Reviewer", "reviewer")
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def login(self, user=None, password=None, remember=False):
        response = sign_in(self.client, user or self.admin, password or self.admin_password, remember)
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def seed_image(self, patch_id, *, color, reviewer=None):
        buffer = BytesIO()
        Image.new("RGB", (64,64), color).save(buffer,"PNG")
        pixels = buffer.getvalue()
        job = self.store.create_job("Existing patches", "import", {})
        with self.store.connect(write=True) as db:
            self.store.store_patch(db, job, {"patch_id":patch_id,"filename":patch_id+".png","candidate_label":"Forest"},
                                   pixels,image_fingerprints(pixels))
            db.execute("UPDATE jobs SET status='completed' WHERE id=?", (job,))
            db.execute("UPDATE patches SET ai=? WHERE patch_id=?", (encode({"label":"Forest"}),patch_id))
        if reviewer:
            self.store.change_reviews([patch_id],reviewer,"review",{"review_status":"Accepted","human_verified_label":"Forest"})

    def test_guest_and_role_based_api_access(self):
        self.assertIsNone(self.client.get("/api/staff/session").json()["user"])
        for route in ("/api/studio/overview","/api/studio/export/zip","/api/studio/offline/history","/api/system","/api/staff/users"):
            self.assertEqual(self.client.get(route).status_code, 401, route)
        self.assertEqual(self.client.get("/api/imagery/selection",params={"latitude":14.6,"longitude":121.0,"size":128}).status_code,200)
        self.login(self.reviewer, self.reviewer_password)
        self.assertEqual(self.client.get("/api/studio/overview").status_code, 200)
        self.assertEqual(self.client.get("/api/studio/patches").status_code, 200)
        for route in ("/api/studio/jobs","/api/studio/offline/history","/api/studio/collection-history"):
            self.assertEqual(self.client.get(route).status_code,200,route)
        for route in ("/api/studio/export/zip?strict=true","/api/studio/split/remapped","/api/system","/api/staff/users"):
            self.assertEqual(self.client.get(route).status_code, 403, route)
        for route in ("/api/studio/split-jobs","/api/studio/collection-history/archive","/api/staff/users"):
            self.assertEqual(self.client.post(route,json={}).status_code, 403, route)

    def test_role_preference_cannot_grant_access_and_attempts_are_limited(self):
        incorrect = sign_in(self.client, self.reviewer, "incorrect-password")
        self.assertEqual(incorrect.status_code, 401)
        spoofed = sign_in(self.client, self.reviewer, self.reviewer_password, legacy_role="administrator")
        self.assertEqual(spoofed.status_code, 403)
        self.assertIsNone(self.client.get("/api/staff/session").json()["user"])
        for _ in range(6):
            self.assertEqual(sign_in(self.client,self.reviewer,"incorrect-password").status_code,401)
        self.assertEqual(sign_in(self.client,self.reviewer,self.reviewer_password).status_code,429)
        self.login()
        statuses = {entry["status"] for entry in self.client.get("/api/staff/activity?action=login").json()["rows"]}
        self.assertEqual(statuses, {"success","invalid_credentials","role_mismatch","rate_limited"})

    def test_session_persistence_logout_expiration_and_csrf(self):
        login = self.login(remember=True)
        cookie = login.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertIn("max-age=", cookie)
        token = self.client.cookies.get(COOKIE)
        self.assertEqual(self.client.get("/api/staff/session").json()["user"]["id"], self.admin["id"])
        with closing(TestClient(app, base_url="https://testserver")) as secure:
            self.assertIn("secure", sign_in(secure,self.admin,self.admin_password).headers["set-cookie"].lower())
        csrf = self.client.headers.pop("X-TerraScope-CSRF")
        self.assertEqual(self.client.post("/api/staff/logout").status_code,403)
        self.assertEqual(self.client.post("/api/staff/logout",headers={"X-TerraScope-CSRF":csrf,"Origin":"https://other.example"}).status_code,403)
        self.assertEqual(self.client.post("/api/staff/logout",headers={"X-TerraScope-CSRF":csrf}).status_code,200)
        with self.staff.connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sessions WHERE token_hash=?", (digest(token),)).fetchone())
        self.login()
        with self.staff.connect(write=True) as db:
            db.execute("UPDATE sessions SET expires_at=0 WHERE token_hash=?", (digest(self.client.cookies.get(COOKIE)),))
        self.assertEqual(self.client.get("/api/studio/overview").status_code,401)
        self.assertIsNone(self.client.get("/api/staff/session").json()["user"])

    def test_account_permissions_last_admin_and_reset(self):
        self.login()
        updated = {field:self.admin[field] for field in ("email","username","full_name","role")}
        self.assertEqual(self.client.put("/api/staff/users/"+self.admin["id"],json={**updated,"is_active":False}).status_code,409)
        with closing(TestClient(app)) as reviewer:
            self.assertEqual(sign_in(reviewer,self.reviewer,self.reviewer_password).status_code,200)
            path = "/api/staff/users/" + self.reviewer["id"]
            self.assertEqual(self.client.post(path+"/reviewer-access/suspend",json={"reason":"Fixture reason"}).status_code,200)
            self.assertEqual(reviewer.get("/api/studio/overview").status_code,401)
            self.assertEqual(sign_in(reviewer,self.reviewer,self.reviewer_password).json()["access"],"application")
            self.assertEqual(self.client.post(path+"/reviewer-access/reactivate",json={}).status_code,200)
            code = self.client.post(path+"/reset").json()["code"]
            new_password = secrets.token_urlsafe(24)
            body = {"code":code,"new_password":new_password}
            self.assertEqual(reviewer.post("/api/staff/reset",headers={"X-TerraScope-Auth":"1"},json=body).status_code,200)
            self.assertEqual(reviewer.post("/api/staff/reset",headers={"X-TerraScope-Auth":"1"},json=body).status_code,400)
            self.assertEqual(sign_in(reviewer,self.reviewer,self.reviewer_password).status_code,401)
            self.assertEqual(sign_in(reviewer,self.reviewer,new_password).status_code,200)

    def test_password_change_revokes_sessions_and_validation_redacts_input(self):
        self.login()
        new_password = secrets.token_urlsafe(24)
        bad = self.client.post("/api/staff/password",json={"current_password":self.admin_password,"new_password":"tiny-secret"})
        self.assertEqual(bad.status_code,422)
        self.assertNotIn("tiny-secret",bad.text)
        self.assertEqual(self.client.post("/api/staff/password",json={"current_password":"wrong","new_password":new_password}).status_code,400)
        body = {"current_password":self.admin_password,"new_password":new_password}
        mismatch = self.client.post("/api/staff/password",json={**body,"confirm_password":secrets.token_urlsafe(24)})
        self.assertEqual(mismatch.status_code,422)
        self.assertNotIn(new_password,mismatch.text)
        result = self.client.post("/api/staff/password",json={**body,"confirm_password":new_password})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(self.client.get("/api/staff/users").status_code,401)
        self.assertEqual(sign_in(self.client,self.admin,self.admin_password).status_code,401)
        self.login(self.admin,new_password)

    def test_profile_photo_validation_ownership_and_persistence(self):
        route = "/api/staff/profile/photo"
        self.assertEqual(self.client.get(route).status_code, 401)
        self.login()
        self.assertEqual(self.client.get(route).status_code, 404)

        image = Image.new("RGB", (120, 60), "red")
        image.paste("blue", (60, 0, 120, 60))
        for image_format in ("JPEG", "PNG", "WEBP"):
            source = BytesIO()
            image.save(source, image_format)
            photo = {"photo": ("actual-image.bin", source.getvalue(), "application/octet-stream")}
            saved = self.client.put(route, files=photo, data={"center_x": 0.9, "zoom": 2})
            self.assertEqual(saved.status_code, 200, saved.text)
            version = saved.json()["photo_version"]
            actual = self.client.get(route)
            self.assertEqual(actual.headers["content-type"], "image/webp")
            self.assertEqual(actual.headers["cache-control"], "private, no-store")
            with Image.open(BytesIO(actual.content)) as avatar:
                self.assertEqual(avatar.size, (256, 256))
                red, green, blue = avatar.getpixel((128, 128))
                self.assertGreater(blue, max(red, green) + 150)
        self.assertEqual(self.client.put(route, files=photo, data={"zoom": 0}).status_code, 422)
        self.assertEqual(self.client.put(route, files={"photo": ("spoof.png", b"not an image", "image/png")}).status_code, 422)
        self.assertEqual(self.client.put(route, files={"photo": ("too-large.png", b"x" * (5 * 1024 ** 2 + 1), "image/png")}).status_code, 413)
        self.assertEqual(self.client.get(route).content, actual.content)

        with closing(TestClient(app)) as reviewer:
            self.assertEqual(sign_in(reviewer,self.reviewer,self.reviewer_password).status_code,200)
            self.assertEqual(reviewer.get(route, params={"v": version}).status_code,404)
            self.assertEqual(reviewer.put(route, files=photo, headers={"X-TerraScope-CSRF":""}).status_code,403)
            self.assertEqual(reviewer.delete(route, params={"user_id":self.admin["id"]}).status_code,200)
            self.assertEqual(self.client.get(route).content, actual.content)
            self.assertEqual(reviewer.put(route, files=photo).status_code,200)
            self.assertEqual(reviewer.get(route).status_code,200)

        self.assertEqual(self.client.post("/api/staff/logout").status_code, 200)
        self.assertEqual(self.client.get(route).status_code,401)
        app.state.staff_store = StaffStore(self.staff.path)
        self.assertEqual(self.login().json()["user"]["photo_version"], version)
        self.assertEqual(self.client.get(route).content, actual.content)
        self.assertIsNone(self.client.delete(route).json()["photo_version"])
        self.assertEqual(self.client.get(route).status_code,404)

    def test_review_identity_and_legacy_attribution(self):
        self.seed_image("old-patch",color="blue",reviewer="Historical Reviewer")
        self.seed_image("new-patch",color="green")
        self.login(self.reviewer,self.reviewer_password)
        response = self.client.post("/api/studio/review",json={"ids":["new-patch"],"reviewer":"Forged Reviewer",
                                    "review_status":"Accepted","human_verified_label":"Forest","review_notes":"Checked"})
        self.assertEqual(response.status_code,200,response.text)
        new = self.client.get("/api/studio/patches/new-patch/reviews").json()[0]
        with closing(TestClient(app)) as archive_admin:
            self.assertTrue(sign_in(archive_admin,self.admin,self.admin_password).is_success)
            old = archive_admin.get("/api/studio/patches/old-patch/reviews").json()[0]
        self.assertEqual(new["reviewer_user_id"],self.reviewer["id"])
        self.assertEqual(new["change"]["after"]["reviewer"],"Verified Reviewer")
        self.assertEqual(new["change"]["ai_suggested_label"],"Forest")
        self.assertEqual(old["reviewer"],"Historical Reviewer")
        self.assertIsNone(old["reviewer_user_id"])
        self.assertEqual(self.client.get("/api/staff/review-stats").json(),{"patches":1,"review_actions":1})
        own = self.client.get("/api/staff/activity", params={"user_id":self.admin["id"],"action":"image_verified"}).json()["rows"]
        self.assertEqual([row["patch_id"] for row in own],["new-patch"])
        renamed = self.client.patch("/api/staff/profile", json={"full_name":"Updated Reviewer","role":"administrator"}).json()
        self.assertEqual(renamed["role"],"reviewer")
        self.assertEqual(renamed["username"],self.reviewer["username"])
        self.assertNotIn("password_hash",renamed)
        history = self.client.get("/api/studio/patches/new-patch/reviews").json()[0]
        self.assertEqual(history["reviewer"],"Verified Reviewer")
        self.assertEqual(history["reviewer_user_id"],self.reviewer["id"])
        self.assertEqual(self.client.post("/api/studio/review/undo",json={}).status_code,200)
        self.assertEqual(self.client.post("/api/studio/review/undo",json={}).status_code,422)
        self.assertEqual(self.client.post("/api/studio/review/redo",json={}).status_code,200)

    def test_personal_contributions_use_permanent_ids_and_completed_work(self):
        endpoint = "/api/staff/contributions"
        self.assertEqual(self.client.get(endpoint).status_code, 401)
        self.seed_image("fixture-verify", color="green")
        self.seed_image("legacy-no-owner", color="yellow", reviewer=self.reviewer["full_name"])
        self.login()
        collection = self.store.create_job("Fixture collection", "collection", {"requested_by":self.admin["id"]})
        generated = self.store.create_job("Completed export", "export", {"requested_by":self.admin["id"]})
        queued = self.store.create_job("Queued export", "export", {"requested_by":self.admin["id"]})
        image = BytesIO()
        Image.new("RGB", (64,64), "blue").save(image, "PNG")
        with self.store.connect(write=True) as db:
            self.store.store_patch(db, collection, {"patch_id":"fixture-collected","filename":"fixture-collected.png"},
                                   image.getvalue(), image_fingerprints(image.getvalue()))
            db.execute("INSERT INTO items(job,item,state) VALUES (?,?,'rejected')", (collection, "fixture-rejected"))
            db.execute("UPDATE jobs SET status='completed' WHERE id=?", (generated,))
            db.executemany("INSERT INTO job_results VALUES (?,?)",
                           [(job,encode({"artifact":{"filename":"fixture.zip"}})) for job in (generated,queued)])
        self.staff.log("collection_started", self.admin, resource=collection)
        self.staff.log("dataset_exported", self.admin, resource=generated)
        self.staff.log("dataset_exported", self.admin, resource=queued)
        self.staff.log("analysis_completed", self.admin, resource="fixture-analysis", details="7")
        self.staff.log("analysis_completed", self.admin, resource="fixture-analysis", details="7")
        for _ in range(2):
            self.assertEqual(self.client.post("/api/analysis/report", json={"id":"fixture-analysis"}).status_code,200)
        admin = self.client.get(endpoint).json()
        self.assertEqual(admin["stats"], {"approved":0,"analyses":1,"collected":1,"corrected":0,
                                           "verified":0,"dataset_exports":1,"reports":1})
        self.assertLessEqual(len(admin["rows"]), 5)
        with closing(TestClient(app)) as reviewer:
            self.assertEqual(sign_in(reviewer,self.reviewer,self.reviewer_password).status_code,200)
            for label in ("Forest", "Pasture", "Forest"):
                response = reviewer.post("/api/studio/review",json={"ids":["fixture-verify"],"review_status":"Accepted",
                                         "human_verified_label":label})
                self.assertEqual(response.status_code,200,response.text)
            info = reviewer.get(endpoint,params={"user_id":self.admin["id"]}).json()
            self.assertEqual(info["stats"], {"analyses":0,"collected":0,"corrected":1,"dataset_exports":0,"reports":0,"verified":1})
            self.assertFalse(any(row["kind"] in ("collection","exports") for row in info["rows"]))
            self.assertEqual(reviewer.get(endpoint+"/history").json()["total"],3)
            self.assertEqual(reviewer.post("/api/studio/review/undo",json={}).status_code,200)
            app.state.staff_store = StaffStore(self.staff.path)
            self.assertEqual(reviewer.get(endpoint).json()["stats"]["corrected"],1)

    def test_private_workspace_survives_storage_restart_and_rejects_other_accounts(self):
        other, password = add_account(self.staff, "test-researcher-b", "Test Researcher B", "reviewer")
        self.login()
        client_a = TestClient(app)
        self.addCleanup(client_a.close)
        client_b = TestClient(app)
        self.addCleanup(client_b.close)
        guest = TestClient(app)
        self.addCleanup(guest.close)
        self.assertEqual(sign_in(client_a,self.reviewer,self.reviewer_password).status_code,200)
        self.assertEqual(sign_in(client_b,other,password).status_code,200)
        for client, user, identifier in (
            (client_a,self.reviewer,"private-a"),(client_b,other,"private-b"),(self.client,self.admin,"private-admin")
        ):
            self.staff.log("analysis_completed",user,resource=identifier,details="1")
            endpoint = f"/api/workspace/analyses/{identifier}"
            self.assertEqual(client.put(endpoint,json={"summary":{"filename":identifier,"analysis_owner_id":"forged"}}).json(),{"saved":True})
            self.assertEqual(client.patch(endpoint+"/explanation",json={"grad_cam":{"method":"gradcam"}}).status_code,200)
            self.assertEqual(client.post("/api/workspace/places",json={"label":identifier,"notes":"Private",
                "latitude":14.6,"longitude":121,"bounds":[14,120,15,122]}).status_code,201)
        endpoint = "/api/workspace/analyses/private-a"
        self.assertEqual(client_b.put(endpoint,json={"summary":{}}).status_code,404)
        self.assertEqual(client_b.patch(endpoint+"/explanation",json={"grad_cam":{}}).status_code,404)
        self.assertEqual(client_b.post(endpoint+"/exports/geojson").status_code,404)
        self.assertEqual(client_b.get("/api/workspace/analyses",headers={"X-TerraScope-Account":self.reviewer["id"]}).status_code,409)
        self.assertEqual(guest.get(endpoint).status_code,401)
        self.assertEqual(guest.post("/api/analysis/report",json={"id":"private-a"}).status_code,404)
        self.assertEqual(client_b.get("/api/staff/researchers").status_code,403)
        self.assertEqual(self.client.get(endpoint).status_code,404)
        users = self.client.get("/api/staff/researchers").json()["users"]
        self.assertEqual({user["id"]:(user["saved"], user["stats"]["analyses"]) for user in users},
                         {self.reviewer["id"]:(1,1), other["id"]:(1,1)})
        self.assertNotIn("email",users[0])
        app.state.staff_store = StaffStore(self.staff.path)
        self.assertEqual(client_a.get(endpoint).json()["assets"]["grad_cam"],{"method":"gradcam"})
        for client, identifier in ((client_a,"private-a"),(client_b,"private-b"),(self.client,"private-admin")):
            self.assertEqual([entry["id"] for entry in client.get("/api/workspace/analyses").json()["rows"]],[identifier])
            self.assertEqual([entry["label"] for entry in client.get("/api/workspace/places").json()],[identifier])
        self.assertEqual(client_a.post("/api/workspace/analyses/delete",json={"ids":["private-a"]}).status_code,200)
        self.assertEqual(client_a.put(endpoint,json={"summary":{},"legacy":True}).json(),{"saved":False})
        self.assertEqual(client_b.get("/api/workspace/analyses").json()["total"],1)

    def test_staff_exports_use_recorded_inference_and_original_image(self):
        self.login()
        app.state.recent_analyses = RecentAnalyses()
        image = BytesIO()
        Image.new("RGB", (64,64), "green").save(image,"PNG")
        original = image.getvalue()
        polygon = {"type":"Polygon","coordinates":[[[121,14],[122,14],[122,15],[121,14]]]}
        result = {"analysis_id":"recorded-analysis","analysis_owner_id":self.admin["id"],
                  "inference_provenance":"server_recorded","source_sha256":sha256(original).hexdigest(),
                  "checkpoint_sha256":"a" * 64,"model_name":"Example checkpoint","filename":"source.png",
                  "timestamp":"2026-12-05T00:00:00+00:00","analysis_mode":"single_patch","width":64,"height":64,
                  "predicted_class":"Forest","original_confidence":.42,
                  "patches":[{"row":0,"column":0,"predicted_class":"Forest","original_confidence":.42,
                              "geographic_footprint":polygon}]}
        request = SimpleNamespace(app=app)
        record_inference(request,self.staff,self.admin,result)
        endpoint = "/api/workspace/analyses/recorded-analysis"
        self.assertEqual(self.client.get(endpoint).status_code,404)
        self.assertEqual(self.client.post(endpoint + "/exports/json").json()["predicted_class"],"Forest")
        with patch("backend.workspace.has_write_capacity",return_value=False):
            self.assertEqual(self.client.put(endpoint,json={"summary":{}}).status_code,507)
        self.assertEqual(self.client.get(endpoint).status_code,404)
        self.assertEqual(self.client.put(endpoint,json={"summary":{"predicted_class":"River","original_confidence":.99},
            "details":{"patches":[]},"assets":{"preview_data_url":"untrusted"}}).json(),{"saved":True})
        self.assertFalse(self.client.get(endpoint).json()["assets"])
        changed = BytesIO()
        Image.new("RGB",(64,64),"blue").save(changed,"PNG")
        self.assertEqual(self.client.put(endpoint + "/original",files={"file":("source.png",changed.getvalue(),"image/png")}).status_code,409)
        self.assertEqual(self.client.put(endpoint + "/original",files={"file":("source.png",original,"image/png")}).status_code,200)
        app.state.staff_store = StaffStore(self.staff.path)
        app.state.recent_analyses = RecentAnalyses()
        self.assertEqual(self.client.post(endpoint + "/exports/json").json()["original_confidence"],.42)
        features = self.client.post(endpoint + "/exports/geojson").json()["features"]
        self.assertEqual(features[0]["geometry"],polygon)
        self.assertEqual(features[0]["properties"]["land_cover"],"Forest")
        raster = "data:image/png;base64," + b64encode(original).decode()
        attribution = {"original_data_url":raster,"heatmap_data_url":raster,"predicted_class":"Forest","resolution":56}
        save_verified_explanation(request,self.admin["id"],result["analysis_id"],result["source_sha256"],attribution)
        browser_snapshot = {**attribution,"predicted_class":"River"}
        self.assertEqual(self.client.patch(endpoint+"/explanation",json={"grad_cam":browser_snapshot}).status_code,200)
        with patch("backend.analysis_report.report_pdf",return_value=b"%PDF") as render:
            self.assertEqual(self.client.post("/api/analysis/report",json={"id":result["analysis_id"],
                "model":"Injected","distribution":[{"class_name":"River"}],"grad_cam":browser_snapshot}).status_code,200)
            report = render.call_args.args[0]
            self.assertEqual(report.model,"Example checkpoint")
            self.assertEqual(report.distribution[0].mean_confidence,.42)
            self.assertEqual(report.source_sha256,result["source_sha256"])
            self.assertTrue(report.verified_explanation)
            self.assertEqual(report.grad_cam.predicted_class,"Forest")
        record_inference(request,self.staff,self.admin,{**result,"analysis_id":"unarchived"})
        app.state.recent_analyses = RecentAnalyses()
        self.assertEqual(self.client.post("/api/analysis/report",json={"id":"unarchived"}).status_code,410)
        self.assertEqual(self.client.post("/api/workspace/analyses/delete",json={"ids":[result["analysis_id"]]}).status_code,200)
        self.assertEqual(self.client.post(endpoint + "/exports/json").status_code,404)

    def test_contribution_notification_is_retried_once_after_a_failed_acknowledgement(self):
        with self.store.connect(write=True) as db:
            enqueue(db,"contribution_decided",self.admin,1,recipients={self.reviewer["id"]:1},decision="approved")
            event = tuple(db.execute("SELECT id,created_at,payload FROM contribution_outbox").fetchone())
        with patch.object(self.staff,"notify",side_effect=sqlite3.OperationalError("test unavailable")):
            with self.assertRaises(sqlite3.OperationalError):
                deliver_pending(self.store,self.staff)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM contribution_outbox").fetchone()[0],1)
        deliver_pending(StudioStore(self.store.root),StaffStore(self.staff.path))
        with self.store.connect(write=True) as db:
            db.execute("INSERT INTO contribution_outbox VALUES(?,?,?)",event)
        deliver_pending(self.store,self.staff)
        with self.staff.connect() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT user_id FROM activity WHERE action='contribution_decided'")],
                             [self.admin["id"]])
            self.assertEqual([row[0] for row in db.execute("SELECT recipient_user_id FROM staff_notifications WHERE type='research_decision'")],
                             [self.reviewer["id"]])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM contribution_outbox").fetchone()[0],0)

    def test_coordinated_restore_preserves_accounts_patches_and_exports(self):
        self.login()
        self.seed_image("recovery-patch",color="green",reviewer="Historical Researcher")
        with self.store.connect(write=True) as db:
            job = db.execute("SELECT id FROM jobs").fetchone()[0]
            db.execute("INSERT INTO job_results VALUES(?,?)",(job,encode({"artifact":{"stored_filename":"fixture.csv"}})))
        exports = self.store.root / "exports"
        exports.mkdir(exist_ok=True)
        (exports / "fixture.csv").write_bytes(b"fixture export")
        base = self.staff.path.parent
        archive, recovered = base / "instance.zip", base / "recovered"
        self.assertEqual(backup(self.staff.path,self.store.root,archive),1)
        self.assertEqual(restore(archive,recovered),1)
        self.assertEqual((recovered / "datasets/exports/fixture.csv").read_bytes(),b"fixture export")
        copied = StaffStore(recovered / "staff/auth.sqlite3")
        with copied.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sessions").fetchone()[0],0)
            self.assertEqual(copied.account(db,self.admin["id"])["id"],self.admin["id"])
        with StudioStore(recovered / "datasets").connect() as db:
            row = db.execute("SELECT review_status,reviewer FROM single_review_patches WHERE patch_id='recovery-patch'").fetchone()
            self.assertEqual(tuple(row),("Accepted","Historical Researcher"))
        with self.assertRaises(ValueError):
            restore(archive,recovered)

    def test_full_sqlite_workspace_rolls_back_original_upload(self):
        self.login()
        identifier = "low-storage-fixture"
        self.staff.log("analysis_completed", self.admin, resource=identifier, details="1")
        url = f"/api/workspace/analyses/{identifier}"
        self.assertEqual(self.client.put(url, json={"summary":{}}).status_code, 200)
        from random import Random
        data = BytesIO()
        Image.frombytes("RGB", (128,128), Random(18).randbytes(128 * 128 * 3)).save(data, "PNG")
        connect = self.staff.connect

        @contextmanager
        def at_capacity(write=False):
            with connect(write=write) as db:
                if write:
                    pages = db.execute("PRAGMA page_count").fetchone()[0]
                    db.execute(f"PRAGMA max_page_count={pages}")
                yield db

        upload = {"file":("source.png", data.getvalue(), "image/png")}
        with patch.object(self.staff,"connect",at_capacity):
            response = self.client.put(url + "/original",files=upload)
        self.assertEqual(response.status_code,507)
        self.assertFalse(self.client.get(url).json()["has_original"])
        self.assertEqual(self.client.put(url + "/original",files=upload).status_code,200)
        self.assertEqual(self.client.get(url + "/original").content,data.getvalue())

    def test_download_cleanup_preserves_recorded_export_files(self):
        self.login()
        self.seed_image("export-cleanup",color="green",reviewer="Historical Researcher")
        exports = self.store.root / "exports"
        exports.mkdir(exist_ok=True)
        archived = exports / "archive.csv"
        archived.write_bytes(b"retained")
        response = self.client.get("/api/studio/export/reviewed")
        self.assertEqual(response.status_code,200)
        self.assertIn("export-cleanup",response.text)
        self.assertEqual(list(exports.iterdir()),[archived])

    def test_https_gateway_requires_exact_origin_and_proxy_authentication(self):
        token = secrets.token_urlsafe(32)
        with patch.dict(os.environ,{"TERRASCOPE_HTTPS_ORIGIN":"https://testserver", "TERRASCOPE_API_TOKEN":token}):
            gateway = RequestGuard(app)
        gateway_auth = {"Authorization":f"Bearer {token}"}
        with closing(TestClient(gateway,base_url="https://testserver")) as client:
            self.assertEqual(client.get("/").status_code,403)
            self.assertEqual(client.get("/",headers=gateway_auth).status_code,200)
            self.assertEqual(client.get("/api/staff/session",headers={**gateway_auth,"Host":"localhost"}).status_code,403)
            client.headers.update(gateway_auth)
            response = sign_in(client,self.admin,self.admin_password)
            self.assertEqual(response.status_code,200)
            self.assertIn("secure",response.headers["set-cookie"].lower())
            denied = client.post("/api/workspace/places",headers={"Origin":"https://elsewhere.invalid"},
                                 json={"label":"Sample","latitude":14.6,"longitude":121})
            self.assertEqual(denied.status_code,403)
        with closing(TestClient(gateway,base_url="http://testserver")) as client:
            self.assertEqual(client.get("/",headers=gateway_auth).status_code,403)

    def test_shared_review_rejects_stale_edit_and_keeps_historical_attribution(self):
        self.seed_image("concurrent-patch",color="orange",reviewer="Historical Reviewer")
        other, password = add_account(self.staff, "test-concurrent", "Concurrent Researcher", "reviewer")
        route = "/api/studio/patches/concurrent-patch/reviews"
        self.login()
        previous = self.client.get(route).json()[0]
        stamp = previous["change"]["after"]["review_timestamp"]
        self.login(self.reviewer,self.reviewer_password)
        payload = {"ids":["concurrent-patch"],"review_status":"Accepted","human_verified_label":"Forest",
                   "expected_reviews":{"concurrent-patch":stamp}}
        self.assertEqual(self.client.post("/api/studio/review",json=payload).status_code,200)
        with closing(TestClient(app)) as second:
            self.assertEqual(sign_in(second,other,password).status_code,200)
            self.assertEqual(second.post("/api/studio/review",json=payload).status_code,409)
        self.login()
        revisions = self.client.get(route).json()
        self.assertEqual(revisions[0]["reviewer_user_id"],self.reviewer["id"])
        self.assertEqual(revisions[-1]["reviewer"],"Historical Reviewer")
        self.assertIsNone(revisions[-1]["reviewer_user_id"])

    def test_collection_creation_and_admin_only_export(self):
        self.seed_image("export-patch",color="red",reviewer="Historical Reviewer")
        self.login()
        options = {"name":"Collection fixture","areas":[{"geometry":{"type":"Point","coordinates":[121.0,14.6]}}],
                   "start_date":"2025-01-01","end_date":"2025-02-01"}
        plan = self.client.post("/api/studio/plan",json=options)
        self.assertEqual(plan.json().get("patches"),16,plan.text)
        job = self.client.post("/api/studio/jobs",json=options)
        self.assertEqual(job.status_code,202,job.text)
        identifier = job.json()["id"]
        self.assertEqual(self.client.get(f"/api/studio/jobs/{identifier}").json()["kind"],"collection")
        exported = self.client.get("/api/studio/export/zip")
        self.assertEqual(exported.status_code,200,exported.text[:300])
        self.assertTrue(exported.content.startswith(b"PK"))
        self.login(self.reviewer,self.reviewer_password)
        self.assertEqual(self.client.get(f"/api/studio/jobs/{identifier}").status_code,404)
        self.assertEqual(self.client.get("/api/studio/export/zip?strict=true").status_code,403)
