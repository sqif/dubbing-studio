#!/usr/bin/env python3
"""Dub one real clip into all five languages with the real providers, and check the results.

    python tests/scripts/run_sample_all_languages.py --video my_clip.mp4 [--out DIR]
        [--api http://localhost:8000] [--languages ar,fr,ru,es,en] [--parallel 1]

Talks to a backend that is already running with real API keys (`/api/health` must report
`mock: false`; pass --allow-mock to try the script against the mock backend). Use a ~30 s clip
with a visible, talking face. By running it you confirm you have the right to use the voice and
face in the clip (the upload sends consent=true).

Per language: upload, follow the progress, download the MP4 and the SRT, then check
  * the job completed,
  * every line starts and ends within 0.3 s of the original (from the transcript),
  * resolution and frame rate equal the input (ffprobe),
  * lip-sync coverage > 0 (the clip has a face).
A job that fails with SAME_LANGUAGE is reported as skipped (the clip is already in that language).
Writes report.md and report.json into --out; exits 1 if any language that was not skipped fails a
check, 2 on a usage / connection problem.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    import httpx
except ImportError:  # pragma: no cover
    print("httpx is required: python -m pip install -r tests/requirements.txt", file=sys.stderr)
    sys.exit(2)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures"))
import media_tools  # noqa: E402

ALL_LANGUAGES = ("ar", "fr", "ru", "es", "en")
LANGUAGE_NAMES = {"ar": "Arabic", "fr": "French", "ru": "Russian", "es": "Spanish", "en": "English"}
OFFSET_LIMIT = 0.3
TERMINAL = {"completed", "failed"}
CONTENT_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime"}


# ---------------------------------------------------------------------------- output
class ProgressBoard:
    """One live status line for all languages (or plain lines when stdout is not a terminal)."""

    def __init__(self, languages: list, live: bool) -> None:
        self.lock = threading.Lock()
        self.state = {lang: "waiting" for lang in languages}
        self.live = live
        self._width = 0
        self._printed: dict = {}

    def update(self, lang: str, text: str, key: Any = None) -> None:
        with self.lock:
            self.state[lang] = text
            if self.live:
                self._render()
            elif self._printed.get(lang) != (key if key is not None else text):
                self._printed[lang] = key if key is not None else text
                print(f"[{lang}] {text}", flush=True)

    def log(self, message: str) -> None:
        with self.lock:
            if self.live:
                sys.stdout.write("\r" + " " * self._width + "\r")
            print(message, flush=True)
            if self.live:
                self._render()

    def finish(self) -> None:
        with self.lock:
            if self.live and self._width:
                sys.stdout.write("\n")
                sys.stdout.flush()
                self._width = 0

    def _render(self) -> None:
        columns = shutil.get_terminal_size((120, 20)).columns - 1
        line = " | ".join(f"{lang} {text}" for lang, text in self.state.items())
        if len(line) > columns:
            line = line[: max(0, columns - 3)] + "..."
        sys.stdout.write("\r" + line.ljust(self._width))
        sys.stdout.flush()
        self._width = len(line)


def error_of(resp: httpx.Response) -> dict:
    try:
        err = resp.json().get("error") or {}
    except ValueError:
        err = {}
    return {"code": err.get("code") or f"HTTP_{resp.status_code}",
            "message": err.get("message") or resp.text[:300]}


def download(client: httpx.Client, url: str, dest: Path) -> None:
    with client.stream("GET", url, timeout=httpx.Timeout(600.0, connect=30.0)) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as fh:
            for chunk in resp.iter_bytes(1 << 16):
                fh.write(chunk)


# ---------------------------------------------------------------------------- one language
def run_language(args: argparse.Namespace, lang: str, video: Path, out_dir: Path,
                 board: ProgressBoard, input_info: Optional[media_tools.MediaInfo]) -> dict:
    result: dict = {
        "language": lang, "status": "error", "job_id": None, "source_language": None,
        "speakers": None, "lines": None, "max_start_offset": None, "max_end_offset": None,
        "lines_over_limit": [], "lipsync_coverage": None, "upload_sec": None, "elapsed_sec": None,
        "warnings": [], "checks": [], "error": None, "note": None, "outputs": {},
    }
    started = time.monotonic()
    with httpx.Client(base_url=args.api, timeout=httpx.Timeout(120.0, connect=30.0)) as client:
        board.update(lang, "uploading", key="uploading")
        try:
            with open(video, "rb") as fh:
                resp = client.post(
                    "/api/jobs",
                    data={"target_language": lang, "consent": "true", "subtitles": "false", "burn_subtitles": "false"},
                    files={"file": (video.name, fh, CONTENT_TYPES.get(video.suffix.lower(), "video/mp4"))},
                    timeout=httpx.Timeout(1800.0, connect=30.0),
                )
        except httpx.HTTPError as exc:
            result["error"] = {"code": "CONNECTION", "message": str(exc)}
            board.update(lang, "upload failed")
            return result
        result["upload_sec"] = round(time.monotonic() - started, 1)
        if resp.status_code != 201:
            result.update(status="failed", error=error_of(resp))
            board.update(lang, f"rejected: {result['error']['code']}")
            return result
        job = resp.json()
        job_id = result["job_id"] = job["id"]

        deadline = started + args.timeout
        while True:
            try:
                r = client.get(f"/api/jobs/{job_id}")
                r.raise_for_status()
                job = r.json()
            except httpx.HTTPError as exc:  # keep polling through short outages
                board.update(lang, f"poll error: {exc}")
                job = job | {"status": job.get("status", "processing")}
            pct = float(job.get("progress") or 0) * 100
            text = job.get("message") or job.get("stage") or job.get("status")
            board.update(lang, f"{pct:3.0f}% {text}", key=(job.get("status"), job.get("stage")))
            if job.get("status") in TERMINAL:
                break
            if time.monotonic() > deadline:
                result["error"] = {"code": "TIMEOUT", "message": f"not finished after {args.timeout:.0f} s"}
                result["elapsed_sec"] = round(time.monotonic() - started, 1)
                return result
            time.sleep(args.poll)
        result["elapsed_sec"] = round(time.monotonic() - started, 1)
        result["source_language"] = job.get("source_language")
        result["speakers"] = job.get("speakers")
        result["warnings"] = list(job.get("warnings") or [])

        if job.get("status") == "failed":
            err = job.get("error") or {}
            result["error"] = {"code": err.get("code"), "message": err.get("message")}
            if err.get("code") == "SAME_LANGUAGE":
                result["status"] = "skipped"
                result["note"] = (f"skipped: the clip is already in {LANGUAGE_NAMES.get(lang, lang)}. "
                                  "Use a clip in another language (e.g. German) to cover all five.")
            else:
                result["status"] = "failed"
            return result

        stem = Path(job.get("filename") or video.name).stem
        mp4 = out_dir / f"{stem}_{lang}.mp4"
        srt = out_dir / f"{stem}_{lang}.srt"
        transcript_path = out_dir / f"{stem}_{lang}.transcript.json"
        transcript: dict = {}
        try:
            download(client, job["result_url"], mp4)
            result["outputs"]["mp4"] = str(mp4)
            if False and job.get("subtitles_srt_url"):  # subtitles are off for now
                download(client, job["subtitles_srt_url"], srt)
                result["outputs"]["srt"] = str(srt)
            r = client.get(job["transcript_url"])
            r.raise_for_status()
            transcript = r.json()
            transcript_path.write_text(json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8")
            result["outputs"]["transcript"] = str(transcript_path)
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            result["error"] = {"code": "DOWNLOAD", "message": str(exc)}

    checks = result["checks"]
    checks.append({"name": "completed", "ok": True, "detail": ""})

    segments = transcript.get("segments") or []
    result["lines"] = len(segments)
    over, starts, ends = [], [], []
    for seg in segments:
        so = seg.get("start_offset")
        eo = seg.get("end_offset")
        if so is None and seg.get("dub_start") is not None:
            so = abs(seg["dub_start"] - seg["start"])
        if eo is None and seg.get("dub_end") is not None:
            eo = abs(seg["dub_end"] - seg["end"])
        starts.append(so or 0.0)
        ends.append(eo or 0.0)
        if so is None or eo is None or so > OFFSET_LIMIT or eo > OFFSET_LIMIT:
            over.append({"index": seg.get("index"), "start": seg.get("start"), "end": seg.get("end"),
                         "start_offset": so, "end_offset": eo, "text": seg.get("translated_text")})
    result["max_start_offset"] = round(max(starts), 3) if starts else None
    result["max_end_offset"] = round(max(ends), 3) if ends else None
    result["lines_over_limit"] = over
    checks.append({"name": f"every line starts/ends within {OFFSET_LIMIT} s",
                   "ok": bool(segments) and not over,
                   "detail": "no transcript lines" if not segments else f"{len(over)} of {len(segments)} lines over"})

    if input_info is None or "mp4" not in result["outputs"]:
        reason = "ffprobe not found" if input_info is None else "result not downloaded"
        checks.append({"name": "resolution and frame rate equal the input", "ok": None, "detail": reason})
    else:
        try:
            out = media_tools.probe(mp4)
            same_size = (out.width, out.height) == (input_info.width, input_info.height)
            same_fps = abs(out.fps - input_info.fps) < 0.01
            checks.append({"name": "resolution and frame rate equal the input", "ok": same_size and same_fps,
                           "detail": f"{out.width}x{out.height} @ {out.fps:.3f} fps vs input "
                                     f"{input_info.width}x{input_info.height} @ {input_info.fps:.3f} fps"})
        except (media_tools.FFmpegError, OSError, ValueError) as exc:
            checks.append({"name": "resolution and frame rate equal the input", "ok": False, "detail": str(exc)})

    coverage = (job.get("metrics") or {}).get("lipsync_coverage")
    result["lipsync_coverage"] = coverage
    checks.append({"name": "lip-sync coverage > 0", "ok": isinstance(coverage, (int, float)) and coverage > 0,
                   "detail": f"coverage {coverage}"})
    if result["error"] is not None:
        checks.append({"name": "downloads", "ok": False, "detail": result["error"]["message"]})

    result["status"] = "passed" if all(c["ok"] is not False for c in checks) else "failed"
    return result


# ---------------------------------------------------------------------------- reports
def fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def write_reports(out_dir: Path, meta: dict, results: list) -> tuple:
    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    json_path.write_text(json.dumps({**meta, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Five-language sample run",
        "",
        f"- Video: `{meta['video']}` ({fmt(meta.get('input', {}).get('duration'), 1)} s, "
        f"{meta.get('input', {}).get('width')}x{meta.get('input', {}).get('height')} @ "
        f"{fmt(meta.get('input', {}).get('fps'), 3)} fps)",
        f"- Backend: {meta['api']} (providers: {json.dumps(meta.get('providers'))})",
        f"- Run at: {meta['started_at']}",
        "",
        "| Language | Status | Source | Speakers | Lines | Max start offset (s) | Max end offset (s) "
        "| Lines > 0.3 s | Lip-sync coverage | Time (s) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        coverage = r.get("lipsync_coverage")
        lines.append(
            f"| {LANGUAGE_NAMES.get(r['language'], r['language'])} ({r['language']}) | {r['status']} "
            f"| {fmt(r.get('source_language'))} | {fmt(r.get('speakers'))} | {fmt(r.get('lines'))} "
            f"| {fmt(r.get('max_start_offset'))} | {fmt(r.get('max_end_offset'))} "
            f"| {len(r.get('lines_over_limit') or [])} "
            f"| {fmt(coverage * 100 if isinstance(coverage, (int, float)) else None, 0)}{'%' if isinstance(coverage, (int, float)) else ''} "
            f"| {fmt(r.get('elapsed_sec'), 0)} |")
    lines.append("")
    for r in results:
        lines.append(f"## {LANGUAGE_NAMES.get(r['language'], r['language'])} ({r['language']}): {r['status']}")
        lines.append("")
        if r.get("note"):
            lines.append(f"- {r['note']}")
        if r.get("error") and r["status"] != "skipped":
            lines.append(f"- Error: `{r['error'].get('code')}` {r['error'].get('message')}")
        for c in r.get("checks") or []:
            mark = "pass" if c["ok"] else ("not checked" if c["ok"] is None else "FAIL")
            lines.append(f"- {mark}: {c['name']}" + (f" ({c['detail']})" if c.get("detail") else ""))
        for o in r.get("lines_over_limit") or []:
            lines.append(f"  - line {o['index']} ({fmt(o['start'])}–{fmt(o['end'])} s): start offset "
                         f"{fmt(o['start_offset'])}, end offset {fmt(o['end_offset'])}")
        for w in r.get("warnings") or []:
            lines.append(f"- Warning: {w}")
        for kind, path in (r.get("outputs") or {}).items():
            lines.append(f"- {kind}: `{path}`")
        lines.append("")
    watch = [r["outputs"]["mp4"] for r in results if (r.get("outputs") or {}).get("mp4")]
    lines += [
        "## Needs a human look",
        "",
        "These checks cannot judge whether the translation sounds natural, whether the voice still",
        "sounds like the speaker, or whether the lips convincingly match. Watch each result next to",
        "the original:",
        "",
        *[f"- `{p}`" for p in watch],
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, json_path


# ---------------------------------------------------------------------------- main
def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Dub one real clip into all five languages and check the results.")
    p.add_argument("--video", required=True, type=Path, help="a ~30 s MP4/MOV clip with a talking face")
    p.add_argument("--api", default="http://localhost:8000", help="backend URL (default: %(default)s)")
    p.add_argument("--out", type=Path, default=Path("dub_sample_run"), help="output folder (default: %(default)s)")
    p.add_argument("--languages", default=",".join(ALL_LANGUAGES), help="comma-separated (default: %(default)s)")
    p.add_argument("--parallel", type=int, default=1, help="languages processed at once (default: 1)")
    p.add_argument("--timeout", type=float, default=3600.0, help="seconds per language (default: 3600)")
    p.add_argument("--poll", type=float, default=2.0, help="polling interval in seconds (default: 2)")
    p.add_argument("--allow-mock", action="store_true", help="run even if the backend is in mock mode")
    return p.parse_args(argv)


def main(argv: Optional[list] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # Arabic in messages on a non-UTF-8 console
        except (AttributeError, ValueError):
            pass
    args = parse_args(argv)
    args.api = args.api.rstrip("/")
    video: Path = args.video.resolve()
    if not video.is_file():
        print(f"error: {video} does not exist", file=sys.stderr)
        return 2
    if video.suffix.lower() not in CONTENT_TYPES:
        print("error: --video must be an .mp4 or .mov file", file=sys.stderr)
        return 2
    languages = [code.strip() for code in args.languages.split(",") if code.strip()]
    unknown = [code for code in languages if code not in ALL_LANGUAGES]
    if not languages or unknown:
        print(f"error: unknown language codes {unknown}; choose from {','.join(ALL_LANGUAGES)}", file=sys.stderr)
        return 2

    try:
        health = httpx.get(f"{args.api}/api/health", timeout=10).json()
    except (httpx.HTTPError, ValueError) as exc:
        print(f"error: backend not reachable at {args.api}/api/health: {exc}", file=sys.stderr)
        return 2
    if health.get("mock") is not False:
        print(f"warning: the backend at {args.api} is in mock mode (DUBBING_MOCK=1): tones instead of "
              "speech, no translation, no lip-sync.", file=sys.stderr)
        if not args.allow_mock:
            print("Start it with real API keys and DUBBING_MOCK=0, or pass --allow-mock.", file=sys.stderr)
            return 2

    input_info = None
    if media_tools.have_ffmpeg():
        try:
            input_info = media_tools.probe(video)
        except media_tools.FFmpegError as exc:
            print(f"warning: ffprobe could not read the input: {exc}", file=sys.stderr)
    else:
        print(f"warning: {media_tools.FFMPEG_MISSING_REASON}; resolution/fps checks are skipped", file=sys.stderr)

    out_dir: Path = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "video": str(video),
        "api": args.api,
        "providers": health.get("providers"),
        "mock": health.get("mock"),
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "input": ({"duration": input_info.duration, "width": input_info.width, "height": input_info.height,
                   "fps": input_info.fps} if input_info else {}),
    }
    print(f"Dubbing {video.name} into {', '.join(languages)} via {args.api} "
          f"(uploading with consent=true: you confirm you may use this voice and face).")

    board = ProgressBoard(languages, live=sys.stdout.isatty())
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = {lang: pool.submit(run_language, args, lang, video, out_dir, board, input_info)
                   for lang in languages}
        results = []
        for lang in languages:
            try:
                r = futures[lang].result()
            except Exception as exc:  # noqa: BLE001 - report, don't crash the other languages
                r = {"language": lang, "status": "error", "error": {"code": "SCRIPT", "message": repr(exc)},
                     "checks": [], "outputs": {}, "warnings": []}
            results.append(r)
            board.log(f"[{lang}] {r['status']}" + (f": {r['error']['code']} {r['error']['message']}"
                                                  if r.get("error") and r["status"] != "passed" else ""))
    board.finish()

    md_path, json_path = write_reports(out_dir, meta, results)
    print()
    for r in results:
        print(f"  {r['language']}: {r['status']:7}  max start/end offset {fmt(r.get('max_start_offset'))}/"
              f"{fmt(r.get('max_end_offset'))} s  lip-sync {fmt(r.get('lipsync_coverage'))}  "
              f"time {fmt(r.get('elapsed_sec'), 0)} s" + (f"  ({r['note']})" if r.get("note") else ""))
    print(f"\nReport: {md_path}\n        {json_path}")
    watch = [(r["language"], r["outputs"]) for r in results if (r.get("outputs") or {}).get("mp4")]
    if watch:
        print("\nReminder: translation quality, voice likeness and lip movement need a human look. Watch:")
        for lang, outputs in watch:
            print(f"  {lang}: {outputs['mp4']}" + (f"  (subtitles {outputs['srt']})" if outputs.get("srt") else ""))
    if any(r["status"] == "skipped" for r in results):
        print("\nSome languages were skipped because the clip is already in that language; "
              "use a clip in another language (e.g. German) to cover all five.")
    failed = [r["language"] for r in results if r["status"] in ("failed", "error")]
    if failed:
        print(f"\nFAILED: {', '.join(failed)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
