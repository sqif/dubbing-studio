"use client";

import { useEffect, useId, useRef, useState, type CSSProperties } from "react";
import NewVideoButton from "./NewVideoButton";
import TranscriptTable, { OFFSET_TARGET_SEC } from "./TranscriptTable";
import styles from "./ResultView.module.css";
import {
  apiUrl,
  getTranscript,
  isAbortError,
  jobPath,
  withQuery,
  type Job,
  type JobMetrics,
  type Transcript,
  type TranscriptSegment,
} from "../lib/api";
import { findLanguage, isRtlLanguage, languageName } from "../lib/languages";
import { cx, fileStem, formatPercent, formatSecondsValue } from "../lib/format";

/** In sync mode the original is re-aligned when it drifts further than this from the dubbed video. */
const DRIFT_TOLERANCE_SEC = 0.25;

interface ClickLike {
  button: number;
  metaKey: boolean;
  ctrlKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  defaultPrevented: boolean;
}

function isPlainLeftClick(event: ClickLike): boolean {
  return (
    !event.defaultPrevented &&
    event.button === 0 &&
    !event.metaKey &&
    !event.ctrlKey &&
    !event.shiftKey &&
    !event.altKey
  );
}

/**
 * Browsers ignore `<a download>` for cross-origin links (the API is on another port), so the
 * subtitle files are fetched and saved from a blob. Falls back to opening the link.
 */
async function downloadViaBlob(url: string, filename: string): Promise<void> {
  try {
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 10000);
  } catch {
    window.location.assign(url);
  }
}

function findSegmentAt(segments: readonly TranscriptSegment[], time: number): TranscriptSegment | null {
  for (const segment of segments) {
    if (time >= segment.dub_start && time < segment.dub_end) return segment;
  }
  return null;
}

function Metrics({ metrics }: { metrics: JobMetrics }) {
  const maxOffset = Math.max(metrics.max_start_offset, metrics.max_end_offset);
  const withinTarget = Number.isFinite(maxOffset) && maxOffset <= OFFSET_TARGET_SEC;
  return (
    <div className={styles.metrics}>
      <dl className={styles.metricList}>
        <div className={styles.metric}>
          <dt>Lines</dt>
          <dd>{metrics.lines}</dd>
        </div>
        <div className={styles.metric}>
          <dt>Max start offset</dt>
          <dd>{formatSecondsValue(metrics.max_start_offset)}</dd>
        </div>
        <div className={styles.metric}>
          <dt>Max end offset</dt>
          <dd>{formatSecondsValue(metrics.max_end_offset)}</dd>
        </div>
        <div className={styles.metric}>
          <dt>Mean end offset</dt>
          <dd>{formatSecondsValue(metrics.mean_end_offset)}</dd>
        </div>
        <div className={styles.metric}>
          <dt>Lip-sync coverage</dt>
          <dd>{formatPercent(metrics.lipsync_coverage)}</dd>
        </div>
      </dl>
      <p className={cx(styles.verdict, withinTarget ? styles.good : styles.bad)}>
        {withinTarget
          ? `Every line starts and ends within ${OFFSET_TARGET_SEC} s of the original.`
          : `Some lines are more than ${OFFSET_TARGET_SEC} s off; they are highlighted in the transcript.`}
      </p>
    </div>
  );
}

export default function ResultView({ job }: { job: Job }) {
  const originalRef = useRef<HTMLVideoElement>(null);
  const dubbedRef = useRef<HTMLVideoElement>(null);
  const headingId = useId();

  const [transcript, setTranscript] = useState<Transcript | null>(null);
  const [transcriptError, setTranscriptError] = useState<string | null>(null);
  const [syncOn, setSyncOn] = useState(true);
  const [showSubtitles, setShowSubtitles] = useState(false);
  const [activeSegment, setActiveSegment] = useState<TranscriptSegment | null>(null);

  const targetLanguage = job.target_language;
  const rtl = job.rtl || isRtlLanguage(targetLanguage);
  const dir = rtl ? "rtl" : "ltr";
  const targetName = findLanguage(targetLanguage)?.name ?? languageName(targetLanguage);
  const stem = fileStem(job.filename || "video");

  const originalSrc = apiUrl(job.original_url || jobPath(job.id, "/original"));
  const resultSrc = apiUrl(job.result_url || jobPath(job.id, "/result"));
  const downloadHref = withQuery(resultSrc, "download=1");
  const srtHref = job.subtitles_srt_url ? apiUrl(job.subtitles_srt_url) : null;
  const vttHref = job.subtitles_vtt_url ? apiUrl(job.subtitles_vtt_url) : null;
  const srtName = `${stem}_${targetLanguage}.srt`;
  const vttName = `${stem}_${targetLanguage}.vtt`;
  const transcriptPath = job.transcript_url || jobPath(job.id, "/transcript");
  const warnings = Array.isArray(job.warnings) ? job.warnings : [];

  const frameStyle: CSSProperties | undefined =
    job.width && job.height ? { aspectRatio: `${job.width} / ${job.height}` } : undefined;

  // Transcript (for the subtitle overlay and the table).
  useEffect(() => {
    const controller = new AbortController();
    setTranscriptError(null);
    getTranscript(transcriptPath, controller.signal)
      .then((loaded) => {
        setTranscript(loaded);
      })
      .catch((err: unknown) => {
        if (isAbortError(err)) return;
        setTranscriptError(err instanceof Error ? err.message : "Unknown error.");
      });
    return () => {
      controller.abort();
    };
  }, [transcriptPath]);

  // "Play both in sync": the dubbed player drives, the original follows with its sound off.
  useEffect(() => {
    const dubbed = dubbedRef.current;
    const original = originalRef.current;
    if (dubbed === null || original === null) return;

    if (!syncOn) {
      original.muted = false;
      return;
    }

    original.muted = true;

    const align = (force: boolean) => {
      if (force || Math.abs(original.currentTime - dubbed.currentTime) > DRIFT_TOLERANCE_SEC) {
        try {
          original.currentTime = dubbed.currentTime;
        } catch {
          // Not seekable yet; the next event will try again.
        }
      }
    };
    const onPlay = () => {
      align(true);
      original.playbackRate = dubbed.playbackRate;
      void original.play().catch(() => undefined);
    };
    const onPause = () => {
      original.pause();
      align(true);
    };
    const onSeek = () => {
      align(true);
    };
    const onTimeUpdate = () => {
      if (!dubbed.paused) align(false);
    };
    const onRateChange = () => {
      original.playbackRate = dubbed.playbackRate;
    };
    const onEnded = () => {
      original.pause();
    };

    dubbed.addEventListener("play", onPlay);
    dubbed.addEventListener("pause", onPause);
    dubbed.addEventListener("seeking", onSeek);
    dubbed.addEventListener("seeked", onSeek);
    dubbed.addEventListener("timeupdate", onTimeUpdate);
    dubbed.addEventListener("ratechange", onRateChange);
    dubbed.addEventListener("ended", onEnded);

    // Line the two up right away.
    if (dubbed.paused) {
      original.pause();
      align(true);
    } else {
      onPlay();
    }

    return () => {
      dubbed.removeEventListener("play", onPlay);
      dubbed.removeEventListener("pause", onPause);
      dubbed.removeEventListener("seeking", onSeek);
      dubbed.removeEventListener("seeked", onSeek);
      dubbed.removeEventListener("timeupdate", onTimeUpdate);
      dubbed.removeEventListener("ratechange", onRateChange);
      dubbed.removeEventListener("ended", onEnded);
    };
  }, [syncOn]);

  // Subtitle overlay: the line whose dubbed time span contains the player's current time.
  useEffect(() => {
    const dubbed = dubbedRef.current;
    if (dubbed === null) return;
    const segments = transcript?.segments ?? [];
    const update = () => {
      setActiveSegment(findSegmentAt(segments, dubbed.currentTime));
    };
    update();
    dubbed.addEventListener("timeupdate", update);
    dubbed.addEventListener("seeked", update);
    dubbed.addEventListener("loadedmetadata", update);
    dubbed.addEventListener("emptied", update);
    return () => {
      dubbed.removeEventListener("timeupdate", update);
      dubbed.removeEventListener("seeked", update);
      dubbed.removeEventListener("loadedmetadata", update);
      dubbed.removeEventListener("emptied", update);
    };
  }, [transcript]);

  const seekTo = (segment: TranscriptSegment) => {
    const dubbed = dubbedRef.current;
    const original = originalRef.current;
    if (dubbed !== null) {
      dubbed.currentTime = segment.dub_start;
      dubbed.scrollIntoView({ block: "nearest" });
    }
    if (original !== null && !syncOn) original.currentTime = segment.start;
  };

  return (
    <section className={styles.result} data-testid="result-section" aria-labelledby={headingId}>
      <div className={styles.head}>
        <div className={styles.headText}>
          <h2 id={headingId} className={styles.title}>
            Your dubbed video
          </h2>
          <p className={styles.lead}>Compare it with the original, then download the MP4.</p>
        </div>
        <div className={styles.toggles}>
          <label className={styles.switch}>
            <input
              type="checkbox"
              role="switch"
              className={styles.switchInput}
              checked={syncOn}
              onChange={(event) => setSyncOn(event.currentTarget.checked)}
            />
            <span>Play both in sync</span>
          </label>
          <label className={styles.switch}>
            <input
              type="checkbox"
              role="switch"
              className={styles.switchInput}
              checked={showSubtitles}
              onChange={(event) => setShowSubtitles(event.currentTarget.checked)}
            />
            <span>Show subtitles</span>
          </label>
        </div>
      </div>

      <div className={styles.players}>
        <figure className={styles.player}>
          <figcaption className={styles.caption}>
            <span className={styles.badge}>Original</span>
            {job.source_language ? <span>{languageName(job.source_language)}</span> : null}
            {syncOn ? <span className={styles.muted}>muted, follows the dubbed player</span> : null}
          </figcaption>
          <div className={styles.frame} style={frameStyle}>
            <video
              ref={originalRef}
              className={styles.video}
              data-testid="original-video"
              src={originalSrc}
              controls
              playsInline
              preload="metadata"
              aria-label="Original video"
            />
          </div>
        </figure>

        <figure className={styles.player}>
          <figcaption className={styles.caption}>
            <span className={cx(styles.badge, styles.badgeAccent)}>Dubbed</span>
            <span>{targetName}</span>
          </figcaption>
          <div className={styles.frame} style={frameStyle}>
            <video
              ref={dubbedRef}
              className={styles.video}
              data-testid="dubbed-video"
              src={resultSrc}
              controls
              playsInline
              preload="metadata"
              aria-label={`Dubbed video in ${targetName}`}
            />
            <div
              className={styles.overlay}
              data-testid="subtitle-overlay"
              dir={dir}
              lang={targetLanguage}
              hidden={!showSubtitles}
              aria-hidden="true"
            >
              {activeSegment !== null ? <span className={styles.cue}>{activeSegment.translated_text}</span> : null}
            </div>
          </div>
        </figure>
      </div>

      <div className={styles.downloads}>
        <a
          className="btn btn--primary btn--lg"
          data-testid="download-button"
          href={downloadHref}
          download={`${stem}_${targetLanguage}.mp4`}
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M12 4v12" />
            <path d="M7 11l5 5 5-5" />
            <path d="M4 20h16" />
          </svg>
          Download MP4
        </a>
        {srtHref !== null ? (
          <a
            className="btn btn--secondary"
            data-testid="download-srt"
            href={srtHref}
            download={srtName}
            onClick={(event) => {
              if (!isPlainLeftClick(event)) return;
              event.preventDefault();
              void downloadViaBlob(srtHref, srtName);
            }}
          >
            Subtitles (.srt)
          </a>
        ) : null}
        {vttHref !== null ? (
          <a
            className="btn btn--secondary"
            data-testid="download-vtt"
            href={vttHref}
            download={vttName}
            onClick={(event) => {
              if (!isPlainLeftClick(event)) return;
              event.preventDefault();
              void downloadViaBlob(vttHref, vttName);
            }}
          >
            Subtitles (.vtt)
          </a>
        ) : null}
        <span className={styles.spacer} />
        <NewVideoButton variant="secondary" />
      </div>

      {job.metrics !== null && job.metrics !== undefined ? <Metrics metrics={job.metrics} /> : null}

      {warnings.length > 0 ? (
        <div className={styles.warnings}>
          <h3 className={styles.subTitle}>Notes from processing</h3>
          <ul className={styles.warningList} data-testid="warnings">
            {warnings.map((warning, index) => (
              <li key={`${index}-${warning}`}>{warning}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className={styles.transcript}>
        <h3 className={styles.subTitle}>Transcript</h3>
        {transcript !== null ? (
          <TranscriptTable
            segments={transcript.segments}
            sourceLanguage={transcript.source_language ?? job.source_language}
            targetLanguage={targetLanguage}
            targetRtl={transcript.rtl || rtl}
            activeIndex={activeSegment !== null ? activeSegment.index : null}
            onSeek={seekTo}
          />
        ) : transcriptError !== null ? (
          <p className={styles.mutedNote}>Couldn&apos;t load the transcript: {transcriptError}</p>
        ) : (
          <p className={styles.mutedNote} role="status">
            Loading the transcript…
          </p>
        )}
      </div>
    </section>
  );
}
