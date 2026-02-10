import { useEffect, useMemo, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { platform } from "@tauri-apps/plugin-os";
import { open, save } from "@tauri-apps/plugin-dialog";
import Button from "./components/Button";
import Metric from "./components/Metric";
import Panel from "./components/Panel";
import StatusBanner from "./components/StatusBanner";
import appIcon from "./assets/app-icon.png";

type ConvertResult = {
  markdown_path: string;
  markdown: string;
  output_dir: string;
  warning?: string | null;
};

type ProgressPayload = {
  stage: string;
  message: string;
  progress: number;
  elapsedSeconds?: number;
  etaSeconds?: number;
};

export default function App() {
  const isTauri = typeof window !== "undefined" && Boolean((window as any).__TAURI__?.core);
  const [inputMode, setInputMode] = useState<"pdf" | "md">("pdf");
  const [deviceMode, setDeviceMode] = useState<"auto" | "cpu" | "gpu">("auto");
  const [isMac, setIsMac] = useState(false);
  const [backendMode, setBackendMode] = useState<"mlx" | "paddle" | "glm">("paddle");
  const [glmApiKey, setGlmApiKey] = useState("");
  const [pdfPath, setPdfPath] = useState<string | null>(null);
  const [mdSourcePath, setMdSourcePath] = useState<string | null>(null);
  const [markdown, setMarkdown] = useState("");
  const [markdownPath, setMarkdownPath] = useState<string | null>(null);
  const [outputDir, setOutputDir] = useState<string | null>(null);
  const [markdownExportPath, setMarkdownExportPath] = useState<string | null>(null);
  const [status, setStatus] = useState<string>("대기 중");
  const [error, setError] = useState<string | null>(null);
  const [warning, setWarning] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [splitByHr, setSplitByHr] = useState(false);
  const [isConverting, setIsConverting] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [progressStage, setProgressStage] = useState<string>("대기");
  const [progressMessage, setProgressMessage] = useState<string>("대기 중");
  const [progressValue, setProgressValue] = useState<number>(0);
  const [elapsedMs, setElapsedMs] = useState<number>(0);
  const [etaMs, setEtaMs] = useState<number | null>(null);

  const fileLabel = useMemo(() => {
    if (inputMode === "md") {
      return mdSourcePath ?? "선택된 Markdown 없음";
    }
    return pdfPath ?? "선택된 PDF 없음";
  }, [inputMode, mdSourcePath, pdfPath]);

  const outputLabel = useMemo(
    () => {
      if (markdownExportPath) {
        return markdownExportPath.replace(/[/\\][^/\\]+$/, "");
      }
      return outputDir ?? "미설정";
    },
    [markdownExportPath, outputDir],
  );

  useEffect(() => {
    if (!isTauri) {
      return;
    }
    const unlistenPromise = listen<ProgressPayload>("ocr:progress", (event) => {
      setProgressStage(event.payload.stage);
      setProgressMessage(event.payload.message);
      setProgressValue(event.payload.progress);
      if (typeof event.payload.elapsedSeconds === "number") {
        setElapsedMs(event.payload.elapsedSeconds * 1000);
      }
      if (typeof event.payload.etaSeconds === "number") {
        setEtaMs(event.payload.etaSeconds * 1000);
      }
    });
    return () => {
      unlistenPromise.then((unlisten) => unlisten());
    };
  }, [isTauri]);

  useEffect(() => {
    const stored = window.localStorage.getItem("ocra.splitByHr");
    if (stored === "true") {
      setSplitByHr(true);
    }
  }, []);

  useEffect(() => {
    if (!isTauri) {
      setIsMac(false);
      return;
    }
    platform()
      .then((os) => setIsMac(os === "macos"))
      .catch(() => {
        setIsMac(false);
      });
  }, [isTauri]);

  useEffect(() => {
    const stored = window.localStorage.getItem("ocra.backend");
    if (stored === "mlx" || stored === "paddle" || stored === "glm") {
      setBackendMode(stored);
      return;
    }
    setBackendMode(isMac ? "mlx" : "paddle");
  }, [isMac]);

  useEffect(() => {
    const stored = window.localStorage.getItem("ocra.glmApiKey");
    if (stored) {
      setGlmApiKey(stored);
    }
  }, []);

  const formatDuration = (ms: number) => {
    const totalSeconds = Math.max(0, Math.floor(ms / 1000));
    const minutes = Math.floor(totalSeconds / 60);
    const seconds = totalSeconds % 60;
    return `${minutes}분 ${seconds.toString().padStart(2, "0")}초`;
  };

  const stageLabel = useMemo(() => {
    const map: Record<string, string> = {
      prepare: "준비",
      bootstrap: "Python",
      ocr: "OCR",
      post: "후처리",
      done: "완료",
    };
    return map[progressStage] ?? progressStage;
  }, [progressStage]);

  const fallbackEtaMs =
    progressValue > 1 ? Math.max(0, (elapsedMs / progressValue) * (100 - progressValue)) : null;

  const handleSelectPdf = async () => {
    setError(null);
    setStatus("파일 선택 대기");
    try {
      const selected = await open({
        multiple: false,
        filters: [{ name: "PDF", extensions: ["pdf"] }],
      });
      if (typeof selected === "string") {
        setInputMode("pdf");
        setPdfPath(selected);
        setMdSourcePath(null);
        setStatus("PDF 선택 완료");
      } else {
        setStatus("선택 취소");
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      setStatus("파일 선택 실패");
      // eslint-disable-next-line no-console
      console.error(err);
    }
  };

  const handleSelectMarkdown = async () => {
    setError(null);
    setStatus("Markdown 선택 대기");
    try {
      const selected = await open({
        multiple: false,
        filters: [{ name: "Markdown", extensions: ["md"] }],
      });
      if (typeof selected === "string") {
        const content = await invoke<string>("load_markdown", { path: selected });
        setInputMode("md");
        setMdSourcePath(selected);
        setPdfPath(null);
        setMarkdown(content);
        setMarkdownPath(selected);
        setStatus("Markdown 불러오기 완료");
      } else {
        setStatus("선택 취소");
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      setStatus("Markdown 불러오기 실패");
      // eslint-disable-next-line no-console
      console.error(err);
    }
  };

  const ensureMarkdownExportPath = async () => {
    const guessedName = pdfPath ? pdfPath.split(/[\\/]/).pop()?.replace(/\.pdf$/i, "") : undefined;
    const defaultName = guessedName && guessedName.length > 0 ? guessedName : "export";
    const preferredPath = markdownExportPath ?? markdownPath ?? `${defaultName}.md`;
    const target = await save({
      defaultPath: preferredPath,
      filters: [{ name: "Markdown", extensions: ["md"] }],
    });
    if (!target) {
      setStatus("내보내기 취소");
      return null;
    }
    setMarkdownExportPath(target);
    return target;
  };

  const handleCopyPath = async (value: string) => {
    if (!value) {
      return;
    }
    try {
      await navigator.clipboard.writeText(value);
      setStatus("경로 복사 완료");
    } catch {
      setStatus("경로 복사 실패");
    }
  };

  const getImgsDir = (dir: string, mdPath?: string | null) => {
    const baseDir = dir.replace(/\/+$/, "");
    if (!mdPath) {
      return `${baseDir}/imgs`;
    }
    const fileName = mdPath.split(/[\\/]/).pop() ?? "";
    const stem = fileName.replace(/\.[^/.]+$/, "");
    if (!stem) {
      return `${baseDir}/imgs`;
    }
    return `${baseDir}/${stem}-imgs`;
  };

  const handleConvert = async () => {
    if (!pdfPath) {
      setError("먼저 PDF를 선택해 주세요.");
      return;
    }
    let deviceForRun = deviceMode;
    const target = await ensureMarkdownExportPath();
    if (!target) {
      return;
    }
    setIsConverting(true);
    setError(null);
    setWarning(null);
    setStatus("Markdown 내보내기 진행 중");
    setProgressStage("prepare");
    setProgressMessage("OCR 준비 중");
    setProgressValue(5);
    setElapsedMs(0);
    setEtaMs(null);
    try {
      const result = await invoke<ConvertResult>("convert_pdf_to_markdown", {
        request: {
          pdfPath,
          outputMarkdownPath: target,
          device: deviceForRun,
          backend: backendMode,
          glmApiKey: glmApiKey.trim() || null,
        },
      });
      setMarkdown(result.markdown);
      setMarkdownPath(result.markdown_path);
      setOutputDir(result.output_dir);
      setWarning(result.warning ?? null);
      setProgressMessage("완료");
      setProgressValue(100);
      setStatus("Markdown 내보내기 완료");
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      setStatus("변환 실패");
    } finally {
      setIsConverting(false);
    }
  };

  const handleExport = async () => {
    if (!markdownPath && !markdown) {
      setError("내보낼 Markdown이 없습니다.");
      return;
    }
    setIsExporting(true);
    setError(null);
    setStatus("ePub 생성 중");
    try {
      const guessedName = pdfPath
        ? pdfPath.split(/[\\/]/).pop()?.replace(/\.pdf$/i, "")
        : mdSourcePath?.split(/[\\/]/).pop()?.replace(/\.md$/i, "");
      const defaultName = guessedName && guessedName.length > 0 ? guessedName : "export";
      const target = await save({
        defaultPath: `${defaultName}.epub`,
        filters: [{ name: "ePub", extensions: ["epub"] }],
      });
      if (!target) {
        setStatus("내보내기 취소");
        return;
      }
      await invoke("export_markdown_to_epub", {
        request: {
          markdownPath,
          markdown,
          outputEpubPath: target,
          title: defaultName,
          splitByHr,
        },
      });
      setStatus("ePub 내보내기 완료");
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      setStatus("내보내기 실패");
    } finally {
      setIsExporting(false);
    }
  };

  return (
    <div className="app-frame">
      <aside className="rail">
        <div className="rail-brand">
          <div className="brand-mark">
            <img src={appIcon} alt="OCRA icon" />
          </div>
          <div>
            <div className="brand-title">OCRA</div>
            <div className="brand-sub">Conversion Suite</div>
          </div>
        </div>

        <div className="rail-section">
          <div className="rail-label">입력 유형</div>
          <div className="mode-toggle">
            <button
              type="button"
              className={`toggle-button ${inputMode === "pdf" ? "active" : ""}`}
              onClick={() => setInputMode("pdf")}
            >
              PDF
            </button>
            <button
              type="button"
              className={`toggle-button ${inputMode === "md" ? "active" : ""}`}
              onClick={() => setInputMode("md")}
            >
              Markdown
            </button>
          </div>
        </div>

        <div className="rail-section">
          <div className="rail-label">처리 장치</div>
          <div className="mode-toggle triple">
            <button
              type="button"
              className={`toggle-button ${deviceMode === "auto" ? "active" : ""}`}
              onClick={() => setDeviceMode("auto")}
            >
              AUTO
            </button>
            <button
              type="button"
              className={`toggle-button ${deviceMode === "cpu" ? "active" : ""}`}
              onClick={() => setDeviceMode("cpu")}
            >
              CPU
            </button>
            <button
              type="button"
              className={`toggle-button ${deviceMode === "gpu" ? "active" : ""}`}
              onClick={() => setDeviceMode("gpu")}
            >
              GPU
            </button>
          </div>
        </div>

        <div className="rail-section">
          <div className="rail-label">현재 입력</div>
          <div className="rail-file">{fileLabel}</div>
        </div>

        <div className="rail-actions">
          {inputMode === "pdf" ? (
            <>
              <Button className="compact" variant="secondary" onClick={handleSelectPdf}>
                PDF 가져오기
              </Button>
              <Button onClick={handleConvert} disabled={!pdfPath || isConverting}>
                {isConverting ? "내보내는 중..." : "MD 내보내기"}
              </Button>
            </>
          ) : (
            <Button className="compact" variant="secondary" onClick={handleSelectMarkdown}>
              Markdown 불러오기
            </Button>
          )}

        </div>

        <div className="rail-foot">
          {(error ?? warning) ? (
            <StatusBanner tone={error ? "error" : "warning"}>
              {error ?? warning}
            </StatusBanner>
          ) : null}
        </div>
      </aside>

      <main className="workspace">
        <header className="toolbar">
          <div>
            <h1 className="toolbar-title">OCRA Studio</h1>
            <p className="toolbar-sub">로컬 파이프라인으로 PDF를 문서 자산으로 전환합니다.</p>
          </div>
          <div className="chip-group">
            <div className="chip">
              {backendMode === "mlx"
                ? "PaddleOCR-VL-1.5 (MLX)"
                : backendMode === "glm"
                  ? "GLM-OCR (SDK)"
                  : "PaddleOCR 문서 파서"}
            </div>
            <div className="chip">Local Runtime</div>
            <button type="button" className="icon-button" onClick={() => setShowSettings(true)}>
              설정
            </button>
          </div>
        </header>

        {showSettings ? (
          <div className="modal-backdrop" role="presentation" onClick={() => setShowSettings(false)}>
            <div
              className="modal-card"
              role="dialog"
              aria-modal="true"
              aria-label="설정"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="modal-header">
                <div>
                  <div className="modal-title">설정</div>
                  <div className="modal-sub">ePub 내보내기 동작을 조정합니다.</div>
                </div>
                <button
                  type="button"
                  className="icon-button ghost"
                  onClick={() => setShowSettings(false)}
                >
                  닫기
                </button>
              </div>
              <div className="modal-body">
                <div className="setting-row">
                  <div>
                    <div className="setting-label">OCR 백엔드</div>
                    <div className="setting-desc">MLX, PaddleOCR 문서 파서, GLM-OCR SDK를 선택합니다.</div>
                  </div>
                  <div className="mode-toggle">
                    <button
                      type="button"
                      className={`toggle-button ${backendMode === "mlx" ? "active" : ""}`}
                      onClick={() => {
                        setBackendMode("mlx");
                        window.localStorage.setItem("ocra.backend", "mlx");
                      }}
                    >
                      MLX
                    </button>
                    <button
                      type="button"
                      className={`toggle-button ${backendMode === "paddle" ? "active" : ""}`}
                      onClick={() => {
                        setBackendMode("paddle");
                        window.localStorage.setItem("ocra.backend", "paddle");
                      }}
                    >
                      PaddleOCR 문서 파서
                    </button>
                    <button
                      type="button"
                      className={`toggle-button ${backendMode === "glm" ? "active" : ""}`}
                      onClick={() => {
                        setBackendMode("glm");
                        window.localStorage.setItem("ocra.backend", "glm");
                      }}
                    >
                      GLM-OCR (SDK)
                    </button>
                  </div>
                </div>
                {backendMode === "glm" ? (
                  <div className="setting-row">
                    <div>
                      <div className="setting-label">GLM API Key (선택)</div>
                      <div className="setting-desc">
                        입력 시 MaaS 우선 사용, 비어 있으면 로컬 서버 자동 시도(Ollama).
                      </div>
                    </div>
                    <input
                      type="password"
                      className="input"
                      value={glmApiKey}
                      placeholder="sk-..."
                      onChange={(event) => {
                        const next = event.target.value;
                        setGlmApiKey(next);
                        window.localStorage.setItem("ocra.glmApiKey", next);
                      }}
                    />
                  </div>
                ) : null}
                <div className="setting-row">
                  <div>
                    <div className="setting-label">XHTML 분할</div>
                    <div className="setting-desc">Markdown의 --- 구분선을 기준으로 XHTML을 분할합니다.</div>
                  </div>
                  <label className="switch">
                    <input
                      type="checkbox"
                      checked={splitByHr}
                      onChange={(event) => {
                        const next = event.target.checked;
                        setSplitByHr(next);
                        window.localStorage.setItem("ocra.splitByHr", String(next));
                      }}
                    />
                    <span className="slider" />
                  </label>
                </div>
              </div>
            </div>
          </div>
        ) : null}

        <Panel className="summary-bar">
          <div className="summary-item">
            <div className="summary-label">입력 타입</div>
            <div className="summary-value">{inputMode === "pdf" ? "PDF" : "Markdown"}</div>
          </div>
          <div className="summary-item">
            <div className="summary-label">대상 폴더</div>
            <div className="summary-value">{outputLabel}</div>
          </div>
          <div className="summary-item">
            <div className="summary-label">파일</div>
            <div className="summary-value">{fileLabel}</div>
          </div>
          <div className="summary-actions">
            <Button
              variant="secondary"
              onClick={handleExport}
              disabled={isExporting || (!markdownPath && !markdown)}
            >
              {isExporting ? "내보내는 중..." : "ePub 내보내기"}
            </Button>
          </div>
        </Panel>

        <div className="workspace-grid">
          <Panel className="stack">
            <div className="panel-header">
              <div className="panel-title">세션 상태</div>
            </div>
            <div className="metrics">
              <div className="metric">
                <div className="metric-label">저장 위치</div>
                <div className="metric-value metric-path">{outputLabel}</div>
              </div>
              <Metric label="문서 상태" value={fileLabel.includes("선택") ? "대기" : "준비됨"} />
            </div>
            <div className="field">
              <div className="field-label">현재 입력</div>
              <div>{fileLabel}</div>
            </div>
            <div className="field">
              <div className="field-label">진행 상태</div>
              <div className="progress">
                <div className="progress-track">
                  <div className="progress-bar" style={{ width: `${progressValue}%` }} />
                </div>
                <div className="progress-text">{progressMessage}</div>
              </div>
              <div className="progress-meta">
                <div className="stat">
                  <div className="stat-label">단계</div>
                  <div className="stat-value">{stageLabel}</div>
                </div>
                <div className="stat">
                  <div className="stat-label">진행률</div>
                  <div className="stat-value">{progressValue.toFixed(0)}%</div>
                </div>
                <div className="stat">
                  <div className="stat-label">경과</div>
                  <div className="stat-value">{formatDuration(elapsedMs)}</div>
                </div>
                <div className="stat">
                  <div className="stat-label">남은 시간</div>
                  <div className="stat-value">
                    {etaMs === null && fallbackEtaMs === null
                      ? "-"
                      : formatDuration(etaMs ?? fallbackEtaMs ?? 0)}
                  </div>
                </div>
              </div>
            </div>
          </Panel>

          <Panel className="stack">
            <div className="panel-header">
              <div className="panel-title">결과 파일</div>
            </div>
            <div className="file-list">
              <div className="file-row">
                <div className="file-meta">
                  <div className="field-label">Markdown 파일</div>
                  <div className="metric-value metric-path">
                    {markdownPath ?? "아직 내보낸 파일이 없습니다."}
                  </div>
                </div>
                {markdownPath ? (
                  <Button className="compact" variant="secondary" onClick={() => handleCopyPath(markdownPath)}>
                    경로 복사
                  </Button>
                ) : null}
              </div>
              <div className="file-row">
                <div className="file-meta">
                  <div className="field-label">출력 폴더</div>
                  <div className="metric-value metric-path">{outputDir ?? "-"}</div>
                </div>
                {outputDir ? (
                  <Button className="compact" variant="secondary" onClick={() => handleCopyPath(outputDir)}>
                    경로 복사
                  </Button>
                ) : null}
              </div>
              <div className="file-row">
                <div className="file-meta">
                  <div className="field-label">이미지 폴더</div>
                  <div className="metric-value metric-path">
                    {outputDir ? getImgsDir(outputDir, markdownPath) : "-"}
                  </div>
                </div>
                {outputDir ? (
                  <Button
                    className="compact"
                    variant="secondary"
                    onClick={() => handleCopyPath(getImgsDir(outputDir, markdownPath))}
                  >
                    경로 복사
                  </Button>
                ) : null}
              </div>
            </div>
          </Panel>
        </div>

        <div className="footer-bar">
          <div className="footer-text">
            <span className="field-label">실행 로그</span>
            <span className="footer-status">{status}</span>
          </div>
        </div>
      </main>
    </div>
  );
}
