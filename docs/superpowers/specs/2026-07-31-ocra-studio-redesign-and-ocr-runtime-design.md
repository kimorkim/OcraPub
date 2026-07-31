# OCRA Studio UI/UX 및 OCR 런타임 개편 디자인

작성일: 2026-07-31

## 1. 목적

OCRA Studio를 문서 변환에 집중한 현대적인 데스크톱 워크벤치로 개편한다. 기존 PDF→Markdown 및 Markdown→EPUB 기능은 유지하면서 여러 문서를 순차 처리하는 작업 큐, 로컬 변환 기록, 자동 테마를 추가한다.

OCR 기본 엔진은 PaddleOCR-VL-1.6으로 올린다. 운영체제와 가속기 환경에 따라 Apple Silicon의 MLX/Metal, NVIDIA의 CUDA, Windows AMD의 llama.cpp/Vulkan을 선택하고, 사용할 수 없는 경우에는 이유를 표시한 뒤 CPU로 전환한다.

## 2. 범위

### 포함

- Studio Workbench 형태의 전체 화면 재설계
- 여러 PDF 및 Markdown 파일 추가
- 한 번에 하나씩 처리하는 순차 작업 큐
- 작업 상태, 페이지 진행률, 경과 시간 및 예상 잔여 시간 표시
- 최근 변환 기록 100건 로컬 보관
- 결과 경로 열기, 재시도, 기록 삭제
- 운영체제 설정에 따른 라이트·다크 테마
- PaddleOCR-VL-1.6 전체 문서 파싱 파이프라인
- Apple Silicon MLX-VLM/Metal 가속
- NVIDIA PaddlePaddle/CUDA 가속
- Windows AMD llama.cpp/Vulkan 가속
- GLM-OCR 보조 엔진 유지
- GPU 실행 실패 시 명시적 경고와 CPU 전환

### 제외

- 병렬 문서 변환
- 작업 순서 드래그 재정렬
- 대시보드 통계 및 분석 차트
- 클라우드 계정, 동기화 및 협업
- GPU 드라이버와 llama.cpp 같은 외부 런타임의 무인 설치
- Windows 네이티브 ROCm 지원
- Unlimited-OCR 통합

## 3. 정보 구조

앱은 왼쪽 내비게이션, 중앙 작업 공간, 오른쪽 설정 패널, 하단 상태 표시줄로 구성한다.

### 왼쪽 내비게이션

- **변환:** 작업 큐와 새 작업 추가
- **기록:** 최근 변환 기록
- **설정:** OCR 엔진, 외부 런타임 및 EPUB 옵션

내비게이션은 아이콘과 툴팁을 사용한다. 현재 위치는 색상뿐 아니라 배경과 선택 표시로도 구분한다.

### 중앙 작업 공간

변환 화면의 헤더에는 `파일 추가`와 `변환 시작`을 둔다. 작업 큐 행에는 다음 정보를 표시한다.

- 원본 파일명과 경로
- 파일 종류와 PDF 페이지 수
- 상태: 대기, 변환 중, 완료, 실패
- 현재 페이지와 진행률
- 경과 시간과 예상 잔여 시간
- 오류 또는 CPU 전환 경고

대기 작업만 제거할 수 있다. 실패한 작업과 완료된 작업은 다시 큐에 넣을 수 있다. 실행 중인 작업은 앱 내부에서 강제 종료하지 않는다.

기록 화면은 최근 100건을 최신순으로 표시한다. 각 기록에서 원본 및 결과 경로 열기, 같은 설정으로 재시도, 기록 삭제를 제공한다. 검색, 필터, 통계는 추가하지 않는다.

### 오른쪽 설정 패널

- 입력 형식: 파일에서 자동 판별
- 출력: Markdown 또는 Markdown+EPUB
- 출력 폴더
- 실행 장치: 자동, CPU, GPU
- OCR 엔진: PaddleOCR-VL-1.6 또는 GLM-OCR
- 감지된 실제 런타임과 가속기

여러 파일을 순차 처리하므로 파일마다 저장 대화상자를 띄우지 않는다. 사용자가 출력 폴더를 한 번 지정하면 `<원본 파일명>.md`와 선택적인 `<원본 파일명>.epub`을 자동 생성한다. 같은 이름이 이미 있으면 덮어쓰지 않고 숫자 접미사를 붙인다.

### 하단 상태 표시줄

- 로컬 런타임 준비 여부
- 활성 OCR 엔진 및 실제 장치
- 현재 처리 중인 파일
- 전체 큐 진행률

## 4. 시각 디자인

### 디자인 원칙

- 장식보다 문서와 상태 정보의 가독성을 우선한다.
- 한 화면에서 작업 목록과 핵심 설정을 함께 확인한다.
- 상태는 색상, 아이콘, 텍스트를 함께 사용한다.
- 웹 페이지가 아닌 독립 데스크톱 도구처럼 보이게 한다.

### 라이트 테마

- 앱 배경: 밝은 회백색
- 패널: 흰색
- 본문: 진한 슬레이트
- 보조 텍스트: 중간 회색
- 주요 동작: 절제된 슬레이트 블루
- 성공, 경고, 오류: 낮은 채도의 초록, 주황, 빨강

### 다크 테마

운영체제의 `prefers-color-scheme`을 따른다. 레이아웃과 정보 위계는 유지하고 배경, 표면, 테두리, 텍스트 토큰만 전환한다. 앱 내부 테마 토글은 만들지 않는다.

### 구성 요소

- 8~14px 모서리 반경
- 얇은 중성 테두리
- 떠 있는 모달에만 분명한 그림자
- 버튼과 입력 요소의 최소 높이 40px
- 명확한 키보드 포커스 링
- 외부 폰트와 아이콘 패키지를 추가하지 않고 시스템 글꼴과 인라인 SVG 사용

## 5. 작업 큐와 로컬 기록

프런트엔드가 작업 배열과 현재 실행 인덱스를 관리한다. 한 작업이 완료 또는 실패한 뒤에만 다음 Tauri 변환 명령을 호출한다.

작업 상태 전이는 다음으로 제한한다.

```text
queued → running → completed
                 ↘ failed
```

진행 이벤트에는 작업 ID를 포함해 이전 작업의 늦은 이벤트가 다음 행을 갱신하지 못하게 한다.

큐와 기록 메타데이터는 Tauri WebView의 `window.localStorage`에 JSON으로 보관한다. 저장 필드는 다음과 같다.

- 작업 ID
- 원본 경로
- 결과 Markdown 및 EPUB 경로
- 상태
- 엔진과 실제 런타임
- 생성 시각과 완료 시각
- 오류 메시지

Markdown 본문과 API 키는 기록에 저장하지 않는다. 앱 재시작 시 `running` 상태였던 작업은 `failed`로 바꾸고 “앱 종료로 중단됨”을 표시한다. 대기 작업은 자동으로 실행하지 않고 사용자가 `변환 시작`을 눌러야 재개한다.

## 6. PaddleOCR-VL-1.6 파이프라인

PaddleOCR 패키지는 `paddleocr[doc-parser]>=3.6.0`, PaddlePaddle은 3.2.1 이상을 사용한다. 파이프라인 생성 시 `pipeline_version="v1.6"`을 명시한다.

PDF를 페이지별로 분리해 VLM만 직접 호출하는 현재 MLX 경로는 제거한다. 모든 장치에서 PaddleOCR의 레이아웃 분석과 VLM 인식을 결합한 전체 파이프라인을 사용하고 `save_to_markdown()` 결과를 수집한다. 이를 통해 표, 수식, 읽기 순서, 이미지 추출 정보를 동일한 방식으로 유지한다.

## 7. 하드웨어별 실행 방식

### 자동 선택 우선순위

1. 요청한 GPU 런타임이 실제로 시작되고 상태 확인에 성공하면 사용
2. GPU 런타임이 실패하면 경고와 원인을 기록
3. CPU PaddleOCR-VL-1.6으로 전환

제조사 이름만으로 GPU 사용 가능 여부를 판단하지 않는다. 각 런타임을 직접 점검한다.

### Apple Silicon

- PaddleOCR 클라이언트는 전체 파이프라인을 담당
- 필요할 때 `mlx_vlm.server`를 로컬로 시작
- `vl_rec_backend="mlx-vlm-server"`
- `vl_rec_api_model_name="PaddlePaddle/PaddleOCR-VL-1.6"`
- 서버 상태 확인 후 작업 시작

MLX-VLM 실행 파일이나 모델 로드에 실패하면 CPU로 전환한다. MLX 모델이 캐시에 없으면 사용자가 변환을 시작한 시점에 표준 Hugging Face 캐시로 내려받으며, 이 상태를 작업 행에 표시한다.

### NVIDIA

- `paddle.is_compiled_with_cuda()`와 GPU 장치 접근 여부 확인
- 성공 시 PaddlePaddle GPU 직접 실행
- CUDA 패키지가 없거나 장치 초기화가 실패하면 CPU로 전환

### Windows AMD

Windows에서는 ROCm을 직접 사용하지 않는다. PaddleOCR 레이아웃 분석은 CPU에서 수행하고, VLM 단계는 llama.cpp의 Vulkan 백엔드로 실행한다.

- 사용자가 설치한 `llama-server` 실행 파일을 PATH 또는 설정 경로에서 찾음
- PaddleOCR-VL-1.6 GGUF 모델과 멀티모달 프로젝터 경로 확인
- `llama-server`를 GPU 레이어 오프로딩과 온도 0으로 로컬 실행
- `vl_rec_backend="llama-cpp-server"`로 PaddleOCR에 연결
- Vulkan 장치와 서버 상태 확인 후 사용

공식 PaddleOCR 지원표에서 AMD+llama.cpp는 검증 진행 상태이므로 UI에 `실험적`으로 표시한다. 앱은 llama.cpp나 모델을 자동 설치하지 않는다. 실행 파일 또는 모델이 없으면 설치 안내와 CPU 전환을 제공한다.

### GLM-OCR

GLM-OCR은 선택형 보조 엔진으로 남긴다. MaaS API, 자체 서버, Transformers 폴백의 현재 우선순위를 유지한다. API 키는 메모리에만 보관하고 로그, 기록, 로컬 저장소에 쓰지 않는다. 기존 `ocra.glmApiKey` 값이 남아 있으면 앱 시작 시 삭제한다.

## 8. 런타임 상태와 오류 처리

설정 화면에 다음 상태를 표시한다.

- 준비됨
- 설치 필요
- 모델 필요
- 서버 시작 실패
- GPU 초기화 실패
- CPU로 전환됨

GPU 실패는 조용히 무시하지 않는다. 작업 행과 하단 상태 표시줄에 실제 사용 장치와 전환 이유를 표시한다. 실패 메시지는 사용자가 조치할 수 있도록 누락된 실행 파일, 모델 경로 또는 패키지 종류를 명시한다.

출력 파일은 OCR과 후처리가 성공한 뒤 최종 위치로 복사한다. 실패 시 기존 결과 파일을 덮어쓰지 않는다.

## 9. 접근성

- 모든 아이콘 버튼에 접근 가능한 이름 제공
- 키보드만으로 내비게이션, 작업 선택, 주요 동작 실행 가능
- 색상 외에 텍스트와 아이콘으로 상태 전달
- 라이트·다크 테마 모두 충분한 대비 확보
- 진행 상태에는 `aria-live`를 적용하되 페이지별 이벤트로 과도하게 알리지 않음
- 모달은 포커스를 내부에 유지하고 닫을 때 원래 컨트롤로 복귀

## 10. 검증

### 자동 확인

- 하드웨어 감지 결과에 따른 런타임 선택
- GPU 실패 시 CPU 전환과 경고 생성
- 작업 큐의 순차 실행
- 앱 재시작 시 실행 중 작업 복원 규칙
- 최근 기록 100건 제한
- 같은 이름의 출력 파일 충돌 처리
- 기존 Markdown→EPUB 변환 회귀

### 스모크 테스트

- PaddleOCR-VL-1.6 단일 PDF→Markdown
- 표와 수식이 포함된 PDF의 Markdown 구조
- Apple Silicon MLX-VLM 연결
- NVIDIA CUDA 연결
- Windows AMD llama.cpp/Vulkan 연결
- 각 GPU 경로 실패 후 CPU 전환

하드웨어별 스모크 테스트는 해당 장치를 사용할 수 있는 환경에서 실행한다. 현재 환경에 장치가 없으면 런타임 선택과 명령 구성 테스트, 설치 누락 및 CPU 전환 테스트로 대체하고 미검증 장치를 완료된 것으로 보고하지 않는다.

### 시각 확인

- 라이트·다크 테마
- 최소 지원 창 크기와 일반 데스크톱 창 크기
- 긴 파일명과 긴 오류 메시지
- 대기, 실행, 완료, 실패 상태
- 키보드 포커스와 모달 동작

## 11. 완료 기준

- 기존 PDF→Markdown 및 Markdown→EPUB 기능이 유지된다.
- 여러 파일이 추가 순서대로 하나씩 처리된다.
- 최근 기록이 앱 재시작 후에도 남는다.
- PaddleOCR-VL-1.6이 기본 파이프라인으로 사용된다.
- 지원되는 GPU 경로에서는 실제 가속기가 표시된다.
- GPU 실패 시 작업이 사라지지 않고 CPU 전환 또는 조치 가능한 오류가 표시된다.
- Windows AMD 모드는 Vulkan 기반 실험 기능으로 명확히 표시된다.
- 라이트·다크 테마와 주요 키보드 동작이 동작한다.

## 12. 공식 참고 자료

- [PaddleOCR-VL-1.6 모델 카드](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.6)
- [PaddleOCR-VL 사용 가이드와 하드웨어 지원표](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PaddleOCR-VL.en.md)
- [Apple Silicon MLX-VLM 가이드](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PaddleOCR-VL-Apple-Silicon.en.md)
- [AMD GPU 가이드](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PaddleOCR-VL-AMD-GPU.en.md)
- [llama.cpp 멀티모달 가이드](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md)
