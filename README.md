# OCRA Studio

로컬 환경에서 PDF를 Markdown으로 변환하고, Markdown을 EPUB으로 내보내는 데스크톱 앱입니다.
Tauri v2 기반으로 동작하며, OCR은 Python 파이프라인을 통해 실행됩니다.

## 주요 기능

- PDF → Markdown 변환 (PaddleOCR-VL-1.5 기본)
- LightOnOCR-2-1B 선택 지원 및 이미지 추출 옵션
- Markdown → EPUB 변환
- 페이지 단위 OCR 진행률 표시 및 ETA 제공
- Markdown `---` 기준 XHTML 분할 옵션

## 설치 및 실행

1) Node 의존성 설치

```bash
pnpm i
```

2) Python 의존성 설치

```bash
python -m pip install -r src-tauri/python/requirements.txt
```

3) 개발 실행

```bash
pnpm tauri dev
```

## PaddleOCR-VL-1.6 runtime setup

OCRA Studio always uses PaddleOCR-VL-1.6. It selects a configured accelerator when one is available and otherwise continues on CPU. OCRA Studio does not install runtimes, servers, or models automatically.

- **CPU (default):** install `src-tauri/python/requirements.txt` as shown above.
- **NVIDIA CUDA:** replace the CPU PaddlePaddle package with the [official CUDA wheel](https://www.paddlepaddle.org.cn/en/install/quick) that matches your installed CUDA version. OCRA Studio uses `cuda` only when PaddlePaddle can probe a CUDA device; otherwise it falls back to CPU.
- **Apple Silicon:** `requirements.txt` installs `mlx-vlm>=0.3.11` on macOS. On first MLX use, the Hugging Face cache may be populated with `PaddlePaddle/PaddleOCR-VL-1.6`; OCRA Studio reports model preparation and falls back to CPU if MLX is unavailable. See the [Apple Silicon guide](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PaddleOCR-VL-Apple-Silicon.en.md).
- **Windows AMD (experimental):** install a Vulkan-enabled `llama-server`, download the official PaddleOCR-VL-1.6 GGUF model and its mmproj, then select all three paths in Settings. OCRA Studio probes Vulkan before using `vulkan` and reports `experimental=true`; CPU fallback is expected when that probe fails. See the [AMD GPU guide](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PaddleOCR-VL-AMD-GPU.en.md) and [llama.cpp multimodal setup](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md).

Use these upstream references for model and pipeline details: [PaddleOCR-VL-1.6 model card](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.6) and the [PaddleOCR-VL hardware support guide](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PaddleOCR-VL.en.md).

## 기술 스택

- Tauri v2
- React + TypeScript + Vite
- Rust (Tauri backend)
- Python OCR 파이프라인
- PaddleOCR / LightOnOCR

## 라이선스

MIT License. 자세한 내용은 `LICENSE` 파일을 참고하세요.
