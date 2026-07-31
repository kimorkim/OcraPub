import json
import pathlib
import sys
import tempfile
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


class PipelineConfigurationTests(unittest.TestCase):
    def test_mlx_uses_official_server_contract(self):
        kwargs = ocr_pipeline.pipeline_kwargs(
            ocr_pipeline.RuntimeInfo("mlx", "Apple Silicon / Metal"),
            {},
        )
        self.assertEqual(kwargs["pipeline_version"], "v1.6")
        self.assertEqual(kwargs["vl_rec_backend"], "mlx-vlm-server")
        self.assertEqual(kwargs["vl_rec_api_model_name"], ocr_pipeline.MODEL_NAME)

    def test_vulkan_uses_llama_server_contract(self):
        kwargs = ocr_pipeline.pipeline_kwargs(
            ocr_pipeline.RuntimeInfo("vulkan", "AMD Radeon", experimental=True),
            {},
        )
        self.assertEqual(kwargs["vl_rec_backend"], "llama-cpp-server")
        self.assertEqual(kwargs["vl_rec_server_url"], "http://127.0.0.1:8112/v1")


class VlmServerTests(unittest.TestCase):
    @patch("shutil.which")
    @patch.object(ocr_pipeline, "_endpoint_ready", return_value=True)
    @patch.object(ocr_pipeline.subprocess, "Popen")
    def test_ready_mlx_endpoint_bypasses_launch_prerequisites(self, popen, _ready, which):
        ocr_pipeline._ensure_vlm_server(ocr_pipeline.RuntimeInfo("mlx", "Apple Silicon / Metal"), {})

        which.assert_not_called()
        popen.assert_not_called()

    @patch("shutil.which")
    @patch.object(ocr_pipeline, "_endpoint_ready", return_value=True)
    @patch.object(ocr_pipeline.subprocess, "Popen")
    def test_ready_vulkan_endpoint_bypasses_launch_prerequisites(self, popen, _ready, which):
        ocr_pipeline._ensure_vlm_server(
            ocr_pipeline.RuntimeInfo("vulkan", "AMD Radeon", experimental=True),
            {},
        )

        which.assert_not_called()
        popen.assert_not_called()

    @patch("time.sleep")
    @patch("shutil.which", return_value="mlx_vlm.server")
    @patch.object(ocr_pipeline, "_endpoint_ready", side_effect=[False, True])
    @patch.object(ocr_pipeline.subprocess, "Popen")
    def test_mlx_starts_official_server_when_endpoint_is_absent(self, popen, _ready, _which, _sleep):
        ocr_pipeline._ensure_vlm_server(ocr_pipeline.RuntimeInfo("mlx", "Apple Silicon / Metal"), {})

        popen.assert_called_once_with(["mlx_vlm.server", "--port", "8111"])

    @patch("time.sleep")
    @patch("shutil.which", return_value="llama-server.exe")
    @patch.object(ocr_pipeline, "_endpoint_ready", side_effect=[False, True])
    @patch.object(ocr_pipeline.subprocess, "Popen")
    def test_vulkan_starts_configured_llama_server_when_endpoint_is_absent(self, popen, _ready, _which, _sleep):
        ocr_pipeline._ensure_vlm_server(
            ocr_pipeline.RuntimeInfo("vulkan", "AMD Radeon", experimental=True),
            {
                "llamaServerPath": "llama-server.exe",
                "llamaModelPath": "model.gguf",
                "llamaMmprojPath": "mmproj.gguf",
            },
        )

        popen.assert_called_once_with(
            [
                "llama-server.exe",
                "-m",
                "model.gguf",
                "--mmproj",
                "mmproj.gguf",
                "--host",
                "127.0.0.1",
                "--port",
                "8112",
                "--temp",
                "0",
                "-ngl",
                "99",
            ]
        )

    @patch("time.sleep")
    @patch("shutil.which", return_value="mlx_vlm.server")
    @patch.object(ocr_pipeline, "_endpoint_ready", return_value=False)
    @patch.object(ocr_pipeline.subprocess, "Popen")
    def test_server_start_failure_instructs_user_to_retry_with_cpu(self, _popen, _ready, _which, _sleep):
        with self.assertRaisesRegex(RuntimeError, "CPU"):
            ocr_pipeline._ensure_vlm_server(ocr_pipeline.RuntimeInfo("mlx", "Apple Silicon / Metal"), {})

    @patch("time.sleep")
    @patch("shutil.which", return_value="mlx_vlm.server")
    @patch.object(ocr_pipeline, "_endpoint_ready", side_effect=[False, True])
    @patch.object(ocr_pipeline.subprocess, "Popen")
    def test_mlx_records_model_preparation_without_download_percentage(self, _popen, _ready, _which, _sleep):
        with tempfile.TemporaryDirectory() as directory:
            progress_file = pathlib.Path(directory, "progress.json")
            ocr_pipeline._ensure_vlm_server(
                ocr_pipeline.RuntimeInfo("mlx", "Apple Silicon / Metal"),
                {"progressFile": str(progress_file)},
            )

            self.assertEqual(
                json.loads(progress_file.read_text(encoding="utf-8")),
                {
                    "stage": "model",
                    "message": "PaddleOCR-VL-1.6 모델 확인 및 다운로드 중",
                    "progress": 0,
                },
            )

    @patch("time.sleep")
    @patch("builtins.open", side_effect=OSError("disk full"))
    @patch("shutil.which", return_value="mlx_vlm.server")
    @patch.object(ocr_pipeline, "_endpoint_ready", return_value=False)
    @patch.object(ocr_pipeline.subprocess, "Popen")
    def test_mlx_progress_write_failure_prevents_server_start(self, popen, _ready, _which, _open, _sleep):
        with self.assertRaisesRegex(RuntimeError, "progress"):
            ocr_pipeline._ensure_vlm_server(
                ocr_pipeline.RuntimeInfo("mlx", "Apple Silicon / Metal"),
                {"progressFile": "progress.json"},
            )

        popen.assert_not_called()
