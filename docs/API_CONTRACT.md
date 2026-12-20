# API contract (frontend ⇄ backend ⇄ tests)

All three parts are written against this file. Do not change a name here without changing every part.

## Processes and ports

| Process | Command (from its folder) | Port |
|---|---|---|
| Backend API (+ embedded worker when `EMBEDDED_WORKER=1`, the default) | `cd backend && python -m uvicorn app.main:app --port 8000` | 8000 |
| Standalone worker (optional, set `EMBEDDED_WORKER=0` on the API) | `cd backend && python -m app.worker` | – |
| Frontend | `cd frontend && npm run dev` (`npm run build && npm start` for production) | 3000 |

The frontend calls the backend directly at `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`).
The backend allows CORS from `CORS_ORIGINS` (comma-separated, default `http://localhost:3000`).

## Backend settings (environment variables, read from `backend/.env` if present)

| Variable | Default | Meaning |
|---|---|---|
| `DATA_DIR` | `./data` (relative to `backend/`) | Job folders and `jobs.db` |
| `MAX_UPLOAD_MB` | `500` | Larger uploads → `FILE_TOO_LARGE` |
| `MAX_DURATION_SEC` | `300` | Longer videos → `VIDEO_TOO_LONG` |
| `CORS_ORIGINS` | `http://localhost:3000` | |
| `EMBEDDED_WORKER` | `1` | `1` = the API process runs the worker in a thread |
| `WORKER_POLL_SEC` | `1.0` | Queue poll interval |
| `FFMPEG_PATH` / `FFPROBE_PATH` | `ffmpeg` / `ffprobe` | |
| `DUBBING_MOCK` | `0` | `1` = every provider below is forced to `mock` |
| `SEPARATION_PROVIDER` | `replicate` | `replicate` \| `demucs` \| `none` \| `mock` |
| `STT_PROVIDER` | `elevenlabs` | `elevenlabs` \| `whisper_local` (faster-whisper on CPU/GPU, single speaker) \| `mock` |
| `WHISPER_MODEL` | `small` | faster-whisper model size for `whisper_local` |
| `TRANSLATION_PROVIDER` | `anthropic` | `anthropic` \| `mock` |
| `TTS_PROVIDER` | `elevenlabs` | `elevenlabs` \| `mock` (OpenAI's TTS models shut down on 2027-01-06, so there is no OpenAI option) |
| `LIPSYNC_PROVIDER` | `replicate` | `replicate` \| `wav2lip` \| `none` \| `mock` |
| `VOICE_CLONING` | `1` | `0` = never clone; use distinct preset voices |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | –, `claude-opus-5-5` | |
| `ELEVENLABS_API_KEY`, `ELEVENLABS_TTS_MODEL`, `ELEVENLABS_STT_MODEL` | –, `eleven_multilingual_v2`, `scribe_v2` | |
| `REPLICATE_API_TOKEN`, `REPLICATE_LIPSYNC_MODEL`, `REPLICATE_DEMUCS_MODEL` | –, `bytedance/latentsync`, `ryan5453/demucs` | |
| `WAV2LIP_DIR`, `WAV2LIP_CHECKPOINT` | – | Local Wav2Lip checkout and `.pth` file |
| `MOCK_SOURCE_LANGUAGE` | `en` | Language the mock speech-to-text "detects" |

## Languages

Codes are ISO 639-1: `ar` Arabic (RTL), `fr` French, `ru` Russian, `es` Spanish, `en` English.

`GET /api/languages` → `200`
```json
[{"code":"ar","name":"Arabic","native":"العربية","rtl":true},
 {"code":"fr","name":"French","native":"Français","rtl":false},
 {"code":"ru","name":"Russian","native":"Русский","rtl":false},
 {"code":"es","name":"Spanish","native":"Español","rtl":false},
 {"code":"en","name":"English","native":"English","rtl":false}]
```

## Endpoints

`GET /api/health` → `200 {"status":"ok","mock":true|false,"providers":{"separation":"…","stt":"…","translation":"…","tts":"…","lipsync":"…"},"limits":{"max_upload_mb":500,"max_duration_sec":300}}`

`POST /api/jobs` — `multipart/form-data`:
- `file` (required): the video. Accepted: `.mp4`, `.mov` (also checked with ffprobe: must contain a video stream).
- `target_language` (required): one of the codes above.
- `consent` (required): must be `"true"`.
- `subtitles` (optional, default `"true"`): embed a soft subtitle track and produce `.vtt`/`.srt`.
- `burn_subtitles` (optional, default `"false"`): also draw subtitles into the picture.

Validation that can be done at upload (extension, size, ffprobe streams, duration, language, consent)
is done **synchronously**, returning a 4xx error below and creating no job. On success → `201` with a
Job object (status `queued`). Upload size is enforced while streaming (stop reading past the limit).

`GET /api/jobs/{id}` → `200` Job, `404 JOB_NOT_FOUND`.

`GET /api/jobs/{id}/original` → the uploaded video. `GET /api/jobs/{id}/result` → the dubbed MP4
(`409 RESULT_NOT_READY` before completion). Both support HTTP Range requests (needed for seeking in
`<video>`). `?download=1` adds `Content-Disposition: attachment; filename="<original stem>_<lang>.mp4"`.

`GET /api/jobs/{id}/subtitles.vtt` and `/subtitles.srt` → target-language subtitles (UTF-8).
Arabic cue lines start with U+200F (RLM) and end with U+200F.

`GET /api/jobs/{id}/transcript` → `200`
```json
{"source_language":"en","target_language":"ar","rtl":true,
 "segments":[{"index":0,"speaker":"S1","start":1.20,"end":3.85,
   "source_text":"Hello and welcome.","translated_text":"مرحبًا وأهلًا بكم.",
   "dub_start":1.20,"dub_end":3.79,"start_offset":0.00,"end_offset":0.06,"tempo":1.08}]}
```
(`start_offset` = |dub_start − start|, `end_offset` = |dub_end − end|, seconds.)

## Job object

```json
{
  "id": "3f2a…",
  "status": "queued | processing | completed | failed",
  "stage": "queued | extracting_audio | separating_audio | transcribing | translating | generating_voice | syncing_lips | merging | completed | failed",
  "progress": 0.42,
  "stage_progress": 0.5,
  "message": "Generating voice: line 6 of 14",
  "filename": "interview.mp4",
  "target_language": "ar",
  "source_language": "en",
  "rtl": true,
  "duration_sec": 30.0,
  "width": 1920,
  "height": 1080,
  "speakers": 2,
  "warnings": ["No face visible from 12.0 s to 18.5 s; audio replaced only there."],
  "error": null,
  "metrics": {"lines": 14, "max_start_offset": 0.0, "max_end_offset": 0.21,
              "mean_end_offset": 0.08, "lipsync_coverage": 0.72},
  "created_at": "2026-12-19T14:00:00Z",
  "updated_at": "2026-12-19T14:01:10Z",
  "original_url": "/api/jobs/3f2a…/original",
  "result_url": "/api/jobs/3f2a…/result",
  "subtitles_vtt_url": "/api/jobs/3f2a…/subtitles.vtt",
  "subtitles_srt_url": "/api/jobs/3f2a…/subtitles.srt",
  "transcript_url": "/api/jobs/3f2a…/transcript"
}
```
- When a job fails, `status` is `failed` and `stage` **stays at the stage that was running** (e.g.
  `transcribing` for NO_SPEECH), so the UI can mark that step as failed. `stage: "failed"` is not used.
- `/subtitles.vtt` and `/subtitles.srt` also accept `?download=1` (attachment, `<stem>_<lang>.vtt|srt`).
- `source_language`, `speakers`, `metrics`, `result_url`, `subtitles_*_url`, `transcript_url` are
  `null` until known. `error` is `null` or `{"code": "...", "message": "..."}` when `status` is `failed`.
- `progress` is overall 0–1 and never goes backwards. Stage weights: extracting_audio 0.03,
  separating_audio 0.10, transcribing 0.12, translating 0.08, generating_voice 0.25, syncing_lips 0.37,
  merging 0.05.
- The four steps the UI shows: **Transcribing** = extracting_audio + separating_audio + transcribing;
  **Translating** = translating; **Generating voice** = generating_voice; **Syncing lips** =
  syncing_lips + merging.

## Errors

Every 4xx/5xx body is `{"error": {"code": "…", "message": "human-readable sentence"}}`.

| Code | HTTP (upload) | When |
|---|---|---|
| `UNSUPPORTED_FILE` | 415 | Not .mp4/.mov, or ffprobe finds no video stream / can't read it |
| `FILE_TOO_LARGE` | 413 | Over `MAX_UPLOAD_MB` |
| `VIDEO_TOO_LONG` | 422 | Over `MAX_DURATION_SEC` |
| `NO_AUDIO_TRACK` | 422 | No audio stream |
| `UNSUPPORTED_LANGUAGE` | 422 | `target_language` not in the list |
| `CONSENT_REQUIRED` | 422 | `consent` is not `"true"` |
| `JOB_NOT_FOUND` | 404 | |
| `RESULT_NOT_READY` | 409 | |
| `NO_SPEECH` | job error | No speech found in the audio |
| `SAME_LANGUAGE` | job error | Detected source language equals the target |
| `MISSING_API_KEY` | job error | A selected provider has no key; message names the variable |
| `PROVIDER_ERROR` | job error | An external API failed after retries; message names the provider |
| `INTERNAL_ERROR` | 500 / job error | Anything else |

## Mock mode (`DUBBING_MOCK=1`) — exact behaviour the tests rely on

- **Separation:** FFmpeg band split at 300 Hz: `lowpass=f=300` → background, `highpass=f=300` → voice.
- **Speech-to-text:** FFmpeg `silencedetect` (noise −30 dB, d=0.35) on the voice stem; every
  non-silent stretch of at least 0.3 s is one segment, text `"Line N"`, speaker `S1` (or `S2` for odd N
  when the voice stem's segments count ≥ 4, to exercise multi-speaker code). Detected language =
  `MOCK_SOURCE_LANGUAGE`. Zero segments → `NO_SPEECH`.
- **Translation:** deterministic sentence per language and line number, e.g. Arabic
  `"هذا هو السطر رقم N."`, French `"Ceci est la ligne N."`, Russian `"Это строка номер N."`,
  Spanish `"Esta es la línea N."`, English `"This is line N."`.
- **Expand (too-short lines):** when a line still ends more than 0.3 s before the original end after
  the maximum slowdown, the fitter asks the translator to expand it to the slot's character budget
  (this uses one of the rewrites). The mock appends `" " + filler` until the text reaches that length,
  filler = ar `نعم`, fr `oui`, ru `да`, es `sí`, en `yes`. So in mock mode `translated_text` **starts
  with** the mock sentence above (it may be followed by fillers).
- **TTS:** a 440 Hz tone whose length is `len(text) / 14` seconds (so fitting has to stretch or squeeze).
- **Lip-sync:** returns the input chunk unchanged (re-encoded to the common chunk format).
- Face detection (OpenCV) is real in mock mode too.

## Frontend `data-testid`s (used by the Playwright tests)

| testid | Element |
|---|---|
| `dropzone` | Drop area |
| `file-input` | The `<input type="file">` (may be visually hidden) |
| `selected-file` | Shows the chosen file name |
| `language-option-{code}` | One per language (radio/button), `aria-checked`/`aria-pressed` reflects selection |
| `consent-checkbox` | Consent checkbox |
| `translate-button` | Starts upload; disabled until file + language + consent |
| `upload-progress` | Upload percentage while sending |
| `error-message` | Any error shown to the user (client-side or from the API); contains the API `message` |
| `job-status` | Text of current status/stage |
| `overall-progress` | Progress bar, `aria-valuenow` 0–100 |
| `stage-transcribing`, `stage-translating`, `stage-generating-voice`, `stage-syncing-lips` | Steps, each with `data-state="pending|active|done|failed"` |
| `result-section` | Shown when completed |
| `original-video`, `dubbed-video` | The two `<video>` elements |
| `subtitle-overlay` | Subtitle text over the dubbed video; has `dir="rtl"` and `lang="ar"` for Arabic |
| `transcript-table` | Source vs translation table; translated cells carry `dir`/`lang` |
| `download-button` | Link to `result_url?download=1` |
| `download-srt`, `download-vtt` | Subtitle download links |
| `warnings` | List of job warnings (only rendered when there are any) |
| `new-video-button` | Back to the upload form |

Routes: `/` (upload form) and `/jobs/[id]` (progress + result). After a successful upload the
browser navigates to `/jobs/{id}`.
