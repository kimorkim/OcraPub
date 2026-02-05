import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path


DEFAULT_DET_URL = "https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_det_infer.tar"
DEFAULT_REC_URL = "https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_rec_infer.tar"
DEFAULT_CLS_URL = "https://paddleocr.bj.bcebos.com/ppocr/cls/ch_ppocr_mobile_v2.0_cls_infer.tar"
DEFAULT_DICT_URL = "https://paddleocr.bj.bcebos.com/ppocr/utils/ppocr_keys_v1.txt"
FALLBACK_DICT_URLS = [
    "https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/release/2.7/ppocr/utils/ppocr_keys_v1.txt",
    "https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/release/2.6/ppocr/utils/ppocr_keys_v1.txt",
    "https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/develop/ppocr/utils/ppocr_keys_v1.txt",
]


def _download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return
    tmp = target.with_suffix(target.suffix + ".download")
    if tmp.exists():
        tmp.unlink()
    urllib.request.urlretrieve(url, tmp)
    tmp.replace(target)
def _download_with_fallback(urls: list[str], target: Path) -> None:
    last_exc = None
    for url in urls:
        try:
            _download(url, target)
            return
        except Exception as exc:
            last_exc = exc
    if last_exc:
        raise last_exc



def _extract_tar(archive_path: Path, output_dir: Path) -> None:
    with tarfile.open(archive_path) as tar:
        tar.extractall(output_dir)


def _locate_dict_from_package() -> Path | None:
    try:
        import paddleocr
    except Exception:
        return None
    package_dir = Path(paddleocr.__file__).resolve().parent
    candidates = [
        package_dir / "ppocr" / "utils" / "ppocr_keys_v1.txt",
        package_dir / "ppocr" / "utils" / "dict" / "ppocr_keys_v1.txt",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    for candidate in package_dir.rglob("ppocr_keys_v1.txt"):
        if candidate.exists():
            return candidate
    return None


def _find_inference_dir(root: Path) -> Path:
    for path in root.rglob("inference.pdmodel"):
        return path.parent
    raise FileNotFoundError(f"inference.pdmodel not found under {root}")


def _convert_to_onnx(model_dir: Path, output_path: Path, opset: int) -> None:
    tool = shutil.which("paddle2onnx") or shutil.which("paddle2onnx.exe")
    if not tool:
        raise RuntimeError(
            "paddle2onnx 실행 파일을 찾을 수 없습니다. "
            "가상환경에서 paddle2onnx가 설치되어 있는지 확인하세요."
        )
    cmd = [
        tool,
        "--model_dir",
        str(model_dir),
        "--model_filename",
        "inference.pdmodel",
        "--params_filename",
        "inference.pdiparams",
        "--save_file",
        str(output_path),
        "--opset_version",
        str(opset),
    ]
    subprocess.check_call(cmd)


def _prepare_model(url: str, output_dir: Path, name: str, opset: int) -> Path:
    archive_path = output_dir / f"{name}.tar"
    extract_dir = output_dir / name
    _download(url, archive_path)
    if not extract_dir.exists():
        extract_dir.mkdir(parents=True, exist_ok=True)
        _extract_tar(archive_path, extract_dir)
    inference_dir = _find_inference_dir(extract_dir)
    onnx_path = output_dir / f"{name}.onnx"
    if not onnx_path.exists():
        _convert_to_onnx(inference_dir, onnx_path, opset)
    return onnx_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="onnx_models", help="ONNX 모델 출력 디렉터리")
    parser.add_argument("--det-url", default=DEFAULT_DET_URL)
    parser.add_argument("--rec-url", default=DEFAULT_REC_URL)
    parser.add_argument("--cls-url", default=DEFAULT_CLS_URL)
    parser.add_argument("--dict-url", default=DEFAULT_DICT_URL)
    parser.add_argument("--opset", default=12, type=int)
    parser.add_argument("--skip-cls", action="store_true")
    args = parser.parse_args()

    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    det_path = _prepare_model(args.det_url, output_dir, "det", args.opset)
    rec_path = _prepare_model(args.rec_url, output_dir, "rec", args.opset)
    cls_path = None
    if not args.skip_cls:
        try:
            cls_path = _prepare_model(args.cls_url, output_dir, "cls", args.opset)
        except Exception as exc:
            print(f"cls 모델 다운로드/변환에 실패했습니다. cls 없이 진행합니다: {exc}")

    dict_path = output_dir / "ppocr_keys_v1.txt"
    try:
        _download_with_fallback([args.dict_url, *FALLBACK_DICT_URLS], dict_path)
    except Exception as exc:
        if not dict_path.exists():
            local_dict = _locate_dict_from_package()
            if local_dict:
                shutil.copy(local_dict, dict_path)
                print(f"딕셔너리 다운로드에 실패해 패키지 내 파일을 사용합니다: {local_dict}")
            else:
                raise
        else:
            print(f"딕셔너리 다운로드에 실패했지만 기존 파일을 사용합니다: {exc}")

    print("ONNX 모델 준비 완료:")
    print(f"  det: {det_path}")
    print(f"  rec: {rec_path}")
    if cls_path:
        print(f"  cls: {cls_path}")
    print(f"  dict: {dict_path}")
    print("")
    print("환경 변수 예시:")
    print(f'  OCRA_MODEL=onnx')
    print(f'  OCRA_ONNX_DET_PATH="{det_path}"')
    print(f'  OCRA_ONNX_REC_PATH="{rec_path}"')
    if cls_path:
        print(f'  OCRA_ONNX_CLS_PATH="{cls_path}"')
    print(f'  OCRA_ONNX_REC_DICT_PATH="{dict_path}"')


if __name__ == "__main__":
    main()
