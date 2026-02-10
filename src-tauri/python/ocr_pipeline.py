import argparse
import ast
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.request import urlopen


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


def _load_mlx_model(model_id: str):
    from mlx_vlm import load

    loaded = load(model_id)
    if isinstance(loaded, tuple) and len(loaded) >= 2:
        return loaded[0], loaded[1]
    if isinstance(loaded, dict) and "model" in loaded and "processor" in loaded:
        return loaded["model"], loaded["processor"]
    raise RuntimeError("mlx_vlm.load() 반환값 형식을 확인할 수 없습니다.")


def _extract_generation_text(text: str) -> str:
    if not text:
        return ""
    if "GenerationResult(" not in text:
        return text
    key = "text="
    idx = text.find(key)
    if idx == -1:
        return text
    rest = text[idx + len(key) :].lstrip()
    if rest and rest[0] in ("'", '"'):
        quote = rest[0]
        escaped = False
        end = None
        for i in range(1, len(rest)):
            ch = rest[i]
            if escaped:
                escaped = False
                continue
            if ch == "\\":
                escaped = True
                continue
            if ch == quote:
                end = i
                break
        if end is not None:
            raw = rest[: end + 1]
            try:
                return ast.literal_eval(raw)
            except Exception:
                return rest[1:end]
    for sep in (", token=", ", prompt_tokens=", ", generation_tokens=", ")"):
        pos = rest.find(sep)
        if pos != -1:
            return rest[:pos].strip()
    return rest.strip()


def _is_dummy_text(text: str) -> bool:
    cleaned = text.strip()
    if not cleaned:
        return True
    lower = cleaned.lower()
    if "quick brown fox jumps over the lazy dog" in lower:
        return True
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    if len(lines) >= 8 and len(set(lines)) == 1:
        return True
    return False


def _cleanup_mlx_text(text: str) -> str:
    if not text:
        return ""
    cleaned = text.strip()
    if not cleaned:
        return ""
    tex_count = cleaned.count("\\text{")
    backslash_ratio = cleaned.count("\\") / max(1, len(cleaned))
    if tex_count >= 8 or backslash_ratio > 0.08:
        cleaned = cleaned.replace("\\text{", "").replace("{", " ").replace("}", " ")
        cleaned = re.sub(r"\\s+", " ", cleaned).strip()
        cleaned = re.sub(r"\\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    alnum_ratio = sum(ch.isalnum() for ch in cleaned) / max(1, len(cleaned))
    if alnum_ratio < 0.2:
        return ""
    return cleaned


def _mlx_generate_with_api(model, processor, prompt: str, image, max_tokens: int) -> str:
    from mlx_vlm import generate
    try:
        result = generate(
            model,
            processor,
            prompt=prompt,
            image=image,
            max_tokens=max_tokens,
            temperature=0.0,
        )
    except TypeError:
        try:
            result = generate(model, processor, prompt, image, max_tokens=max_tokens, temperature=0.0)
        except TypeError:
            result = generate(model, processor, prompt, image)
    def normalize(value) -> str:
        if value is None:
            return ""
        if isinstance(value, dict) and "text" in value:
            return str(value["text"])
        if hasattr(value, "text"):
            return str(getattr(value, "text"))
        return str(value)

    if isinstance(result, (list, tuple)):
        return _extract_generation_text(normalize(result[0]) if result else "")
    return _extract_generation_text(normalize(result))


def _mlx_generate_with_cli(image, model_id: str, prompt: str, max_tokens: int) -> str:
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        image_path = handle.name
        image.save(image_path)
    try:
        cmd = [
            sys.executable,
            "-m",
            "mlx_vlm.generate",
            "--model",
            model_id,
            "--max-tokens",
            str(max_tokens),
            "--temperature",
            "0.0",
            "--prompt",
            prompt,
            "--image",
            image_path,
        ]
        output = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if output.returncode != 0:
            raise RuntimeError(output.stderr.strip() or "mlx_vlm 실행 실패")
        lines = [line.strip() for line in output.stdout.splitlines() if line.strip()]
        last_line = lines[-1] if lines else ""
        return _extract_generation_text(last_line)
    finally:
        try:
            os.remove(image_path)
        except Exception:
            pass


def _build_mlx_prompts(primary: str) -> list[str]:
    candidates = [
        primary,
        "OCR:",
        "OCR: Return plain text only. Preserve line breaks. Do not use LaTeX or markdown.",
        "Extract all text from the image. Preserve line breaks. Output plain text only.",
    ]
    seen: set[str] = set()
    prompts: list[str] = []
    for item in candidates:
        value = item.strip()
        if not value or value in seen:
            continue
        seen.add(value)
        prompts.append(value)
    return prompts


def _run_mlx_ocr(
    input_path: str,
    output_dir: str,
    progress_file: str | None,
    total_pages: int | None,
) -> dict:
    try:
        import pypdfium2 as pdfium
        from PIL import Image
    except Exception as exc:
        raise RuntimeError("mlx OCR 의존성을 불러오지 못했습니다. requirements.txt 설치 여부를 확인하세요.") from exc

    model_id = os.environ.get("OCRA_MLX_MODEL", "mlx-community/PaddleOCR-VL-1.5-bf16")
    prompt = os.environ.get(
        "OCRA_MLX_PROMPT",
        "OCR: Return plain text only. Preserve line breaks. Do not use LaTeX or markdown.",
    )
    max_tokens = int(os.environ.get("OCRA_MLX_MAX_TOKENS", "1024"))
    scale = float(os.environ.get("OCRA_MLX_SCALE", str(200 / 72)))
    warning = None
    pdf = pdfium.PdfDocument(input_path)
    total = total_pages or len(pdf)
    combined_md_parts: list[str] = []
    model = processor = None
    use_cli = False

    try:
        model, processor = _load_mlx_model(model_id)
    except Exception as exc:
        warning = f"mlx 모델 로드 실패로 CLI 방식으로 전환했습니다. ({exc})"
        use_cli = True

    for index in range(len(pdf)):
        page = pdf[index]
        image = page.render(scale=scale).to_pil()
        if not isinstance(image, Image.Image):
            image = Image.fromarray(image)
        if image.mode != "RGB":
            image = image.convert("RGB")

        text = ""
        prompt_candidates = _build_mlx_prompts(prompt)
        for candidate in prompt_candidates:
            if use_cli:
                text = _mlx_generate_with_cli(image, model_id, candidate, max_tokens)
            else:
                try:
                    text = _mlx_generate_with_api(model, processor, candidate, image, max_tokens)
                except Exception as exc:
                    warning = f"mlx API 호출 실패로 CLI 방식으로 전환했습니다. ({exc})"
                    use_cli = True
                    text = _mlx_generate_with_cli(image, model_id, candidate, max_tokens)
            text = _cleanup_mlx_text(text)
            if not _is_dummy_text(text):
                break
        if warning is None and _is_dummy_text(text):
            warning = "mlx OCR 결과가 반복 텍스트/빈 결과로 판단되어 품질이 낮을 수 있습니다."
        combined_md_parts.append(text.strip())
        _write_progress(progress_file, index + 1, total)

    combined_md = "\n\n---\n\n".join(part for part in combined_md_parts if part)
    combined_path = os.path.join(output_dir, "combined.md")
    with open(combined_path, "w", encoding="utf-8") as handle:
        handle.write(combined_md)

    return {"markdown_path": combined_path, "markdown": combined_md, "warning": warning}


def _run_glm_ocr(
    input_path: str,
    output_dir: str,
    progress_file: str | None,
    total_pages: int | None,
    device: str,
) -> dict:
    try:
        import pypdfium2 as pdfium
        from PIL import Image
        from glmocr import parse
    except Exception as exc:
        raise RuntimeError(
            "GLM-OCR SDK 의존성을 불러오지 못했습니다. requirements.txt 설치 여부를 확인하세요."
        ) from exc

    _ = device  # SDK 파이프라인은 자체 설정/서버 구성 사용
    scale = float(os.environ.get("OCRA_GLM_SCALE", str(200 / 72)))
    mode_env = os.environ.get("OCRA_GLM_MODE", "auto").strip().lower()
    api_key = os.environ.get("OCRA_GLM_API_KEY") or os.environ.get("GLMOCR_API_KEY")
    api_url = os.environ.get("OCRA_GLM_API_URL")
    glm_model = os.environ.get("OCRA_GLM_MODEL", "glm-ocr")
    timeout = int(os.environ.get("OCRA_GLM_TIMEOUT", "300"))
    enable_layout = os.environ.get("OCRA_GLM_ENABLE_LAYOUT", "1") != "0"
    if mode_env not in ("auto", "maas", "selfhosted"):
        mode_env = "auto"
    mode = "maas" if mode_env == "auto" and api_key else ("selfhosted" if mode_env == "auto" else mode_env)
    warning = None

    def run_local_glm_fallback(images: list[str]) -> str:
        try:
            import torch
            from PIL import Image
            from transformers import AutoModelForImageTextToText, AutoProcessor
        except Exception as exc:
            raise RuntimeError(
                "GLM 로컬 폴백(Transformers) 의존성을 불러오지 못했습니다. "
                "requirements.txt 설치 여부를 확인하세요."
            ) from exc

        model_id = os.environ.get("OCRA_GLM_FALLBACK_MODEL", "zai-org/GLM-OCR")
        local_prompt = os.environ.get("OCRA_GLM_FALLBACK_PROMPT", "Text Recognition:")
        local_max_tokens = int(os.environ.get("OCRA_GLM_FALLBACK_MAX_TOKENS", "512"))
        local_max_pixels = int(os.environ.get("OCRA_GLM_FALLBACK_MAX_PIXELS", str(896 * 896)))

        requested = (device or "auto").lower()
        if requested == "gpu":
            if torch.cuda.is_available():
                local_device = "cuda"
            elif torch.backends.mps.is_available():
                local_device = "mps"
            else:
                local_device = "cpu"
        elif requested == "cpu":
            local_device = "cpu"
        else:
            local_device = "cuda" if torch.cuda.is_available() else ("mps" if torch.backends.mps.is_available() else "cpu")
        if local_device == "mps":
            # GLM은 MPS에서 메모리 급등이 잦아 CPU로 강제.
            local_device = "cpu"

        processor = AutoProcessor.from_pretrained(model_id)
        model_instance = AutoModelForImageTextToText.from_pretrained(
            pretrained_model_name_or_path=model_id,
            torch_dtype="auto",
        ).to(local_device)
        model_instance.eval()

        pages: list[str] = []
        for idx, image_path in enumerate(images, start=1):
            image = Image.open(image_path).convert("RGB")
            width, height = image.size
            if width * height > local_max_pixels:
                ratio = (local_max_pixels / float(width * height)) ** 0.5
                new_size = (max(64, int(width * ratio)), max(64, int(height * ratio)))
                image = image.resize(new_size)

            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "image": image},
                        {"type": "text", "text": local_prompt},
                    ],
                }
            ]
            inputs = processor.apply_chat_template(
                messages,
                tokenize=True,
                add_generation_prompt=True,
                return_dict=True,
                return_tensors="pt",
            ).to(model_instance.device)
            inputs.pop("token_type_ids", None)
            generated_ids = model_instance.generate(**inputs, max_new_tokens=local_max_tokens)
            text = processor.decode(
                generated_ids[0][inputs["input_ids"].shape[1] :],
                skip_special_tokens=True,
            ).strip()
            if text:
                pages.append(text)
            _write_progress(progress_file, idx, total)
        return "\n\n---\n\n".join(pages)

    def endpoint_ready(url: str) -> bool:
        try:
            with urlopen(url, timeout=2) as resp:
                return 200 <= getattr(resp, "status", 200) < 500
        except Exception:
            return False

    def ensure_ollama_server() -> bool:
        if endpoint_ready("http://127.0.0.1:11434"):
            return True
        try:
            subprocess.Popen(
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:
            return False
        for _ in range(20):
            if endpoint_ready("http://127.0.0.1:11434"):
                return True
            time.sleep(0.5)
        return False

    pdf = pdfium.PdfDocument(input_path)
    total = total_pages or len(pdf)
    page_images: list[str] = []
    for index in range(len(pdf)):
        page = pdf[index]
        image = page.render(scale=scale).to_pil()
        if not isinstance(image, Image.Image):
            image = Image.fromarray(image)
        if image.mode != "RGB":
            image = image.convert("RGB")
        page_path = os.path.join(output_dir, f"glm_page_{index + 1:04d}.png")
        image.save(page_path)
        page_images.append(page_path)
        _write_progress(progress_file, index + 1, total)

    try:
        result = parse(
            page_images,
            mode=mode,
            api_key=api_key,
            api_url=api_url,
            model=glm_model,
            timeout=timeout,
            enable_layout=enable_layout,
        )
    except Exception as exc:
        exc_text = str(exc)
        if "Failed to connect to API server" in exc_text:
            if mode == "selfhosted":
                ollama_ready = ensure_ollama_server()
                if ollama_ready:
                    try:
                        result = parse(
                            page_images,
                            mode="selfhosted",
                            api_url=os.environ.get(
                                "OCRA_GLM_OLLAMA_API_URL", "http://127.0.0.1:11434/v1/chat/completions"
                            ),
                            model=os.environ.get("OCRA_GLM_OLLAMA_MODEL", "glm-ocr"),
                            timeout=timeout,
                            enable_layout=enable_layout,
                        )
                        warning = "GLM 로컬 API 서버(8080) 미연결로 Ollama 자동 폴백을 사용했습니다."
                    except Exception as inner:
                        try:
                            combined_md = run_local_glm_fallback(page_images)
                            for page_path in page_images:
                                try:
                                    os.remove(page_path)
                                except Exception:
                                    pass
                            combined_path = os.path.join(output_dir, "combined.md")
                            with open(combined_path, "w", encoding="utf-8") as handle:
                                handle.write(combined_md)
                            return {
                                "markdown_path": combined_path,
                                "markdown": combined_md,
                                "warning": "GLM SDK/Ollama 연결 실패로 로컬 Transformers 폴백을 사용했습니다.",
                            }
                        except Exception as fallback_exc:
                            raise RuntimeError(
                                "GLM self-hosted 모드 연결 실패: vLLM/SGLang 서버(127.0.0.1:8080) 또는 "
                                "Ollama(glm-ocr) 실행 상태를 확인하세요. "
                                f"(원인: {inner}; 로컬 폴백 실패: {fallback_exc})"
                            ) from fallback_exc
                else:
                    try:
                        combined_md = run_local_glm_fallback(page_images)
                        for page_path in page_images:
                            try:
                                os.remove(page_path)
                            except Exception:
                                pass
                        combined_path = os.path.join(output_dir, "combined.md")
                        with open(combined_path, "w", encoding="utf-8") as handle:
                            handle.write(combined_md)
                        return {
                            "markdown_path": combined_path,
                            "markdown": combined_md,
                            "warning": "GLM API 서버/Ollama 연결 실패로 로컬 Transformers 폴백을 사용했습니다.",
                        }
                    except Exception as fallback_exc:
                        raise RuntimeError(
                            "GLM self-hosted 모드 연결 실패: 127.0.0.1:8080 서버가 없고, "
                            "Ollama 자동 기동에도 실패했습니다. "
                            "OCRA_GLM_API_KEY를 설정해 MaaS를 사용하거나 로컬 서버를 실행하세요. "
                            f"(로컬 폴백 실패: {fallback_exc})"
                        ) from fallback_exc
            else:
                raise RuntimeError(
                    "GLM MaaS 모드 연결 실패: OCRA_GLM_API_KEY/GLMOCR_API_KEY 값과 "
                    f"네트워크 접근을 확인하세요. ({exc_text})"
                ) from exc
        raise RuntimeError(
            f"GLM-OCR SDK 파이프라인 실행에 실패했습니다. SDK 설정(config.yaml/API 서버) 상태를 확인하세요. ({exc_text})"
        ) from exc

    def collect_markdown(item, idx: int) -> str:
        markdown_attr = getattr(item, "markdown_result", None)
        if isinstance(markdown_attr, str) and markdown_attr.strip():
            return markdown_attr.strip()
        glm_out_dir = os.path.join(output_dir, f"glmocr_output_{idx:04d}")
        os.makedirs(glm_out_dir, exist_ok=True)
        try:
            item.save(output_dir=glm_out_dir)
            md_path = os.path.join(glm_out_dir, "result.md")
            if os.path.exists(md_path):
                with open(md_path, "r", encoding="utf-8") as handle:
                    return handle.read().strip()
        except Exception:
            pass
        return ""

    if isinstance(result, list):
        parts = [collect_markdown(item, idx + 1) for idx, item in enumerate(result)]
        combined_md = "\n\n---\n\n".join(part for part in parts if part.strip())
    else:
        combined_md = collect_markdown(result, 1)
    if not combined_md:
        warning = (
            "GLM-OCR SDK 결과에서 Markdown을 찾지 못했습니다. "
            "MaaS API 키 또는 로컬 vLLM/SGLang 서버 설정을 확인하세요."
        )

    for page_path in page_images:
        try:
            os.remove(page_path)
        except Exception:
            pass

    combined_path = os.path.join(output_dir, "combined.md")
    with open(combined_path, "w", encoding="utf-8") as handle:
        handle.write(combined_md)
    return {"markdown_path": combined_path, "markdown": combined_md, "warning": warning}


def run_pipeline(input_path: str, output_dir: str, progress_file: str | None, total_pages: int | None) -> dict:
    device = os.environ.get("OCRA_DEVICE", "auto").lower()
    warning = None
    is_macos = sys.platform == "darwin"
    backend = os.environ.get("OCRA_BACKEND")
    if not backend:
        backend = "mlx" if is_macos else "paddle"
    cpu_threads = os.environ.get("OCRA_CPU_THREADS")
    if not cpu_threads:
        count = os.cpu_count() or 4
        cpu_threads = str(max(2, count))
    os.makedirs(output_dir, exist_ok=True)
    if backend == "mlx":
        return _run_mlx_ocr(input_path, output_dir, progress_file, total_pages)
    if backend == "glm":
        return _run_glm_ocr(input_path, output_dir, progress_file, total_pages, device)
    if backend == "paddle":
        pass

    if device in ("cpu", "auto"):
        os.environ.setdefault("OMP_NUM_THREADS", cpu_threads)
        os.environ.setdefault("MKL_NUM_THREADS", cpu_threads)
        os.environ.setdefault("OPENBLAS_NUM_THREADS", cpu_threads)
        os.environ.setdefault("NUMEXPR_NUM_THREADS", cpu_threads)
    if device == "gpu":
        try:
            import paddle

            if not paddle.is_compiled_with_cuda():
                warning = "GPU 가속을 선택했지만 CUDA 지원이 없어 CPU로 전환했습니다."
                os.environ["FLAGS_use_gpu"] = "0"
                os.environ["PADDLEOCR_USE_GPU"] = "0"
                os.environ["CUDA_VISIBLE_DEVICES"] = ""
            else:
                os.environ.setdefault("FLAGS_use_gpu", "1")
                os.environ.setdefault("PADDLEOCR_USE_GPU", "1")
        except Exception:
            warning = "GPU 가속 확인에 실패해 CPU로 전환했습니다."
            os.environ["FLAGS_use_gpu"] = "0"
            os.environ["PADDLEOCR_USE_GPU"] = "0"
            os.environ["CUDA_VISIBLE_DEVICES"] = ""
    elif device == "cpu":
        os.environ["FLAGS_use_gpu"] = "0"
        os.environ["PADDLEOCR_USE_GPU"] = "0"
        os.environ["CUDA_VISIBLE_DEVICES"] = ""

    try:
        from paddleocr import PaddleOCRVL
        from pypdf import PdfReader, PdfWriter
    except Exception as exc:
        raise RuntimeError(
            "PaddleOCR 패키지를 불러오지 못했습니다. requirements.txt 설치 여부를 확인하세요."
        ) from exc

    pipeline = PaddleOCRVL()
    reader = PdfReader(input_path)
    pages = reader.pages
    total = total_pages or len(pages)
    combined_md_parts: list[str] = []

    with tempfile.TemporaryDirectory(dir=output_dir) as temp_dir:
        for index, page in enumerate(pages, start=1):
            page_dir = os.path.join(temp_dir, f"page_{index:04d}")
            os.makedirs(page_dir, exist_ok=True)
            page_pdf = os.path.join(page_dir, f"page_{index:04d}.pdf")
            writer = PdfWriter()
            writer.add_page(page)
            with open(page_pdf, "wb") as handle:
                writer.write(handle)

            results = pipeline.predict(page_pdf)
            for res in results:
                res.save_to_markdown(save_path=page_dir)

            md_files = sorted(glob.glob(os.path.join(page_dir, "*.md")), key=os.path.getmtime)
            if md_files:
                md_path = md_files[-1]
                with open(md_path, "r", encoding="utf-8") as handle:
                    md_content = handle.read()
                md_content = _rewrite_images(md_content, page_dir, output_dir, index, temp_dir)
                combined_md_parts.append(md_content)

            _write_progress(progress_file, index, total)

    combined_md = "\n\n---\n\n".join(part for part in combined_md_parts if part.strip())
    combined_path = os.path.join(output_dir, "combined.md")
    with open(combined_path, "w", encoding="utf-8") as handle:
        handle.write(combined_md)

    return {"markdown_path": combined_path, "markdown": combined_md, "warning": warning}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="입력 PDF 경로")
    parser.add_argument("--output", required=True, help="출력 디렉터리")
    parser.add_argument("--progress-file", required=False, help="진행률 저장 경로")
    parser.add_argument("--total-pages", required=False, type=int, help="총 페이지 수")
    parser.add_argument("--result-json", required=False, help="결과 JSON 저장 경로")
    args = parser.parse_args()

    try:
        result = run_pipeline(args.input, args.output, args.progress_file, args.total_pages)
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
