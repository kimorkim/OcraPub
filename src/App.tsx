import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { open } from "@tauri-apps/plugin-dialog";
import { useEffect, useRef, useState } from "react";
import appIcon from "./assets/app-icon.png";
import Icon from "./components/Icon";
import {
  completeJob,
  failJob,
  loadJobs,
  nextQueuedJob,
  removeQueuedJob,
  removeTerminalJob,
  retryJob,
  saveJobs,
  startJob,
  terminalJobsLatestFirst,
  type ConvertResult,
  type DeviceMode,
  type Job,
  type JobCompletion,
  type OutputMode,
  type ProgressEvent,
  type RuntimeInfo,
  type RuntimeOptions,
} from "./jobQueue";

type View = "convert" | "history" | "settings";
type Settings = {
  device: DeviceMode;
  outputMode: OutputMode;
  outputDir: string;
  runtimeOptions: RuntimeOptions;
  splitByHr: boolean;
};

const INSPECTOR_ID = "job-settings-panel";
const SETTINGS_STORAGE_KEY = "ocra.settings.v1";
const DEFAULT_SETTINGS: Settings = {
  device: "auto",
  outputMode: "markdown",
  outputDir: "",
  runtimeOptions: {},
  splitByHr: false,
};

const NAV_ITEMS: { id: View; label: string }[] = [
  { id: "convert", label: "변환" },
  { id: "history", label: "기록" },
  { id: "settings", label: "설정" },
];

const outputFilePath = (job: Job, extension: string) => {
  const separator = job.outputDir.includes("\\") ? "\\" : "/";
  const stem = job.sourceName.replace(/\.(pdf|md)$/i, "");
  return `${job.outputDir.replace(/[\\/]$/, "")}${separator}${stem}.${extension}`;
};

const STATUS_LABELS: Record<Job["status"], string> = {
  queued: "대기",
  running: "변환 중",
  completed: "완료",
  failed: "실패",
};

function loadSettings(): Settings {
  try {
    const stored = JSON.parse(
      window.localStorage.getItem(SETTINGS_STORAGE_KEY) ?? "{}",
    ) as Partial<Settings>;
    const options =
      stored.runtimeOptions && typeof stored.runtimeOptions === "object" ? stored.runtimeOptions : {};
    return {
      device: stored.device === "cpu" || stored.device === "gpu" ? stored.device : "auto",
      outputMode: stored.outputMode === "markdown-epub" ? stored.outputMode : "markdown",
      outputDir: typeof stored.outputDir === "string" ? stored.outputDir : "",
      runtimeOptions: {
        ...(typeof options.llamaServerPath === "string" ? { llamaServerPath: options.llamaServerPath } : {}),
        ...(typeof options.llamaModelPath === "string" ? { llamaModelPath: options.llamaModelPath } : {}),
        ...(typeof options.llamaMmprojPath === "string" ? { llamaMmprojPath: options.llamaMmprojPath } : {}),
      },
      splitByHr: stored.splitByHr === true,
    };
  } catch {
    return DEFAULT_SETTINGS;
  }
}

export default function App() {
  const [savedSettings] = useState(loadSettings);
  const [view, setView] = useState<View>("convert");
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [isCompact, setIsCompact] = useState(() => window.matchMedia("(max-width: 979px)").matches);
  const [jobs, setJobs] = useState<Job[]>(() => loadJobs(window.localStorage));
  const [queueStarted, setQueueStarted] = useState(false);
  const [runningJobId, setRunningJobId] = useState<string | null>(null);
  const [device, setDevice] = useState(savedSettings.device);
  const [outputMode, setOutputMode] = useState(savedSettings.outputMode);
  const [outputDir, setOutputDir] = useState(savedSettings.outputDir);
  const [runtimeOptions, setRuntimeOptions] = useState(savedSettings.runtimeOptions);
  const [splitByHr, setSplitByHr] = useState(savedSettings.splitByHr);
  const [runtimeInfo, setRuntimeInfo] = useState<RuntimeInfo | null>(null);
  const [runtimeError, setRuntimeError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const inspectorTriggerRef = useRef<HTMLButtonElement>(null);
  const inspectorCloseRef = useRef<HTMLButtonElement>(null);
  const runtimeProbeIdRef = useRef(0);
  const runningJobIdRef = useRef<string | null>(null);
  const activeJobs = jobs.filter((job) => job.status === "queued" || job.status === "running");
  const queuedJobs = jobs.filter((job) => job.status === "queued");
  const runningJobs = jobs.filter((job) => job.status === "running");
  const historyJobs = terminalJobsLatestFirst(jobs);
  const currentJob = runningJobs[0] ?? queuedJobs[0];
  const runtimeLabel = runtimeInfo
    ? `PaddleOCR-VL-1.6 · ${
        runtimeInfo.runtime === "cuda"
          ? "CUDA"
          : runtimeInfo.runtime === "mlx"
            ? "MLX"
            : runtimeInfo.runtime === "vulkan"
              ? "Vulkan · 실험적"
              : "CPU"
      }`
    : `PaddleOCR-VL-1.6 · ${runtimeError ? "감지 실패" : "확인 중"}`;
  let runtimeState = runtimeInfo ? "준비됨" : "확인 중";
  if (runtimeError) {
    runtimeState = "감지 실패";
  } else if (runtimeInfo?.warning) {
    runtimeState =
      device === "gpu" && !runtimeOptions.llamaServerPath
        ? "설치 필요"
        : device === "gpu" && (!runtimeOptions.llamaModelPath || !runtimeOptions.llamaMmprojPath)
          ? "모델 필요"
          : runtimeInfo.runtime === "cpu"
            ? "CPU로 전환됨"
            : "GPU 초기화 실패";
  }
  const canStart = queuedJobs.length > 0 && queuedJobs.every((job) => Boolean(job.outputDir));

  const processJob = async (job: Job): Promise<JobCompletion> => {
    const title = job.sourceName.replace(/\.(pdf|md)$/i, "");
    const epubOutputPath = outputFilePath(job, "epub");
    const jobRuntimeOptions = job.runtimeOptions ?? runtimeOptions;
    const jobSplitByHr = job.splitByHr ?? splitByHr;

    if (job.sourceType === "md") {
      if (job.outputMode === "markdown") return { markdownPath: job.sourcePath };
      const epubPath = await invoke<string>("export_markdown_to_epub", {
        request: {
          markdownPath: job.sourcePath,
          outputEpubPath: epubOutputPath,
          title,
          splitByHr: jobSplitByHr,
        },
      });
      return { markdownPath: job.sourcePath, epubPath };
    }

    const result = await invoke<ConvertResult>("convert_pdf_to_markdown", {
      request: {
        jobId: job.id,
        pdfPath: job.sourcePath,
        outputDir: job.outputDir,
        outputStem: title,
        device: job.device,
        runtimeOptions: jobRuntimeOptions,
        ...(job.outputMode === "markdown-epub"
          ? {
              epub: {
                outputPath: epubOutputPath,
                title,
                splitByHr: jobSplitByHr,
              },
            }
          : {}),
      },
    });
    return {
      markdownPath: result.markdownPath,
      epubPath: result.epubPath,
      runtime: result.runtime,
    };
  };

  useEffect(() => {
    const media = window.matchMedia("(max-width: 979px)");
    const updateCompactMode = () => setIsCompact(media.matches);
    media.addEventListener("change", updateCompactMode);
    return () => media.removeEventListener("change", updateCompactMode);
  }, []);

  useEffect(() => {
    let disposed = false;
    let stopListening: (() => void) | undefined;
    void listen<ProgressEvent>("ocr:progress", ({ payload }) => {
      if (payload.jobId !== runningJobIdRef.current) return;
      setJobs((current) =>
        current.map((job) =>
          job.id === payload.jobId && job.status === "running"
            ? {
                ...job,
                progress: payload.progress,
                message: payload.message,
                elapsedSeconds: payload.elapsedSeconds,
                etaSeconds: payload.etaSeconds,
              }
            : job,
        ),
      );
    })
      .then((unlisten) => {
        if (disposed) unlisten();
        else stopListening = unlisten;
      })
      .catch((error: unknown) => {
        if (!disposed) setNotice(error instanceof Error ? error.message : String(error));
      });
    return () => {
      disposed = true;
      stopListening?.();
    };
  }, []);

  useEffect(() => {
    saveJobs(window.localStorage, jobs);
  }, [jobs]);

  useEffect(() => {
    if (!queueStarted || runningJobId) return;
    const job = nextQueuedJob(jobs);
    if (!job) {
      setQueueStarted(false);
      return;
    }

    runningJobIdRef.current = job.id;
    setRunningJobId(job.id);
    setJobs((current) =>
      current.map((item) => (item.id === job.id && item.status === "queued" ? startJob(item) : item)),
    );
    void processJob(job)
      .then((result) => {
        setJobs((current) =>
          current.map((item) =>
            item.id === job.id && item.status === "running" ? completeJob(item, result) : item,
          ),
        );
      })
      .catch((error: unknown) => {
        const message = error instanceof Error ? error.message : String(error);
        setJobs((current) =>
          current.map((item) =>
            item.id === job.id && item.status === "running" ? failJob(item, message) : item,
          ),
        );
      })
      .finally(() => {
        runningJobIdRef.current = null;
        setRunningJobId(null);
      });
  }, [jobs, queueStarted, runningJobId]);

  useEffect(() => {
    if (inspectorOpen && isCompact) {
      inspectorCloseRef.current?.focus();
    }
  }, [inspectorOpen, isCompact]);

  useEffect(() => {
    window.localStorage.setItem(
      SETTINGS_STORAGE_KEY,
      JSON.stringify({ device, outputMode, outputDir, runtimeOptions, splitByHr }),
    );
  }, [device, outputMode, outputDir, runtimeOptions, splitByHr]);

  useEffect(() => {
    setJobs((current) =>
      current.map((job) =>
        job.status === "queued"
          ? { ...job, device, outputMode, outputDir, runtimeOptions, splitByHr }
          : job,
      ),
    );
  }, [device, outputMode, outputDir, runtimeOptions, splitByHr]);

  useEffect(() => {
    const probeId = ++runtimeProbeIdRef.current;
    setRuntimeInfo(null);
    setRuntimeError(null);
    invoke<RuntimeInfo>("detect_ocr_runtime", {
      device,
      runtimeOptions,
    })
      .then((info) => {
        if (probeId === runtimeProbeIdRef.current) setRuntimeInfo(info);
      })
      .catch((error: unknown) => {
        if (probeId === runtimeProbeIdRef.current) {
          setRuntimeInfo(null);
          setRuntimeError(error instanceof Error ? error.message : String(error));
        }
      });
    return () => {
      if (probeId === runtimeProbeIdRef.current) runtimeProbeIdRef.current += 1;
    };
  }, [device, runtimeOptions]);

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

  const addFiles = async () => {
    try {
      const selected = await open({
        multiple: true,
        filters: [{ name: "Documents", extensions: ["pdf", "md"] }],
      });
      const paths = typeof selected === "string" ? [selected] : selected ?? [];
      const activePaths = new Set(activeJobs.map((job) => job.sourcePath));
      const newPaths = paths.filter((path) => {
        if (activePaths.has(path)) return false;
        activePaths.add(path);
        return true;
      });
      setNotice(newPaths.length < paths.length ? "이미 작업 큐에 있는 문서는 제외했습니다." : null);
      setJobs((current) => [
        ...current,
        ...newPaths.map(
          (sourcePath): Job => ({
            id: crypto.randomUUID(),
            sourcePath,
            sourceName: sourcePath.split(/[\\/]/).pop() ?? sourcePath,
            sourceType: /\.md$/i.test(sourcePath) ? "md" : "pdf",
            outputMode,
            outputDir,
            device,
            runtimeOptions,
            splitByHr,
            status: "queued",
            progress: 0,
            message: "대기 중",
            createdAt: new Date().toISOString(),
          }),
        ),
      ]);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : String(error));
    }
  };

  const chooseOutputDir = async () => {
    try {
      const selected = await open({ directory: true, multiple: false });
      if (typeof selected === "string") setOutputDir(selected);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : String(error));
    }
  };

  const openDocument = async (path: string) => {
    try {
      await invoke("open_local_document", { path });
      setNotice(null);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : String(error));
    }
  };

  const updateRuntimeOption = (key: keyof RuntimeOptions, value: string) => {
    runtimeProbeIdRef.current += 1;
    setRuntimeInfo(null);
    setRuntimeError(null);
    setRuntimeOptions((current) => ({ ...current, [key]: value || undefined }));
  };

  const updateDevice = (mode: DeviceMode) => {
    if (mode === device) return;
    runtimeProbeIdRef.current += 1;
    setRuntimeInfo(null);
    setRuntimeError(null);
    setDevice(mode);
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
                <button className="button secondary" type="button" onClick={addFiles}>
                  <Icon name="add" size={17} />
                  파일 추가
                </button>
                <button
                  className="button primary"
                  type="button"
                  disabled={!canStart || queueStarted}
                  onClick={() => setQueueStarted(true)}
                >
                  <Icon name="play" size={17} />
                  변환 시작
                </button>
              </div>
            </header>

            <section className="workspace-panel queue-panel" aria-labelledby="queue-title">
              <div className="section-heading">
                <div>
                  <h2 id="queue-title">작업 큐</h2>
                  <p aria-live="polite" aria-atomic="true">
                    실행 중 {runningJobs.length}개 · 대기 {queuedJobs.length}개
                  </p>
                </div>
                <span className="queue-count">{activeJobs.length}</span>
              </div>
              {notice ? (
                <p className="queue-notice" role="alert">
                  {notice}
                </p>
              ) : null}
              <div className="job-list">
                {activeJobs.map((job) => (
                  <article className="job-row" key={job.id}>
                    <div className="file-icon">
                      <Icon name="file" size={20} />
                    </div>
                    <div className="job-details">
                      <div className="job-title-line">
                        <h3 title={job.sourcePath}>{job.sourceName}</h3>
                        <span className={`status-badge ${job.status}`}>{STATUS_LABELS[job.status]}</span>
                      </div>
                      <p className="job-path">{job.sourcePath}</p>
                      <div className="job-meta">
                        <span>{job.sourceType.toUpperCase()}</span>
                        <span>{job.outputMode === "markdown-epub" ? "Markdown + EPUB" : "Markdown"}</span>
                        <span>{job.message}</span>
                        {job.elapsedSeconds !== undefined ? <span>{job.elapsedSeconds}초</span> : null}
                        {job.etaSeconds !== undefined ? (
                          <span>{job.etaSeconds === null ? "남은 시간 계산 중" : `약 ${job.etaSeconds}초 남음`}</span>
                        ) : null}
                      </div>
                      <progress
                        role="progressbar"
                        aria-label={`${job.sourceName} 진행률`}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={job.progress}
                        max={100}
                        value={job.progress}
                      >
                        {job.progress}%
                      </progress>
                    </div>
                    {job.status === "queued" ? (
                      <button
                        className="icon-button"
                        type="button"
                        aria-label={`${job.sourceName} 대기열에서 제거`}
                        title="대기열에서 제거"
                        onClick={() => setJobs((current) => removeQueuedJob(current, job.id))}
                      >
                        <Icon name="trash" size={17} />
                      </button>
                    ) : (
                      <span className="progress-value">{job.progress}%</span>
                    )}
                  </article>
                ))}
                {activeJobs.length === 0 ? (
                  <p className="empty-state">PDF 또는 Markdown 파일을 추가해 주세요.</p>
                ) : null}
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
              {notice ? (
                <p className="queue-notice" role="alert">
                  {notice}
                </p>
              ) : null}
              <div className="job-list">
                {historyJobs.map((job) => {
                  const completedAt = job.completedAt ?? job.createdAt;
                  const resultPath = job.markdownPath ?? job.epubPath;
                  const runtime = job.runtime
                    ? `${job.runtime.runtime.toUpperCase()} · ${job.runtime.device}`
                    : job.device.toUpperCase();
                  return (
                    <article className="job-row history-row" key={job.id}>
                      <div className={job.status === "completed" ? "file-icon completed" : "file-icon failed"}>
                        <Icon name="file" size={20} />
                      </div>
                      <div className="job-details">
                        <div className="job-title-line">
                          <h3 title={job.sourcePath}>{job.sourceName}</h3>
                          <span className={`status-badge ${job.status}`}>{STATUS_LABELS[job.status]}</span>
                        </div>
                        <div className="job-meta">
                          <time dateTime={completedAt}>{new Date(completedAt).toLocaleString("ko-KR")}</time>
                          <span>{runtime}</span>
                        </div>
                        {job.markdownPath || job.epubPath ? (
                          <div className="output-badges" aria-label="생성된 결과">
                            {job.markdownPath ? <span>Markdown</span> : null}
                            {job.epubPath ? <span>EPUB</span> : null}
                          </div>
                        ) : null}
                        {job.error ? <p className="history-error">{job.error}</p> : null}
                      </div>
                      <div className="row-actions">
                        <button
                          className="history-action"
                          type="button"
                          onClick={() => void openDocument(job.sourcePath)}
                        >
                          원본 열기
                        </button>
                        <button
                          className="history-action"
                          type="button"
                          disabled={!resultPath}
                          onClick={() => resultPath && void openDocument(resultPath)}
                        >
                          결과 열기
                        </button>
                        <button
                          className="history-action"
                          type="button"
                          onClick={() =>
                            setJobs((current) => [
                              ...current,
                              retryJob(job, crypto.randomUUID()),
                            ])
                          }
                        >
                          재시도
                        </button>
                        <button
                          className="history-action danger"
                          type="button"
                          onClick={() =>
                            setJobs((current) => removeTerminalJob(current, job.id))
                          }
                        >
                          기록 삭제
                        </button>
                      </div>
                    </article>
                  );
                })}
                {historyJobs.length === 0 ? <p className="empty-state">변환 기록이 없습니다.</p> : null}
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
              <article className="workspace-panel settings-card settings-form">
                <h2>변환 기본값</h2>
                <div className="settings-field">
                  <span className="setting-label">실행 장치</span>
                  <div className="segmented-control three">
                    {(["auto", "cpu", "gpu"] as const).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        className={device === mode ? "selected" : ""}
                        aria-pressed={device === mode}
                        onClick={() => updateDevice(mode)}
                      >
                        {mode === "auto" ? "자동" : mode.toUpperCase()}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="settings-field">
                  <span className="setting-label">출력 형식</span>
                  <div className="segmented-control">
                    <button
                      type="button"
                      className={outputMode === "markdown" ? "selected" : ""}
                      aria-pressed={outputMode === "markdown"}
                      onClick={() => setOutputMode("markdown")}
                    >
                      Markdown
                    </button>
                    <button
                      type="button"
                      className={outputMode === "markdown-epub" ? "selected" : ""}
                      aria-pressed={outputMode === "markdown-epub"}
                      onClick={() => setOutputMode("markdown-epub")}
                    >
                      Markdown + EPUB
                    </button>
                  </div>
                </div>
                <div className="settings-field">
                  <span className="setting-label">출력 폴더</span>
                  <button
                    className="path-field"
                    type="button"
                    onClick={chooseOutputDir}
                    title={outputDir || undefined}
                  >
                    <Icon name="folder" size={17} />
                    <span>{outputDir || "폴더 선택"}</span>
                  </button>
                </div>
                <label className="checkbox-setting">
                  <input
                    type="checkbox"
                    checked={splitByHr}
                    onChange={(event) => setSplitByHr(event.target.checked)}
                  />
                  <span>
                    <strong>XHTML 분할</strong>
                    <small>가로줄을 기준으로 EPUB 문서를 나눕니다.</small>
                  </span>
                </label>
              </article>
              <article className="workspace-panel settings-card settings-form">
                <span className="setting-kicker">PaddleOCR-VL-1.6</span>
                <h2>Windows 로컬 런타임</h2>
                <label className="settings-field">
                  <span className="setting-label">llama-server 실행 파일</span>
                  <input
                    type="text"
                    value={runtimeOptions.llamaServerPath ?? ""}
                    placeholder="llama-server.exe 경로"
                    onChange={(event) => updateRuntimeOption("llamaServerPath", event.target.value)}
                  />
                </label>
                <label className="settings-field">
                  <span className="setting-label">GGUF 모델</span>
                  <input
                    type="text"
                    value={runtimeOptions.llamaModelPath ?? ""}
                    placeholder=".gguf 파일 경로"
                    onChange={(event) => updateRuntimeOption("llamaModelPath", event.target.value)}
                  />
                </label>
                <label className="settings-field">
                  <span className="setting-label">mmproj 파일</span>
                  <input
                    type="text"
                    value={runtimeOptions.llamaMmprojPath ?? ""}
                    placeholder="mmproj .gguf 파일 경로"
                    onChange={(event) => updateRuntimeOption("llamaMmprojPath", event.target.value)}
                  />
                </label>
                <span className={`runtime-state ${runtimeState === "준비됨" ? "success" : "warning"}`}>
                  {runtimeLabel} · {runtimeState}
                </span>
                {runtimeInfo?.warning || runtimeError ? (
                  <p className="runtime-warning">{runtimeInfo?.warning ?? runtimeError}</p>
                ) : null}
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
              <button
                type="button"
                className={outputMode === "markdown" ? "selected" : ""}
                aria-pressed={outputMode === "markdown"}
                onClick={() => setOutputMode("markdown")}
              >
                Markdown
              </button>
              <button
                type="button"
                className={outputMode === "markdown-epub" ? "selected" : ""}
                aria-pressed={outputMode === "markdown-epub"}
                onClick={() => setOutputMode("markdown-epub")}
              >
                + EPUB
              </button>
            </div>
          </section>

          <section className="inspector-section">
            <span className="setting-label">출력 폴더</span>
            <button className="path-field" type="button" onClick={chooseOutputDir} title={outputDir || undefined}>
              <Icon name="folder" size={17} />
              <span>{outputDir || "폴더 선택"}</span>
            </button>
            <p className="setting-note">원본 파일명으로 결과를 자동 생성합니다.</p>
          </section>

          <section className="inspector-section">
            <span className="setting-label">실행 장치</span>
            <div className="segmented-control three" aria-label="실행 장치">
              {(["auto", "cpu", "gpu"] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  className={device === mode ? "selected" : ""}
                  aria-pressed={device === mode}
                  onClick={() => updateDevice(mode)}
                >
                  {mode === "auto" ? "자동" : mode.toUpperCase()}
                </button>
              ))}
            </div>
            {runtimeInfo?.warning || runtimeError ? (
              <p className="runtime-warning">{runtimeInfo?.warning ?? runtimeError}</p>
            ) : null}
          </section>

          <section className="inspector-section runtime-paths">
            <label>
              <span className="setting-label">llama-server 실행 파일</span>
              <input
                type="text"
                value={runtimeOptions.llamaServerPath ?? ""}
                placeholder="설치 필요"
                onChange={(event) => updateRuntimeOption("llamaServerPath", event.target.value)}
              />
            </label>
            <label>
              <span className="setting-label">GGUF 모델</span>
              <input
                type="text"
                value={runtimeOptions.llamaModelPath ?? ""}
                placeholder="모델 필요"
                onChange={(event) => updateRuntimeOption("llamaModelPath", event.target.value)}
              />
            </label>
            <label>
              <span className="setting-label">mmproj 모델</span>
              <input
                type="text"
                value={runtimeOptions.llamaMmprojPath ?? ""}
                placeholder="모델 필요"
                onChange={(event) => updateRuntimeOption("llamaMmprojPath", event.target.value)}
              />
            </label>
          </section>

          <section className={`runtime-card ${runtimeState === "준비됨" ? "success" : "warning"}`}>
            <div className="runtime-card-header">
              <span className={`runtime-dot ${runtimeState === "준비됨" ? "" : "warning"}`} />
              <strong>{runtimeLabel}</strong>
            </div>
            <dl>
              <div>
                <dt>상태</dt>
                <dd>{runtimeState}</dd>
              </div>
              <div>
                <dt>실제 장치</dt>
                <dd>{runtimeInfo?.device || runtimeState}</dd>
              </div>
            </dl>
          </section>
        </aside>
      ) : null}

      <footer className="status-bar">
        <span className={`status-ready ${runtimeState === "준비됨" ? "" : "warning"}`}>
          <span className={`runtime-dot ${runtimeState === "준비됨" ? "" : "warning"}`} />
          {runtimeState}
        </span>
        <span>{runtimeLabel}</span>
        <span className="status-current">{currentJob ? `${currentJob.sourceName} · ${currentJob.progress}%` : "대기 중"}</span>
        <span>전체 {activeJobs.length}</span>
      </footer>
    </div>
  );
}
