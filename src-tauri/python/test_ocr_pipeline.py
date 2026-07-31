import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ocr_pipeline


class SingleEngineTests(unittest.TestCase):
    def test_pipeline_version_is_v16(self):
        self.assertEqual(ocr_pipeline.PIPELINE_VERSION, "v1.6")

    def test_legacy_entry_points_are_removed(self):
        self.assertFalse(hasattr(ocr_pipeline, "_run_glm_ocr"))
        self.assertFalse(hasattr(ocr_pipeline, "_run_mlx_ocr"))
