"""Backend regression checks using isolated local fixtures."""

import csv
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import unittest
from zipfile import ZipFile

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

from backend.main import app
from backend.studio_jobs import StudioWorker
from backend.studio_split import GAP_METERS, join_nearby
from backend.studio_store import StudioStore, image_fingerprints
from tools.backup_studio import backup, restore
from staff_fixture import staff_client


class ScalabilityTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = StudioStore(self.root / "data")
        self.worker = StudioWorker(self.store, app.state)
        self.worker.start()
        self.addCleanup(self.worker.stop)
        app.state.studio_store = self.store
        app.state.studio_worker = self.worker
        self.client = staff_client(app, self.root / "auth.sqlite3", "Fixture reviewer")
        self.addCleanup(self.client.close)

    def wait_for(self, identifier, status):
        deadline = monotonic() + 10
        while monotonic() < deadline:
            response = self.client.get(f"/api/studio/jobs/{identifier}")
            self.assertEqual(response.status_code, 200, response.text)
            details = response.json()
            if details["status"] == status:
                return details
            Event().wait(.05)
        self.fail(f"Job {identifier} did not reach {status}: {details}")

    def seed_patch(self):
        self.data = BytesIO()
        Image.fromarray(np.random.default_rng(2).integers(0, 256, (64, 64, 3), dtype=np.uint8)).save(self.data, format="PNG")
        job = self.store.create_job("Fixture", "import", {})
        with self.store.connect(write=True) as db:
            self.store.store_patch(db, job, {"patch_id": "fixture", "filename": "fixture.png",
                                             "candidate_label": "AnnualCrop", "latitude": 14.6, "longitude": 120.9},
                                   self.data.getvalue(), image_fingerprints(self.data.getvalue()))
            db.execute("UPDATE jobs SET status='completed' WHERE id=?", (job,))
        response = self.client.post("/api/studio/review", json={"ids": ["fixture"], "reviewer": "Fixture reviewer",
                                    "review_status": "Accepted", "human_verified_label": "PermanentCrop"})
        self.assertEqual(response.status_code, 200, response.text)

    def test_background_exports_sse_and_recovery(self):
        self.seed_patch()
        response = self.client.post("/api/studio/export-jobs", json={"format": "zip", "taxonomy": "remapped"})
        self.assertEqual(response.status_code, 202, response.text)
        identifier = response.json()["id"]
        self.wait_for(identifier, "completed")
        events = self.client.get(f"/api/studio/jobs/{identifier}/events?once=true")
        self.assertIn("text/event-stream", events.headers["content-type"])
        self.assertEqual(json.loads(events.text.removeprefix("data: "))["status"], "completed")
        artifact = self.client.get(f"/api/studio/jobs/{identifier}/artifact")
        self.assertEqual(artifact.status_code, 200)
        with ZipFile(BytesIO(artifact.content)) as archive:
            self.assertEqual(archive.read("images/Cropland/fixture.png"), self.data.getvalue())
            self.assertIsNone(archive.testzip())
        split = self.client.post("/api/studio/split-jobs", json={"taxonomy": "remapped"})
        self.assertEqual(split.status_code, 202)
        self.assertFalse(self.wait_for(split.json()["id"], "completed")["result"]["feasible"])
        archive = self.root / "backup.zip"
        restored = self.root / "restored"
        self.assertEqual(backup(self.store.root, archive), 1)
        self.assertEqual(restore(archive, restored), 1)
        with StudioStore(restored).connect() as db:
            saved = db.execute("SELECT human_verified_label,remapped_landcover_label FROM single_review_patches").fetchone()
            self.assertEqual(tuple(saved), ("PermanentCrop", "Cropland"))

    def test_pending_bulk_confirmation_is_atomic_and_undoable(self):
        self.seed_patch()
        job = self.store.create_job("Pending fixtures", "import", {})
        with self.store.connect(write=True) as db:
            for seed, identifier in ((17,"pending-one"),(18,"pending-two")):
                output = BytesIO()
                Image.fromarray(np.random.default_rng(seed).integers(0,256,(64,64,3),dtype=np.uint8)).save(output,format="PNG")
                png = output.getvalue()
                self.store.store_patch(db,job,{"patch_id":identifier,"filename":identifier+".png"},png,image_fingerprints(png))
            db.execute("UPDATE jobs SET status='completed' WHERE id=?", (job,))
        request = {"reviewer":"Jhanna","review_status":"Accepted","human_verified_label":"Forest","confirmed":True,"pending_only":True}
        failed = self.client.post("/api/studio/review",json={**request,"ids":["pending-one","fixture"]})
        self.assertEqual(failed.status_code, 422, failed.text)
        with self.store.connect() as db:
            statuses = dict(db.execute("SELECT patch_id,review_status FROM single_review_patches"))
            self.assertEqual(statuses, {"pending-one":"Pending","pending-two":"Pending","fixture":"Accepted"})

        saved = self.client.post("/api/studio/review",json={**request,"ids":["pending-one","pending-two"]})
        self.assertEqual(saved.json(), {"updated":2})
        with self.store.connect() as db:
            rows = list(db.execute("SELECT review_status,human_verified_label,reviewer FROM single_review_patches WHERE patch_id LIKE 'pending-%'"))
            self.assertEqual([tuple(row) for row in rows], [("Accepted","Forest","Fixture reviewer")]*2)
        self.assertEqual(self.client.post("/api/studio/review/undo",json={}).json(), {"updated":2})
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM single_review_patches WHERE review_status='Pending'").fetchone()[0], 2)

    def test_collection_progress_keeps_older_active_jobs_and_tracked_results(self):
        settings = {"max_patches": 2, "areas": [
            {"region": "Laguna", "geometry": {"type": "Point", "coordinates": [121.2,14.3]}}
        ]}
        first, second, paused, latest = [
            self.store.create_job(name, "collection", settings, [{"patches":[{"key":"one"},{"key":"two"}]}])
            for name in ("First","Second","Paused","Latest")
        ]
        with self.store.connect(write=True) as db:
            for index, identifier in enumerate((first,second,paused,latest),start=1):
                db.execute("UPDATE jobs SET started=? WHERE id=?", (f"2026-01-0{index}T00:00:00+00:00",identifier))
            db.execute("UPDATE items SET state='accepted',downloaded=1 WHERE job=? AND item='one'", (first,))
            db.execute("UPDATE jobs SET status='paused' WHERE id=?", (paused,))
            db.execute("UPDATE jobs SET status='completed' WHERE id=?", (latest,))

        def summaries(**params):
            response = self.client.get("/api/studio/collection-progress", params=params)
            self.assertEqual(response.status_code, 200, response.text)
            return {row["id"]: row for row in response.json()["jobs"]}

        jobs = summaries()
        self.assertEqual(set(jobs), {first,second,paused,latest})
        self.assertEqual((jobs[first]["progress"],jobs[first]["downloaded"]), (.5,1))
        self.assertEqual((jobs[second]["progress"],jobs[second]["downloaded"]), (0,0))
        self.assertEqual(jobs[paused]["status"], "paused")
        self.assertEqual(jobs[first]["sites"], ["Laguna"])
        with self.store.connect(write=True) as db:
            db.execute("UPDATE jobs SET status='completed' WHERE id=?", (first,))
        self.assertEqual(summaries(tracked=first)[first]["status"], "completed")
        self.assertNotIn(first,summaries())

    def test_collection_manager_pages_filters_and_terminal_transition(self):
        with self.store.connect(write=True) as db:
            settings = json.dumps({"max_patches": 1, "candidate_label": "River", "areas": [
                {"region": "Palanan, Isabela", "geometry": {"type": "Point", "coordinates": [122.4,17.1]}}
            ]})
            db.executemany("INSERT INTO jobs VALUES(?,?,'collection','completed',?,?,?)", [
                (f"history-{index:03}", "Northern coast", settings if index==520 else "{}",
                 "2026-02-01T00:00:00+00:00", "2026-02-01T00:00:15+00:00" if index==520 else "2026-02-01T00:00:04+00:00")
                for index in range(521)
            ])
            db.execute("INSERT INTO items(job,item,state,downloaded) VALUES('history-520','accepted','accepted',1)")
        working, queued = [
            self.store.create_job(name, "collection", {}, [{"patches": [{"key":"one"}]}])
            for name in ("Working","Queued")
        ]
        with self.store.connect(write=True) as db:
            db.execute("UPDATE blocks SET state='working' WHERE job=?", (working,))
            db.execute("UPDATE items SET state='working' WHERE job=?", (working,))

        def get(endpoint, **params):
            response = self.client.get(f"/api/studio/{endpoint}", params=params)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        active = get("collection-progress", active_only=True)
        self.assertEqual({job["id"]:job["collection_status"] for job in active["jobs"]}, {working:"running",queued:"queued"})
        self.assertEqual((active["summary"]["total"],active["summary"]["completed"],active["summary"]["active"],active["summary"]["queued"]), (523,521,2,1))
        self.assertEqual((active["summary"]["downloaded"],active["summary"]["accepted"]), (1,1))
        self.assertEqual(active["latest_result"]["id"], "history-520")
        self.assertEqual((active["latest_result"]["requested"],active["latest_result"]["downloaded"]), (1,1))
        latest = get("collection-history")
        self.assertEqual((latest["total"],len(latest["jobs"]),latest["jobs"][0]["id"]), (521,10,"history-520"))
        self.assertEqual(get("collection-history",page=2,page_size=25)["jobs"][0]["id"], "history-495")
        self.assertEqual(get("collection-history",page=6,page_size=100)["jobs"][-1]["id"], "history-000")
        self.assertEqual(get("collection-history",page=12,page_size=50)["page"], 11)
        self.assertEqual(get("collection-history",sort="oldest")["jobs"][0]["id"], "history-000")
        self.assertEqual(get("collection-history",sort="accepted")["jobs"][0]["accepted"], 1)
        self.assertEqual(get("collection-history",sort="duration")["jobs"][0]["elapsed_seconds"], 15)
        found = get("collection-history",search="palanan",group="isabela",batch="Northern",target="River",
                    start="2026-02-01",end="2026-02-01",status="completed")
        self.assertEqual(found["total"], 1)
        self.assertEqual(found["jobs"][0]["sites"], ["Palanan, Isabela"])
        self.assertEqual(get("collection-history",search="HISTORY-520")["total"], 1)
        self.assertEqual(get("collection-history",search="Palanan",end="2026-01-31")["total"], 0)
        self.assertEqual(get("collection-history",status="active")["total"], 2)
        details = get("jobs/history-520")
        self.assertEqual(details["coordinates"], [{"latitude":17.1,"longitude":122.4,"type":"Point"}])

        with self.store.connect(write=True) as db:
            db.execute("UPDATE jobs SET status='completed',started=?,updated=? WHERE id=?",
                       ("2026-01-31T00:00:00+00:00","2026-02-02T00:00:00+00:00",working))
            db.execute("UPDATE blocks SET state='done' WHERE job=?", (working,))
            db.execute("UPDATE items SET state='accepted',downloaded=1 WHERE job=?", (working,))
        finished = get("collection-progress", active_only=True)
        self.assertNotEqual(finished["history_revision"], active["history_revision"])
        self.assertEqual([job["id"] for job in finished["jobs"]], [queued])
        self.assertEqual(finished["latest_result"]["id"], working)
        self.assertEqual(finished["latest_result"]["progress"], 1)
        self.assertEqual(get("collection-history",search=working)["jobs"][0]["accepted"], 1)
        report = self.client.get("/api/studio/collection-history.csv", params={"search":"palanan"})
        self.assertEqual(report.status_code, 200)
        self.assertEqual([row["job_id"] for row in csv.DictReader(StringIO(report.content.decode("utf-8-sig")))], ["history-520"])

    def test_collection_archives_preserve_reviews_and_failed_jobs_can_retry(self):
        self.seed_patch()
        failed = self.store.create_job("Failed coast", "collection", {}, [{"patches": [{"key":"one"}]}])
        pending = self.store.create_job("Queued coast", "collection", {}, [{"patches": [{"key":"one"}]}])
        with self.store.connect(write=True) as db:
            complete = db.execute("SELECT job FROM patches WHERE patch_id='fixture'").fetchone()[0]
            db.execute("UPDATE jobs SET kind='collection' WHERE id=?", (complete,))
            db.execute("UPDATE jobs SET status='completed_with_errors' WHERE id=?", (failed,))
            db.execute("UPDATE blocks SET state='done' WHERE job=?", (failed,))
            db.execute("UPDATE items SET state='failed',reason='Fixture download failed' WHERE job=?", (failed,))
        archive = "/api/studio/collection-history/archive"
        history = "/api/studio/collection-history"
        self.assertEqual(self.client.get(history, params={"status":"failed"}).json()["total"], 1)
        change = self.client.post(archive, json={"ids":[complete,pending,failed]})
        self.assertEqual(change.json(), {"changed":2})
        self.assertEqual(self.client.get(history).json()["total"], 0)
        self.assertEqual(self.client.get(history, params={"archived":True}).json()["total"], 2)
        self.assertIsNone(self.client.get("/api/studio/collection-progress", params={"active_only":True}).json()["latest_result"])

        reopened = StudioStore(self.store.root)
        with reopened.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM collection_job_archive").fetchone()[0], 2)
            patch = db.execute("SELECT * FROM single_review_patches WHERE patch_id='fixture'").fetchone()
            self.assertEqual(patch["human_verified_label"], "PermanentCrop")
            self.assertEqual(patch["reviewer"], "Fixture reviewer")
            self.assertEqual(reopened.patch_path(patch).read_bytes(), self.data.getvalue())
        self.assertEqual(self.client.post(archive, json={"action":"restore","ids":[complete]}).json(), {"changed":1})
        self.assertEqual(self.client.post(archive, json={"all_completed":True}).json(), {"changed":1})
        self.assertEqual(self.client.post(archive, json={"action":"restore","ids":[complete]}).json(), {"changed":1})
        self.assertEqual(self.client.get(history).json()["jobs"][0]["id"], complete)
        self.assertEqual(self.client.post(f"/api/studio/jobs/{failed}/retry").json(), {"status":"running"})
        progress = self.client.get("/api/studio/collection-progress", params={"active_only":True}).json()
        self.assertTrue(any(job["id"]==failed and job["collection_status"]=="queued" for job in progress["jobs"]))
        self.assertEqual(self.client.get(history, params={"archived":True}).json()["total"], 0)

    def test_collection_grid_replays_patch_states_during_active_jobs(self):
        endpoint = "/api/studio/collection-progress"
        footprint = {"type":"Polygon","coordinates":[[[121,14],[121.01,14],[121.01,14.01],[121,14.01],[121,14]]]}
        block = {"patches":[{"key":f"patch-{index}","footprint":footprint} for index in range(16)]}
        job = self.store.create_job("Live grid", "collection", {"max_patches":16}, [block])
        other = self.store.create_job("Other grid", "collection", {}, [block])
        snapshot = self.client.get(f"/api/studio/jobs/{job}", params={"grid":True}).json()
        self.assertEqual(len(snapshot["grid"]), 16)
        self.assertEqual({feature["properties"]["item_id"] for feature in snapshot["grid"]}, {f"patch-{i}" for i in range(16)})

        def updates(cursor):
            response = self.client.get(endpoint, params={"active_only":True,"overview":False,"grid_job":job,"after":cursor})
            self.assertEqual(response.status_code, 200, response.text)
            event_batch = response.json()["grid_updates"]
            self.assertTrue(all(event["job_id"]==job for event in event_batch["events"]))
            active = next((item for item in response.json()["jobs"] if item["id"]==job), None)
            return event_batch["events"], event_batch["cursor"], active

        initial, cursor, active = updates(0)
        self.assertEqual([event["state"] for event in initial], ["pending"]*16)
        self.assertEqual(cursor, snapshot["grid_cursor"])
        self.assertEqual(active["progress"], 0)

        with self.store.connect(write=True) as db:
            db.execute("UPDATE items SET state='working' WHERE job IN (?,?)", (job,other))
            db.execute("UPDATE items SET downloaded=1 WHERE job=? AND item<>'patch-3'", (job,))
            db.execute("UPDATE items SET state='accepted',patch_id='saved-patch' WHERE job=? AND item='patch-0'", (job,))
        changes, cursor, active = updates(cursor)
        self.assertEqual([event["state"] for event in changes if event["item_id"]=="patch-0"], ["working","downloaded","accepted"])
        self.assertEqual(changes[-1]["patch_id"], "saved-patch")
        self.assertEqual((active["progress"],active["downloaded"]), (1/16,15))

        with self.store.connect(write=True) as db:
            db.executemany("UPDATE items SET state=? WHERE job=? AND item=?",
                           (("rejected",job,"patch-1"),("duplicate",job,"patch-2"),("failed",job,"patch-3")))
        changes, cursor, active = updates(cursor)
        self.assertEqual([event["state"] for event in changes], ["rejected","duplicate","failed"])
        self.assertEqual(active["progress"], 4/16)
        self.assertEqual(active["counts"]["working"], 12)

        final = self.client.post(f"/api/studio/jobs/{job}/cancel", json={})
        self.assertEqual(final.status_code, 200)
        changes, cursor, active = updates(cursor)
        self.assertIsNone(active)
        self.assertEqual(len(changes), 13)
        self.assertIsNone(changes[-1]["item_id"])
        self.assertEqual(changes[-1]["state"],"cancelled")
        self.assertEqual(updates(cursor)[0], [])
        self.assertEqual(self.client.get(f"/api/studio/jobs/{job}").json()["progress"], 4/16)

    def test_request_limits_and_archive_validation(self):
        origin = self.client.post("/api/studio/review", headers={"Origin": "https://example.invalid"}, json={})
        self.assertEqual(origin.status_code, 403)
        too_large = self.client.post("/api/image-preview", headers={"Content-Length": str(60 * 1024 ** 2)}, content=b"x")
        self.assertEqual(too_large.status_code, 413)
        content = BytesIO()
        with ZipFile(content, "w") as archive:
            archive.writestr("../outside.png", b"fixture")
        invalid = self.client.post("/api/studio/import", data={"name": "Fixture"}, files={"archive": ("unsafe.zip", content.getvalue())})
        self.assertEqual(invalid.status_code, 422)

    def test_restart_reclaims_remaining_work_only(self):
        isolated = StudioStore(self.root / "restart")
        block = {"patches": [{"key": "already-saved"}, {"key": "unfinished"}]}
        identifier = isolated.create_job("Fixture", "collection", {"concurrency": 1, "request_key": "restart"}, [block])
        self.assertEqual(isolated.create_job("Duplicate", "collection", {"request_key": "restart"}), identifier)
        with isolated.connect(write=True) as db:
            db.execute("UPDATE jobs SET status='paused'")
            db.execute("UPDATE blocks SET state='working'")
            db.execute("UPDATE items SET state=CASE item WHEN 'already-saved' THEN 'accepted' ELSE 'working' END")
        worker = StudioWorker(isolated, app.state)
        worker.start()
        try:
            with isolated.connect() as db:
                self.assertEqual(dict(db.execute("SELECT item,state FROM items")), {"already-saved": "accepted", "unfinished": "pending"})
        finally:
            worker.stop()

    def test_geographic_grouping_matches_pairwise_graph(self):
        rng = np.random.default_rng(3)
        xyz = rng.uniform(0, 90000, (850, 3))
        xyz[1] = xyz[0] + [0, GAP_METERS, 0]
        xyz[10:15] = xyz[2]

        def partition(join_nodes):
            parent = list(range(len(xyz)))
            def root(index):
                while parent[index] != index:
                    index = parent[index]
                return index
            def join(first, second):
                left, right = sorted((root(first), root(second)))
                parent[right] = left
            join_nodes(join, root)
            return [root(index) for index in range(len(xyz))]

        expected = partition(lambda join, root: [join(*pair) for pair in cKDTree(xyz).query_pairs(GAP_METERS)])
        self.assertEqual(partition(lambda join, root: join_nearby(xyz, join, root, cKDTree)), expected)
