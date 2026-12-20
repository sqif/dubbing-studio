"use client";

import { useEffect, useId, useState } from "react";
import ErrorMessage from "./ErrorMessage";
import NewVideoButton from "./NewVideoButton";
import ProgressBar from "./ProgressBar";
import ResultView from "./ResultView";
import StageStepper from "./StageStepper";
import styles from "./JobView.module.css";
import {
  ApiError,
  errorTitle,
  fallbackMessage,
  getJob,
  isAbortError,
  networkErrorMessage,
  type Job,
  type JobStage,
} from "../lib/api";
import { computeStepStates, describeStatus, isPipelineStage, stageLabel } from "../lib/stages";
import { findLanguage, languageName, textDirection } from "../lib/languages";
import { clamp, formatClock } from "../lib/format";

const POLL_INTERVAL_MS = 1500;
/** Consecutive failed polls before the page says the connection is lost. */
const FAILURES_BEFORE_NOTICE = 3;

interface FatalError {
  title: string;
  message: string;
}

function overallPercent(job: Job): number {
  if (job.status === "completed") return 100;
  return Math.round(clamp(job.progress, 0, 1) * 100);
}

/** Extra help under the error for codes the user (or admin) can act on. */
function errorHint(code: string): string | null {
  switch (code) {
    case "NO_SPEECH":
      return "Try a video where someone is speaking clearly.";
    case "SAME_LANGUAGE":
      return "Go back and pick a different language.";
    case "MISSING_API_KEY":
      return "Add the key named above to backend/.env and restart the backend, or set DUBBING_MOCK=1 to try the app without keys.";
    case "PROVIDER_ERROR":
      return "This is usually temporary. Try again in a few minutes.";
    default:
      return null;
  }
}

function ConnectionNotice() {
  return (
    <p className={styles.notice} role="status">
      {networkErrorMessage()} Still retrying…
    </p>
  );
}

export default function JobView({ jobId }: { jobId: string }) {
  const [job, setJob] = useState<Job | null>(null);
  const [lastStage, setLastStage] = useState<JobStage | null>(null);
  const [failures, setFailures] = useState(0);
  const [fatal, setFatal] = useState<FatalError | null>(null);
  const headingId = useId();

  // Poll until the job is completed or failed. Transient errors are retried.
  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    let controller: AbortController | undefined;
    let consecutiveFailures = 0;

    const poll = async (): Promise<void> => {
      controller = new AbortController();
      try {
        const next = await getJob(jobId, controller.signal);
        if (cancelled) return;
        consecutiveFailures = 0;
        setFailures(0);
        setJob(next);
        if (isPipelineStage(next.stage)) setLastStage(next.stage);
        if (next.status === "completed" || next.status === "failed") return;
      } catch (err: unknown) {
        if (cancelled || isAbortError(err)) return;
        if (err instanceof ApiError && (err.code === "JOB_NOT_FOUND" || err.status === 404)) {
          setFatal({ title: errorTitle("JOB_NOT_FOUND"), message: err.message || fallbackMessage("JOB_NOT_FOUND") });
          return;
        }
        consecutiveFailures += 1;
        setFailures(consecutiveFailures);
      }
      if (!cancelled) {
        timer = window.setTimeout(() => {
          void poll();
        }, POLL_INTERVAL_MS);
      }
    };

    void poll();

    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
      controller?.abort();
    };
  }, [jobId]);

  // Show progress in the tab title, handy when the tab is in the background.
  useEffect(() => {
    if (job === null) return;
    if (job.status === "completed") document.title = `Done · ${job.filename}`;
    else if (job.status === "failed") document.title = `Failed · ${job.filename}`;
    else document.title = `${overallPercent(job)}% · ${job.filename}`;
  }, [job]);

  if (fatal !== null) {
    return (
      <div className={styles.page}>
        <ErrorMessage title={fatal.title} message={fatal.message} />
        <div className={styles.actions}>
          <NewVideoButton label="Upload a video" />
        </div>
      </div>
    );
  }

  if (job === null) {
    return (
      <div className={styles.page}>
        <div className={styles.loading}>
          <span className={styles.spinner} aria-hidden="true" />
          <p data-testid="job-status" role="status" aria-live="polite">
            Loading the job…
          </p>
        </div>
        {failures >= FAILURES_BEFORE_NOTICE ? <ConnectionNotice /> : null}
      </div>
    );
  }

  const percent = overallPercent(job);
  const states = computeStepStates(job, lastStage);
  const target = findLanguage(job.target_language);
  const finished = job.status === "completed" || job.status === "failed";
  const activeDetail = job.status === "processing" && isPipelineStage(job.stage) ? stageLabel(job.stage) : null;
  const stageProgress =
    job.status === "processing" && typeof job.stage_progress === "number" && Number.isFinite(job.stage_progress)
      ? clamp(job.stage_progress, 0, 1)
      : null;
  const failedCode = job.error?.code || "INTERNAL_ERROR";
  const failedHint = errorHint(failedCode);

  let heading = "Working on it";
  if (job.status === "queued") heading = "Waiting to start";
  else if (job.status === "completed") heading = "Finished";
  else if (job.status === "failed") heading = "Stopped";

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <p className={styles.eyebrow}>Dubbing job</p>
        <h1 className={styles.title}>{job.filename}</h1>
        <dl className={styles.facts}>
          <div className={styles.fact}>
            <dt>Translating into</dt>
            <dd>
              {target ? (
                <>
                  <span lang={target.code} dir={textDirection(target.code)} className={styles.native}>
                    {target.native}
                  </span>
                  {target.native !== target.name ? ` (${target.name})` : null}
                </>
              ) : (
                job.target_language
              )}
            </dd>
          </div>
          <div className={styles.fact}>
            <dt>Spoken language</dt>
            <dd>{job.source_language ? languageName(job.source_language) : "Not detected yet"}</dd>
          </div>
          <div className={styles.fact}>
            <dt>Speakers</dt>
            <dd>{typeof job.speakers === "number" ? job.speakers : "Not known yet"}</dd>
          </div>
          {job.duration_sec ? (
            <div className={styles.fact}>
              <dt>Length</dt>
              <dd>{formatClock(job.duration_sec)}</dd>
            </div>
          ) : null}
          {job.width && job.height ? (
            <div className={styles.fact}>
              <dt>Resolution</dt>
              <dd>
                {job.width}×{job.height}
              </dd>
            </div>
          ) : null}
        </dl>
      </header>

      <section className={styles.card} aria-labelledby={headingId}>
        <div className={styles.cardHeader}>
          <h2 id={headingId} className={styles.cardTitle}>
            {heading}
          </h2>
          <span className={styles.percent} aria-hidden="true">
            {percent}%
          </span>
        </div>
        <ProgressBar
          value={percent}
          label="Overall progress"
          testId="overall-progress"
          tone={job.status === "failed" ? "danger" : job.status === "completed" ? "success" : "accent"}
          animated={!finished}
        />
        <p className={styles.status} data-testid="job-status" role="status" aria-live="polite">
          {describeStatus(job)}
        </p>
        <StageStepper states={states} activeDetail={activeDetail} activeProgress={stageProgress} />
        {!finished ? (
          <p className={styles.note}>
            Long videos take a while. Processing continues on the server if you close this tab; keep this page&apos;s
            address to come back to it.
          </p>
        ) : null}
        {failures >= FAILURES_BEFORE_NOTICE ? <ConnectionNotice /> : null}
      </section>

      {job.status === "failed" ? (
        <section className={styles.failure} aria-label="What went wrong">
          <ErrorMessage title={errorTitle(failedCode)} message={job.error?.message || fallbackMessage(failedCode)}>
            {failedHint}
          </ErrorMessage>
          <div className={styles.actions}>
            <NewVideoButton label="Try another video" />
          </div>
        </section>
      ) : null}

      {job.status === "completed" ? <ResultView job={job} /> : null}
    </div>
  );
}
