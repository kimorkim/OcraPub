import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ocr_pipeline


class FakeResult:
    def __init__(self, text, name="combined.md"):
        self.text = text
        self.name = name

    def save_to_markdown(self, save_path):
        pathlib.Path(save_path, self.name).write_text(self.text, encoding="utf-8")


class FakePipeline:
    def __init__(self):
        self.predicted = None
        self.restructured = None

    def predict(self, input):
        self.predicted = input
        return [FakeResult("p1"), FakeResult("p2")]

    def restructure_pages(self, pages, **kwargs):
        self.restructured = (pages, kwargs)
        return [FakeResult("# Document\n\nMerged table")]


class SingleEngineTests(unittest.TestCase):
    def test_pipeline_version_is_v16(self):
        self.assertEqual(ocr_pipeline.PIPELINE_VERSION, "v1.6")

    def test_legacy_entry_points_are_removed(self):
        self.assertFalse(hasattr(ocr_pipeline, "_run_glm_ocr"))
        self.assertFalse(hasattr(ocr_pipeline, "_run_mlx_ocr"))


class RuntimeSelectionTests(unittest.TestCase):
    def test_probe_prints_only_runtime_json(self):
        env = os.environ.copy()
        env.update(OCRA_DEVICE="cpu", OCRA_RUNTIME_OPTIONS="{}")
        result = subprocess.run(
            [sys.executable, pathlib.Path(ocr_pipeline.__file__), "--probe"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

        self.assertEqual(result.returncode, 0)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "runtime": "cpu",
                "device": "CPU",
                "experimental": False,
                "warning": None,
            },
        )
        self.assertEqual(result.stderr, "")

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
    def test_constructor_uses_pipeline_version_without_model_name(self):
        captured = {}

        class PaddleOCRVL:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        with patch.dict(sys.modules, {"paddleocr": SimpleNamespace(PaddleOCRVL=PaddleOCRVL)}):
            ocr_pipeline._create_pipeline(ocr_pipeline.RuntimeInfo("cpu", "CPU"), {})

        self.assertEqual(captured["pipeline_version"], "v1.6")
        self.assertNotIn("model_name", captured)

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


class ImageRewriteTests(unittest.TestCase):
    def test_rewrites_markdown_and_html_image_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            page_dir = pathlib.Path(directory, "page")
            output_dir = pathlib.Path(directory, "output")
            page_dir.mkdir()
            pathlib.Path(page_dir, "markdown.png").write_bytes(b"markdown")
            pathlib.Path(page_dir, "html.jpg").write_bytes(b"html")

            rewritten = ocr_pipeline._rewrite_images(
                '![diagram](markdown.png)\n<img alt="scan" src="html.jpg">',
                str(page_dir),
                str(output_dir),
                3,
                None,
            )

            self.assertEqual(
                rewritten,
                '![diagram](imgs/p0003_markdown.png)\n<img alt="scan" src="imgs/p0003_html.jpg">',
            )


class PipelineRunTests(unittest.TestCase):
    def test_cpu_smoke_fixture_writes_table_markdown_and_final_progress(self):
        fake = FakePipeline()
        fake.restructure_pages = lambda pages, **kwargs: [
            FakeResult("# Document\n\n| Item | Total |\n| --- | ---: |\n| A | 1 |\n\n$x = y$\n")
        ]
        with tempfile.TemporaryDirectory() as directory, patch.object(
            ocr_pipeline, "_create_pipeline", return_value=fake
        ), patch.object(
            ocr_pipeline, "resolve_runtime", return_value=ocr_pipeline.RuntimeInfo("cpu", "CPU")
        ), patch.object(
            ocr_pipeline, "_ensure_vlm_server"
        ):
            output_dir = pathlib.Path(directory, "output")
            progress_file = pathlib.Path(directory, "progress.json")
            result = ocr_pipeline.run_pipeline(
                "input.pdf", str(output_dir), str(progress_file), 2, device="cpu"
            )
            self.assertEqual(len(list(output_dir.glob("*.md"))), 1)
            self.assertIn("| Item | Total |", result["markdown"])
            self.assertEqual(
                json.loads(progress_file.read_text(encoding="utf-8"))["page"],
                json.loads(progress_file.read_text(encoding="utf-8"))["total"],
            )
            self.assertEqual(result["runtime"]["runtime"], "cpu")

    def test_predicts_and_restructures_the_full_document(self):
        fake = FakePipeline()
        with tempfile.TemporaryDirectory() as directory, patch.object(
            ocr_pipeline, "_create_pipeline", return_value=fake
        ), patch.object(
            ocr_pipeline, "resolve_runtime", return_value=ocr_pipeline.RuntimeInfo("cpu", "CPU")
        ), patch.object(
            ocr_pipeline, "_ensure_vlm_server"
        ):
            input_path = str(pathlib.Path(directory, "input.pdf"))
            output_dir = str(pathlib.Path(directory, "output"))
            result = ocr_pipeline.run_pipeline(input_path, output_dir, None, 2)

        self.assertEqual(fake.predicted, input_path)
        self.assertEqual(
            fake.restructured[1],
            {
                "merge_tables": True,
                "relevel_titles": True,
                "concatenate_pages": True,
            },
        )
        self.assertIn("Merged table", result["markdown"])
        self.assertEqual(result["runtime"]["runtime"], "cpu")

    def test_raises_when_restructure_creates_no_markdown(self):
        fake = FakePipeline()
        fake.restructure_pages = lambda pages, **kwargs: []
        with tempfile.TemporaryDirectory() as directory, patch.object(
            ocr_pipeline, "_create_pipeline", return_value=fake
        ), patch.object(
            ocr_pipeline, "resolve_runtime", return_value=ocr_pipeline.RuntimeInfo("cpu", "CPU")
        ), patch.object(
            ocr_pipeline, "_ensure_vlm_server"
        ):
            output_dir = str(pathlib.Path(directory, "output"))
            with self.assertRaisesRegex(
                RuntimeError,
                r"PaddleOCR-VL-1\.6이 Markdown 결과를 생성하지 못했습니다\..*files=\[\]",
            ):
                ocr_pipeline.run_pipeline("input.pdf", output_dir, None, 2)

    def test_raises_when_restructure_creates_multiple_markdown_files(self):
        fake = FakePipeline()
        fake.restructure_pages = lambda pages, **kwargs: [
            FakeResult("one", "one.md"),
            FakeResult("two", "two.md"),
        ]
        with tempfile.TemporaryDirectory() as directory, patch.object(
            ocr_pipeline, "_create_pipeline", return_value=fake
        ), patch.object(
            ocr_pipeline, "resolve_runtime", return_value=ocr_pipeline.RuntimeInfo("cpu", "CPU")
        ), patch.object(
            ocr_pipeline, "_ensure_vlm_server"
        ):
            output_dir = str(pathlib.Path(directory, "output"))
            with self.assertRaisesRegex(RuntimeError, r"one\.md.*two\.md"):
                ocr_pipeline.run_pipeline("input.pdf", output_dir, None, 2)

    def test_gpu_server_failure_retries_once_on_cpu(self):
        fake = FakePipeline()
        runtimes = []

        def create_pipeline(runtime, _options):
            runtimes.append(runtime.runtime)
            return fake

        with tempfile.TemporaryDirectory() as directory, patch.object(
            ocr_pipeline, "_create_pipeline", side_effect=create_pipeline
        ), patch.object(
            ocr_pipeline,
            "resolve_runtime",
            return_value=ocr_pipeline.RuntimeInfo("mlx", "Apple Silicon / Metal"),
        ), patch.object(
            ocr_pipeline,
            "_ensure_vlm_server",
            side_effect=[RuntimeError("MLX-VLM server did not start"), None],
        ) as ensure_server:
            result = ocr_pipeline.run_pipeline(
                "input.pdf",
                str(pathlib.Path(directory, "output")),
                None,
                2,
                device="gpu",
            )

        self.assertEqual(runtimes, ["cpu"])
        self.assertEqual(ensure_server.call_count, 2)
        self.assertEqual(result["runtime"]["runtime"], "cpu")
        self.assertIn("MLX-VLM server did not start", result["warning"])
        self.assertIn("CPU", result["warning"])

    def test_cuda_pipeline_failure_retries_once_on_cpu(self):
        fake = FakePipeline()
        runtimes = []

        def create_pipeline(runtime, _options):
            runtimes.append(runtime.runtime)
            if runtime.runtime == "cuda":
                raise RuntimeError("CUDA pipeline initialization failed")
            return fake

        with tempfile.TemporaryDirectory() as directory, patch.object(
            ocr_pipeline, "_create_pipeline", side_effect=create_pipeline
        ), patch.object(
            ocr_pipeline,
            "resolve_runtime",
            return_value=ocr_pipeline.RuntimeInfo("cuda", "NVIDIA RTX"),
        ), patch.object(
            ocr_pipeline, "_ensure_vlm_server"
        ):
            result = ocr_pipeline.run_pipeline(
                "input.pdf",
                str(pathlib.Path(directory, "output")),
                None,
                2,
                device="gpu",
            )

        self.assertEqual(runtimes, ["cuda", "cpu"])
        self.assertEqual(result["runtime"]["runtime"], "cpu")
        self.assertIn("CUDA pipeline initialization failed", result["warning"])
        self.assertIn("CPU", result["warning"])

    def test_postprocessing_failure_retries_once_on_cpu(self):
        with tempfile.TemporaryDirectory() as directory:
            output_dir = pathlib.Path(directory, "output")
            failing = FakePipeline()

            def fail_postprocessing(pages, **kwargs):
                pathlib.Path(output_dir, "accelerator.tmp").write_text("partial", encoding="utf-8")
                raise RuntimeError("cross-page reconstruction failed")

            failing.restructure_pages = fail_postprocessing
            fake = FakePipeline()
            with patch.object(
                ocr_pipeline, "_create_pipeline", side_effect=[failing, fake]
            ), patch.object(
                ocr_pipeline,
                "resolve_runtime",
                return_value=ocr_pipeline.RuntimeInfo("cuda", "NVIDIA RTX"),
            ), patch.object(
                ocr_pipeline, "_ensure_vlm_server"
            ):
                result = ocr_pipeline.run_pipeline(
                    "input.pdf",
                    str(output_dir),
                    None,
                    2,
                    device="gpu",
                )

            self.assertFalse(pathlib.Path(output_dir, "accelerator.tmp").exists())
        self.assertEqual(result["runtime"]["runtime"], "cpu")
        self.assertIn("cross-page reconstruction failed", result["warning"])
        self.assertIn("CPU", result["warning"])

    def test_writes_only_inside_the_supplied_run_directory(self):
        fake = FakePipeline()
        with tempfile.TemporaryDirectory() as directory:
            final_destination = pathlib.Path(directory, "final.md")
            final_destination.write_text("keep", encoding="utf-8")
            output_dir = pathlib.Path(directory, "run")
            with patch.object(
                ocr_pipeline, "_create_pipeline", return_value=fake
            ), patch.object(
                ocr_pipeline, "resolve_runtime", return_value=ocr_pipeline.RuntimeInfo("cpu", "CPU")
            ), patch.object(
                ocr_pipeline, "_ensure_vlm_server"
            ):
                result = ocr_pipeline.run_pipeline("input.pdf", str(output_dir), None, 2)

            self.assertEqual(final_destination.read_text(encoding="utf-8"), "keep")
            self.assertEqual(pathlib.Path(result["markdown_path"]).parent, output_dir)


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
