import type { Job, JobStage, PipelineStage } from "./api";

export type StepKey = "transcribing" | "translating" | "generating_voice" | "syncing_lips";
export type StepState = "pending" | "active" | "done" | "failed";

export interface StepDefinition {
  key: StepKey;
  label: string;
  testId: string;
  /** Backend stages shown as this one step (docs/API_CONTRACT.md, "The four steps the UI shows"). */
  stages: readonly PipelineStage[];
  /** Overall progress (0–1) at which this step is finished, from the contract's stage weights. */
  endsAt: number;
}

export const STEPS: readonly StepDefinition[] = [
  {
    key: "transcribing",
    label: "Transcribing",
    testId: "stage-transcribing",
    stages: ["extracting_audio", "separating_audio", "transcribing"],
    endsAt: 0.25, // 0.03 + 0.10 + 0.12
  },
  {
    key: "translating",
    label: "Translating",
    testId: "stage-translating",
    stages: ["translating"],
    endsAt: 0.33, // + 0.08
  },
  {
    key: "generating_voice",
    label: "Generating voice",
    testId: "stage-generating-voice",
    stages: ["generating_voice"],
    endsAt: 0.58, // + 0.25
  },
  {
    key: "syncing_lips",
    label: "Syncing lips",
    testId: "stage-syncing-lips",
    stages: ["syncing_lips", "merging"],
    endsAt: 1, // + 0.37 + 0.05
  },
];

const PIPELINE_STAGES: readonly string[] = STEPS.flatMap((step) => step.stages);

export function isPipelineStage(stage: string | null | undefined): stage is PipelineStage {
  return typeof stage === "string" && PIPELINE_STAGES.includes(stage);
}

const STAGE_LABELS: Record<JobStage, string> = {
  queued: "Waiting in the queue…",
  extracting_audio: "Extracting the audio…",
  separating_audio: "Separating the voice from background sound…",
  transcribing: "Transcribing speech…",
  translating: "Translating…",
  generating_voice: "Generating the new voice…",
  syncing_lips: "Syncing lips to the new audio…",
  merging: "Merging audio and video…",
  completed: "Completed",
  failed: "Failed",
};

export function stageLabel(stage: string): string {
  return (STAGE_LABELS as Record<string, string | undefined>)[stage] ?? "Working…";
}

/** Index into STEPS for a backend stage, or -1 (queued, completed, failed, unknown). */
export function stepIndexForStage(stage: string | null | undefined): number {
  if (!isPipelineStage(stage)) return -1;
  return STEPS.findIndex((step) => step.stages.includes(stage));
}

/** Step that was running when overall progress stood at `progress`. */
export function stepIndexForProgress(progress: number): number {
  const value = Number.isFinite(progress) ? progress : 0;
  const index = STEPS.findIndex((step) => value < step.endsAt - 1e-6);
  return index === -1 ? STEPS.length - 1 : index;
}

/**
 * State of each of the four steps.
 * `lastSeenStage` is the last pipeline stage seen while polling; it tells which step failed
 * when the job reports `stage: "failed"`.
 */
export function computeStepStates(
  job: Pick<Job, "status" | "stage" | "progress">,
  lastSeenStage: JobStage | null,
): StepState[] {
  if (job.status === "completed" || job.stage === "completed") {
    return STEPS.map((): StepState => "done");
  }
  if (job.status === "queued") {
    return STEPS.map((): StepState => "pending");
  }

  if (job.status === "failed") {
    let failedIndex = stepIndexForStage(job.stage);
    if (failedIndex < 0) {
      failedIndex = Math.max(stepIndexForStage(lastSeenStage), stepIndexForProgress(job.progress));
    }
    return STEPS.map((_, i): StepState => (i < failedIndex ? "done" : i === failedIndex ? "failed" : "pending"));
  }

  const activeIndex = stepIndexForStage(job.stage);
  if (activeIndex < 0) return STEPS.map((): StepState => "pending");
  return STEPS.map((_, i): StepState => (i < activeIndex ? "done" : i === activeIndex ? "active" : "pending"));
}

/** Text for the `job-status` line. */
export function describeStatus(job: Pick<Job, "status" | "stage" | "message" | "error">): string {
  const message = job.message?.trim();
  switch (job.status) {
    case "queued":
      return message ? message : "Queued: waiting for a worker to pick up the job…";
    case "processing":
      return message ? message : stageLabel(job.stage);
    case "completed":
      return "Completed: your dubbed video is ready.";
    case "failed": {
      const reason = job.error?.message?.trim() || message || "something went wrong.";
      return `Failed: ${reason}`;
    }
    default:
      return message ? message : stageLabel(job.stage);
  }
}
