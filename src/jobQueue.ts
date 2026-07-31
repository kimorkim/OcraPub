export type JobStatus = "queued" | "running" | "completed" | "failed";
export type SourceType = "pdf" | "md";
export type OutputMode = "markdown" | "markdown-epub";
export type DeviceMode = "auto" | "cpu" | "gpu";
export type RuntimeOptions = {
  llamaServerPath?: string;
  llamaModelPath?: string;
  llamaMmprojPath?: string;
};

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
  runtimeOptions?: RuntimeOptions;
  splitByHr?: boolean;
  status: JobStatus;
  progress: number;
  message: string;
  elapsedSeconds?: number;
  etaSeconds?: number | null;
  createdAt: string;
  completedAt?: string;
  markdownPath?: string;
  epubPath?: string;
  runtime?: RuntimeInfo;
  error?: string;
};

export type JobCompletion = {
  markdownPath: string;
  epubPath?: string | null;
  runtime?: RuntimeInfo;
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
    ...(result.runtime ? { runtime: result.runtime } : {}),
    completedAt,
  };
}

export function failJob(job: Job, error: string, completedAt = new Date().toISOString()): Job {
  if (job.status !== "running") throw new Error("Only running jobs can fail");
  return { ...job, status: "failed", message: error, error, completedAt };
}

export function removeQueuedJob(jobs: Job[], id: string): Job[] {
  return jobs.some((job) => job.id === id && job.status === "queued")
    ? jobs.filter((job) => job.id !== id)
    : jobs;
}

export function removeTerminalJob(jobs: Job[], id: string): Job[] {
  return jobs.some((job) => job.id === id && terminal(job))
    ? jobs.filter((job) => job.id !== id)
    : jobs;
}

export function retryJob(
  job: Job,
  id: string = crypto.randomUUID(),
  createdAt = new Date().toISOString(),
): Job {
  if (!terminal(job)) throw new Error("Only terminal jobs can be retried");
  if (id === job.id) throw new Error("A retry requires a new job ID");
  const retried = {
    ...job,
    id,
    status: "queued" as const,
    progress: 0,
    message: "\uB300\uAE30 \uC911",
    createdAt,
  };
  delete retried.completedAt;
  delete retried.markdownPath;
  delete retried.epubPath;
  delete retried.runtime;
  delete retried.error;
  delete retried.elapsedSeconds;
  delete retried.etaSeconds;
  return retried;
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

export function terminalJobsLatestFirst(jobs: Job[]): Job[] {
  return jobs.filter(terminal).sort((left, right) => timestamp(right) - timestamp(left));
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
