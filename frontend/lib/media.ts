/** Browser-side checks on the chosen video file. Only call these from event handlers or effects. */

export const ACCEPTED_EXTENSIONS: readonly string[] = [".mp4", ".mov"];

/** Value for `<input type="file" accept>`. */
export const ACCEPT_ATTRIBUTE = ".mp4,.mov,video/mp4,video/quicktime";

/** The backend accepts by extension (.mp4 / .mov), so the check here does the same. */
export function hasAllowedExtension(fileName: string): boolean {
  const lower = fileName.trim().toLowerCase();
  return ACCEPTED_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

/**
 * Reads the duration of a video file with a detached `<video>` element.
 * Resolves `null` when the browser can't decode the file (for example an HEVC .mov in a browser
 * without HEVC support) or takes too long; the server then makes the call.
 */
export function probeVideoDuration(file: File, timeoutMs = 8000): Promise<number | null> {
  return new Promise<number | null>((resolve) => {
    if (typeof document === "undefined" || typeof URL.createObjectURL !== "function") {
      resolve(null);
      return;
    }

    const video = document.createElement("video");
    const objectUrl = URL.createObjectURL(file);
    let settled = false;
    let timer = 0;

    const finish = (value: number | null) => {
      if (settled) return;
      settled = true;
      window.clearTimeout(timer);
      video.onloadedmetadata = null;
      video.onerror = null;
      video.removeAttribute("src");
      video.load();
      URL.revokeObjectURL(objectUrl);
      resolve(value);
    };

    timer = window.setTimeout(() => finish(null), timeoutMs);

    video.preload = "metadata";
    video.muted = true;
    video.onloadedmetadata = () => {
      const duration = video.duration;
      finish(Number.isFinite(duration) && duration > 0 ? duration : null);
    };
    video.onerror = () => finish(null);
    video.src = objectUrl;
  });
}
