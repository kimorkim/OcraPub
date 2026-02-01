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

## 기술 스택

- Tauri v2
- React + TypeScript + Vite
- Rust (Tauri backend)
- Python OCR 파이프라인
- PaddleOCR / LightOnOCR

## 라이선스

MIT License. 자세한 내용은 `LICENSE` 파일을 참고하세요.
