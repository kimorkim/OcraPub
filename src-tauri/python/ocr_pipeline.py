import argparse
import importlib.util
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from dataclasses import asdict, dataclass
from urllib.request import urlopen


PIPELINE_VERSION = "v1.6"
MODEL_NAME = "PaddlePaddle/PaddleOCR-VL-1.6"
_VLM_PROCESSES: list[subprocess.Popen] = []


@dataclass(frozen=True)
class RuntimeInfo:
    runtime: str
    device: str
    experimental: bool = False
    warning: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _cuda_device() -> str | None:
    try:
        import paddle

        if not paddle.is_compiled_with_cuda() or not paddle.device.cuda.device_count():
            return None
        return paddle.device.cuda.get_device_name(0)
    except Exception:
        return None


def _mlx_available() -> bool:
    return importlib.util.find_spec("mlx_vlm") is not None


def _llama_vulkan_device(options: dict) -> str | None:
    paths = (
        options.get("llamaServerPath"),
        options.get("llamaModelPath"),
        options.get("llamaMmprojPath"),
    )
    if not all(paths) or not all(os.path.isfile(path) for path in paths):
        return None
    try:
        result = subprocess.run(
            [paths[0], "--list-devices"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    return next((line for line in result.stdout.splitlines() if "Vulkan" in line or "AMD" in line), None)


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
    warning = None
    if requested == "gpu":
        warning = (
            "Requested GPU runtime is unavailable; using CPU. Make MLX-VLM available to enable Apple Silicon / Metal acceleration."
            if platform_name == "darwin"
            else "Requested GPU runtime is unavailable; using CPU. Configure CUDA or valid llama-server and GGUF paths for Windows AMD Vulkan."
        )
    return RuntimeInfo("cpu", "CPU", warning=warning)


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


def _endpoint_ready(endpoint: str) -> bool:
    try:
        with urlopen(endpoint, timeout=1):
            return True
    except OSError:
        return False


def _write_model_progress(path: str | None) -> None:
    if not path:
        return
    payload = {
        "stage": "model",
        "message": "PaddleOCR-VL-1.6 모델 확인 및 다운로드 중",
        "progress": 0,
    }
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
    except OSError as exc:
        raise RuntimeError("Unable to write model preparation progress. Retry with CPU.") from exc


def _ensure_vlm_server(runtime: RuntimeInfo, options: dict) -> None:
    if runtime.runtime == "mlx":
        endpoint = "http://127.0.0.1:8111/health"
    elif runtime.runtime == "vulkan":
        endpoint = "http://127.0.0.1:8112/health"
    else:
        return

    if _endpoint_ready(endpoint):
        return

    if runtime.runtime == "mlx":
        _write_model_progress(options.get("progressFile"))
        command = shutil.which("mlx_vlm.server")
        if not command:
            raise RuntimeError("MLX-VLM server is unavailable. Install mlx-vlm or retry with CPU.")
        args = [command, "--port", "8111"]
    else:
        command = shutil.which(options.get("llamaServerPath", ""))
        model = options.get("llamaModelPath")
        mmproj = options.get("llamaMmprojPath")
        if not command or not model or not mmproj:
            raise RuntimeError("llama.cpp server or GGUF models are unavailable. Configure them or retry with CPU.")
        args = [
            command,
            "-m",
            model,
            "--mmproj",
            mmproj,
            "--host",
            "127.0.0.1",
            "--port",
            "8112",
            "--temp",
            "0",
            "-ngl",
            "99",
        ]
    try:
        _VLM_PROCESSES.append(subprocess.Popen(args))
    except OSError as exc:
        raise RuntimeError("VLM server could not start. Retry with CPU.") from exc
    for _ in range(20):
        time.sleep(0.5)
        if _endpoint_ready(endpoint):
            return
    raise RuntimeError("VLM server did not become ready. Retry with CPU.")


def _write_progress(path: str | None, page: int, total: int) -> None:
    if not path:
        return
    payload = {"page": page, "total": total, "message": f"페이지 {page}/{total}"}
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
    except Exception:
        pass


def _rewrite_images(markdown: str, page_dir: str, output_dir: str, page_index: int, all_dir: str | None) -> str:
    image_dir_name = os.environ.get("OCRA_IMAGE_DIR_NAME", "imgs")
    image_dir = os.path.join(output_dir, image_dir_name)
    os.makedirs(image_dir, exist_ok=True)
    search_dirs = [page_dir]
    if all_dir:
        search_dirs.append(all_dir)
    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

    def replace_match(match: re.Match) -> str:
        raw = match.group(1).strip()
        if raw.startswith("http://") or raw.startswith("https://") or raw.startswith("data:"):
            return match.group(0)
        src_path = None
        raw_clean = raw.replace("\\", "/")
        try:
            from urllib.parse import unquote
        except Exception:
            unquote = None
        raw_decoded = unquote(raw_clean) if unquote else raw_clean
        candidates = [raw_clean]
        if raw_decoded != raw_clean:
            candidates.append(raw_decoded)
        if raw_clean.startswith("./"):
            candidates.append(raw_clean[2:])
        for prefix in ("imgs/", "images/"):
            if raw_clean.startswith(prefix):
                candidates.append(raw_clean[len(prefix):])
        file_name = os.path.basename(raw_decoded)
        file_stem = os.path.splitext(file_name)[0] if file_name else ""
        candidates.append(file_name)
        for base in search_dirs:
            for candidate in candidates:
                candidate_path = os.path.join(base, candidate)
                if os.path.exists(candidate_path):
                    src_path = candidate_path
                    break
            if src_path:
                break
        if not src_path and file_name:
            for base in search_dirs:
                for root, _dirs, files in os.walk(base):
                    if file_name in files:
                        src_path = os.path.join(root, file_name)
                        break
                if src_path:
                    break
        if not src_path and file_stem:
            for base in search_dirs:
                for root, _dirs, files in os.walk(base):
                    for candidate_name in files:
                        if os.path.splitext(candidate_name)[0] == file_stem:
                            src_path = os.path.join(root, candidate_name)
                            break
                    if src_path:
                        break
                if src_path:
                    break
        if not src_path:
            return match.group(0)
        target_name = f"p{page_index:04d}_{file_name}"
        target_path = os.path.join(image_dir, target_name)
        if not os.path.exists(target_path):
            try:
                with open(src_path, "rb") as src, open(target_path, "wb") as dst:
                    dst.write(src.read())
            except Exception:
                return match.group(0)
        return match.group(0).replace(raw, f"{image_dir_name}/{target_name}")

    md = re.sub(r"!\[[^\\]]*\\]\\(([^)]+)\\)", replace_match, markdown)
    md = re.sub(r"<img\\s+[^>]*src=\\\\?[\"']([^\"']+)\\\\?[\"'][^>]*>", replace_match, md)
    for base in search_dirs:
        for root, _dirs, files in os.walk(base):
            for file_name in files:
                ext = os.path.splitext(file_name)[1].lower()
                if ext not in image_exts:
                    continue
                src_path = os.path.join(root, file_name)
                target_path = os.path.join(image_dir, file_name)
                if os.path.exists(target_path):
                    continue
                try:
                    with open(src_path, "rb") as src, open(target_path, "wb") as dst:
                        dst.write(src.read())
                except Exception:
                    pass
    return md


def _create_pipeline(runtime: RuntimeInfo, options: dict):
    try:
        from paddleocr import PaddleOCRVL
    except Exception as exc:
        raise RuntimeError(
            "PaddleOCR 패키지를 불러오지 못했습니다. requirements.txt 설치 여부를 확인하세요."
        ) from exc
    return PaddleOCRVL(model_name=MODEL_NAME, **pipeline_kwargs(runtime, options))


def _run_pipeline_attempt(
    runtime: RuntimeInfo,
    input_path: str,
    output_dir: str,
    progress_file: str | None,
    total_pages: int | None,
    options: dict,
) -> dict:
    _ensure_vlm_server(runtime, options)
    pipeline = _create_pipeline(runtime, options)
    existing_markdown = set(glob.glob(os.path.join(output_dir, "*.md")))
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

    markdown_files = set(glob.glob(os.path.join(output_dir, "*.md"))) - existing_markdown
    if len(markdown_files) != 1:
        raise RuntimeError(
            "PaddleOCR-VL-1.6이 Markdown 결과를 생성하지 못했습니다. "
            f"output_dir={output_dir}; files={sorted(markdown_files)}"
        )
    markdown_path = markdown_files.pop()
    with open(markdown_path, "r", encoding="utf-8") as handle:
        markdown = handle.read()
    markdown = _rewrite_images(markdown, output_dir, output_dir, 1, None)
    with open(markdown_path, "w", encoding="utf-8") as handle:
        handle.write(markdown)
    return {
        "markdown_path": markdown_path,
        "markdown": markdown,
        "warning": runtime.warning,
        "runtime": runtime.to_dict(),
    }


def _remove_new_outputs(output_dir: str, existing_outputs: set[str]) -> None:
    for name in set(os.listdir(output_dir)) - existing_outputs:
        path = os.path.join(output_dir, name)
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError:
            pass


def run_pipeline(
    input_path: str,
    output_dir: str,
    progress_file: str | None,
    total_pages: int | None,
    device: str = "auto",
    runtime_options: dict | None = None,
) -> dict:
    options = dict(runtime_options or {})
    if progress_file:
        options["progressFile"] = progress_file
    runtime = resolve_runtime(device, options)
    os.makedirs(output_dir, exist_ok=True)
    existing_outputs = set(os.listdir(output_dir))
    try:
        return _run_pipeline_attempt(
            runtime,
            input_path,
            output_dir,
            progress_file,
            total_pages,
            options,
        )
    except Exception as exc:
        if runtime.runtime == "cpu":
            raise
        _remove_new_outputs(output_dir, existing_outputs)
        cpu_runtime = RuntimeInfo(
            "cpu",
            "CPU",
            warning=(
                f"{runtime.device} acceleration failed: {exc} Retried once on CPU. "
                "Check the accelerator, server, and model configuration before retrying GPU."
            ),
        )
        return _run_pipeline_attempt(
            cpu_runtime,
            input_path,
            output_dir,
            progress_file,
            total_pages,
            options,
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--input", required=False, help="입력 PDF 경로")
    parser.add_argument("--output", required=False, help="출력 디렉터리")
    parser.add_argument("--progress-file", required=False, help="진행률 저장 경로")
    parser.add_argument("--total-pages", required=False, type=int, help="총 페이지 수")
    parser.add_argument("--result-json", required=False, help="결과 JSON 저장 경로")
    args = parser.parse_args()

    try:
        device = os.environ.get("OCRA_DEVICE", "auto")
        runtime_options = json.loads(os.environ.get("OCRA_RUNTIME_OPTIONS", "{}"))
        if args.probe:
            print(json.dumps(resolve_runtime(device, runtime_options).to_dict(), ensure_ascii=False))
            return
        if not args.input or not args.output:
            parser.error("--input and --output are required unless --probe is used")
        result = run_pipeline(
            args.input,
            args.output,
            args.progress_file,
            args.total_pages,
            device=device,
            runtime_options=runtime_options,
        )
        payload = json.dumps(result, ensure_ascii=False)
        if args.result_json:
            with open(args.result_json, "w", encoding="utf-8") as handle:
                handle.write(payload)
        print(payload)
        sys.stdout.flush()
    except Exception as exc:
        traceback.print_exc()
        print(str(exc), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
