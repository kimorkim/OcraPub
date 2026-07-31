# OCRA PaddleOCR-VL-1.6 Runtime Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace every OCR path with the full PaddleOCR-VL-1.6 pipeline and select CPU, NVIDIA CUDA, Apple MLX/Metal, or experimental Windows AMD llama.cpp/Vulkan at runtime.

**Architecture:** Python owns runtime probing, optional local VLM server startup, full-PDF inference, cross-page restructuring, and Markdown generation. Rust launches the Python process, exposes a runtime probe command, and tags progress with a job ID. The existing React screen is kept compiling but loses the GLM/backend selector; the Workbench redesign is handled by the follow-up UI plan.

**Tech Stack:** Python 3.10+, PaddlePaddle 3.2.1+, PaddleOCR 3.6.0+, MLX-VLM 0.3.11+, llama.cpp server, Rust/Tauri 2, React 18, Python `unittest`, Rust built-in tests.

## Global Constraints

- The only OCR engine is PaddleOCR-VL-1.6.
- Always construct `PaddleOCRVL(pipeline_version="v1.6", ...)`.
- Use the complete layout-analysis + VLM pipeline and `restructure_pages(..., merge_tables=True, relevel_titles=True, concatenate_pages=True)`.
- Process one document at a time; do not add parallel inference.
- Apple Silicon uses MLX-VLM; NVIDIA uses PaddlePaddle CUDA.
- Windows AMD uses llama.cpp/Vulkan and must be labeled experimental.
- Missing or failed GPU runtimes fall back to CPU with an actionable warning.
- Do not silently install GPU drivers, llama.cpp, or GGUF files.
- Preserve unrelated existing working-tree changes in `src-tauri/Cargo.toml`, generated schemas, `vite.config.ts`, and `pnpm-workspace.yaml`.

---

## File Map

- Modify `src-tauri/python/ocr_pipeline.py`: runtime probe, server startup, PaddleOCR-VL-1.6 inference, result metadata.
- Modify `src-tauri/python/requirements.txt`: keep only dependencies used by the single PaddleOCR path.
- Delete `src-tauri/python/prepare_onnx_models.py`: remove the unused legacy RapidOCR/ONNX preparation path.
- Create `src-tauri/python/test_ocr_pipeline.py`: standard-library tests for runtime selection, server commands, and full-PDF restructuring.
- Modify `src-tauri/src/main.rs`: Tauri runtime probe, job-scoped progress, simplified conversion request.
- Modify `src/App.tsx`: temporary compatibility update that removes GLM and backend selection until the UI plan replaces the screen.
- Modify `package.json`: remove `@tauri-apps/plugin-os` and add the missing React type packages required by strict TypeScript builds.
- Modify `src-tauri/Cargo.toml`: remove `tauri-plugin-os` only if the existing user change is line-ending-only.
- Modify `src-tauri/src/main.rs`: remove `.plugin(tauri_plugin_os::init())`.

### Runtime Contract

Python and Rust use the same serialized shape:

```json
{
  "runtime": "cpu|cuda|mlx|vulkan",
  "device": "human-readable device name",
  "experimental": false,
  "warning": null
}
```

Conversion progress includes `jobId`. Conversion results include `runtime`.

---

### Task 1: Remove Legacy OCR Engines and Pin PaddleOCR-VL-1.6

**Files:**
- Modify: `src-tauri/python/requirements.txt`
- Delete: `src-tauri/python/prepare_onnx_models.py`
- Modify: `src-tauri/python/ocr_pipeline.py:1-615`
- Test: `src-tauri/python/test_ocr_pipeline.py`

**Interfaces:**
- Produces: `PIPELINE_VERSION = "v1.6"` in `ocr_pipeline.py`.
- Produces: one backend entry point, `run_pipeline(...)`; no `_run_glm_ocr` or direct `_run_mlx_ocr`.

- [ ] **Step 1: Write the failing single-engine test**

```python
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
```

- [ ] **Step 2: Run the test and verify the baseline failure**

Run:

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
```

Expected: FAIL because `PIPELINE_VERSION` is absent and legacy functions still exist.

- [ ] **Step 3: Reduce requirements to the dependencies used by the approved design**

Set `src-tauri/python/requirements.txt` to:

```text
paddlepaddle>=3.2.1
paddleocr[doc-parser]>=3.6.0
numpy<2
mlx-vlm>=0.3.11; platform_system=="Darwin"
pillow
```

Remove GLM-OCR, Transformers, Torch, RapidOCR, ONNX Runtime, Paddle2ONNX, and direct `mlx` entries. `mlx-vlm` owns its compatible MLX dependency.

- [ ] **Step 4: Delete legacy paths and establish the version constant**

At the top of `ocr_pipeline.py` add:

```python
PIPELINE_VERSION = "v1.6"
MODEL_NAME = "PaddlePaddle/PaddleOCR-VL-1.6"
```

Delete `_run_glm_ocr`, `_run_mlx_ocr`, their prompt/cleanup helpers, and GLM/MLX-only imports. Delete `prepare_onnx_models.py`.

- [ ] **Step 5: Run the single-engine test**

Run:

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
```

Expected: PASS.

- [ ] **Step 6: Commit the removal**

```powershell
git add src-tauri/python/ocr_pipeline.py src-tauri/python/requirements.txt src-tauri/python/prepare_onnx_models.py src-tauri/python/test_ocr_pipeline.py
git commit -m "refactor: standardize OCR on PaddleOCR-VL 1.6"
```

---

### Task 2: Add Deterministic Runtime Probing

**Files:**
- Modify: `src-tauri/python/ocr_pipeline.py`
- Modify: `src-tauri/python/test_ocr_pipeline.py`

**Interfaces:**
- Produces: `RuntimeInfo(runtime, device, experimental=False, warning=None)`.
- Produces: `resolve_runtime(requested, options=None, platform_name=None) -> RuntimeInfo`.
- Consumes: optional runtime option keys `llamaServerPath`, `llamaModelPath`, `llamaMmprojPath`.

- [ ] **Step 1: Write failing selection tests**

```python
from unittest.mock import patch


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
```

- [ ] **Step 2: Run the tests and verify they fail**

Run:

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
```

Expected: FAIL because `RuntimeInfo` and `resolve_runtime` do not exist.

- [ ] **Step 3: Implement the serialized runtime value**

```python
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class RuntimeInfo:
    runtime: str
    device: str
    experimental: bool = False
    warning: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)
```

Implement `_cuda_device()` by importing Paddle lazily, checking `paddle.is_compiled_with_cuda()`, checking `paddle.device.cuda.device_count()`, and returning the first device name when available. Catch import and initialization failures and return `None`.

Implement `_mlx_available()` with `importlib.util.find_spec("mlx_vlm") is not None`.

Implement `_llama_vulkan_device(options)` by requiring the executable and both GGUF paths, running:

```text
llama-server --list-devices
```

Return the first output line containing `Vulkan` or `AMD`; return `None` on missing files, non-zero exit, or timeout.

- [ ] **Step 4: Implement `resolve_runtime` in priority order**

```python
def resolve_runtime(requested: str, options: dict | None = None, platform_name: str | None = None) -> RuntimeInfo:
    requested = requested if requested in {"auto", "cpu", "gpu"} else "auto"
    platform_name = platform_name or sys.platform
    options = options or {}
    if requested == "cpu":
        return RuntimeInfo("cpu", "CPU")
    cuda = _cuda_device()
    if cuda:
        return RuntimeInfo("cuda", cuda)
    if platform_name == "darwin" and _mlx_available():
        return RuntimeInfo("mlx", "Apple Silicon / Metal")
    if platform_name == "win32":
        vulkan = _llama_vulkan_device(options)
        if vulkan:
            return RuntimeInfo("vulkan", vulkan, experimental=True)
    warning = "요청한 GPU 런타임을 사용할 수 없어 CPU로 전환했습니다." if requested == "gpu" else None
    return RuntimeInfo("cpu", "CPU", warning=warning)
```

- [ ] **Step 5: Run runtime selection tests**

Run:

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
```

Expected: PASS.

- [ ] **Step 6: Commit runtime probing**

```powershell
git add src-tauri/python/ocr_pipeline.py src-tauri/python/test_ocr_pipeline.py
git commit -m "feat: detect PaddleOCR acceleration runtime"
```

---

### Task 3: Start Optional MLX and llama.cpp VLM Servers

**Files:**
- Modify: `src-tauri/python/ocr_pipeline.py`
- Modify: `src-tauri/python/test_ocr_pipeline.py`

**Interfaces:**
- Consumes: `RuntimeInfo` and runtime options from Task 2.
- Produces: `pipeline_kwargs(runtime, options) -> dict`.
- Produces: `_ensure_vlm_server(runtime, options) -> None`.

- [ ] **Step 1: Write failing pipeline configuration tests**

```python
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
```

- [ ] **Step 2: Run the tests and verify they fail**

Run:

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
```

Expected: FAIL because `pipeline_kwargs` does not exist.

- [ ] **Step 3: Implement exact PaddleOCR constructor arguments**

```python
def pipeline_kwargs(runtime: RuntimeInfo, options: dict) -> dict:
    kwargs = {"pipeline_version": PIPELINE_VERSION, "device": "cpu"}
    if runtime.runtime == "cuda":
        kwargs["device"] = "gpu"
    elif runtime.runtime == "mlx":
        kwargs.update(
            vl_rec_backend="mlx-vlm-server",
            vl_rec_server_url="http://127.0.0.1:8111/",
            vl_rec_api_model_name=MODEL_NAME,
        )
    elif runtime.runtime == "vulkan":
        kwargs.update(
            vl_rec_backend="llama-cpp-server",
            vl_rec_server_url="http://127.0.0.1:8112/v1",
            vl_rec_api_model_name=MODEL_NAME,
        )
    return kwargs
```

- [ ] **Step 4: Write server command tests**

Patch `subprocess.Popen` and `_endpoint_ready`. Assert MLX starts:

```text
mlx_vlm.server --port 8111
```

Assert Windows AMD starts:

```text
llama-server.exe -m model.gguf --mmproj mmproj.gguf --host 127.0.0.1 --port 8112 --temp 0 -ngl 99
```

Assert `_ensure_vlm_server` raises a clear `RuntimeError` when the process starts but its health endpoint never responds.

- [ ] **Step 5: Implement bounded server startup**

Use `shutil.which`, `subprocess.Popen`, and the existing `urlopen` approach. Check the endpoint first, start only when absent, poll at most 20 times with 0.5-second intervals, and retain the child process for the duration of the Python OCR process. Do not start a server for CPU or CUDA.

Before starting an absent MLX server, write a progress record with stage `model`, message `PaddleOCR-VL-1.6 모델 확인 및 다운로드 중`, and progress `0`. The MLX server may populate the standard Hugging Face cache on first use; the UI must display this state without inventing a download percentage.

- [ ] **Step 6: Run all Python tests**

Run:

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
```

Expected: PASS.

- [ ] **Step 7: Commit server integration**

```powershell
git add src-tauri/python/ocr_pipeline.py src-tauri/python/test_ocr_pipeline.py
git commit -m "feat: connect PaddleOCR to MLX and Vulkan servers"
```

---

### Task 4: Use Full-PDF Inference and Cross-Page Reconstruction

**Files:**
- Modify: `src-tauri/python/ocr_pipeline.py`
- Modify: `src-tauri/python/test_ocr_pipeline.py`

**Interfaces:**
- Consumes: `resolve_runtime`, `_ensure_vlm_server`, and `pipeline_kwargs`.
- Produces: `run_pipeline(input_path, output_dir, progress_file, total_pages, device="auto", runtime_options=None) -> dict`.
- Result keys: `markdown_path`, `markdown`, `warning`, `runtime`.

- [ ] **Step 1: Write a failing full-document test with a fake pipeline**

```python
class FakeResult:
    def __init__(self, text):
        self.text = text

    def save_to_markdown(self, save_path):
        pathlib.Path(save_path, "combined.md").write_text(self.text, encoding="utf-8")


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
```

Patch `_create_pipeline` to return `FakePipeline`, call `run_pipeline`, then assert:

```python
self.assertEqual(fake.predicted, input_path)
self.assertEqual(fake.restructured[1], {
    "merge_tables": True,
    "relevel_titles": True,
    "concatenate_pages": True,
})
self.assertIn("Merged table", result["markdown"])
self.assertEqual(result["runtime"]["runtime"], "cpu")
```

- [ ] **Step 2: Run the test and verify it fails**

Run:

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
```

Expected: FAIL because the current code splits the PDF and never calls `restructure_pages`.

- [ ] **Step 3: Implement full-PDF inference**

Implement this flow:

```python
runtime = resolve_runtime(device, runtime_options)
_ensure_vlm_server(runtime, runtime_options or {})
pipeline = _create_pipeline(runtime, runtime_options or {})
pages = []
for index, result in enumerate(pipeline.predict(input=input_path), start=1):
    pages.append(result)
    _write_progress(progress_file, index, total_pages or index)
restructured = pipeline.restructure_pages(
    pages,
    merge_tables=True,
    relevel_titles=True,
    concatenate_pages=True,
)
for result in restructured:
    result.save_to_markdown(save_path=output_dir)
```

Read the generated Markdown, run the existing image-link rewrite once against `output_dir`, and return the runtime dictionary. Keep output writes UTF-8.

- [ ] **Step 4: Add failure-path tests**

Test that:

- no Markdown file raises `RuntimeError("PaddleOCR-VL-1.6이 Markdown 결과를 생성하지 못했습니다.")`;
- a GPU server failure retries once with `RuntimeInfo("cpu", "CPU", warning=...)`;
- Python writes only inside the per-run temporary output directory supplied by Rust.

- [ ] **Step 5: Run all Python tests**

Run:

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
```

Expected: PASS.

- [ ] **Step 6: Commit the full pipeline**

```powershell
git add src-tauri/python/ocr_pipeline.py src-tauri/python/test_ocr_pipeline.py
git commit -m "feat: restructure PaddleOCR results across pages"
```

---

### Task 5: Expose Runtime Probe and Job-Scoped Progress Through Tauri

**Files:**
- Modify: `src-tauri/src/main.rs:1-436`
- Modify: `src/App.tsx:1-675`
- Modify: `package.json`
- Modify: `src-tauri/Cargo.toml`

**Interfaces:**
- Produces Rust `RuntimeInfo { runtime, device, experimental, warning }`.
- Produces Tauri command `detect_ocr_runtime(device, runtime_options)`.
- Conversion request fields: `jobId`, `pdfPath`, `outputDir`, `outputStem`, `device`, `runtimeOptions`.
- Progress event fields: `jobId`, `stage`, `message`, `progress`, `elapsedSeconds`, `etaSeconds`.
- Conversion result fields: `markdownPath`, `markdown`, `outputDir`, `warning`, `runtime`.
- Apply `#[serde(rename_all = "camelCase")]` to Rust progress and result structs so these field names match the frontend contract.

- [ ] **Step 1: Add a failing Rust JSON parsing test**

Inside `main.rs` add:

```rust
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_runtime_info() {
        let info: RuntimeInfo = serde_json::from_str(
            r#"{"runtime":"vulkan","device":"AMD Radeon","experimental":true,"warning":null}"#,
        )
        .unwrap();
        assert_eq!(info.runtime, "vulkan");
        assert!(info.experimental);
    }
}
```

- [ ] **Step 2: Run Rust tests and verify the type is missing**

Run:

```powershell
cargo test --manifest-path src-tauri/Cargo.toml
```

Expected: FAIL because `RuntimeInfo` does not exist.

- [ ] **Step 3: Add Rust request and result types**

```rust
#[derive(Clone, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
struct RuntimeInfo {
    runtime: String,
    device: String,
    experimental: bool,
    warning: Option<String>,
}

#[derive(Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
struct RuntimeOptions {
    llama_server_path: Option<String>,
    llama_model_path: Option<String>,
    llama_mmproj_path: Option<String>,
}
```

Remove `backend` and `glm_api_key` from `ConvertRequest`. Add `job_id`, `output_stem`, and `runtime_options`.

- [ ] **Step 4: Add the Python `--probe` mode**

Change Python argparse so `--probe` does not require input/output. It must print only:

```python
print(json.dumps(resolve_runtime(device, runtime_options).to_dict(), ensure_ascii=False))
```

Pass runtime options to Python as one JSON environment variable, `OCRA_RUNTIME_OPTIONS`.

- [ ] **Step 5: Implement `detect_ocr_runtime`**

Launch the same Python script with `--probe`, `OCRA_DEVICE`, and `OCRA_RUNTIME_OPTIONS`; parse the last non-empty stdout line into `RuntimeInfo`. Register it in `tauri::generate_handler!`.

- [ ] **Step 6: Tag every progress event with the request job ID**

Add `job_id: &str` to `emit_progress` and include:

```rust
"jobId": job_id
```

Update every call in `convert_pdf_to_markdown`.

- [ ] **Step 7: Make output names collision-safe in Rust**

Add:

```rust
fn available_path(dir: &Path, stem: &str, extension: &str) -> PathBuf
```

Try `<stem>.<extension>`, then `<stem>-2.<extension>`, `<stem>-3.<extension>`, and so on. Add a unit test using a temporary directory under `std::env::temp_dir()` and remove only the exact test directory afterward.

Keep Python output inside the existing per-run temporary directory. Only after OCR and optional EPUB generation succeed, move each completed artifact to its `available_path`; on failure, delete only that exact temporary run directory and leave existing destination files unchanged.

- [ ] **Step 8: Make the current frontend compile against the single-engine contract**

In `App.tsx`:

- remove `platform`, `isMac`, `backendMode`, `glmApiKey`, and their effects;
- remove the OCR backend and API key controls;
- stop sending `backend` and `glmApiKey`;
- send a temporary `jobId: "single-job"` and derive `outputDir`/`outputStem` from the selected save path until the UI plan replaces this flow.

Remove `@tauri-apps/plugin-os` from `package.json`, `tauri-plugin-os` from Cargo, and `.plugin(tauri_plugin_os::init())` from Rust. Keep the dialog permission.

Add `@types/react` and `@types/react-dom` to `devDependencies`; the baseline strict TypeScript build currently lacks both declarations.

- [ ] **Step 9: Run focused verification**

Run:

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
cargo test --manifest-path src-tauri/Cargo.toml
pnpm.cmd build
```

Expected: all commands exit 0.

- [ ] **Step 10: Commit the Tauri contract**

```powershell
git add src/App.tsx package.json pnpm-lock.yaml src-tauri/Cargo.toml src-tauri/src/main.rs
git commit -m "feat: expose PaddleOCR runtime through Tauri"
```

---

### Task 6: Runtime Smoke Tests and Documentation

**Files:**
- Modify: `README.md`
- Test: `src-tauri/python/test_ocr_pipeline.py`

**Interfaces:**
- Consumes the runtime contract from Tasks 2-5.
- Produces operator instructions for CPU, CUDA, MLX, and Windows AMD Vulkan.

- [ ] **Step 1: Add exact installation and fallback documentation**

Document:

- CPU: install `requirements.txt`.
- NVIDIA: replace CPU PaddlePaddle with the official CUDA wheel matching the installed CUDA version.
- Apple Silicon: `mlx-vlm>=0.3.11`; first use may populate the Hugging Face model cache.
- Windows AMD: install a Vulkan-enabled `llama-server`, download the official PaddleOCR-VL-1.6 GGUF and mmproj, then select their paths in settings.
- Windows AMD is experimental and CPU fallback is expected when Vulkan probing fails.

Link the five official references already recorded in the design spec.

- [ ] **Step 2: Run all automated checks**

```powershell
python -m unittest discover -s src-tauri/python -p "test_*.py" -v
cargo test --manifest-path src-tauri/Cargo.toml
pnpm.cmd build
```

Expected: all commands exit 0.

- [ ] **Step 3: Run the CPU smoke test**

Use one small PDF containing text, one table, and one formula. Run the app with device `CPU`; confirm one Markdown file is created, table markup is present, and progress reaches 100%.

- [ ] **Step 4: Run available hardware checks without claiming unavailable devices**

For each available device:

- Apple Silicon: confirm runtime `mlx`.
- NVIDIA: confirm runtime `cuda`.
- Windows AMD: confirm runtime `vulkan`, `experimental=true`.

If hardware is unavailable, record `not run: hardware unavailable` and rely on command-construction plus fallback tests.

- [ ] **Step 5: Commit documentation**

```powershell
git add README.md
git commit -m "docs: explain PaddleOCR acceleration setup"
```
