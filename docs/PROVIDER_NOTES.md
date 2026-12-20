# Provider notes: request/response formats, checked against the live docs (2026-12-19/20)

Use this to review the provider code. Every fact comes from the source URL listed with it.
**UNCONFIRMED** = could not be verified from a primary source; treat it as a guess.

## Bugs to look for first

1. **Both Replicate models are community models, not official ones.** `replicate.run("bytedance/latentsync", …)` and
   `replicate.run("ryan5453/demucs", …)` with no version call `POST /v1/models/{owner}/{name}/predictions`, which only
   works for official models. Neither model is in replicate.com/collections/official. Pin `owner/name:<version>` or
   resolve the version at runtime (§3).
2. **The demucs input names changed in the latest version.** Use `isolate_stem` and `format`, not the old `stem` and
   `output_format` (§2).
3. **LatentSync on Replicate has no `inference_steps` input.** It also has no 1–3 range on `guidance_scale`. Those come
   from upstream `predict.py` (LatentSync 1.5/1.6), not from the deployed versions (§1).
4. **ElevenLabs default voices expire on 2026-12-31**, and accounts created after March 2026 never get them. Their
   replacements ("Infinity" voices) are in the Voice Library, and Voice Library voices **cannot be used through the API on
   the Free plan**. Don't hard-code voice IDs without a fallback (§4e).
5. **`language_code` in the TTS body "is not supported for multilingual_v2 models"** and is ignored. It's harmless, but
   don't count on it.
6. **The `pcm_44100` and `wav_44100` output formats need the Pro tier**, and `mp3_44100_192` needs Creator. On Starter
   use `mp3_44100_128` (the default) or `pcm_24000`/`wav_24000`.
7. **`replicate.run` has no overall timeout.** After the 60 s sync wait it polls forever. The client also never retries a
   POST on 429 (§3).
8. **Replicate deletes API inputs and outputs after 1 hour.** Download results right away.

## 1. Replicate `bytedance/latentsync`

| Item | Value | Source |
|---|---|---|
| Model type | Community (Cog). Priced by hardware time: about **$0.057/run**, "varies with inputs". Runs on an **Nvidia L40S**, typically done in **~59 s** | replicate.com/bytedance/latentsync |
| Versions (newest first) | `637ce1919f807ca20da3a448ddc2743535d2853649574cd52a933120e9b9e293` (Latest, ~Mar 2025), `ad8a00b5fb3bc5286ffbd16cf9d7d85499f5a301416071c15a89bcd81eddfd47`, `839aba2e94ed8b18657a685c07f532946337e93c216e152c0bdf7b66cb54877d` | …/latentsync/versions |
| Needs a version? | **Yes.** Official-only endpoint, see §3 | replicate.com/docs/reference/http |

Inputs (the same in all 3 public versions; source: `…/versions/<id>/api`):

| Field | Type | Default | Range | Notes |
|---|---|---|---|---|
| `video` | file/URI string | – | – | **mp4** only (README) |
| `audio` | file/URI string | – | – | **mp3, aac, wav, m4a** (README) |
| `guidance_scale` | number | **1** | max **10**; min not shown (**UNCONFIRMED**) | |
| `seed` | integer | **0** | – | 0 = random |

- **No `inference_steps` field.** Upstream `predict.py` on `main` (LatentSync 1.6, Jun 2025) has `guidance_scale` 1–3
  (default 2.0) and `inference_steps` 20–50 (default 20), but that version is not deployed on Replicate. Whether an
  unknown input is ignored or rejected is **UNCONFIRMED**, so don't send it.
- **Output** is `{"type":"string","format":"uri"}`: one mp4 URL. With client ≥1.0 that is **one `FileOutput`**, not a list.
- README: "Do not include spaces in your filenames." It states no limits on duration, resolution or fps
  (**UNCONFIRMED**). Its behaviour when a frame has no face is **UNCONFIRMED**, so send only the spans that have a face.
- Replicate sync wait (`Prefer: wait`) is ≤60 s and a run takes ~59 s, so expect to poll.
- Sources: https://replicate.com/bytedance/latentsync , /readme , /versions , /versions/637ce191…/api ,
  https://raw.githubusercontent.com/bytedance/LatentSync/main/predict.py ,
  https://github.com/bytedance/LatentSync/commits/main/predict.py

## 2. Replicate `ryan5453/demucs`

Still maintained: the latest version was pushed ~Oct 2025. It runs on an **Nvidia A100 40GB**, costs about
**$0.0074/run** and typically finishes in **~7 s** (replicate.com/ryan5453/demucs). The README says it uses the fork
github.com/adefossez/demucs.

| Version | Hash |
|---|---|
| Latest (~2.5 months old) | `ff5ad47d2685b27c0f820ee134c4394140804f08fa755cb20c846459faa4b337` |
| Previous (~2 years old, **different field names**) | `5a7041cc9b82e5a558fea6b3d7b12dea89625e89da33f0447bd727c2d0ab9e77` |

Inputs of the **latest** version (`ff5ad47d…`):

| Field | Type | Default | Notes |
|---|---|---|---|
| `audio` | file/URI | – | "The audio file to separate" |
| `model` | enum | `htdemucs` | "this deployment serves htdemucs". Other enum values **UNCONFIRMED** |
| `format` | string | `wav` | "Output audio format, anything supported by FFmpeg" |
| `isolate_stem` | enum | `none` | "Only creates a {stem} and no_{stem} stem/file". Values are probably `vocals`/`drums`/`bass`/`other` (**UNCONFIRMED**; inferred from the output keys) |
| `shifts` | int | 1 | max 20; 0 disables |
| `split_overlap` | number | 0.25 | max 0.99 |
| `seed` | int | -1 | -1 = random |
| `clip_mode` | enum | `rescale` | `none` disables clipping prevention. Older versions also had `clamp` |

**Output:** an object with 8 optional URI properties: `vocals`, `no_vocals`, `drums`, `no_drums`, `bass`, `no_bass`,
`other`, `no_other`. For voice and background, send `isolate_stem="vocals"` and read **`vocals`** and **`no_vocals`**.
Which keys come back as null when `isolate_stem` is set is **UNCONFIRMED**. Fallback: when `no_vocals` is null, mix
`drums+bass+other`. The client turns each URL into a `FileOutput` and leaves `None` values as they are.

The old version `5a7041cc…` takes `audio, model, stem, output_format (mp3), mp3_bitrate (320), mp3_preset, wav_format
(int24), clip_mode, shifts, overlap, split, segment, jobs`. Code written for that version silently loses its settings on
the latest version.

Sources: https://replicate.com/ryan5453/demucs , /readme , /versions , /versions/ff5ad47d…/api , /versions/5a7041cc…/api

## 3. Replicate Python client (`pip install replicate`)

- **Versions:** stable **1.0.7** (2025-05-27). **2.0.0b4** is a pre-release (2025-12-18); don't use it unless you pin it
  on purpose. Source: https://pypi.org/project/replicate/
- **Token:** env var `REPLICATE_API_TOKEN`; base URL `REPLICATE_BASE_URL` (default `https://api.replicate.com`). HTTP
  header: `Authorization: Bearer <token>`. Or create `replicate.Client(api_token=...)`.
- **Local file:** `input={"video": open(path, "rb")}`. The client uploads the handle through the Files API
  (`client.files.create(f).urls["get"]`) unless `file_encoding_strategy="base64"`, which sends a data URL instead
  (helpers.py). The Files API limit is **100 MiB** per file; bigger files get a 413 (source: the replicate-javascript
  README, secondary). The HTTP docs suggest data URLs only for files of 256 KB or less.
- **Run by name or by version:** `owner/name:<64-hex>` → `POST /v1/predictions` (works for any model).
  `owner/name` → `POST /v1/models/{o}/{n}/predictions`, which is **official models only** ("For all other models, the
  specific version is required").
- **Latest version at runtime:** `replicate.models.get("bytedance/latentsync").latest_version.id`. `Model.latest_version`
  is an `Optional[Version]`. `.id` is **UNCONFIRMED** from source but standard; the HTTP `GET /v1/models/{o}/{n}` returns
  `latest_version` including its `openapi_schema`.
- **Return value:** with `use_file_output=True` (the default), any `https:`/`data:` string in the output (walking dicts
  and lists) becomes `FileOutput`. `FileOutput` has `.read() -> bytes`, iteration (chunks), `.aread()`, and `.url: str`.
  The README warns that `.url` "may not always return HTTP URLs in future", so prefer `.read()`. Plain `http:` strings
  stay `str`. Pass `use_file_output=False` to get raw URLs.
- **Waiting:** `replicate.run` defaults to `wait=True` (sync mode, holds the connection ≤60 s, `wait=1..60` or `False`),
  then calls `prediction.wait()`, which polls every `REPLICATE_POLL_INTERVAL` s (default **0.5**) with **no deadline**.
  For a bounded run: `p = replicate.predictions.create(version=…, input=…)`, then loop `p.reload()` with your own
  deadline and call `p.cancel()` when it runs out. The HTTP API also accepts `Cancel-After: 10m` (minimum 5 s); passing it
  through the client (e.g. `Client(headers=…)`) is **UNCONFIRMED**.
- **HTTP timeouts:** default `httpx.Timeout(5.0, read=30.0, write=30.0, connect=5.0, pool=10.0)`. Large uploads may need
  `Client(timeout=httpx.Timeout(...))`.
- **Retries:** built in for 429/503/504 on **GET/PUT/DELETE/HEAD/OPTIONS only**, up to 10 attempts. **POST is not
  retried**, so create-prediction and file upload need app-level retries.
- **Errors:** `replicate.exceptions.ModelError` (has `.prediction`) when status is `failed`. `ReplicateError` for API
  errors is from memory (**UNCONFIRMED**).
- **Statuses:** `starting | processing | succeeded | failed | canceled`.
- **Rate limits:** 600 create-prediction requests/min, 3000/min for everything else; over the limit returns 429.
- **Retention:** API inputs, outputs and logs are deleted after **1 hour**. Outputs are served from `replicate.delivery`.
- Sources: https://github.com/replicate/replicate-python (README, `replicate/run.py`, `client.py`, `helpers.py`,
  `model.py`), https://replicate.com/docs/reference/http , https://replicate.com/docs/topics/models/official-models

## 4. ElevenLabs (base `https://api.elevenlabs.io`, auth header `xi-api-key: <key>`)

### 4a. Speech-to-text: `POST /v1/speech-to-text` (multipart/form-data)
| Field | Type | Notes |
|---|---|---|
| `model_id` | string, **required** | `scribe_v2` is still valid (previous generation). `scribe_v3` is the newest batch model. `scribe_v1` is **deprecated**. Realtime models (`scribe_v2_realtime`, `scribe_v3_live`) are WebSocket only |
| `file` | file | exactly one of `file` / `source_url` / `cloud_storage_url` (deprecated, <2 GB). ≥100 ms, **<5 GB**. Accepts audio and video (mp4, mov, …) |
| `language_code` | string | ISO 639-1 or 639-3; `null` = auto-detect |
| `diarize` | bool | speaker labels |
| `num_speakers` | int | ≤32; null = model max |
| `timestamps_granularity` | enum | `word` \| `character` (the docs also mention `none`) |
| `tag_audio_events` | bool | e.g. "(laughter)" |
| `temperature` | double 0–2 | `seed` 0–2147483647, `use_multi_channel` (≤5 channels), `webhook`, `additional_formats` |

Query param: `enable_logging` (default true). **Response 200:** `{language_code, language_probability, text,
words:[{text, type: "word"|"spacing"|"audio_event", start, end, speaker_id, logprob}], transcription_id}`, times in
seconds. Limits: up to **15 h** per file; files over 8 min are processed in 8-min chunks. Price **$0.20/hour**
(v2 and v3 batch).
- Whether `language_code` comes back as 2 letters (`en`) or 3 letters (`eng`) is **UNCONFIRMED**. Normalise both before
  the `SAME_LANGUAGE` check.
- Sources: https://elevenlabs.io/docs/api-reference/speech-to-text/convert ,
  https://elevenlabs.io/docs/overview/capabilities/speech-to-text , https://elevenlabs.io/docs/overview/models

### 4b. Instant voice clone: `POST /v1/voices/add` (multipart/form-data)
- Fields: `name` (string, required), `files` (required, "a multipart form with multiple files"; repeat the `files` part
  once per sample, e.g. `files=[("files", f1), ("files", f2)]`. The repeated-part form is standard but the docs examples
  show only one file, so **UNCONFIRMED**), `remove_background_noise` (bool), `description`, `labels` (keys: language,
  accent, gender, age).
- Response: `{"voice_id": "…", "requires_verification": false}`, plus `library_voice_match` when the samples match a
  protected library voice. Error 422 returns `{detail:[…]}`.
- Samples: at least **10 s total, each file ≥5 s**. **1–2 min is ideal**, and over 3 min doesn't help. One speaker, no
  background noise or reverb, MP3 192 kbps recommended. WAV "can cause problems with the upload process". Loudness
  −23 to −18 LUFS. Works for every Multilingual v2 language. The user must have consent to clone the voice.
- Plans: **Starter ($6/mo) and up**; Free has no IVC. Custom voice slots: Free 3, Starter 10, Creator 30, Pro 160.
  **Delete each clone after the job.**
- Sources: https://elevenlabs.io/docs/api-reference/voices/ivc/create ,
  https://elevenlabs.io/docs/product-guides/voices/voice-cloning/instant-voice-cloning , https://elevenlabs.io/pricing

### 4c. Text-to-speech: `POST /v1/text-to-speech/{voice_id}?output_format=…` (JSON body)
| Body field | Notes |
|---|---|
| `text` | required. **eleven_multilingual_v2: 10,000 characters per request** |
| `model_id` | default `eleven_multilingual_v2`. Others: `eleven_v3` (5k chars), `eleven_flash_v2_5` (40k chars), `eleven_v4`. `eleven_turbo_v2(_5)` is deprecated |
| `language_code` | ISO 639-1; **"not supported for multilingual_v2 models"** (ignored) |
| `voice_settings` | `stability` (0.5), `similarity_boost` (0.75), `style` (0), `use_speaker_boost` (true), `speed` (1.0). Speed range **0.7–1.2** (agents/help docs; the API reference gives no range). Ranges for the other settings aren't shown on the API page (0–1 is the usual range, **UNCONFIRMED**) |
| `seed` | 0–4294967295, best effort |
| `previous_text`, `next_text` | context for continuity. `previous_request_ids`/`next_request_ids` take ≤3 each |
| `apply_text_normalization` | `auto` (default) \| `on` \| `off` |

- `output_format` values: `mp3_22050_32, mp3_24000_48, mp3_44100_32/64/96/128/192, opus_48000_32/64/96/128/192,
  pcm_8000/16000/22050/24000/32000/44100/48000, wav_8000/16000/22050/24000/32000/44100/48000, ulaw_8000, alaw_8000`.
  The default is `mp3_44100_128`. **192 kbps MP3 needs Creator+; PCM/WAV at 44.1 kHz needs Pro+.** `pcm_*` is raw
  16-bit little-endian mono with no header (**UNCONFIRMED**; standard).
- Response 200 is the audio bytes. 422 returns `{detail:[{loc,msg,type}]}`.
- Price: Multilingual v2 **$0.08 / 1K characters**; Flash **$0.04 / 1K characters**.
- Multilingual v2 supports **all five languages**: Arabic (Saudi Arabia, UAE), French (France, Canada), Russian, Spanish
  (Spain, Mexico), English. It supports 29 languages in all.
- Sources: https://elevenlabs.io/docs/api-reference/text-to-speech/convert , https://elevenlabs.io/docs/overview/models ,
  https://elevenlabs.io/pricing/api

### 4d. Delete a voice: `DELETE /v1/voices/{voice_id}`, returns `{"status": "ok"}` (422 returns `detail`)
Source: https://elevenlabs.io/docs/api-reference/voices/delete

### 4e. Preset voices (the `VOICE_CLONING=0` / short-speaker fallback)
- **Default voices expire 2026-12-31** and exist only on accounts created before March 2026. They're being replaced by
  **Infinity voices** in the Voice Library ("not a strict 1-to-1 replacement"). **Voice Library voices are not available
  via the API on the Free plan.** So there is no preset voice guaranteed to work on every plan.
- Whether a Voice Library voice must first be added with `POST /v1/voices/add/{public_user_id}/{voice_id}` (body
  `{"new_name": …}`) before TTS will accept it is **UNCONFIRMED**.
- Listing: `GET /v2/voices?voice_type=default` (or `category=premade`), with `page_size` ≤100 and `next_page_token`. The
  response is `{voices:[{voice_id, name, category, labels:{gender, accent, age, …}}], has_more, total_count,
  next_page_token}`. `GET /v1/voices` (`show_legacy`) is deprecated. **Pick voices at runtime by `labels.gender`.** The
  source tables give no gender.
- Old default ID → Infinity replacement ID (official table):

| Old default (expires 2026-12-31) | ID | Infinity replacement | ID |
|---|---|---|---|
| Roger | CwhRBWXzGAHq8TQ4Fs17 | Darian – Warm Grounded Storyteller | gOupLcAkjEnguROwi4oS |
| Sarah | EXAVITQu4vr4xnSDxMaL | Talia – Warm Soft Guide | OZ0L6eISlOejga3XjDFt |
| Laura | FGY2WhTYpPnrIDTdsKH5 | Elara – Crisp Pro Narrator | WQP7cQUF5aAS6Axh5yaa |
| Charlie | IKne3meq5aSn9XLyUdCD | Baxter – Dry Calm Aussie | jSuBIjxMKhqIfb0wCK1F |
| George | JBFqnCBsd6RMkjVDRZzb | Eldrin – Crisp British Baritone | 6WwXjDDEMyNmFG95zycZ |
| Callum | N2lVS1w4EtoT3dr4eOWO | Callum – Husky Trickster | fs2OqxduwXgp9foh2xjK |
| Liam | TX3LPaxmHKxFdv7VOQHJ | Lawrence – Bright and Informative | ktkP7Nsj67dw2zcplQYt |
| Alice | Xb7hH8MSUJpSbSDYk0k2 | Alicia – Polished Global Anchor | BFd5oBc2DDna33pSi4Gf |
| Matilda | XrExE9yKIg1WjnnlVkGX | Maisie – Friendly Casual Neighbor | QtY3JBOUKEB5xzrRfOKc |
| Jessica | cgSgspJ2msm6clMCkdW9 | Jade – Upbeat and Natural | g7LVvkPWALzPxOQbF6OE |
| Brian | nPczCjzI2devNBz1zQrb | Sawyer – Midnight Storyteller | 8dEUmyPMdDdK91vboYih |
| Daniel | onwK4e9ZLuTAKqWW03F9 | Finley – Articulate Anchor | fnYMz3F5gMEDGMWcH1ex |
| Lily | pFZP5JQG7iQjIQuC4Bku | Florence – Atmospheric Storyteller | 22N9cF8z0o7y23njdyaY |
| Bill | pqHfZKP75CvOlQylNhV4 | Wyatt – Seasoned Mentor | FrS6cKLB1wg4WYgPa9GW |

(The same table also lists River, Harry, Will, Eric and Chris.) Source:
https://elevenlabs.io/docs/help-center/product/voices/my-voices/what-are-default-voices ,
https://elevenlabs.io/docs/overview/capabilities/voices , https://elevenlabs.io/docs/api-reference/voices/search

## 5. faster-whisper (PyPI **1.2.1**, 2025-10-31, Python ≥3.9)
- `WhisperModel(model_size_or_path, device="auto", device_index=0, compute_type="default", cpu_threads=0,
  num_workers=1, download_root=None, local_files_only=False)`. For CPU: `WhisperModel("small", device="cpu",
  compute_type="int8")`. For GPU: `device="cuda", compute_type="float16"` (needs CUDA 12 + cuDNN 9).
- Sizes: `tiny(.en) base(.en) small(.en) medium(.en) large-v1 large-v2 large-v3 large distil-large-v2 distil-medium.en
  distil-small.en distil-large-v3 distil-large-v3.5 large-v3-turbo turbo`.
- `segments, info = model.transcribe(path, language=None, task="transcribe", beam_size=5, word_timestamps=True,
  vad_filter=True, …)`. **`segments` is a generator**: nothing runs until you iterate it, so wrap it in `list()`.
- `Segment`: `id, seek, start, end, text, tokens, avg_logprob, compression_ratio, no_speech_prob, words, temperature`.
  `Word`: `start, end, word, probability`. `TranscriptionInfo`: `language, language_probability, duration,
  duration_after_vad, all_language_probs, …`. Times are in seconds; `language` is a 2-letter code (e.g. `en`).
- No system FFmpeg is needed (it decodes with PyAV). There's no diarization, so treat everything as one speaker.
- Sources: https://github.com/SYSTRAN/faster-whisper , `faster_whisper/transcribe.py`, `faster_whisper/utils.py`,
  https://pypi.org/project/faster-whisper/

## 6. Wav2Lip (github.com/Rudrabha/Wav2Lip, local, optional)
- CLI (`inference.py`): `--checkpoint_path` (required), `--face` (required, video/image), `--audio` (required),
  `--outfile` (default `results/result_voice.mp4`), `--static` (`type=bool`, so **any non-empty string is True**),
  `--fps` (25, static image only), `--pads T B L R` (default `0 10 0 0`; README tip `0 20 0 0` to include the chin),
  `--face_det_batch_size` (16), `--wav2lip_batch_size` (128), `--resize_factor` int (1), `--crop T B L R`
  (`0 -1 0 -1`), `--box T B L R` (`-1 -1 -1 -1`), `--rotate`, `--nosmooth` (flags).
- Behaviour: a 96 px face crop. Non-`.wav` audio is converted with `ffmpeg -y -i {audio} -strict -2 temp/temp.wav`
  (shell, **paths unquoted**, so keep spaces out of paths). Final mux: `ffmpeg -y -i {audio} -i temp/result.avi
  -strict -2 -q:v 1 {outfile}`. It writes to a relative **`temp/` that it doesn't create**, so run it with
  `cwd=WAV2LIP_DIR` and create `temp/` first. When a frame has no face it writes `temp/faulty_frame.jpg` and aborts, so
  send only spans that have a face. Device is `cuda` if available, otherwise CPU (CPU works but is very slow; README
  gives no GPU spec).
- Checkpoints: `wav2lip.pth` (more accurate sync) and `wav2lip_gan.pth` (better visual quality), from Google Drive links
  in the README. The README doesn't print the file names (the names are from memory, **UNCONFIRMED**). Face detector:
  `face_detection/detection/sfd/s3fd.pth` from https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth
- Python **3.6**. `requirements.txt` pins `torch==1.1.0, torchvision==0.3.0, librosa==0.7.0, numpy==1.17.1,
  opencv-python==4.1.0.25, numba==0.48`. Those pins won't install on a modern Python, so use a separate old venv or
  conda env, or loosen the pins (whether newer versions work is **UNCONFIRMED**). FFmpeg is required.
- **License: personal, research or non-commercial use only**; commercial use is "strictly prohibited" (LRS2-trained).
  The README points to sync labs for commercial use.
- Sources: https://github.com/Rudrabha/Wav2Lip (README.md, inference.py, requirements.txt)
