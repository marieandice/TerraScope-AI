"""Run the MySQL-specific application checks against the migrated rehearsal schemas."""

from contextlib import closing
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.main import app
from backend.mysql_store import mysql_config
from backend.staff_auth import StaffStore
from backend.studio_store import StudioStore, encode, image_fingerprints
from tests.staff_fixture import add_account, sign_in


def check():
    config = mysql_config()
    if not config or not all(config[name].startswith("terrascope_qa_") for name in ("staff", "studio")):
        raise RuntimeError("Use a MySQL test configuration with dedicated terrascope_qa_ schemas.")
    staff = app.state.staff_store = StaffStore()
    studio = app.state.studio_store = StudioStore()
    app.state.studio_worker = None
    app.state.studio_model_version = "migration-rehearsal"
    tag = uuid4().hex[:10]
    admin, password = add_account(staff, "qa-admin-" + tag, "QA Administrator", "administrator")
    researcher, researcher_password = add_account(staff, "qa-researcher-" + tag, "QA Researcher", "reviewer")
    failed = []
    with closing(TestClient(app)) as client, closing(TestClient(app)) as private:
        assert sign_in(client, admin, password).status_code == 200
        assert sign_in(private, researcher, researcher_password).status_code == 200
        assert private.get("/api/staff/users").status_code == 403
        for route in (
            "/api/staff/users", "/api/staff/reviewer-applications",
            "/api/staff/contributions", "/api/staff/researchers",
            "/api/studio/overview", "/api/studio/collection-progress",
            "/api/studio/collection-history?search=Manila", "/api/studio/collection-history?region=Manila",
            "/api/studio/coverage?west=120&east=122&south=14&north=16&zoom=10",
            "/api/studio/patches", "/api/studio/patches?sort=low",
            "/api/studio/patches?sort=confidence", "/api/studio/patches?sort=random",
            "/api/studio/patches?sort=diversity", "/api/studio/patches?sort=shortage",
            "/api/studio/patches?ai_class=Forest&sort=selected",
            "/api/studio/contributions", "/api/studio/offline/history",
            "/api/workspace/places", "/api/workspace/analyses", "/api/studio/split/remapped",
        ):
            response = client.get(route)
            print(response.status_code, route, flush=True)
            if not response.is_success:
                failed.append(route)
        filename = Path("frontend/assets/philippine-patches/Forest.png")
        pixels = filename.read_bytes()
        photo = client.put("/api/staff/profile/photo", files={"photo": (filename.name, pixels, "image/png")})
        assert photo.is_success, photo.text
        assert client.delete("/api/staff/profile/photo").is_success
        pin = client.post("/api/workspace/places", json={"label": "MySQL rehearsal", "latitude": 14.6, "longitude": 121.1})
        assert pin.is_success, pin.text
        assert not private.get("/api/workspace/places").json()
        job = studio.create_job("MySQL QA", "collection", {"concurrency": 1, "requested_by": researcher["id"], "research_contribution": True},
                                [{"patches": [{"key": "qa-item"}]}])
        with studio.connect(write=True) as db:
            db.execute("UPDATE items SET state='working',downloaded=1 WHERE job=?", (job,))
            assert db.execute("SELECT count(*) FROM collection_progress_events WHERE job=?", (job,)).fetchone()[0] == 2
            patch_id = "qa-patch-" + tag
            hashes = image_fingerprints(pixels)
            studio.store_patch(db, job, {
                "patch_id": patch_id, "filename": filename.name, "latitude": 14.6, "longitude": 121.1
            }, pixels, (hashes[0], tag.ljust(64, "0"), hashes[2]))
            db.execute("UPDATE patches SET ai=? WHERE patch_id=?", (encode({"label": "Forest", "confidence": .91}), patch_id))
            assert db.execute("SELECT patch_id FROM research_contributions WHERE patch_id=?", (patch_id,)).fetchone()
            db.execute("UPDATE jobs SET status='paused' WHERE id=?", (job,))
        studio.change_reviews([patch_id], researcher["full_name"], "review", {
            "review_status": "Accepted", "human_verified_label": "Forest",
        }, actor_id=researcher["id"])
        assert private.post("/api/studio/contributions/submit", json={"ids": [patch_id]}).is_success
        response = client.post("/api/studio/contributions/decide", json={"action": "approved", "ids": [patch_id]})
        assert response.is_success, response.text
        print("Verified account permissions, photo lifecycle, personal map notes, collection progress and research contribution approval.", flush=True)
    if failed:
        raise RuntimeError("Failed MySQL workflow routes: " + ", ".join(failed))


if __name__ == "__main__":
    with TemporaryDirectory(prefix="terrascope-mysql-test-") as temp:
        os.environ["TERRASCOPE_DATASET_DIR"] = temp
        check()
