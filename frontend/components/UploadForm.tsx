"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Dropzone from "./Dropzone";
import ErrorMessage from "./ErrorMessage";
import LanguagePicker from "./LanguagePicker";
import ProgressBar from "./ProgressBar";
import styles from "./UploadForm.module.css";
import {
  ApiError,
  DEFAULT_LIMITS,
  NetworkError,
  UNSUPPORTED_FILE_MESSAGE,
  fileTooLargeMessage,
  getHealth,
  getLanguages,
  isAbortError,
  networkErrorMessage,
  uploadJob,
  videoTooLongMessage,
  type HealthLimits,
  type Language,
  type LanguageCode,
  type UploadHandle,
} from "../lib/api";
import { LANGUAGES } from "../lib/languages";
import { formatBytes, formatClock, formatLimitDuration, formatMegabytes, joinList } from "../lib/format";
import { hasAllowedExtension, probeVideoDuration } from "../lib/media";

const BYTES_PER_MB = 1024 * 1024;
/** Browsers and ffprobe can disagree by a few frames; the server has the final say. */
const DURATION_TOLERANCE_SEC = 0.5;

type Phase = "idle" | "uploading" | "verifying" | "redirecting";

interface ServerState {
  reachable: boolean;
  mock: boolean;
}

function sanitizeLimits(value: Partial<HealthLimits> | null | undefined): HealthLimits {
  const mb = value?.max_upload_mb;
  const seconds = value?.max_duration_sec;
  return {
    max_upload_mb: typeof mb === "number" && Number.isFinite(mb) && mb > 0 ? mb : DEFAULT_LIMITS.max_upload_mb,
    max_duration_sec:
      typeof seconds === "number" && Number.isFinite(seconds) && seconds > 0 ? seconds : DEFAULT_LIMITS.max_duration_sec,
  };
}

function describeUploadError(err: unknown): string {
  if (err instanceof ApiError || err instanceof NetworkError) return err.message;
  if (err instanceof Error && err.message) return `Upload failed: ${err.message}`;
  return "Upload failed. Please try again.";
}

export default function UploadForm() {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const uploadRef = useRef<UploadHandle | null>(null);
  const probeToken = useRef(0);
  const fileHeadingId = useId();
  const languageHeadingId = useId();
  const confirmHeadingId = useId();
  const helperId = useId();

  const [languages, setLanguages] = useState<readonly Language[]>(LANGUAGES);
  const [limits, setLimits] = useState<HealthLimits>(DEFAULT_LIMITS);
  const [server, setServer] = useState<ServerState | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [duration, setDuration] = useState<number | null>(null);
  const [checking, setChecking] = useState(false);
  const [language, setLanguage] = useState<LanguageCode | null>(null);
  const [consent, setConsent] = useState(false);
  const [subtitles, setSubtitles] = useState(false);
  const [burnSubtitles, setBurnSubtitles] = useState(false);

  const [phase, setPhase] = useState<Phase>("idle");
  const [uploadPercent, setUploadPercent] = useState(0);
  const [error, setError] = useState<string | null>(null);

  // Limits and languages come from the server; the built-in defaults are used until then.
  useEffect(() => {
    const controller = new AbortController();
    getHealth(controller.signal)
      .then((health) => {
        setLimits(sanitizeLimits(health.limits));
        setServer({ reachable: true, mock: health.mock === true });
      })
      .catch((err: unknown) => {
        if (isAbortError(err)) return;
        setServer({ reachable: !(err instanceof NetworkError), mock: false });
      });
    getLanguages(controller.signal)
      .then((list) => {
        if (list.length > 0) setLanguages(list);
      })
      .catch(() => {
        // Keep the built-in list.
      });
    return () => {
      controller.abort();
    };
  }, []);

  // Leaving the page cancels an upload in flight.
  useEffect(() => {
    return () => {
      uploadRef.current?.abort();
    };
  }, []);

  const busy = phase !== "idle";

  const resetInput = () => {
    if (inputRef.current) inputRef.current.value = "";
  };

  const rejectFile = (message: string) => {
    probeToken.current += 1;
    setFile(null);
    setDuration(null);
    setChecking(false);
    resetInput();
    setError(message);
  };

  const clearFile = () => {
    probeToken.current += 1;
    setFile(null);
    setDuration(null);
    setChecking(false);
    resetInput();
    setError(null);
  };

  const handleFile = async (picked: File) => {
    if (busy) return;
    setError(null);

    if (!hasAllowedExtension(picked.name)) {
      rejectFile(UNSUPPORTED_FILE_MESSAGE);
      return;
    }
    if (picked.size > limits.max_upload_mb * BYTES_PER_MB) {
      rejectFile(fileTooLargeMessage(limits));
      return;
    }

    probeToken.current += 1;
    const token = probeToken.current;
    setFile(picked);
    setDuration(null);
    setChecking(true);

    const seconds = await probeVideoDuration(picked);
    if (token !== probeToken.current) return; // another file was chosen meanwhile
    setChecking(false);

    if (seconds !== null && seconds > limits.max_duration_sec + DURATION_TOLERANCE_SEC) {
      rejectFile(videoTooLongMessage(limits));
      return;
    }
    setDuration(seconds);
  };

  const canSubmit = file !== null && language !== null && consent && !checking && !busy;

  const startUpload = () => {
    if (!canSubmit || file === null || language === null) return;
    if (file.size > limits.max_upload_mb * BYTES_PER_MB) {
      rejectFile(fileTooLargeMessage(limits));
      return;
    }

    setError(null);
    setUploadPercent(0);
    setPhase("uploading");

    const handle = uploadJob({
      file,
      targetLanguage: language,
      consent: true,
      subtitles,
      burnSubtitles: subtitles && burnSubtitles,
      limits,
      onProgress: (fraction) => {
        setUploadPercent(Math.round(fraction * 100));
      },
      onUploaded: () => {
        setPhase((current) => (current === "uploading" ? "verifying" : current));
      },
    });
    uploadRef.current = handle;

    handle.promise.then(
      (job) => {
        uploadRef.current = null;
        setPhase("redirecting");
        router.push(`/jobs/${encodeURIComponent(job.id)}`);
      },
      (err: unknown) => {
        uploadRef.current = null;
        setPhase("idle");
        if (isAbortError(err)) return;
        setError(describeUploadError(err));
      },
    );
  };

  const cancelUpload = () => {
    uploadRef.current?.abort();
  };

  const missing: string[] = [];
  if (file === null) missing.push("choose a video");
  if (language === null) missing.push("pick a language");
  if (!consent) missing.push("confirm you have permission");

  let helperText: string;
  if (checking) helperText = "Checking the video…";
  else if (missing.length > 0) helperText = `To continue, ${joinList(missing)}.`;
  else if (busy) helperText = "Keep this tab open until the upload finishes.";
  else helperText = "Ready. Processing continues on the server after the upload.";

  let buttonLabel = "Translate";
  if (phase === "uploading") buttonLabel = `Uploading… ${uploadPercent}%`;
  else if (phase === "verifying") buttonLabel = "Checking video…";
  else if (phase === "redirecting") buttonLabel = "Opening job…";

  let uploadText = "";
  if (phase === "uploading") uploadText = `Uploading… ${uploadPercent}%`;
  else if (phase === "verifying") uploadText = "Uploaded 100%. The server is checking the video…";
  else if (phase === "redirecting") uploadText = "Uploaded 100%. Opening the job page…";

  const dropHint = `MP4 or MOV · up to ${formatLimitDuration(limits.max_duration_sec)} · max ${formatMegabytes(
    limits.max_upload_mb,
  )} MB`;

  return (
    <form
      className={styles.form}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        startUpload();
      }}
    >
      {server !== null && !server.reachable && error === null ? (
        <p className={styles.notice} role="status">
          {networkErrorMessage()}
        </p>
      ) : null}
      {server?.mock ? (
        <p className={styles.mockNote}>
          <span className={styles.mockBadge}>Mock mode</span>
          The server is using local stand-ins instead of the paid speech, voice and lip-sync services.
        </p>
      ) : null}

      <section className={styles.card} aria-labelledby={fileHeadingId}>
        <h2 id={fileHeadingId} className={styles.cardTitle}>
          <span className={styles.stepNumber} aria-hidden="true">
            1
          </span>
          Choose a video
        </h2>
        <Dropzone
          inputRef={inputRef}
          disabled={busy}
          hasFile={file !== null}
          hint={dropHint}
          onFile={(picked) => {
            void handleFile(picked);
          }}
        />
        {file !== null ? (
          <div className={styles.fileRow}>
            <svg className={styles.fileIcon} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <rect x="3" y="5" width="14" height="14" rx="2" />
              <path d="M17 10l4-2.5v9L17 14" />
            </svg>
            <div className={styles.fileText}>
              <span className={styles.fileName} data-testid="selected-file">
                {file.name}
              </span>
              <span className={styles.fileMeta}>
                {checking
                  ? "Checking the video…"
                  : `${duration !== null ? formatClock(duration) : "Length unknown until upload"} · ${formatBytes(file.size)}`}
              </span>
            </div>
            <button type="button" className="btn btn--ghost btn--sm" onClick={clearFile} disabled={busy}>
              Remove
            </button>
          </div>
        ) : null}
      </section>

      <section className={styles.card} aria-labelledby={languageHeadingId}>
        <h2 id={languageHeadingId} className={styles.cardTitle}>
          <span className={styles.stepNumber} aria-hidden="true">
            2
          </span>
          Translate into
        </h2>
        <LanguagePicker
          languages={languages}
          value={language}
          onChange={setLanguage}
          labelledBy={languageHeadingId}
          disabled={busy}
        />
        <p className={styles.note}>The spoken language of your video is detected automatically.</p>
      </section>

      <section className={styles.card} aria-labelledby={confirmHeadingId}>
        <h2 id={confirmHeadingId} className={styles.cardTitle}>
          <span className={styles.stepNumber} aria-hidden="true">
            3
          </span>
          Confirm and translate
        </h2>

        <label className={styles.checkRow}>
          <input
            type="checkbox"
            className={styles.checkbox}
            data-testid="consent-checkbox"
            checked={consent}
            disabled={busy}
            onChange={(event) => setConsent(event.currentTarget.checked)}
          />
          <span>I own this video or have permission to use the voice and face of everyone in it.</span>
        </label>

        <details className={styles.options}>
          <summary className={styles.summary}>Subtitle options</summary>
          <div className={styles.optionList}>
            <label className={styles.checkRow}>
              <input
                type="checkbox"
                className={styles.checkbox}
                checked={subtitles}
                disabled={busy}
                onChange={(event) => setSubtitles(event.currentTarget.checked)}
              />
              <span>Add a subtitle track to the MP4 and make .srt / .vtt files</span>
            </label>
            <label className={styles.checkRow}>
              <input
                type="checkbox"
                className={styles.checkbox}
                checked={subtitles && burnSubtitles}
                disabled={busy || !subtitles}
                onChange={(event) => setBurnSubtitles(event.currentTarget.checked)}
              />
              <span>Also draw the subtitles into the picture</span>
            </label>
          </div>
        </details>

        {error !== null ? <ErrorMessage message={error} /> : null}

        {busy ? (
          <div className={styles.upload} data-testid="upload-progress" role="status" aria-live="polite">
            <div className={styles.uploadRow}>
              <span className={styles.uploadText}>{uploadText}</span>
              {phase === "uploading" ? (
                <button type="button" className="btn btn--ghost btn--sm" onClick={cancelUpload}>
                  Cancel
                </button>
              ) : null}
            </div>
            <ProgressBar
              value={phase === "uploading" ? uploadPercent : 100}
              label="Upload progress"
              size="sm"
              animated={phase !== "uploading"}
            />
          </div>
        ) : null}

        <div className={styles.actions}>
          <button
            type="submit"
            className="btn btn--primary btn--lg"
            data-testid="translate-button"
            disabled={!canSubmit}
            aria-describedby={helperId}
          >
            {buttonLabel}
          </button>
          <p id={helperId} className={styles.helper}>
            {helperText}
          </p>
        </div>
      </section>
    </form>
  );
}
