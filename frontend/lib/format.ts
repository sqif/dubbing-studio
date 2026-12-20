/** Small formatting helpers shared by the pages. Pure functions, safe on the server and the client. */

export function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, value));
}

/** Joins class names, skipping falsy entries. */
export function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** 75.4 -> "1:15", 3725 -> "1:02:05". */
export function formatClock(seconds: number | null | undefined): string {
  if (!isFiniteNumber(seconds) || seconds < 0) return "–";
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = String(total % 60).padStart(2, "0");
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, "0")}:${secs}` : `${minutes}:${secs}`;
}

/** 5.27 -> "0:05.3" (tenths of a second, for transcript lines). */
export function formatTimestamp(seconds: number | null | undefined): string {
  if (!isFiniteNumber(seconds) || seconds < 0) return "–";
  const tenths = Math.round(seconds * 10);
  const minutes = Math.floor(tenths / 600);
  const secs = (tenths % 600) / 10;
  return `${minutes}:${secs.toFixed(1).padStart(4, "0")}`;
}

export function formatBytes(bytes: number): string {
  if (!isFiniteNumber(bytes) || bytes < 0) return "–";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const shown = unit === 0 ? String(value) : value.toFixed(value >= 10 ? 0 : 1);
  return `${shown} ${units[unit]}`;
}

/** 0.214 -> "0.21 s". */
export function formatSecondsValue(value: number | null | undefined, digits = 2): string {
  return isFiniteNumber(value) ? `${value.toFixed(digits)} s` : "–";
}

/** 0.72 -> "72%". */
export function formatPercent(fraction: number | null | undefined): string {
  return isFiniteNumber(fraction) ? `${Math.round(fraction * 100)}%` : "–";
}

/** 500 -> "500", 1.5 -> "1.5". */
export function formatMegabytes(mb: number): string {
  if (!isFiniteNumber(mb)) return "?";
  return Number.isInteger(mb) ? String(mb) : mb.toFixed(1);
}

/** 300 -> "5 minutes", 60 -> "1 minute", 45 -> "45 seconds", 90 -> "1.5 minutes". */
export function formatLimitDuration(seconds: number): string {
  if (!isFiniteNumber(seconds) || seconds <= 0) return "?";
  if (seconds < 60) return `${Math.round(seconds)} seconds`;
  if (seconds % 60 === 0) {
    const minutes = seconds / 60;
    return `${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
  }
  return `${(seconds / 60).toFixed(1)} minutes`;
}

/** "interview.final.mp4" -> "interview.final". */
export function fileStem(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(0, dot) : name;
}

/** ["a", "b", "c"] -> "a, b and c". */
export function joinList(items: readonly string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}
