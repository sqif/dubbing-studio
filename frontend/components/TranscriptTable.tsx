"use client";

import { useId } from "react";
import styles from "./TranscriptTable.module.css";
import type { TranscriptSegment } from "../lib/api";
import { textDirection } from "../lib/languages";
import { cx, formatSecondsValue, formatTimestamp } from "../lib/format";

/** Lines whose dubbed audio starts or ends further than this from the original are highlighted. */
export const OFFSET_TARGET_SEC = 0.3;

const SPEAKER_TONES = 4;

interface TranscriptTableProps {
  segments: readonly TranscriptSegment[];
  sourceLanguage: string | null;
  targetLanguage: string;
  targetRtl: boolean;
  /** `index` of the line being heard in the dubbed player. */
  activeIndex: number | null;
  /** Jump both players to this line. */
  onSeek?: (segment: TranscriptSegment) => void;
}

function isLate(segment: TranscriptSegment): boolean {
  return segment.start_offset > OFFSET_TARGET_SEC || segment.end_offset > OFFSET_TARGET_SEC;
}

export default function TranscriptTable({
  segments,
  sourceLanguage,
  targetLanguage,
  targetRtl,
  activeIndex,
  onSeek,
}: TranscriptTableProps) {
  const captionId = useId();
  const sourceDir = textDirection(sourceLanguage);
  const targetDir = targetRtl ? "rtl" : "ltr";
  const speakers = Array.from(new Set(segments.map((segment) => segment.speaker ?? "")));
  const lateCount = segments.filter(isLate).length;

  return (
    <div className={styles.wrap}>
      <div className={styles.scroller} role="region" aria-labelledby={captionId} tabIndex={0}>
        <table className={styles.table} data-testid="transcript-table">
          <caption id={captionId} className={styles.caption}>
            {segments.length} {segments.length === 1 ? "line" : "lines"}, original and translation.{" "}
            {lateCount > 0
              ? `${lateCount} ${lateCount === 1 ? "line is" : "lines are"} more than ${OFFSET_TARGET_SEC} s off and highlighted.`
              : `Every line is within ${OFFSET_TARGET_SEC} s of the original.`}
          </caption>
          <thead>
            <tr>
              <th scope="col" className={styles.timeCol}>
                Time
              </th>
              <th scope="col">Speaker</th>
              <th scope="col">Original</th>
              <th scope="col">Translation</th>
              <th scope="col" className={styles.offsetCol}>
                Offset start / end
              </th>
            </tr>
          </thead>
          <tbody>
            {segments.length === 0 ? (
              <tr>
                <td colSpan={5} className={styles.empty}>
                  No lines.
                </td>
              </tr>
            ) : null}
            {segments.map((segment) => {
              const late = isLate(segment);
              const active = activeIndex === segment.index;
              const tone = Math.max(0, speakers.indexOf(segment.speaker ?? "")) % SPEAKER_TONES;
              const timeRange = `${formatTimestamp(segment.start)}–${formatTimestamp(segment.end)}`;
              return (
                <tr
                  key={segment.index}
                  className={cx(late && styles.late, active && styles.active)}
                  data-late={late ? "true" : undefined}
                  aria-current={active ? "true" : undefined}
                >
                  <td className={styles.time}>
                    {onSeek ? (
                      <button type="button" className={styles.seek} onClick={() => onSeek(segment)}>
                        <span className="visually-hidden">Play from </span>
                        {timeRange}
                      </button>
                    ) : (
                      timeRange
                    )}
                    <span className={styles.dubTime}>
                      dub {formatTimestamp(segment.dub_start)}–{formatTimestamp(segment.dub_end)}
                    </span>
                  </td>
                  <td>
                    {segment.speaker ? (
                      <span className={styles.speaker} data-tone={tone}>
                        {segment.speaker}
                      </span>
                    ) : (
                      "–"
                    )}
                  </td>
                  <td className={styles.text} lang={sourceLanguage ?? undefined} dir={sourceDir}>
                    {segment.source_text}
                  </td>
                  <td className={cx(styles.text, styles.translation)} lang={targetLanguage} dir={targetDir}>
                    {segment.translated_text}
                  </td>
                  <td className={styles.offsets}>
                    <span>
                      {formatSecondsValue(segment.start_offset)} / {formatSecondsValue(segment.end_offset)}
                    </span>
                    {late ? <span className={styles.lateBadge}>Over {OFFSET_TARGET_SEC} s</span> : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
