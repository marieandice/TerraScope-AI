import csv
from datetime import date
from io import BytesIO, StringIO
import json
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from PIL import Image

from backend.studio_api import Area, Collection, Filters
from backend.studio_geo import build_plan, selection_at
from backend.studio_split import generate_split, optimize
from backend.studio_store import ORIGINAL_CLASSES, REMAP, StudioError, StudioStore, encode, image_fingerprints
from backend.studio_transfer import export_rows, export_zip, import_archive


class DatasetStudioTest(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = StudioStore(self.directory.name)

    def sample_archive(self):
        pixels = np.random.default_rng(4).integers(0, 255, (64, 64, 3), dtype=np.uint8)
        patch = BytesIO()
        Image.fromarray(pixels).save(patch, format="PNG")
        manifest = ("patch_id,filename,patch_latitude,patch_longitude,candidate_eurosat_label,reviewed_eurosat_label,reviewer,review_status,is_ground_truth,review_notes\n"
                    "fixture_crop,fixture_crop.png,15.4,120.9,AnnualCrop,PermanentCrop,Review fixture,Verified,TRUE,Original review note\n")
        source = BytesIO()
        with ZipFile(source, "w") as archive:
            archive.writestr("metadata.csv", manifest)
            archive.writestr("images/AnnualCrop/fixture_crop.png", patch.getvalue())
        source.seek(0)
        return source

    def test_exact_taxonomy_and_separate_export(self):
        self.assertEqual(len(ORIGINAL_CLASSES), 10)
        self.assertEqual(REMAP["AnnualCrop"], REMAP["PermanentCrop"])
        self.assertEqual(REMAP["Pasture"], REMAP["HerbaceousVegetation"])
        import_archive(self.store, self.sample_archive(), "Fixture archive")
        reopened = StudioStore(self.directory.name)
        for taxonomy, label in (("original", "PermanentCrop"), ("remapped", "Cropland")):
            found, audit = export_rows(reopened, taxonomy, Filters(), supervised=True)
            self.assertEqual(len(found), 1)
            path = export_zip(reopened, found, taxonomy, audit, [])
            with ZipFile(path) as archive:
                row = next(csv.DictReader(StringIO(archive.read("metadata.csv").decode("utf-8-sig"))))
                self.assertEqual(row["human_verified_label"], "PermanentCrop")
                self.assertEqual(row["candidate_label"], "AnnualCrop")
                self.assertEqual(row["remapped_landcover_label"], "Cropland")
                self.assertEqual(row["review_notes"], "Original review note")
                self.assertEqual(row["training_label"], label)
                self.assertEqual(row["patch_id"], "fixture_crop")
                self.assertIn(f"images/{label}/fixture_crop.png", archive.namelist())
                self.assertEqual(image_fingerprints(archive.read(row["patch_path"]))[:2], (row["file_sha256"], row["pixel_sha256"]))

    def test_import_preview_does_not_commit_and_reports_existing_duplicates(self):
        preview = import_archive(self.store, self.sample_archive(), "Preview", preview=True)
        self.assertEqual(preview["counts"], {"ready": 1, "duplicate": 0, "rejected": 0, "warnings": 0})
        self.assertEqual(preview["rows"][0]["patch_id"], "fixture_crop")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM patches").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
        import_archive(self.store, self.sample_archive(), "Commit")
        preview = import_archive(self.store, self.sample_archive(), "Second preview", preview=True)
        self.assertEqual(preview["counts"]["duplicate"], 1)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM patches").fetchone()[0], 1)

    def test_ambiguous_ai_review_edit_and_history_are_transactional(self):
        import_archive(self.store, self.sample_archive(), "Fixture archive")
        identifier = "fixture_crop"
        with self.store.connect(write=True) as db:
            db.execute("UPDATE patches SET ai=? WHERE patch_id=?", (encode({"label": "Cropland"}), identifier))
        with self.assertRaisesRegex(StudioError, "Broad AI suggestions"):
            self.store.change_reviews([identifier], "Review fixture", "accept_ai", {})
        self.store.change_reviews([identifier], "Manual fixture", "review", {"review_status": "Accepted", "human_verified_label": "AnnualCrop", "review_notes": "Updated"})
        self.store.undo_redo()
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM single_review_patches WHERE patch_id=?", (identifier,)).fetchone()
            self.assertEqual(row["human_verified_label"], "PermanentCrop")
        self.store.undo_redo(redo=True)
        import_archive(self.store, self.sample_archive(), "Duplicate archive")
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM single_review_patches WHERE patch_id=?", (identifier,)).fetchone()
            self.assertEqual((row["human_verified_label"], row["remapped_landcover_label"], row["candidate_label"]), ("AnnualCrop", "Cropland", "AnnualCrop"))
            self.assertEqual(db.execute("SELECT count(*) FROM patches").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM items WHERE state='duplicate'").fetchone()[0], 1)
        self.assertFalse(generate_split(self.store, "remapped")["feasible"])

    def test_metric_grid_presets_and_strict_integer_split(self):
        options = Collection(name="Grid test", areas=[Area(geometry={"type": "Point", "coordinates": [120.9842, 14.5995]})],
                             rows=4, columns=4, start_date=date(2025, 2, 1), end_date=date(2025, 4, 1))
        blocks = build_plan(options)
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual((block["size"], len(block["patches"])), (256, 16))
        geo = selection_at(block["epsg"], block["left"], block["top"], block["size"])
        self.assertEqual(geo.transform.a, 10)
        self.assertEqual(len({item["key"] for item in block["patches"]}), 16)
        counts = np.asarray([[10] * 10, [5] * 10, [10] * 10])
        assignment, status = optimize(counts, [2])
        self.assertEqual(status, 0)
        self.assertEqual(assignment[2, 2], 1)
        self.assertTrue(np.all(assignment.T @ counts >= [[10], [5], [10]]))
        self.assertIsNone(optimize(np.asarray([[25] * 10]), [0])[0])

    def test_point_grid_cap_uses_cells_nearest_the_selected_center(self):
        from shapely.geometry import Point, shape

        longitude, latitude = 120.9842, 14.5995
        center = Point(longitude, latitude)
        options = Collection(name="Capped grid", areas=[Area(geometry={"type":"Point","coordinates":[longitude,latitude]})],
                             rows=8, columns=8, max_patches=1, start_date=date(2025,2,1), end_date=date(2025,4,1))
        single = build_plan(options)[0]["patches"][0]
        self.assertTrue(shape(single["footprint"]).covers(center))
        four = [patch for block in build_plan(options.model_copy(update={"max_patches":4})) for patch in block["patches"]]
        self.assertEqual(len(four), 4)
        corners = [vertex for patch in four for vertex in patch["footprint"]["coordinates"][0]]
        self.assertAlmostEqual((min(x for x, _ in corners) + max(x for x, _ in corners)) / 2, longitude, places=4)
        self.assertAlmostEqual((min(y for _, y in corners) + max(y for _, y in corners)) / 2, latitude, places=4)


if __name__ == "__main__":
    unittest.main()
