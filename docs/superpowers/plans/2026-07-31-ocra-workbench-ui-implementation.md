# OCRA Studio Workbench UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the current screen with the approved Studio Workbench, including a sequential queue, recent local history, runtime status, automatic light/dark themes, and accessible desktop interactions.

**Architecture:** React owns persisted job metadata and invokes one Tauri conversion at a time. Pure queue/storage transitions live in one TypeScript module tested with Node’s built-in test runner; `App.tsx` coordinates dialogs, Tauri commands, progress events, and the three app views. Existing Button, Panel, and StatusBanner primitives are reused; the dashboard-only Metric component is removed.

**Tech Stack:** React 18, TypeScript 5.6, Vite 5, Tauri 2 APIs, CSS custom properties, Node 24 built-in test runner, inline SVG.

## Global Constraints

- The only OCR engine shown or invoked is PaddleOCR-VL-1.6.
- Queue order is insertion order and only one job runs at a time.
- Persist at most 100 completed or failed records in `window.localStorage`.
- Convert `running` jobs to `failed` with “앱 종료로 중단됨” on reload.
- Do not auto-resume queued jobs after app startup.
- Light theme is the default; follow operating-system dark mode automatically.
- Do not add a theme switch, dashboard analytics, drag reordering, or a UI component library.
- Windows AMD Vulkan is visibly marked experimental.
- Preserve unrelated working-tree changes and consume the runtime contract from the OCR runtime plan.

---

## File Map

- Create `src/jobQueue.ts`: job types, storage, restoration, transition helpers, 100-record cap.
- Create `src/jobQueue.test.ts`: Node built-in tests for queue and persistence rules.
- Create `src/components/Icon.tsx`: the small approved inline SVG icon set.
- Modify `src/App.tsx`: app shell, view routing, dialogs, queue worker, progress handling.
- Modify `src/styles/tokens.css`: light/dark design tokens.
- Modify `src/styles/app.css`: Workbench layout and responsive behavior.
- Modify `src/components/Panel.tsx`: retain as a surface primitive.
- Modify `src/components/StatusBanner.tsx`: runtime and error messaging.
- Delete `src/components/Metric.tsx`: remove the unused dashboard-only component.
- Modify `package.json`: add a zero-dependency Node test script.
- Modify `src-tauri/Cargo.toml`: add Tauri opener plugin.
- Modify `src-tauri/src/main.rs`: initialize opener plugin and expose a validated local-file opening command.

### Frontend Job Contract

```ts
export type JobStatus = "queued" | "running" | "completed" | "failed";
export type SourceType = "pdf" | "md";
export type OutputMode = "markdown" | "markdown-epub";
export type DeviceMode = "auto" | "cpu" | "gpu";

export type RuntimeInfo = {
  runtime: "cpu" | "cuda" | "mlx" | "vulkan";
  device: string;
  experimental: boolean;
  warning: string | null;
};

export type ProgressEvent = {
  jobId: string;
  stage: string;
  message: string;
  progress: number;
  elapsedSeconds: number;
  etaSeconds: number | null;
};

export type ConvertResult = {
  markdownPath: string;
  markdown: string;
  outputDir: string;
  epubPath: string | null;
  warning: string | null;
  runtime: RuntimeInfo;
};

export type Job = {
  id: string;
  sourcePath: string;
  sourceName: string;
  sourceType: SourceType;
  outputMode: OutputMode;
  outputDir: string;
  device: DeviceMode;
  status: JobStatus;
  progress: number;
  message: string;
  createdAt: string;
  completedAt?: string;
  markdownPath?: string;
  epubPath?: string;
  runtime?: RuntimeInfo;
  error?: string;
};
```

---

### Task 1: Build and Test the Queue State Model

**Files:**
- Create: `src/jobQueue.ts`
- Create: `src/jobQueue.test.ts`
- Modify: `package.json`

**Interfaces:**
- Produces: `Job`, `JobStatus`, `SourceType`, `OutputMode`, `DeviceMode`, `RuntimeInfo`.
- Produces: `restoreJobs`, `nextQueuedJob`, `startJob`, `completeJob`, `failJob`, `removeQueuedJob`, `limitHistory`, `loadJobs`, `saveJobs`.

- [ ] **Step 1: Add the zero-dependency test command**

Add:

```json
"test": "node --experimental-strip-types --test src/jobQueue.test.ts"
```

- [ ] **Step 2: Write failing queue transition tests**

```ts
import assert from "node:assert/strict";
import test from "node:test";
import {
  completeJob,
  limitHistory,
  nextQueuedJob,
  restoreJobs,
  startJob,
  type Job,
} from "./jobQueue.ts";

const job = (id: string, status: Job["status"] = "queued"): Job => ({
  id,
  sourcePath: `C:\\docs\\${id}.pdf`,
  sourceName: `${id}.pdf`,
  sourceType: "pdf",
  outputMode: "markdown",
  outputDir: "C:\\out",
  device: "auto",
  status,
  progress: 0,
  message: "대기",
  createdAt: "2026-07-31T00:00:00.000Z",
});

test("nextQueuedJob returns insertion-order work", () => {
  assert.equal(nextQueuedJob([job("a", "completed"), job("b"), job("c")])?.id, "b");
});

test("only queued work can enter running", () => {
  assert.equal(startJob(job("a")).status, "running");
  assert.throws(() => startJob(job("b", "completed")));
});

test("running work is marked failed after restart", () => {
  const restored = restoreJobs([job("a", "running"), job("b")]);
  assert.equal(restored[0].status, "failed");
  assert.equal(restored[0].error, "앱 종료로 중단됨");
  assert.equal(restored[1].status, "queued");
});

test("history is capped at 100 terminal jobs", () => {
  const jobs = Array.from({ length: 105 }, (_, i) => job(String(i), "completed"));
  assert.equal(limitHistory(jobs).length, 100);
});
```

- [ ] **Step 3: Run tests and verify they fail**

Run:

```powershell
pnpm.cmd test
```

Expected: FAIL because `jobQueue.ts` does not exist.

- [ ] **Step 4: Implement the smallest pure transition module**

Use immutable object/array updates. Throw only when code attempts an invalid transition. `removeQueuedJob` must leave non-queued jobs untouched. `limitHistory` must retain all active jobs plus the newest 100 terminal jobs by `completedAt ?? createdAt`.

Use this storage contract:

```ts
export const JOB_STORAGE_KEY = "ocra.jobs.v1";

export function loadJobs(storage: Pick<Storage, "getItem">): Job[] {
  try {
    const value = storage.getItem(JOB_STORAGE_KEY);
    return restoreJobs(value ? JSON.parse(value) as Job[] : []);
  } catch {
    return [];
  }
}

export function saveJobs(storage: Pick<Storage, "setItem">, jobs: Job[]): void {
  storage.setItem(JOB_STORAGE_KEY, JSON.stringify(limitHistory(jobs)));
}
```

- [ ] **Step 5: Add malformed-storage and completion tests**

Assert malformed JSON returns an empty list. Assert `completeJob` sets `progress: 100`, clears `error`, writes paths/runtime, and sets `completedAt`.

- [ ] **Step 6: Run tests**

Run:

```powershell
pnpm.cmd test
```

Expected: PASS.

- [ ] **Step 7: Commit queue state**

```powershell
git add package.json src/jobQueue.ts src/jobQueue.test.ts
git commit -m "feat: add persistent sequential job state"
```

---

### Task 2: Build the Studio Workbench Shell

**Files:**
- Create: `src/components/Icon.tsx`
- Modify: `src/App.tsx`
- Modify: `src/styles/tokens.css`
- Modify: `src/styles/app.css`

**Interfaces:**
- Consumes: job types from Task 1.
- Produces: views `"convert" | "history" | "settings"` and the approved four-region shell.

- [ ] **Step 1: Replace color and spacing tokens**

Use exact light defaults:

```css
:root {
  color-scheme: light;
  --bg: #f6f7f9;
  --surface: #ffffff;
  --surface-muted: #f0f2f5;
  --text: #18202b;
  --text-muted: #687385;
  --accent: #4263eb;
  --accent-hover: #3451c7;
  --success: #16835f;
  --warning: #b26a00;
  --danger: #c43d4b;
  --border: #dfe3e8;
  --focus: #6d83ff;
  --radius-sm: 8px;
  --radius-md: 12px;
  --radius-lg: 16px;
  --font-body: ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
}
```

Under `@media (prefers-color-scheme: dark)`, set `color-scheme: dark` and replace only background, surface, text, border, and focus tokens.

- [ ] **Step 2: Implement one inline SVG icon component**

`Icon.tsx` accepts:

```ts
type IconName = "convert" | "history" | "settings" | "add" | "play" | "file" | "folder" | "retry" | "trash";
type IconProps = { name: IconName; size?: number };
```

Return one `<svg aria-hidden="true" focusable="false">` with a `switch` over the approved paths. Do not add an icon package.

- [ ] **Step 3: Replace `App.tsx` presentation with the shell**

Create:

```tsx
<div className="app-shell">
  <aside className="nav-rail">...</aside>
  <main className="main-workspace">...</main>
  {view === "convert" ? <aside className="inspector">...</aside> : null}
  <footer className="status-bar">...</footer>
</div>
```

Use buttons with `aria-current="page"` in the rail. Keep the current job data static for this task; Task 4 wires execution.

- [ ] **Step 4: Add desktop layout CSS**

Use:

```css
.app-shell {
  min-height: 100vh;
  display: grid;
  grid-template-columns: 68px minmax(560px, 1fr) 320px;
  grid-template-rows: minmax(0, 1fr) 34px;
  grid-template-areas:
    "nav main inspector"
    "status status status";
}
```

At widths below 980px, make the inspector a fixed drawer opened by a `설정` button. Do not hide core actions.

- [ ] **Step 5: Build and inspect**

Run:

```powershell
pnpm.cmd build
```

Expected: exit 0.

Start:

```powershell
pnpm.cmd dev
```

Inspect at 1200×820 and 980×720. Confirm no horizontal page scroll, rail labels have tooltips, and the status bar stays visible.

- [ ] **Step 6: Commit shell styling**

```powershell
git add src/App.tsx src/components/Icon.tsx src/styles/tokens.css src/styles/app.css
git commit -m "feat: build OCRA Studio workbench shell"
```

---

### Task 3: Add Files, Output Settings, and Runtime Status

**Files:**
- Modify: `src/App.tsx`
- Modify: `src/styles/app.css`

**Interfaces:**
- Consumes: `detect_ocr_runtime(device, runtimeOptions)` from the runtime plan.
- Produces: `RuntimeOptions { llamaServerPath?, llamaModelPath?, llamaMmprojPath? }`.
- Produces queued `Job` values from selected PDF/Markdown paths.

- [ ] **Step 1: Add multi-file selection**

Use:

```ts
const selected = await open({
  multiple: true,
  filters: [
    { name: "Documents", extensions: ["pdf", "md"] },
  ],
});
const paths = typeof selected === "string" ? [selected] : selected ?? [];
```

Derive the file name from both slash styles and set `sourceType` from the extension. Ignore duplicate source paths already in an active queue and show one non-blocking notice.

- [ ] **Step 2: Add one output-folder selection**

```ts
const selected = await open({ directory: true, multiple: false });
if (typeof selected === "string") setOutputDir(selected);
```

Disable `변환 시작` until every queued job has an output directory.

- [ ] **Step 3: Store non-secret runtime options**

Persist device mode, output mode, output folder, and llama paths under `ocra.settings.v1`. Do not store Markdown content or secret values.

- [ ] **Step 4: Probe runtime whenever device or llama paths change**

Invoke:

```ts
invoke<RuntimeInfo>("detect_ocr_runtime", {
  device,
  runtimeOptions,
});
```

Render `PaddleOCR-VL-1.6 · CUDA`, `PaddleOCR-VL-1.6 · MLX`, `PaddleOCR-VL-1.6 · Vulkan · 실험적`, or `PaddleOCR-VL-1.6 · CPU`. Show the returned warning directly below the control.

- [ ] **Step 5: Build and verify error states**

Run:

```powershell
pnpm.cmd build
```

Expected: exit 0.

Manually verify missing llama paths show `설치 필요` or `모델 필요`, not an empty device label.

- [ ] **Step 6: Commit file and runtime controls**

```powershell
git add src/App.tsx src/styles/app.css
git commit -m "feat: add workbench file and runtime controls"
```

---

### Task 4: Execute the Queue Sequentially

**Files:**
- Modify: `src/App.tsx`
- Modify: `src/jobQueue.ts`
- Modify: `src/jobQueue.test.ts`

**Interfaces:**
- Consumes: Tauri conversion and EPUB commands.
- Produces: `processJob(job) -> Promise<JobCompletion>`.
- Consumes progress events containing `jobId`.

- [ ] **Step 1: Add failing transition coverage for retry and removal**

Test that:

- retry turns a failed job into a new queued job with a new ID and cleared result fields;
- removing a queued job works;
- removing running/completed jobs returns the original array.

- [ ] **Step 2: Implement retry/removal helpers and run tests**

Run:

```powershell
pnpm.cmd test
```

Expected: PASS.

- [ ] **Step 3: Subscribe once to progress events**

In one `useEffect`, listen to `ocr:progress`. Ignore events whose `jobId` does not match the current running job. Update only `progress`, `message`, elapsed time, and ETA for that row.

- [ ] **Step 4: Implement the explicit queue worker**

Use state `queueStarted` and `runningJobId`. An effect starts work only when:

```ts
queueStarted && !runningJobId && nextQueuedJob(jobs)
```

Await one job. On success or failure, clear `runningJobId`; the next render may start the next queued item. Stop when no queued jobs remain. Never call `Promise.all`.

- [ ] **Step 5: Implement PDF and Markdown processing**

For PDF:

```ts
invoke<ConvertResult>("convert_pdf_to_markdown", {
  request: {
    jobId: job.id,
    pdfPath: job.sourcePath,
    outputDir: job.outputDir,
    outputStem: job.sourceName.replace(/\.pdf$/i, ""),
    device: job.device,
    runtimeOptions,
  },
});
```

For Markdown:

- use its source path as `markdownPath`;
- load content only when EPUB output is selected;
- skip OCR entirely.

For PDF jobs with `outputMode === "markdown-epub"`, include `epub: { outputPath, title, splitByHr }` in the conversion request, with `outputPath` inside the job's `outputDir`. This keeps Markdown, images, and EPUB in the runtime's single atomic promotion. For Markdown source jobs, invoke EPUB export after loading the source Markdown. Mark the job completed only after all requested output formats succeed.

- [ ] **Step 6: Persist after every terminal transition**

Call `saveJobs(window.localStorage, jobs)` from an effect. On initial load call `loadJobs`, which applies the interrupted-job rule. Do not set `queueStarted` during restoration.

- [ ] **Step 7: Run tests and build**

```powershell
pnpm.cmd test
pnpm.cmd build
```

Expected: both commands exit 0.

- [ ] **Step 8: Manual sequential check**

Add two small PDFs. Confirm the second remains `대기` until the first is `완료` or `실패`, and confirm each progress event updates only its own row.

- [ ] **Step 9: Commit queue execution**

```powershell
git add src/App.tsx src/jobQueue.ts src/jobQueue.test.ts
git commit -m "feat: run document conversions sequentially"
```

---

### Task 5: Add History, Path Opening, and Settings

**Files:**
- Modify: `src/App.tsx`
- Modify: `src/styles/app.css`
- Modify: `src-tauri/Cargo.toml`
- Modify: `src-tauri/src/main.rs`
- Delete: `src/components/Metric.tsx`

**Interfaces:**
- Consumes terminal jobs from Task 4.
- Produces history actions: open source, open result, retry, delete record.

- [ ] **Step 1: Add the official opener plugin**

Add the matching Tauri 2 opener Cargo dependency and initialize:

```rust
.plugin(tauri_plugin_opener::init())
```

Add `open_local_document(path)` as a Rust command. Canonicalize the path, require an existing regular file, allow only `.pdf`, `.md`, and `.epub`, then call `app.opener().open_path(...)`. Register the command with the existing handlers. The frontend invokes this validated command, so do not expose the plugin’s unrestricted guest `openPath` permission.

- [ ] **Step 2: Render recent history**

Display terminal jobs latest-first with:

- source name;
- completed timestamp;
- runtime/device;
- Markdown and EPUB output badges;
- failure message when present.

Do not add search, filtering, charts, or pagination.

- [ ] **Step 3: Implement exact row actions**

- `원본 열기`: open source path.
- `결과 열기`: open the Markdown path, otherwise EPUB path.
- `재시도`: append a new queued job using the saved settings and a new `crypto.randomUUID()`.
- `기록 삭제`: remove only that terminal record.

Require no confirmation for retry or record deletion. Record deletion removes local metadata only; it never deletes source/output files.

- [ ] **Step 4: Render the settings view**

Include:

- device mode;
- output mode;
- output folder;
- Windows llama-server executable;
- GGUF model;
- mmproj file;
- XHTML split option.

Do not render an OCR engine selector.

- [ ] **Step 5: Remove dead components**

Run:

```powershell
rg -n "Metric|Panel|StatusBanner" src
```

Remove the obsolete `Metric` import from `App.tsx`, delete `Metric.tsx`, and keep `Panel` and `StatusBanner`.

- [ ] **Step 6: Run verification**

```powershell
pnpm.cmd test
pnpm.cmd build
cargo test --manifest-path src-tauri/Cargo.toml
```

Expected: all commands exit 0.

- [ ] **Step 7: Commit history and settings**

```powershell
git add src src-tauri/Cargo.toml src-tauri/src/main.rs
git commit -m "feat: add conversion history and path actions"
```

---

### Task 6: Accessibility, Theme, and Visual Verification

**Files:**
- Modify: `src/App.tsx`
- Modify: `src/styles/tokens.css`
- Modify: `src/styles/app.css`
- Modify: `src/components/Button.tsx`
- Modify: `src/components/StatusBanner.tsx`

**Interfaces:**
- Consumes all finished Workbench views.
- Produces the final accessible light/dark desktop experience.

- [ ] **Step 1: Add semantic names and live regions**

- Every icon-only button gets `aria-label`.
- The selected rail button gets `aria-current="page"`.
- Queue status uses `aria-live="polite"` at the queue summary level, not once per row.
- Progress elements use `role="progressbar"` with min, max, and current values.
- Dialog close returns focus to the control that opened it.

- [ ] **Step 2: Add keyboard and focus CSS**

Use:

```css
:where(button, input, select, [tabindex]):focus-visible {
  outline: 3px solid color-mix(in srgb, var(--focus) 65%, transparent);
  outline-offset: 2px;
}
```

Keep interactive controls at least 40px high. Never remove outlines without a replacement.

- [ ] **Step 3: Verify light and dark themes**

Run the app once with light OS mode and once with dark OS mode. Confirm:

- text and status badges remain readable;
- selected and hover states are distinct;
- no hard-coded light background appears in dark mode;
- the app starts in light mode when the OS has no preference.

- [ ] **Step 4: Verify difficult content**

Check:

- a 100-character filename truncates visually but retains the full path in a title/accessible label;
- a multiline GPU error wraps without widening the inspector;
- 100 history rows scroll inside the main content, not the whole app shell;
- 980×720 and 1200×820 layouts remain usable.

- [ ] **Step 5: Run complete frontend and Rust checks**

```powershell
pnpm.cmd test
pnpm.cmd build
cargo test --manifest-path src-tauri/Cargo.toml
```

Expected: all commands exit 0.

- [ ] **Step 6: Commit final polish**

```powershell
git add src
git commit -m "fix: complete workbench accessibility and themes"
```
