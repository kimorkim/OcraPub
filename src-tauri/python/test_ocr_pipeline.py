import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ocr_pipeline


class SingleEngineTests(unittest.TestCase):
    def test_pipeline_version_is_v16(self):
        self.assertEqual(ocr_pipeline.PIPELINE_VERSION, "v1.6")

    def test_legacy_entry_points_are_removed(self):
        self.assertFalse(hasattr(ocr_pipeline, "_run_glm_ocr"))
        self.assertFalse(hasattr(ocr_pipeline, "_run_mlx_ocr"))


class RuntimeSelectionTests(unittest.TestCase):
    @patch.object(ocr_pipeline, "_cuda_device", return_value="NVIDIA RTX")
    def test_auto_prefers_cuda(self, _cuda):
        info = ocr_pipeline.resolve_runtime("auto", platform_name="win32")
        self.assertEqual(info.runtime, "cuda")
        self.assertEqual(info.device, "NVIDIA RTX")

    @patch.object(ocr_pipeline, "_cuda_device", return_value=None)
    @patch.object(ocr_pipeline, "_mlx_available", return_value=True)
    def test_macos_uses_mlx(self, _mlx, _cuda):
        info = ocr_pipeline.resolve_runtime("auto", platform_name="darwin")
        self.assertEqual(info.runtime, "mlx")

    @patch.object(ocr_pipeline, "_cuda_device", return_value=None)
    @patch.object(ocr_pipeline, "_mlx_available", return_value=False)
    def test_macos_gpu_fallback_warning_names_mlx_vlm(self, _mlx, _cuda):
        info = ocr_pipeline.resolve_runtime("gpu", platform_name="darwin")
        self.assertEqual(info.runtime, "cpu")
        self.assertIn("MLX-VLM", info.warning)

    @patch.object(ocr_pipeline, "_cuda_device", return_value=None)
    @patch.object(ocr_pipeline, "_llama_vulkan_device", return_value="AMD Radeon")
    def test_windows_amd_uses_experimental_vulkan(self, _llama, _cuda):
        info = ocr_pipeline.resolve_runtime(
            "gpu",
            options={
                "llamaServerPath": "llama-server.exe",
                "llamaModelPath": "model.gguf",
                "llamaMmprojPath": "mmproj.gguf",
            },
            platform_name="win32",
        )
        self.assertEqual(info.runtime, "vulkan")
        self.assertTrue(info.experimental)

    @patch.object(ocr_pipeline, "_cuda_device", return_value=None)
    @patch.object(ocr_pipeline, "_llama_vulkan_device", return_value=None)
    def test_missing_gpu_falls_back_to_cpu_with_warning(self, _llama, _cuda):
        info = ocr_pipeline.resolve_runtime("gpu", platform_name="win32")
        self.assertEqual(info.runtime, "cpu")
        self.assertIn("CPU", info.warning)
