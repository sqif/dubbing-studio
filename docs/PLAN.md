# Video dubbing + lip-sync: plan

## What it does

Upload a video (MP4/MOV, up to 5 minutes, up to 500 MB), pick Arabic, French, Russian, Spanish or English,
press **Translate**, watch the progress (Transcribing → Translating → Generating voice → Syncing lips),
compare the result with the original side by side, then download the MP4.

## Architecture

```
 Browser (Next.js, port 3000)
   │  multipart upload (XHR, shows upload %)     poll GET /api/jobs/{id} every 1.5 s
   ▼
 FastAPI (port 8000) ── writes job row ──► SQLite job queue (data/jobs.db)
                                               │  claimed by
                                               ▼
                                Worker (thread inside the API, or `python -m app.worker`)
                                               │
   1 ffprobe validate ─ 2 ffmpeg extract audio ─ 3 separate voice / background
   4 speech-to-text + speakers + language ─ 5 translate (Claude) ─ 6 TTS per line, cloned voice,
   fitted to the original time slot ─ 7 mix voice + background ─ 8 find faces per scene
   9 lip-sync only the face spans ─ 10 stitch, mux audio + subtitles, keep original resolution
                                               │
                                  data/jobs/{id}/  (original, stems, clips, result.mp4, subtitles)
```

- **Queue:** a small SQLite-backed queue (no Redis needed, works on Windows). Jobs survive restarts.
  The API runs one worker thread by default; for heavier use, start more workers with `python -m app.worker`.
- **Providers sit behind interfaces**, so each step can be swapped through `.env` without code changes.
  `DUBBING_MOCK=1` replaces every paid or network step with a local stand-in, so the whole pipeline
  (and the tests) run with only FFmpeg installed.

## Models and APIs chosen, and why

| Step | Default | Why | Alternatives in the code |
|---|---|---|---|
| Audio extraction, cutting, muxing | **FFmpeg** | Standard and free; keeps the original resolution and frame rate | – |
| Voice / background separation | **Demucs htdemucs** via Replicate | Best open model for separating voice from music; runs hosted, so this laptop needs no GPU | `demucs` locally (free, slow on CPU), `none` |
| Speech-to-text | **ElevenLabs Scribe v2** | Detects the source language, gives word timestamps and **speaker labels** (needed for several speakers) in one call | **Whisper locally** (faster-whisper, free, single speaker; OpenAI's hosted `whisper-1` shuts down on 2027-02-26) |
| Translation | **Claude Opus 5.5** (Anthropic API) | Natural, idiomatic translation that keeps the tone; each line gets a length budget so it fits its time slot, and lines that run too long are rewritten shorter | – |
| Voice (TTS) | **ElevenLabs Multilingual v2 + Instant Voice Cloning** | Keeps each speaker's own voice in all five languages; one cloned voice per speaker | ElevenLabs premade voices, a distinct one per speaker (`VOICE_CLONING=0`). OpenAI's TTS models shut down on 2027-01-06, so they're not offered |
| Face detection | **OpenCV** (local, CPU) | Free; finds the scenes with a visible face, so lip-sync is skipped elsewhere | – |
| Lip-sync | **LatentSync** (ByteDance) via Replicate | Sharper mouths than Wav2Lip, hosted GPU, no setup | **Wav2Lip** locally (needs an NVIDIA GPU), `none` |

## Timing (the 0.3 s target)

Every line keeps its original start time. Translation is given a character budget from the slot length.
After TTS the leading and trailing silence is trimmed and the clip is measured. If it is too long it is
sped up (at most 1.25×), and past that the line is rewritten shorter and synthesized again. If it is too
short it is slowed (at most 0.85×) and padded. Each clip is placed sample-accurately in the timeline,
and the start and end offset of every line is recorded and shown in the result.

## Requirements and where they are handled

- **Arabic right-to-left:** subtitles get RTL marks, the page sets `dir="rtl"` and `lang="ar"` on
  translated text and on the subtitle overlay, and the MP4's subtitle track is tagged `ara`.
- **Background music and noise:** the voice is separated from the background, and the background is
  mixed back under the new voice.
- **Several speakers:** each speaker label gets their own cloned voice, or a distinct preset voice
  when cloning isn't available or a speaker talks for less than 10 seconds.
- **No visible face:** only scenes with a face are lip-synced; elsewhere the audio is replaced and the
  video is left untouched.
- **Clear errors:** unsupported file, file too large, video too long, no audio track, no speech found,
  video already in the target language, missing API key, provider failure.
- **Consent:** the upload form asks the user to confirm they have the right to use the voice and face
  in the video. Voice cloning and lip-sync change how a real person looks and sounds.

## What needs a GPU or a paid key

Only the hosted APIs cost money. Everything else (FFmpeg, OpenCV, the queue, the web app) is free and
runs on CPU. A local GPU is needed only for the optional local Wav2Lip, and it speeds up local Demucs.
Prices are in the README.

## Layout

```
frontend/   Next.js app: uploader, language picker, progress, side-by-side preview, download
backend/    FastAPI app, SQLite queue, worker, pipeline steps, providers, unit tests
tests/      end-to-end tests (API in mock mode, browser via Playwright), sample-video
            generator, five-language sample run script
docs/       this plan and the API contract
```
