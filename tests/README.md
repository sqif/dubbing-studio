# End-to-end tests

| Suite | Folder | Runs against | Needs |
|---|---|---|---|
| Sample media | `fixtures/` | – | Python 3.10+, FFmpeg |
| API end-to-end | `e2e_api/` | the real backend in mock mode (`DUBBING_MOCK=1`), started by the tests | Python + backend requirements, FFmpeg |
| Browser end-to-end | `e2e_ui/` | mock backend + Next.js dev server, started by Playwright | Node 20+, Python, FFmpeg, Edge/Chrome |
| Five-language sample run | `scripts/run_sample_all_languages.py` | a backend you started with **real API keys** | a ~30 s clip with a talking face, API credit |

The mock suites need no API keys and no GPU: every paid step is replaced by a local stand-in
(see "Mock mode" in `docs/API_CONTRACT.md`). Only the sample run costs money.

## Install

From the repository root (Windows PowerShell or a POSIX shell):

```bash
# FFmpeg: ffmpeg and ffprobe on PATH (Windows: winget install Gyan.FFmpeg), or set FFMPEG_PATH / FFPROBE_PATH

# Python: the backend's requirements and the test tools in the same environment
python -m pip install -r backend/requirements.txt -r tests/requirements.txt
#   (or use the backend's virtualenv: backend/.venv/Scripts/python.exe on Windows, backend/.venv/bin/python elsewhere)

# Browser tests
cd frontend && npm install && cd ..
cd tests/e2e_ui && npm install && npm run install-browsers && cd ../..
```

`npm run install-browsers` downloads Playwright's Chromium. That build **cannot play H.264/AAC**,
so by default the browser tests use **Microsoft Edge** on Windows (`PW_CHANNEL=msedge`). Use
`PW_CHANNEL=chrome` for Google Chrome, or `PW_CHANNEL=chromium` for the bundled build. With the
bundled build (the default in CI) only the playback / subtitle-overlay checks are skipped, and the
test report says so.

## Sample media

```bash
python tests/fixtures/make_samples.py            # -> tests/.cache/media (cached, gitignored)
python tests/fixtures/make_samples.py --force    # regenerate
python tests/fixtures/make_samples.py --simulate # level analysis of the mock band split, no FFmpeg needed
```

Both test suites generate the files on first use. What they contain:

| File | Content | Used for |
|---|---|---|
| `sample_30s.mp4` | 30 s, 1280×720, 30 fps, H.264 + AAC 48 kHz, `testsrc2` picture (no face). 110 Hz background tone all the way; a 1000 Hz "voice" tone in six lines: 1.0–3.5, 4.2–7.0, 8.0–10.5, 12.0–15.5, 17.0–20.0, 22.0–26.5 s (`SPEECH_INTERVALS`) | the full flow, five languages |
| `sample_30s.mov` | the same in a QuickTime container | .mov upload |
| `no_speech.mp4` | 8 s, background tone only | job fails with `NO_SPEECH` |
| `no_audio.mp4` | 5 s, no audio stream | 422 `NO_AUDIO_TRACK` |
| `long_12s.mp4` | 12 s, three lines | 422 `VIDEO_TOO_LONG` with `MAX_DURATION_SEC=10` |
| `not_a_video.txt`, `fake.mp4` | plain text | 415 `UNSUPPORTED_FILE` |

**Levels.** The mock splits voice and background at 300 Hz and its speech-to-text runs
`silencedetect=noise=-30dB:d=0.35` on the `highpass=f=300` voice stem. The background peaks at
−26 dBFS; after the highpass it peaks at −41.9 dBFS in every gap (measured with FFmpeg 9.1;
−43.5 dBFS in theory), so it is ~12 dB below the −30 dB threshold, while the 1000 Hz lines pass at
−5.4 dBFS. Every generated file is checked with the real FFmpeg filters right after encoding: the
mock rule finds exactly the six lines (within 1 ms) and nothing in `no_speech.mp4`.

## API end-to-end tests

```bash
python -m pytest tests/e2e_api -v
# with the backend's virtualenv:
backend/.venv/Scripts/python.exe -m pytest tests/e2e_api -v
```

The tests start the backend themselves (`python -m uvicorn app.main:app` in `backend/`, a free
port, `DUBBING_MOCK=1`, `EMBEDDED_WORKER=1`, a temporary `DATA_DIR`): one shared server with
`MOCK_SOURCE_LANGUAGE=de`, plus small extra servers for `MAX_UPLOAD_MB=1`, `MAX_DURATION_SEC=10`
and `MOCK_SOURCE_LANGUAGE=en`. The five language jobs run one after another; a full run takes a few
minutes. Tests that need FFmpeg are skipped with the reason when it is missing.

| Variable | Default | |
|---|---|---|
| `E2E_BACKEND_PYTHON` | the interpreter running pytest | Python that has the backend's requirements |
| `E2E_BACKEND_DIR` | `backend/` | |
| `E2E_SERVER_TIMEOUT` | 30 | seconds to wait for `/api/health` (the server output is shown on failure) |
| `E2E_JOB_TIMEOUT` | 180 | seconds per job |
| `E2E_MEDIA_DIR` | `tests/.cache/media` | |

What it proves, for **each of ar, fr, ru, es, en**:

- the upload returns a queued job; it completes; `progress` never goes back and the stages come in
  contract order; the detected language is `de`; `speakers == 2`; 409 `RESULT_NOT_READY` before;
- the transcript has the six lines at the fixture's times (±0.35 s), the mock translation (plus
  optional fillers) and the S1/S2 speaker rule; **every line starts and ends within 0.3 s** of the
  original, and the metrics agree;
- the result MP4 keeps the width, height and frame rate, its duration is within 0.25 s, it has an
  AAC track and a subtitle track tagged with the ISO 639-2 language (`ara`, `fra`/`fre`, `rus`,
  `spa`, `eng`);
- VTT and SRT carry the translations; for Arabic every cue line starts and ends with U+200F, and
  `rtl` is true;
- with no face in the picture there is a warning about it and lip-sync coverage is 0;
- `?download=1` gives `Content-Disposition: attachment; filename="sample_30s_<lang>.mp4"`;
  Range requests on `/result` and `/original` return 206;
- audio (`volumedetect` after band filters, thresholds explained in `test_background_audio.py`):
  the 110 Hz **background is still there** (whole file and between lines), the original 1000 Hz
  voice is gone, and the dubbed 440 Hz tone plays during every line.

Also: the .mov upload; and the errors `UNSUPPORTED_FILE` (415, .txt and text named .mp4),
`FILE_TOO_LARGE` (413), `VIDEO_TOO_LONG`, `NO_AUDIO_TRACK`, `UNSUPPORTED_LANGUAGE`,
`CONSENT_REQUIRED` (422), `NO_SPEECH` and `SAME_LANGUAGE` (failed jobs), `JOB_NOT_FOUND` (404),
each with `error.code` and a non-empty `error.message`. `test_fixtures.py` checks the sample media
on its own, so a broken fixture is not mistaken for a backend bug.

## Browser end-to-end tests

```bash
cd tests/e2e_ui
npm test                      # Edge on Windows; PW_CHANNEL=chrome|chromium to change
npm run report                # HTML report of the last run
npm run typecheck
```

Playwright starts the mock backend on port 8000 (`DATA_DIR=tests/.cache/ui-backend-data`,
`MOCK_SOURCE_LANGUAGE=de`; Python from `PYTHON`, else `backend/.venv`, else `python`) and
`npm run dev` in `frontend/` on port 3000 with `NEXT_PUBLIC_API_URL=http://localhost:8000`. Already
running servers are reused outside CI; the global setup refuses a backend that is not in mock mode,
and generates the sample media if they are missing.

What it proves, using only the contract's `data-testid`s:

- Translate is disabled until a file, a language and consent are given;
- a `.txt` file shows `error-message`;
- Arabic: upload progress is shown, the page moves to `/jobs/…`, the four steps reach `done` in
  order, both videos have a source, the translated transcript cells are `dir="rtl"`, seeking the
  dubbed video into a line shows the subtitle overlay with `dir="rtl"`, `lang="ar"` and Arabic text,
  the download link has `download=1` and answers with an attachment, warnings mention the face;
- French completes with a left-to-right overlay;
- `no_speech.mp4` ends with an error that mentions speech and the Transcribing step `failed`.

## Five-language sample run (real APIs)

Start the backend with real keys (`DUBBING_MOCK=0`, see the main README), then:

```bash
python tests/scripts/run_sample_all_languages.py --video path/to/clip_30s.mp4 --out dub_sample_run
#   --api http://localhost:8000  --languages ar,fr,ru,es,en  --parallel 1  --timeout 3600  --allow-mock
```

It uploads the clip once per language (with `consent=true`: only use a clip you have the right to
use), prints a live progress line, downloads `<clip>_<lang>.mp4`, `.srt` and the transcript into
`--out`, and writes `report.md` / `report.json`: status, detected language, speakers, lines, max
start/end offset, lines over 0.3 s, lip-sync coverage, time, warnings and files. It checks that each
job completed, every line is within 0.3 s, resolution and fps equal the input, and lip-sync coverage
is above 0. A language equal to the clip's own is reported as skipped (use e.g. a German clip to
cover all five). Exit code 1 if any other language fails a check.

## What cannot be checked automatically

- **Whether the translation is accurate and natural**: in mock mode the "translation" is a fixed
  sentence; with real APIs a person who speaks the language has to listen.
- **Whether the cloned voice sounds like the speaker**, and whether the pacing feels natural (the
  0.3 s timing is measured, how it sounds is not).
- **How convincing the lips look**: the tests only measure that lip-sync ran over the face spans
  (coverage); the mock lip-sync returns the picture unchanged and the test video has no face.
- Background separation quality on real music (the mock is a simple band split).

Watch the outputs of the sample run side by side with the original for all of these.
