import assert from "node:assert/strict";
import test from "node:test";
import {
  completeJob,
  limitHistory,
  loadJobs,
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
  message: "대기 중",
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

test("malformed storage returns an empty list", () => {
  assert.deepEqual(loadJobs({ getItem: () => "{" }), []);
});

test("completion records output paths, runtime, and completion time", () => {
  const completed = completeJob(
    { ...job("a", "running"), error: "old error" },
    {
      markdownPath: "C:\\out\\a.md",
      epubPath: "C:\\out\\a.epub",
      runtime: { runtime: "cpu", device: "CPU", experimental: false, warning: null },
    },
    "2026-07-31T01:00:00.000Z",
  );

  assert.deepEqual(completed, {
    ...job("a", "running"),
    status: "completed",
    progress: 100,
    message: "완료",
    markdownPath: "C:\\out\\a.md",
    epubPath: "C:\\out\\a.epub",
    runtime: { runtime: "cpu", device: "CPU", experimental: false, warning: null },
    completedAt: "2026-07-31T01:00:00.000Z",
  });
});
