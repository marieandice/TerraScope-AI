"""Verify source masks and NoData reporting without running model inference."""

import io
import unittest

import numpy as np
from PIL import Image
from rasterio.io import MemoryFile

from backend.inference import image_preview
from backend.sentinel import _geotiff, _scene_patch_reasons, _scene_quality, _selection


class PatchValidityTest(unittest.TestCase):
    def setUp(self):
        self.area = _selection(14.6, 121.0, 128)
        self.rgb = np.zeros((3, 128, 128), dtype=np.uint8)

    def test_dark_pixels_and_actual_mask_exclusions(self):
        valid = np.ones((128, 128), dtype=bool)
        valid[:64, 64:] = False
        valid[100, 4] = False
        plan = image_preview(_geotiff(self.area, self.rgb, valid))["patch_plan"]
        self.assertEqual((plan["candidate_patch_count"], plan["patch_count"], plan["coverage_fraction"]), (4, 2, .5))
        fully, partially = plan["excluded_patches"]
        self.assertEqual((fully["row"], fully["column"], fully["status"], fully["invalid_pixels"]), (0, 1, "fully_invalid", 4096))
        self.assertEqual((partially["row"], partially["column"], partially["status"], partially["valid_pixels"]), (1, 0, "partially_invalid", 4095))
        self.assertEqual(partially["reason_counts"], {"source_mask": 1})

    def test_explicit_nodata_is_respected(self):
        self.rgb[:, :64, :64] = 16
        with MemoryFile() as file:
            with file.open(driver="GTiff", width=128, height=128, count=3, dtype="uint8", nodata=0,
                           crs=self.area.crs, transform=self.area.transform) as dataset:
                dataset.write(self.rgb)
            plan = image_preview(file.read())["patch_plan"]
        self.assertEqual(plan["patch_count"], 1)
        self.assertEqual(plan["omitted_nodata_patches"], 3)

    def test_alpha_and_all_invalid_preview(self):
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        with io.BytesIO() as buffer:
            image.save(buffer, format="PNG")
            plan = image_preview(buffer.getvalue())["patch_plan"]
        self.assertIsNotNone(plan["validation_error"])
        self.assertEqual(plan["patch_count"], 0)
        self.assertEqual(plan["excluded_patches"][0]["reason_counts"], {"transparency": 4096})

    def test_scene_quality_reasons_round_trip(self):
        scl = np.full((128, 128), 6, dtype=np.uint8)  # Water stays valid.
        rgb_valid = np.ones((128, 128), dtype=bool)
        scl[0, 0] = 2  # Dark area stays valid.
        scl[0, 1:5] = [8, 3, 11, 0]
        rgb_valid[0, 5] = False
        quality = _scene_quality(scl, rgb_valid)
        plan = image_preview(_geotiff(self.area, self.rgb, quality == 0, _scene_patch_reasons(quality)))["patch_plan"]
        self.assertEqual(plan["patch_count"], 3)
        self.assertEqual(plan["excluded_patches"][0]["reason_counts"],
                         {"cloud_or_shadow": 2, "missing_source": 2, "other_quality": 1})
