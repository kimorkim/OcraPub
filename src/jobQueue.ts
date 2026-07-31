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

type JobCompletion = {
  markdownPath: string;
  epubPath?: string | null;
  runtime: RuntimeInfo;
};

const terminal = (job: Job) => job.status === "completed" || job.status === "failed";
const timestamp = (job: Job) => Date.parse(job.completedAt ?? job.createdAt);

export const JOB_STORAGE_KEY = "ocra.jobs.v1";

export function restoreJobs(jobs: Job[]): Job[] {
  return jobs.map((job) =>
    job.status === "running"
      ? { ...job, status: "failed", message: "앱 종료로 중단됨", error: "앱 종료로 중단됨" }
      : job,
  );
}

export function nextQueuedJob(jobs: Job[]): Job | undefined {
  return jobs.find((job) => job.status === "queued");
}

export function startJob(job: Job): Job {
  if (job.status !== "queued") throw new Error("Only queued jobs can start");
  const queuedJob = { ...job };
  delete queuedJob.error;
  return { ...queuedJob, status: "running", message: "처리 중" };
}

export function completeJob(job: Job, result: JobCompletion, completedAt = new Date().toISOString()): Job {
  if (job.status !== "running") throw new Error("Only running jobs can complete");
  const runningJob = { ...job };
  delete runningJob.error;
  return {
    ...runningJob,
    status: "completed",
    progress: 100,
    message: "완료",
    markdownPath: result.markdownPath,
    ...(result.epubPath ? { epubPath: result.epubPath } : {}),
    runtime: result.runtime,
    completedAt,
  };
}

export function failJob(job: Job, error: string, completedAt = new Date().toISOString()): Job {
  if (job.status !== "running") throw new Error("Only running jobs can fail");
  return { ...job, status: "failed", message: error, error, completedAt };
}

export function removeQueuedJob(jobs: Job[], id: string): Job[] {
  return jobs.filter((job) => job.id !== id || job.status !== "queued");
}

export function limitHistory(jobs: Job[]): Job[] {
  const retained = new Set(
    jobs
      .filter(terminal)
      .sort((left, right) => timestamp(right) - timestamp(left))
      .slice(0, 100),
  );
  return jobs.filter((job) => !terminal(job) || retained.has(job));
}

export function loadJobs(storage: Pick<Storage, "getItem">): Job[] {
  try {
    const value = storage.getItem(JOB_STORAGE_KEY);
    return restoreJobs(value ? (JSON.parse(value) as Job[]) : []);
  } catch {
    return [];
  }
}

export function saveJobs(storage: Pick<Storage, "setItem">, jobs: Job[]): void {
  storage.setItem(JOB_STORAGE_KEY, JSON.stringify(limitHistory(jobs)));
}
