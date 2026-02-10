import argparse
import ast
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import traceback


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


def _resolve_glm_device(device: str) -> tuple[str, str | None]:
    try:
        import torch
    except Exception:
        return "cpu", "torch가 설치되지 않아 CPU로 전환했습니다."

    if device == "cpu":
        return "cpu", None
    if device == "gpu":
        if torch.cuda.is_available():
            return "cuda", None
        if torch.backends.mps.is_available():
            return "mps", None
        return "cpu", "GPU(MPS/CUDA) 사용 불가로 CPU로 전환했습니다."
    if torch.cuda.is_available():
        return "cuda", None
    if torch.backends.mps.is_available():
        return "mps", None
    return "cpu", None


def _resize_image_for_glm(image, max_pixels: int):
    if max_pixels <= 0:
        return image
    width, height = image.size
    pixels = width * height
    if pixels <= max_pixels:
        return image
    ratio = (max_pixels / float(pixels)) ** 0.5
    new_width = max(64, int(width * ratio))
    new_height = max(64, int(height * ratio))
    try:
        from PIL import Image

        resample = Image.Resampling.LANCZOS
    except Exception:
        resample = None
    if resample is not None:
        return image.resize((new_width, new_height), resample)
    return image.resize((new_width, new_height))


def _run_glm_ocr(
    input_path: str,
    output_dir: str,
    progress_file: str | None,
    total_pages: int | None,
    device: str,
) -> dict:
    try:
        import torch
        import pypdfium2 as pdfium
        from PIL import Image
        from transformers import AutoModelForImageTextToText, AutoProcessor
    except Exception as exc:
        raise RuntimeError(
            "GLM-OCR 의존성을 불러오지 못했습니다. requirements.txt 설치 여부를 확인하세요."
        ) from exc

    model_id = os.environ.get("OCRA_GLM_MODEL", "zai-org/GLM-OCR")
    prompt = os.environ.get("OCRA_GLM_PROMPT", "Text Recognition:")
    max_new_tokens = int(os.environ.get("OCRA_GLM_MAX_TOKENS", "1024"))
    scale = float(os.environ.get("OCRA_GLM_SCALE", str(200 / 72)))
    max_pixels = int(os.environ.get("OCRA_GLM_MAX_PIXELS", str(1280 * 28 * 28)))

    device_name, warning = _resolve_glm_device(device)
    if device_name == "mps":
        max_new_tokens = min(max_new_tokens, 768)
        max_pixels = min(max_pixels, 1024 * 28 * 28)
        if warning is None:
            warning = "GLM-OCR MPS 메모리 사용량을 줄이기 위해 해상도/토큰을 자동 제한했습니다."

    attn_impl = os.environ.get("OCRA_GLM_ATTN_IMPL", "eager" if device_name == "mps" else "sdpa")
    model_dtype = torch.float16 if device_name == "mps" else "auto"
    processor = AutoProcessor.from_pretrained(model_id)
    model_instance = AutoModelForImageTextToText.from_pretrained(
        pretrained_model_name_or_path=model_id,
        torch_dtype=model_dtype,
        attn_implementation=attn_impl,
    ).to(device_name)
    model_instance.eval()

    pdf = pdfium.PdfDocument(input_path)
    total = total_pages or len(pdf)
    combined_md_parts: list[str] = []

    for index in range(len(pdf)):
        page = pdf[index]
        image = page.render(scale=scale).to_pil()
        if not isinstance(image, Image.Image):
            image = Image.fromarray(image)
        if image.mode != "RGB":
            image = image.convert("RGB")
        image = _resize_image_for_glm(image, max_pixels)

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": image},
                    {"type": "text", "text": prompt},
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

        try:
            generated_ids = model_instance.generate(**inputs, max_new_tokens=max_new_tokens)
        except RuntimeError as exc:
            message = str(exc).lower()
            if (
                device_name == "mps"
                and ("invalid buffer size" in message or "out of memory" in message)
            ):
                device_name = "cpu"
                model_instance = model_instance.to(device_name)
                warning = "GLM-OCR MPS 메모리 부족으로 CPU로 자동 전환했습니다."
                inputs = processor.apply_chat_template(
                    messages,
                    tokenize=True,
                    add_generation_prompt=True,
                    return_dict=True,
                    return_tensors="pt",
                ).to(model_instance.device)
                inputs.pop("token_type_ids", None)
                generated_ids = model_instance.generate(
                    **inputs,
                    max_new_tokens=min(max_new_tokens, 512),
                )
            else:
                raise
        output_text = processor.decode(
            generated_ids[0][inputs["input_ids"].shape[1] :],
            skip_special_tokens=True,
        ).strip()
        combined_md_parts.append(output_text)
        _write_progress(progress_file, index + 1, total)

    combined_md = "\n\n---\n\n".join(part for part in combined_md_parts if part)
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
