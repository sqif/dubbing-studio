# Dubbing studio: translate a video and re-sync the lips

Upload an MP4 or MOV (up to 5 minutes), pick **Arabic, French, Russian, Spanish or English**, press
**Translate**, and get back the same video in the new language. The speaker keeps their own voice, every
line stays in its original time slot, the background music stays, and the mouth movements are re-synced
wherever a face is visible.

- Plan and model choices: [docs/PLAN.md](docs/PLAN.md)
- API contract between the parts: [docs/API_CONTRACT.md](docs/API_CONTRACT.md)
- Tests: [tests/README.md](tests/README.md)

## Quick start (one command)

After installing the tools in step 1, this sets up both parts, starts them and opens the browser.
`-Mock` runs everything with no API keys (test tone instead of a voice, lips unchanged); leave it out
once `backend\.env` has your keys.

```powershell
.\scripts\dev.ps1 -Install -Mock
```

On macOS/Linux: `./scripts/dev.sh --install` (set `DUBBING_MOCK=1` in `backend/.env` for mock mode).
Docker for a Linux server: `docker compose up --build` (needs `backend/.env`).

## 1. Install the tools (once)

Windows (PowerShell):

```powershell
winget install --id OpenJS.NodeJS.LTS -e
```

```powershell
winget install --id Gyan.FFmpeg -e
```

macOS: `brew install node ffmpeg`. Linux: install Node.js 20+ and FFmpeg from your package manager.
You also need Python 3.11 or newer. Open a new terminal afterwards so `node` and `ffmpeg` are on PATH.

## 2. Backend

```powershell
cd backend
```

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
Copy-Item .env.example .env
```

Edit `backend\.env` and add your keys (next section), or set `DUBBING_MOCK=1` to try everything with
no keys at all (the voice becomes a test tone and the lips are left as they are).

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

The API runs the background worker in the same process. For long videos or several at once, set
`EMBEDDED_WORKER=0` and run one or more workers next to it: `.\.venv\Scripts\python.exe -m app.worker`.

## 3. Frontend

```powershell
cd frontend
```

```powershell
npm install
```

```powershell
npm run dev
```

Open http://localhost:3000. (`npm run build` then `npm start` for a production build.)

## 4. API keys and what they cost

Only the hosted APIs cost money. FFmpeg, face detection, the queue and the web app are free and run on
any CPU. Prices were checked on 2026-12-19 and change often, so check the linked pages before you
budget.

| Step | Default service | Key (`backend/.env`) | Needs a GPU? | Price | 30 s clip | 5 min video |
|---|---|---|---|---|---|---|
| Voice/background separation | Demucs on [Replicate](https://replicate.com/ryan5453/demucs) | `REPLICATE_API_TOKEN` | Hosted (A100) | ~$0.0074 per short run | < $0.01 | ~$0.02–0.05 |
| Speech-to-text + speakers | [ElevenLabs Scribe v2](https://elevenlabs.io/pricing/api) | `ELEVENLABS_API_KEY` | Hosted | $0.20 per hour of audio | < $0.01 | ~$0.02 |
| Translation | [Claude Opus 5.5](https://platform.claude.com/docs/en/about-claude/pricing) | `ANTHROPIC_API_KEY` | Hosted | $4 per M input tokens, $20 per M output | ~$0.02–0.05 | ~$0.10–0.30 |
| Voice + voice cloning | [ElevenLabs Multilingual v2](https://elevenlabs.io/pricing/api) | `ELEVENLABS_API_KEY` | Hosted | $0.08 per 1,000 characters; cloning needs a paid plan ([Starter, $6/month](https://elevenlabs.io/pricing), is the cheapest that lists it) | ~$0.04–0.08 | ~$0.40–0.80 |
| Lip-sync | LatentSync on [Replicate](https://replicate.com/bytedance/latentsync) | `REPLICATE_API_TOKEN` | Hosted (L40S) | ~$0.06 per short run, billed by GPU time | ~$0.06–0.20 | ~$1–2 |

That's about **$0.15–0.40 for a 30-second clip** and **$1.50–3.50 for a 5-minute video**. Rewriting
lines to fit their time slot can double the voice cost in the worst case. The five-language sample run
on a 30-second clip costs roughly $1–2.

Free alternatives, all set in `backend/.env`:
- `SEPARATION_PROVIDER=demucs`: Demucs on your own machine (`pip install -r requirements-local.txt`).
  Works on CPU but takes several minutes per minute of audio on a laptop. An NVIDIA GPU makes it fast.
- `STT_PROVIDER=whisper_local`: Whisper on your own machine via faster-whisper. Free, no speaker labels.
- `LIPSYNC_PROVIDER=wav2lip`: Wav2Lip on your own machine. **Needs an NVIDIA GPU** (about 4 GB of
  video memory), a checkout of the Wav2Lip repository, its checkpoint, and its own Python 3.6 +
  torch 1.1 environment (`WAV2LIP_DIR`, `WAV2LIP_CHECKPOINT`, `WAV2LIP_PYTHON`). Wav2Lip's license
  allows **non-commercial use only**.

ElevenLabs notes: voice cloning needs the Starter plan or above (up to 10 custom voices there; the app
deletes its cloned voices after each job). ElevenLabs retires its old default voices on 2026-12-31, so
with `VOICE_CLONING=0` the app picks distinct voices from your own account's voice list.
- `LIPSYNC_PROVIDER=none`: replace the audio only.

OpenAI is not used: its text-to-speech models shut down on 2027-01-06 and `whisper-1` on 2027-02-26.

## 5. Test it

Details in [tests/README.md](tests/README.md). The mock-mode suites need only FFmpeg and Node:

```powershell
backend\.venv\Scripts\python.exe -m pytest backend\tests\unit -q
```

```powershell
backend\.venv\Scripts\python.exe -m pytest tests\e2e_api -q
```

```powershell
cd tests\e2e_ui; npm install; npx playwright test
```

Results on 2026-12-20: 89 unit tests passed, 97 API end-to-end tests passed (all five languages,
timing within 0.3 s, resolution kept, background kept, every error code), and 5 browser tests passed in
Edge. One earlier full API run failed all checks for one language and passed on rerun; the cause wasn't
found yet.

**The five-language test with the real services.** Start the backend with your keys (no mock), then run
a 30-second clip with a visible, talking face through all five languages. Pick a clip whose language
isn't one of the five (for example German), or the matching language is reported as skipped:

```powershell
backend\.venv\Scripts\python.exe tests\scripts\run_sample_all_languages.py --video C:\path\to\clip.mp4 --out sample-run
```

It writes `sample-run\report.md` with, per language: status, line offsets (pass if every line starts
and ends within 0.3 s), resolution check, lip-sync coverage, time taken, and the output files. Watch the
MP4s yourself for translation quality and how well the lips match: no script can judge those.

## Live demo

A static demo of the interface with one finished English to Arabic dub is published with GitHub Pages
(https://sqif.github.io/dubbing-studio/). It has no backend and uploading is switched off. To rebuild it:
`cd frontend; npm run build:demo` (output in `frontend/.next-demo`).
