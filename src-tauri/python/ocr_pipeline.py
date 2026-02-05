import argparse
import glob
import json
import os
import re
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


def _extract_lighton_bboxes(text: str, image, output_dir: str, page_index: int) -> str:
    image_dir_name = os.environ.get("OCRA_IMAGE_DIR_NAME", "imgs")
    image_dir = os.path.join(output_dir, image_dir_name)
    os.makedirs(image_dir, exist_ok=True)
    width, height = image.size
    cleaned = text.replace("`", "")
    pattern = re.compile(r"!\[image\]\(image_(\d+)\.png\)\s*([0-9]+),([0-9]+),([0-9]+),([0-9]+)")

    def replace(match: re.Match) -> str:
        idx = match.group(1)
        x1, y1, x2, y2 = (int(match.group(i)) for i in range(2, 6))
        x1 = max(0, min(width, int(x1 / 1000 * width)))
        x2 = max(0, min(width, int(x2 / 1000 * width)))
        y1 = max(0, min(height, int(y1 / 1000 * height)))
        y2 = max(0, min(height, int(y2 / 1000 * height)))
        if x2 <= x1 or y2 <= y1:
            return ""
        crop = image.crop((x1, y1, x2, y2))
        file_name = f"p{page_index:04d}_img_{idx}.png"
        file_path = os.path.join(image_dir, file_name)
        try:
            crop.save(file_path)
        except Exception:
            return ""
        return f"![image]({image_dir_name}/{file_name})"

    return pattern.sub(replace, cleaned)


def _resolve_onnx_providers(requested: str | None) -> tuple[list[str], str | None]:
    try:
        import onnxruntime as ort
    except Exception as exc:
        raise RuntimeError(
            "ONNX Runtime을 불러오지 못했습니다. requirements.txt 설치 여부를 확인하세요."
        ) from exc

    available = ort.get_available_providers()
    requested = (requested or "auto").lower()

    if requested in ("cpu",):
        return ["CPUExecutionProvider"], None

    if requested in ("dml", "directml", "gpu"):
        if "DmlExecutionProvider" in available:
            return ["DmlExecutionProvider", "CPUExecutionProvider"], None
        return ["CPUExecutionProvider"], "DirectML을 사용할 수 없어 CPU로 전환했습니다."

    if requested in ("cuda",):
        if "CUDAExecutionProvider" in available:
            return ["CUDAExecutionProvider", "CPUExecutionProvider"], None
        return ["CPUExecutionProvider"], "CUDA를 사용할 수 없어 CPU로 전환했습니다."

    if "DmlExecutionProvider" in available:
        return ["DmlExecutionProvider", "CPUExecutionProvider"], None
    if "CUDAExecutionProvider" in available:
        return ["CUDAExecutionProvider", "CPUExecutionProvider"], None
    return ["CPUExecutionProvider"], None


def _build_rapidocr_engine(
    det_model_path: str | None,
    rec_model_path: str | None,
    cls_model_path: str | None,
    rec_dict_path: str | None,
    providers: list[str],
):
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception as exc:
        raise RuntimeError(
            "RapidOCR 의존성을 불러오지 못했습니다. requirements.txt 설치 여부를 확인하세요."
        ) from exc

    import inspect

    kwargs: dict[str, object] = {}
    if det_model_path:
        kwargs["det_model_path"] = det_model_path
    if rec_model_path:
        kwargs["rec_model_path"] = rec_model_path
    if cls_model_path:
        kwargs["cls_model_path"] = cls_model_path
    if rec_dict_path:
        if "rec_char_dict_path" in inspect.signature(RapidOCR.__init__).parameters:
            kwargs["rec_char_dict_path"] = rec_dict_path
        elif "rec_char_dict" in inspect.signature(RapidOCR.__init__).parameters:
            kwargs["rec_char_dict"] = rec_dict_path
    signature = inspect.signature(RapidOCR.__init__).parameters
    if "onnxruntime_providers" in signature:
        kwargs["onnxruntime_providers"] = providers
    elif "providers" in signature:
        kwargs["providers"] = providers

    return RapidOCR(**kwargs)


def _format_rapidocr_markdown(result) -> str:
    if not result:
        return ""
    lines: list[str] = []
    for item in result:
        text = None
        if isinstance(item, dict):
            text = item.get("text") or item.get("rec_text")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            text = item[1]
        if text and isinstance(text, str):
            cleaned = text.strip()
            if cleaned:
                lines.append(cleaned)
    return "\n".join(lines)


def _run_onnx_pipeline(
    input_path: str,
    output_dir: str,
    progress_file: str | None,
    total_pages: int | None,
) -> dict:
    try:
        import numpy as np
        import pypdfium2 as pdfium
        from PIL import Image
    except Exception as exc:
        raise RuntimeError(
            "ONNX OCR 의존성을 불러오지 못했습니다. requirements.txt 설치 여부를 확인하세요."
        ) from exc

    det_model_path = os.environ.get("OCRA_ONNX_DET_PATH")
    rec_model_path = os.environ.get("OCRA_ONNX_REC_PATH")
    cls_model_path = os.environ.get("OCRA_ONNX_CLS_PATH")
    rec_dict_path = os.environ.get("OCRA_ONNX_REC_DICT_PATH")
    provider_pref = os.environ.get("OCRA_ONNX_PROVIDER", "auto")

    if det_model_path and not os.path.exists(det_model_path):
        raise RuntimeError(f"ONNX det 모델 경로를 찾을 수 없습니다: {det_model_path}")
    if rec_model_path and not os.path.exists(rec_model_path):
        raise RuntimeError(f"ONNX rec 모델 경로를 찾을 수 없습니다: {rec_model_path}")
    if cls_model_path and not os.path.exists(cls_model_path):
        raise RuntimeError(f"ONNX cls 모델 경로를 찾을 수 없습니다: {cls_model_path}")
    if rec_dict_path and not os.path.exists(rec_dict_path):
        raise RuntimeError(f"ONNX rec 딕셔너리 경로를 찾을 수 없습니다: {rec_dict_path}")

    providers, warning = _resolve_onnx_providers(provider_pref)
    ocr_engine = _build_rapidocr_engine(
        det_model_path=det_model_path,
        rec_model_path=rec_model_path,
        cls_model_path=cls_model_path,
        rec_dict_path=rec_dict_path,
        providers=providers,
    )

    pdf = pdfium.PdfDocument(input_path)
    total = total_pages or len(pdf)
    combined_md_parts: list[str] = []
    scale = 200 / 72

    with tempfile.TemporaryDirectory(dir=output_dir) as temp_dir:
        for index in range(len(pdf)):
            page = pdf[index]
            image = page.render(scale=scale).to_pil()
            if not isinstance(image, Image.Image):
                image = Image.fromarray(image)
            image_np = np.array(image)

            result, _elapsed = ocr_engine(image_np)
            page_md = _format_rapidocr_markdown(result)

            page_dir = os.path.join(temp_dir, f"page_{index + 1:04d}")
            os.makedirs(page_dir, exist_ok=True)
            page_md_path = os.path.join(page_dir, f"page_{index + 1:04d}.md")
            with open(page_md_path, "w", encoding="utf-8") as handle:
                handle.write(page_md)

            if page_md.strip():
                combined_md_parts.append(page_md)
            _write_progress(progress_file, index + 1, total)

    combined_md = "\n\n---\n\n".join(part for part in combined_md_parts if part.strip())
    combined_path = os.path.join(output_dir, "combined.md")
    with open(combined_path, "w", encoding="utf-8") as handle:
        handle.write(combined_md)

    return {"markdown_path": combined_path, "markdown": combined_md, "warning": warning}


def _resolve_device_for_lighton(device: str, force_cpu: bool) -> tuple[str, str | None]:
    try:
        import torch
    except Exception:
        return "cpu", "torch가 설치되지 않아 CPU로 전환했습니다."

    if force_cpu:
        return "cpu", "LightOnOCR은 현재 MPS에서 불안정하여 CPU로 전환했습니다."

    if device == "cpu":
        return "cpu", None
    if device == "gpu":
        if torch.backends.mps.is_available():
            return "mps", None
        if torch.cuda.is_available():
            return "cuda", None
        return "cpu", "GPU(MPS/CUDA) 사용 불가로 CPU로 전환했습니다."
    if torch.backends.mps.is_available():
        return "mps", None
    if torch.cuda.is_available():
        return "cuda", None
    return "cpu", None


def run_pipeline(input_path: str, output_dir: str, progress_file: str | None, total_pages: int | None) -> dict:
    device = os.environ.get("OCRA_DEVICE", "auto").lower()
    model = os.environ.get("OCRA_MODEL", "paddle").lower()
    force_lighton_cpu = os.environ.get("OCRA_LIGHTON_FORCE_CPU", "0") == "1"
    extract_images = os.environ.get("OCRA_LIGHTON_EXTRACT_IMAGES", "0") == "1"
    warning = None
    cpu_threads = os.environ.get("OCRA_CPU_THREADS")
    if not cpu_threads:
        count = os.cpu_count() or 4
        cpu_threads = str(max(2, count))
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
    os.makedirs(output_dir, exist_ok=True)

    if model == "onnx":
        return _run_onnx_pipeline(input_path, output_dir, progress_file, total_pages)

    if model == "lighton":
        try:
            import torch
            import pypdfium2 as pdfium
            from PIL import Image
            from transformers import LightOnOcrForConditionalGeneration, LightOnOcrProcessor
        except Exception as exc:
            raise RuntimeError(
                "LightOnOCR 의존성을 불러오지 못했습니다. requirements.txt 설치 여부를 확인하세요."
            ) from exc

        device_name, device_warning = _resolve_device_for_lighton(device, force_lighton_cpu)
        if device_warning:
            warning = device_warning

        dtype = torch.float32 if device_name == "mps" or device_name == "cpu" else torch.bfloat16
        model_path = "lightonai/LightOnOCR-2-1B-bbox" if extract_images else "lightonai/LightOnOCR-2-1B"
        processor = LightOnOcrProcessor.from_pretrained(model_path)
        model_instance = (
            LightOnOcrForConditionalGeneration.from_pretrained(model_path, torch_dtype=dtype)
            .to(device_name)
            .eval()
        )

        pdf = pdfium.PdfDocument(input_path)
        total = total_pages or len(pdf)
        combined_md_parts: list[str] = []
        scale = 200 / 72

        for index in range(len(pdf)):
            page = pdf[index]
            image = page.render(scale=scale).to_pil()
            if not isinstance(image, Image.Image):
                image = Image.fromarray(image)

            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "image": image},
                    ],
                }
            ]
            inputs = processor.apply_chat_template(
                messages,
                add_generation_prompt=True,
                tokenize=True,
                return_dict=True,
                return_tensors="pt",
            )
            processed_inputs = {}
            for key, value in inputs.items():
                if hasattr(value, "dtype"):
                    if getattr(value, "is_floating_point", lambda: False)():
                        processed_inputs[key] = value.to(device=device_name, dtype=dtype)
                    else:
                        processed_inputs[key] = value.to(device=device_name)
                else:
                    processed_inputs[key] = value
            inputs = processed_inputs
            outputs = model_instance.generate(**inputs, max_new_tokens=2048)
            generated_ids = outputs[0, inputs["input_ids"].shape[1]:]
            text = processor.decode(generated_ids, skip_special_tokens=True)
            if extract_images:
                text = _extract_lighton_bboxes(text, image, output_dir, index)
            combined_md_parts.append(text.strip())
            _write_progress(progress_file, index + 1, total)

        combined_md = "\n\n---\n\n".join(part for part in combined_md_parts if part)
        combined_path = os.path.join(output_dir, "combined.md")
        with open(combined_path, "w", encoding="utf-8") as handle:
            handle.write(combined_md)

        return {"markdown_path": combined_path, "markdown": combined_md, "warning": warning}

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
