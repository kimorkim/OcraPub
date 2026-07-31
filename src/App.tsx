import { useEffect, useRef, useState } from "react";
import appIcon from "./assets/app-icon.png";
import Icon from "./components/Icon";
import type { Job } from "./jobQueue";

type View = "convert" | "history" | "settings";

const INSPECTOR_ID = "job-settings-panel";

const NAV_ITEMS: { id: View; label: string }[] = [
  { id: "convert", label: "변환" },
  { id: "history", label: "기록" },
  { id: "settings", label: "설정" },
];

const JOBS: Job[] = [
  {
    id: "sample-running",
    sourcePath: "C:\\문서\\2026_연구보고서.pdf",
    sourceName: "2026_연구보고서.pdf",
    sourceType: "pdf",
    outputMode: "markdown-epub",
    outputDir: "C:\\문서\\OCRA",
    device: "auto",
    status: "running",
    progress: 62,
    message: "48 / 78 페이지 · 약 3분 남음",
    createdAt: "2026-07-31T09:00:00.000Z",
  },
  {
    id: "sample-queued",
    sourcePath: "C:\\문서\\회의자료.pdf",
    sourceName: "회의자료.pdf",
    sourceType: "pdf",
    outputMode: "markdown",
    outputDir: "C:\\문서\\OCRA",
    device: "auto",
    status: "queued",
    progress: 0,
    message: "대기 중",
    createdAt: "2026-07-31T09:03:00.000Z",
  },
  {
    id: "sample-completed",
    sourcePath: "C:\\문서\\제품안내서.pdf",
    sourceName: "제품안내서.pdf",
    sourceType: "pdf",
    outputMode: "markdown",
    outputDir: "C:\\문서\\OCRA",
    device: "cpu",
    status: "completed",
    progress: 100,
    message: "완료",
    createdAt: "2026-07-30T05:20:00.000Z",
    completedAt: "2026-07-30T05:26:00.000Z",
    markdownPath: "C:\\문서\\OCRA\\제품안내서.md",
  },
];

const STATUS_LABELS: Record<Job["status"], string> = {
  queued: "대기",
  running: "변환 중",
  completed: "완료",
  failed: "실패",
};

export default function App() {
  const [view, setView] = useState<View>("convert");
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [isCompact, setIsCompact] = useState(() => window.matchMedia("(max-width: 979px)").matches);
  const inspectorTriggerRef = useRef<HTMLButtonElement>(null);
  const inspectorCloseRef = useRef<HTMLButtonElement>(null);
  const activeJobs = JOBS.filter((job) => job.status === "queued" || job.status === "running");
  const historyJobs = JOBS.filter((job) => job.status === "completed" || job.status === "failed");

  useEffect(() => {
    const media = window.matchMedia("(max-width: 979px)");
    const updateCompactMode = () => setIsCompact(media.matches);
    media.addEventListener("change", updateCompactMode);
    return () => media.removeEventListener("change", updateCompactMode);
  }, []);

  useEffect(() => {
    if (inspectorOpen && isCompact) {
      inspectorCloseRef.current?.focus();
    }
  }, [inspectorOpen, isCompact]);

  useEffect(() => {
    if (!inspectorOpen || !isCompact) {
      return;
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setInspectorOpen(false);
        inspectorTriggerRef.current?.focus();
      }
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [inspectorOpen, isCompact]);

  const changeView = (nextView: View) => {
    setView(nextView);
    setInspectorOpen(false);
  };

  return (
    <div className="app-shell" data-view={view}>
      <aside className="nav-rail">
        <div className="rail-brand" title="OCRA Studio">
          <img src={appIcon} alt="" />
          <span className="sr-only">OCRA Studio</span>
        </div>
        <nav className="rail-nav" aria-label="주요 탐색">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              type="button"
              className="rail-button"
              aria-current={view === item.id ? "page" : undefined}
              aria-label={item.label}
              title={item.label}
              onClick={() => changeView(item.id)}
            >
              <Icon name={item.id} />
              <span className="nav-tooltip" role="tooltip">
                {item.label}
              </span>
            </button>
          ))}
        </nav>
        <div className="rail-version" title="OCRA 0.1.0">
          v0.1
        </div>
      </aside>

      <main className="main-workspace">
        {view === "convert" ? (
          <>
            <header className="workspace-header">
              <div>
                <p className="eyebrow">OCRA Studio</p>
                <h1>문서 변환</h1>
                <p>PDF와 Markdown 문서를 로컬에서 순서대로 처리합니다.</p>
              </div>
              <div className="header-actions">
                <button
                  ref={inspectorTriggerRef}
                  className="button secondary mobile-settings"
                  type="button"
                  aria-expanded={inspectorOpen}
                  aria-controls={INSPECTOR_ID}
                  onClick={() => setInspectorOpen(true)}
                >
                  <Icon name="settings" size={17} />
                  설정
                </button>
                <button className="button secondary" type="button">
                  <Icon name="add" size={17} />
                  파일 추가
                </button>
                <button className="button primary" type="button">
                  <Icon name="play" size={17} />
                  변환 시작
                </button>
              </div>
            </header>

            <section className="workspace-panel queue-panel" aria-labelledby="queue-title">
              <div className="section-heading">
                <div>
                  <h2 id="queue-title">작업 큐</h2>
                  <p>실행 중 1개 · 대기 1개</p>
                </div>
                <span className="queue-count">{activeJobs.length}</span>
              </div>
              <div className="job-list">
                {activeJobs.map((job) => (
                  <article className="job-row" key={job.id}>
                    <div className="file-icon">
                      <Icon name="file" size={20} />
                    </div>
                    <div className="job-details">
                      <div className="job-title-line">
                        <h3>{job.sourceName}</h3>
                        <span className={`status-badge ${job.status}`}>{STATUS_LABELS[job.status]}</span>
                      </div>
                      <p className="job-path">{job.sourcePath}</p>
                      <div className="job-meta">
                        <span>{job.sourceType.toUpperCase()}</span>
                        <span>{job.outputMode === "markdown-epub" ? "Markdown + EPUB" : "Markdown"}</span>
                        <span>{job.message}</span>
                      </div>
                      <progress aria-label={`${job.sourceName} 진행률`} max="100" value={job.progress}>
                        {job.progress}%
                      </progress>
                    </div>
                    {job.status === "queued" ? (
                      <button
                        className="icon-button"
                        type="button"
                        aria-label={`${job.sourceName} 대기열에서 제거`}
                        title="대기열에서 제거"
                      >
                        <Icon name="trash" size={17} />
                      </button>
                    ) : (
                      <span className="progress-value">{job.progress}%</span>
                    )}
                  </article>
                ))}
              </div>
            </section>
          </>
        ) : null}

        {view === "history" ? (
          <>
            <header className="workspace-header">
              <div>
                <p className="eyebrow">최근 100건</p>
                <h1>변환 기록</h1>
                <p>완료되거나 실패한 로컬 작업을 확인합니다.</p>
              </div>
            </header>
            <section className="workspace-panel" aria-labelledby="history-title">
              <div className="section-heading">
                <h2 id="history-title">최근 작업</h2>
                <span className="queue-count">{historyJobs.length}</span>
              </div>
              <div className="job-list">
                {historyJobs.map((job) => (
                  <article className="job-row history-row" key={job.id}>
                    <div className="file-icon completed">
                      <Icon name="file" size={20} />
                    </div>
                    <div className="job-details">
                      <div className="job-title-line">
                        <h3>{job.sourceName}</h3>
                        <span className={`status-badge ${job.status}`}>{STATUS_LABELS[job.status]}</span>
                      </div>
                      <p className="job-path">{job.markdownPath ?? job.error}</p>
                      <div className="job-meta">
                        <span>2026. 7. 30.</span>
                        <span>6분 12초</span>
                        <span>CPU</span>
                      </div>
                    </div>
                    <div className="row-actions">
                      <button className="icon-button" type="button" aria-label="결과 폴더 열기" title="결과 폴더 열기">
                        <Icon name="folder" size={17} />
                      </button>
                      <button className="icon-button" type="button" aria-label="같은 설정으로 재시도" title="재시도">
                        <Icon name="retry" size={17} />
                      </button>
                      <button className="icon-button" type="button" aria-label="기록 삭제" title="기록 삭제">
                        <Icon name="trash" size={17} />
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            </section>
          </>
        ) : null}

        {view === "settings" ? (
          <>
            <header className="workspace-header">
              <div>
                <p className="eyebrow">로컬 런타임</p>
                <h1>설정</h1>
                <p>변환 엔진과 가속기 상태를 확인합니다.</p>
              </div>
            </header>
            <section className="settings-grid" aria-label="런타임 설정">
              <article className="workspace-panel settings-card">
                <span className="setting-kicker">OCR 엔진</span>
                <h2>PaddleOCR-VL-1.6</h2>
                <p>문서 구조와 텍스트를 로컬 환경에서 분석합니다.</p>
                <span className="runtime-state success">● 준비됨</span>
              </article>
              <article className="workspace-panel settings-card">
                <span className="setting-kicker">실행 장치</span>
                <h2>자동 선택</h2>
                <p>사용 가능한 가속기를 확인하고 적합한 런타임을 선택합니다.</p>
                <span className="runtime-state">CPU · 감지됨</span>
              </article>
            </section>
          </>
        ) : null}
      </main>

      {view === "convert" ? (
        <aside
          id={INSPECTOR_ID}
          className="inspector"
          data-open={inspectorOpen}
          aria-hidden={isCompact && !inspectorOpen}
          aria-labelledby={`${INSPECTOR_ID}-title`}
          inert={isCompact && !inspectorOpen ? "" : undefined}
        >
          <div className="inspector-header">
            <div>
              <p className="eyebrow">현재 작업</p>
              <h2 id={`${INSPECTOR_ID}-title`}>변환 설정</h2>
            </div>
            <button
              className="icon-button inspector-close"
              type="button"
              ref={inspectorCloseRef}
              aria-label="설정 닫기"
              title="닫기"
              onClick={() => {
                setInspectorOpen(false);
                inspectorTriggerRef.current?.focus();
              }}
            >
              ×
            </button>
          </div>

          <section className="inspector-section">
            <span className="setting-label">출력 형식</span>
            <div className="segmented-control" aria-label="출력 형식">
              <span className="selected">Markdown</span>
              <span>+ EPUB</span>
            </div>
          </section>

          <section className="inspector-section">
            <span className="setting-label">출력 폴더</span>
            <div className="path-field">
              <Icon name="folder" size={17} />
              <span>C:\문서\OCRA</span>
            </div>
            <p className="setting-note">원본 파일명으로 결과를 자동 생성합니다.</p>
          </section>

          <section className="inspector-section">
            <span className="setting-label">실행 장치</span>
            <div className="segmented-control three" aria-label="실행 장치">
              <span className="selected">자동</span>
              <span>CPU</span>
              <span>GPU</span>
            </div>
          </section>

          <section className="runtime-card">
            <div className="runtime-card-header">
              <span className="runtime-dot" />
              <strong>PaddleOCR-VL-1.6</strong>
            </div>
            <dl>
              <div>
                <dt>엔진</dt>
                <dd>PaddleOCR-VL-1.6</dd>
              </div>
              <div>
                <dt>실제 장치</dt>
                <dd>CPU</dd>
              </div>
            </dl>
          </section>
        </aside>
      ) : null}

      <footer className="status-bar" role="status" aria-live="polite">
        <span className="status-ready">
          <span className="runtime-dot" />
          로컬 런타임 준비됨
        </span>
        <span>PaddleOCR-VL-1.6 · CPU</span>
        <span className="status-current">2026_연구보고서.pdf · 62%</span>
        <span>전체 1 / 2</span>
      </footer>
    </div>
  );
}
