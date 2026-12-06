"""Optional real Sentinel-2 smoke check using a disposable Dataset Studio directory."""

import argparse
import csv
from io import BytesIO, StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from zipfile import ZipFile

from fastapi.testclient import TestClient
from docx import Document
from PIL import Image

from backend.main import app
from backend.studio_split import current_revision, eligible_records
from tests.staff_fixture import add_account, sign_in
from tests.test_offline_review import cards, edited_document, set_field


def check(client, archive):
    def get(path):
        response = client.get(path)
        assert response.is_success, response.text[:400]
        return response.json()

    def post(path, data, status=200):
        response = client.post(path, json=data)
        assert response.status_code == status, (path, response.status_code, response.text[:400])
        return response.json()

    def wait(job):
        for _ in range(110):
            result = get(f"/api/studio/jobs/{job}")
            if result["status"] != "running":
                return result
            sleep(1)
        raise AssertionError("The background job did not settle within 110 seconds.")

    assert get("/api/health")["status"] == "ok"
    options = {
        "name": "Manila Sentinel-2 smoke check", "rows": 2, "columns": 2, "max_patches": 4, "candidate_label": "Residential",
        "start_date": "2025-02-01", "end_date": "2025-04-01", "concurrency": 1, "min_quality": 0,
        "areas": [{"geometry": {"type": "Point", "coordinates": [120.9842, 14.5995]}, "region": "Manila"}],
    }
    planned = post("/api/studio/plan", options)
    assert (planned["patches"], planned["blocks"], planned["effective_spacing_m"]) == (4, 1, 640)
    maximum = post("/api/studio/plan?grid=false", {**options, "rows": 64, "columns": 64, "max_patches": 4096})
    assert maximum["patches"] == 4096 and maximum["blocks"] == 64
    job = post("/api/studio/jobs", options, 202)["id"]
    result = wait(job)
    print("Live collection", result["status"], result["counts"], result["errors"], flush=True)
    assert result["counts"]["accepted"] > 0
    rows = get(f"/api/studio/patches?collection={job}")["rows"]
    assert all(row["review_status"] == "Pending" and not row["human_verified_label"] and row["metadata"]["spatial_resolution"] == 10 for row in rows)
    patch = rows[0]["patch_id"]
    pixels = client.get(f"/api/studio/patches/{patch}/image").content
    assert Image.open(BytesIO(pixels)).size == (64, 64)
    same = wait(post("/api/studio/jobs", options, 202)["id"])
    assert same["counts"]["duplicate"] == len(rows) and same["counts"]["accepted"] == 0
    labels = wait(post("/api/studio/suggestions", {"ids": [patch]}, 202)["id"])
    assert labels["counts"]["accepted"] == 1
    saved = get(f"/api/studio/patches?search={patch}")["rows"][0]
    assert saved["review_status"] == "Pending" and len(saved["ai"]["top_three"]) == 3 and saved["ai"]["model_version"]
    original = {"ids": [patch], "reviewer": "Temporary smoke fixture", "review_status": "Accepted", "human_verified_label": "AnnualCrop",
                "human_confidence": .8, "review_notes": "Fixture metadata for review persistence"}
    assert post("/api/studio/review", original)["updated"] == 1
    assert post("/api/studio/review", {**original, "human_verified_label": "PermanentCrop"})["updated"] == 1
    assert post("/api/studio/review/undo", {})["updated"] == 1
    assert get(f"/api/studio/patches?search={patch}")["rows"][0]["human_verified_label"] == "AnnualCrop"
    assert post("/api/studio/review/redo", {})["updated"] == 1
    assert len(get(f"/api/studio/patches/{patch}/reviews")) == 2
    for taxonomy, label in [("original", "PermanentCrop"), ("remapped", "Cropland")]:
        response = client.get(f"/api/studio/export/zip?taxonomy={taxonomy}")
        assert response.is_success, response.text[:400]
        with ZipFile(BytesIO(response.content)) as file:
            assert file.testzip() is None
            row = next(csv.DictReader(StringIO(file.read("metadata.csv").decode("utf-8-sig"))))
            assert row["patch_id"] == patch and row["training_label"] == label
            assert row["candidate_label"] == "Residential" and row["human_verified_label"] == "PermanentCrop"
            assert file.read(row["patch_path"]) == pixels and row["review_notes"] == original["review_notes"]
        assert not post(f"/api/studio/split/{taxonomy}", {})["feasible"]
        assert client.get(f"/api/studio/export/zip?strict=true&taxonomy={taxonomy}").status_code == 422
    assert client.get("/api/studio/export/xlsx").content.startswith(b"PK")
    assert client.get("/api/studio/export/docx?status=Accepted").content.startswith(b"PK")
    assert get("/api/studio/coverage?west=120.8&east=121.1&south=14.3&north=14.9&zoom=15")["total"] == len(rows)
    prediction = client.post("/api/predict/auto", files={"file": (patch + ".png", pixels, "image/png")}).json()
    assert prediction["analysis_mode"] == "single_patch" and prediction["predicted_class"] == saved["ai"]["label"]
    print("Inference suggestions, human review, undo/redo, separate ZIPs, strict shortages, reports, coverage, and normal inference passed.", flush=True)
    if archive:
        with archive.open("rb") as stream:
            response = client.post("/api/studio/import", files={"archive": (archive.name, stream, "application/zip")}, data={"name": "Temporary archive import check"})
        assert response.status_code == 201, response.text[:400]
        imported = get(f"/api/studio/jobs/{response.json()['id']}")
        print("Archived dataset import", imported["counts"], imported["errors"][:3], flush=True)
        assert imported["counts"]["accepted"] > 0
    return patch


def check_researchers(admin):
    store = app.state.studio_store
    staff = app.state.staff_store
    a, secret_a = add_account(staff,"live-researcher-a","Live Researcher A","reviewer")
    b, secret_b = add_account(staff,"live-researcher-b","Live Researcher B","reviewer")

    def ok(response, expected=200):
        assert response.status_code == expected,(response.status_code,response.text[:400])
        return response.json()

    def wait(client,job):
        for _ in range(110):
            result = ok(client.get(f"/api/studio/jobs/{job}"))
            if result["status"] != "running":
                return result
            sleep(1)
        raise AssertionError("Researcher job timed out.")

    with store.connect() as db:
        initial_revision = current_revision(db)
    first, second, guest = TestClient(app), TestClient(app), TestClient(app)
    try:
        assert sign_in(first,a,secret_a).is_success and sign_in(second,b,secret_b).is_success
        options = {"name":"Researcher A field area","rows":2,"columns":2,"max_patches":4,"candidate_label":"Residential",
                   "start_date":"2025-02-01","end_date":"2025-04-01","concurrency":1,"min_quality":0,
                   "areas":[{"geometry":{"type":"Point","coordinates":[120.9842,14.5995]},"region":"Manila"}]}
        assert first.post("/api/studio/plan",json={**options,"max_patches":257}).status_code == 422
        assert guest.post("/api/studio/jobs",json=options).status_code == 401
        job = ok(first.post("/api/studio/jobs",json=options),202)["id"]
        assert second.get(f"/api/studio/jobs/{job}").status_code == 404
        assert second.post(f"/api/studio/jobs/{job}/cancel").status_code == 404
        assert second.get("/api/studio/collection-progress",params={"active_only":True,"grid_job":job}).status_code == 404
        result = wait(first,job)
        assert result["counts"]["accepted"] > 0
        print("Researcher collection quality results", result["counts"],flush=True)
        assert any(row["id"] == job for row in ok(first.get("/api/studio/collection-history"))["jobs"])
        assert not ok(second.get("/api/studio/collection-history"))["jobs"]
        row = ok(first.get("/api/studio/patches",params={"collection":job}))["rows"][0]
        patch = row["patch_id"]
        assert second.get(f"/api/studio/patches/{patch}/image").status_code == 404
        assert not ok(second.get("/api/studio/patches",params={"collection":job}))["rows"]
        ai_job = ok(first.post("/api/studio/suggestions",json={"ids":[patch]}),202)["id"]
        assert wait(first,ai_job)["counts"]["accepted"] == 1
        assert ok(first.get("/api/studio/patches",params={"search":patch}))["rows"][0]["ai"]["label"]

        book = ok(first.post("/api/studio/offline/exports",json={"reviewer":"Researcher A","quantity":1,"ids":[patch]}),202)["id"]
        assert wait(first,book)["status"] == "completed"
        assert second.get(f"/api/studio/jobs/{book}/artifact").status_code == 404
        assert second.get(f"/api/studio/offline/exports/{book}/manifest").status_code == 404
        doc = Document(BytesIO(first.get(f"/api/studio/jobs/{book}/artifact").content))
        set_field(cards(doc)[0],"Primary classification","Residential")
        upload = {"data":{"reviewer":"Researcher A"},"files":{"file":("review.docx",edited_document(doc))}}
        assert second.post("/api/studio/offline/imports",**upload).status_code == 422
        preview = ok(first.post("/api/studio/offline/imports",**upload),201)["id"]
        assert second.get(f"/api/studio/offline/imports/{preview}").status_code == 404
        assert ok(first.post(f"/api/studio/offline/imports/{preview}/confirm",json={}))["imported"] == 1
        assert ok(first.get("/api/studio/contributions",params={"status":"verified"}))["total"] == 1
        assert second.post("/api/studio/contributions/submit",json={"ids":[patch]}).status_code == 409
        assert ok(first.post("/api/studio/contributions/submit",json={"ids":[patch]}))["updated"] == 1
        assert first.post("/api/studio/contributions/decide",json={"ids":[patch],"action":"approved"}).status_code == 403
        assert any(row["type"]=="research_submission" for row in ok(admin.get("/api/staff/notifications"))["rows"])
        assert ok(admin.post("/api/studio/contributions/decide",json={"ids":[patch],"action":"approved"}))["updated"] == 1
        assert any(row["type"]=="research_decision" for row in ok(first.get("/api/staff/notifications"))["rows"])
        assert not ok(second.get("/api/staff/notifications"))["rows"]
        assert ok(first.get("/api/studio/overview"))["personal"]["approved"] == 1
        assert ok(second.get("/api/studio/overview"))["personal"]["collected"] == 0
        personal = first.get("/api/studio/export/reviewed")
        assert personal.status_code == 200 and patch in personal.text
        official = admin.get("/api/studio/export/reviewed")
        assert official.status_code == 200 and patch not in official.text
        dataset_export = ok(first.post("/api/studio/export-jobs",json={"format":"reviewed"}),202)["id"]
        assert wait(first,dataset_export)["status"] == "completed"
        export_history = {"kind":"export","limit":1,"offset":0}
        assert [job["id"] for job in ok(first.get("/api/studio/jobs",params=export_history))] == [dataset_export]
        assert not ok(first.get("/api/studio/jobs",params={**export_history,"offset":100}))
        assert not ok(second.get("/api/studio/jobs",params=export_history))
        assert patch in first.get(f"/api/studio/jobs/{dataset_export}/artifact").text
        assert second.get(f"/api/studio/jobs/{dataset_export}/artifact").status_code == 404
        assert first.get("/api/studio/export/zip?strict=true").status_code == 403
        assert first.post("/api/studio/split-jobs",json={"taxonomy":"remapped"}).status_code == 403
        with store.connect() as db:
            assert current_revision(db) == initial_revision
            assert not eligible_records(db)
        print("Researcher collection, AI suggestion, private Word round trip, submission, administrator approval, notifications and scoped exports passed.",flush=True)
    finally:
        first.close()
        second.close()
        guest.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--researchers", action="store_true", help="Exercise the researcher contribution workflow.")
    args = parser.parse_args()
    if not os.getenv("TERRASCOPE_EE_PROJECT"):
        parser.error("Set TERRASCOPE_EE_PROJECT and sign in before the live check.")
    with TemporaryDirectory(prefix="terrascope-studio-check-") as directory:
        os.environ["TERRASCOPE_DATASET_DIR"] = directory
        os.environ["TERRASCOPE_AUTH_DB"] = str(Path(directory) / "isolated-staff.sqlite3")
        with TestClient(app) as client:
            user, password = add_account(app.state.staff_store, "live-check-admin", "Live Check Reviewer", "administrator")
            assert sign_in(client, user, password).is_success
            if args.researchers:
                check_researchers(client)
                return
            patch = check(client, args.archive)
        with TestClient(app) as client:
            assert sign_in(client, user, password).is_success
            response = client.get(f"/api/studio/patches?search={patch}")
            assert response.is_success
            assert response.json()["rows"][0]["human_verified_label"] == "PermanentCrop"
        print("Review data recovered after a fresh startup.")


if __name__ == "__main__":
    main()
