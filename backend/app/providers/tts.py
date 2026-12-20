"""Text-to-speech with ElevenLabs: one cloned voice per speaker (Instant Voice Cloning), or a
distinct voice from the account for speakers that can't be cloned."""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import httpx

from ..errors import DubbingError, brief_message
from .base import TtsProvider
from .elevenlabs import ElevenLabsClient

log = logging.getLogger(__name__)

OUTPUT_FORMAT = "mp3_44100_128"  # available on every plan (44.1 kHz PCM/WAV need Pro)
SPEED_RANGE = (0.7, 1.2)
MAX_CHARS = 10_000               # eleven_multilingual_v2 limit per request
CLONE_PREFIX = "dubbing-tmp"
# Models that ignore language_code (it is "not supported for multilingual_v2 models").
_NO_LANGUAGE_CODE = {"eleven_multilingual_v2", "eleven_multilingual_v1", "eleven_monolingual_v1",
                     "eleven_flash_v2", "eleven_turbo_v2"}


def pick_distinct_voices(voices: list[dict], count: int) -> list[str]:
    """``count`` voice ids, as distinct as possible, alternating ``labels.gender``."""
    usable = [v for v in voices if v.get("voice_id")
              and not str(v.get("name") or "").startswith(CLONE_PREFIX)]
    if not usable:
        return []
    by_gender: dict[str, list[str]] = {}
    for voice in usable:
        gender = str((voice.get("labels") or {}).get("gender") or "unknown").lower()
        by_gender.setdefault(gender, []).append(voice["voice_id"])
    order = sorted(by_gender, key=lambda g: (g == "unknown", g))  # e.g. female, male, unknown
    interleaved: list[str] = []
    while any(by_gender.values()):
        for gender in order:
            if by_gender[gender]:
                interleaved.append(by_gender[gender].pop(0))
    return [interleaved[i % len(interleaved)] for i in range(count)]


MAX_PREVIEWS = 30


def _preview_profiles(voices: list[dict]) -> dict[str, object]:
    """voice_id -> VoiceProfile measured from each voice's free preview clip."""
    from .. import audio, voice_match

    out: dict[str, object] = {}
    with tempfile.TemporaryDirectory(prefix="voice_previews_") as tmp, \
            httpx.Client(timeout=15.0, follow_redirects=True) as http:
        for voice in voices[:MAX_PREVIEWS]:
            url, vid = voice.get("preview_url"), voice.get("voice_id")
            if not url or not vid:
                continue
            try:
                resp = http.get(url)
                resp.raise_for_status()
                path = Path(tmp) / f"{vid}.mp3"
                path.write_bytes(resp.content)
                prof = voice_match.profile(audio.load(path, audio.SR, 1), audio.SR)
            except Exception as exc:  # a missing preview only removes that candidate
                log.info("preview of voice %s unusable: %s", vid, exc)
                continue
            if prof is not None:
                out[vid] = prof
    return out


def pick_matching_voices(voices: list[dict], profiles: dict[str, object],
                         speakers: list[str]) -> dict[str, str]:
    """speaker -> the stock voice that sounds closest to them (distinct when possible)."""
    from .. import voice_match

    usable = [v for v in voices if v.get("voice_id")
              and not str(v.get("name") or "").startswith(CLONE_PREFIX)]
    targets = {s: p for s, p in profiles.items() if s in speakers and p is not None}
    if not usable or not targets:
        return {}
    cands = _preview_profiles(usable)
    if not cands:
        return {}
    names = {v["voice_id"]: v.get("name") for v in usable}
    chosen: dict[str, str] = {}
    taken: set[str] = set()
    # speakers with the most distinctive pitch choose first
    for spk in sorted(targets, key=lambda s: -abs(targets[s].f0 - 150.0)):
        ranked = sorted(cands, key=lambda vid: voice_match.distance(targets[spk], cands[vid]))
        best = next((vid for vid in ranked if vid not in taken), ranked[0])
        taken.add(best)
        chosen[spk] = best
        log.info("closest stock voice for %s (%.0f Hz): %s (%.0f Hz)", spk, targets[spk].f0,
                 names.get(best), cands[best].f0)
    return chosen


class ElevenLabsTts(TtsProvider):
    name = "elevenlabs"
    supports_speed = True
    speed_range = SPEED_RANGE
    file_extension = "mp3"

    def __init__(self, client: ElevenLabsClient, model_id: str, *, job_id: str,
                 preset_voices: list[str] | None = None, stability: float = 0.35,
                 style: float = 0.35) -> None:
        self.client = client
        self.stability = max(0.0, min(1.0, stability))
        self.style = max(0.0, min(1.0, style))
        # (previous line, next line) of the line being spoken, so the delivery flows naturally
        self.line_context: tuple[str | None, str | None] = (None, None)
        self.model_id = model_id
        self.job_id = job_id
        self.preset_voices = [v for v in (preset_voices or []) if v]
        self.voices: dict[str, str] = {}
        self.cloned: list[str] = []

    # --- voices ------------------------------------------------------------------------
    def _account_voices(self) -> list[dict]:
        resp = self.client.request("GET", "/v2/voices", what="listing voices",
                                   params={"page_size": 100})
        try:
            return list(resp.json().get("voices") or [])
        except ValueError:
            return []

    def _clone(self, speaker: str, sample: Path) -> str | None:
        resp = self.client.request(
            "POST", "/v1/voices/add",
            what=f"cloning the voice of {speaker}",
            attempts=2,
            data={
                "name": f"{CLONE_PREFIX}-{self.job_id[:8]}-{speaker}",
                "description": "Temporary voice for a dubbing job; deleted when the job ends.",
                "remove_background_noise": "false",
            },
            files=[("files", (sample.name, sample.read_bytes(), "audio/mpeg"))],
        )
        data = resp.json()
        voice_id = data.get("voice_id")
        if voice_id:
            self.cloned.append(voice_id)
        if data.get("requires_verification"):
            log.warning("cloned voice for %s requires verification; not using it", speaker)
            return None
        return voice_id

    def uses_stock_voice(self, speaker: str) -> bool:
        voice_id = self.voices.get(speaker)
        return voice_id is not None and voice_id not in self.cloned

    def prepare_voices(self, speakers: list[str], samples: dict[str, Path],
                       target_language: str, profiles: dict | None = None) -> list[str]:
        warnings: list[str] = []
        for speaker in speakers:
            sample = samples.get(speaker)
            if sample is None:
                continue
            try:
                voice_id = self._clone(speaker, sample)
            except DubbingError as exc:
                if exc.code == "MISSING_API_KEY":
                    raise
                log.warning("voice cloning failed for %s: %s", speaker, exc.message)
                warnings.append(f"Couldn't clone the voice of {speaker} ({brief_message(exc.message)}); "
                                "a stock voice was used instead.")
                continue
            if voice_id:
                self.voices[speaker] = voice_id
            else:
                warnings.append(f"ElevenLabs asked to verify the cloned voice of {speaker}; "
                                "a stock voice was used instead.")
        missing = [s for s in speakers if s not in self.voices]
        if missing:
            pool = self.preset_voices
            if not pool:
                listed = self._account_voices()
                matched = pick_matching_voices(listed, profiles or {}, missing) if profiles else {}
                for speaker, voice_id in matched.items():
                    self.voices[speaker] = voice_id
                missing = [s for s in missing if s not in self.voices]
                pool = pick_distinct_voices(listed, max(len(speakers), 1)) if missing else []
            if missing and not pool:
                raise DubbingError(
                    "PROVIDER_ERROR",
                    "ElevenLabs: this account has no voices to use for speakers that can't be "
                    "cloned. Add voices in the ElevenLabs Voice Library (or set "
                    "ELEVENLABS_PRESET_VOICES), or enable VOICE_CLONING (needs the Starter plan).",
                )
            used = set(self.voices.values())
            free = [v for v in dict.fromkeys(pool) if v not in used] or list(dict.fromkeys(pool))
            for i, speaker in enumerate(missing):
                self.voices[speaker] = free[i % len(free)]
        return warnings

    # --- speech ------------------------------------------------------------------------
    def synthesize(self, text: str, speaker: str, target_language: str, out_path: Path,
                   speed: float = 1.0) -> Path:
        voice_id = self.voices.get(speaker) or next(iter(self.voices.values()), None)
        if voice_id is None:
            raise DubbingError("INTERNAL_ERROR", "No voice was prepared for text-to-speech.")
        body = {
            "text": text[:MAX_CHARS],
            "model_id": self.model_id,
            "voice_settings": {
                "stability": self.stability,
                "similarity_boost": 0.75,
                "style": self.style,
                "use_speaker_boost": True,
                "speed": round(max(SPEED_RANGE[0], min(SPEED_RANGE[1], speed)), 3),
            },
        }
        if self.model_id not in _NO_LANGUAGE_CODE:
            body["language_code"] = target_language
        previous_text, next_text = self.line_context
        if previous_text:
            body["previous_text"] = previous_text[-1000:]
        if next_text:
            body["next_text"] = next_text[:1000]
        resp = self.client.request(
            "POST", f"/v1/text-to-speech/{voice_id}", what="text-to-speech",
            params={"output_format": OUTPUT_FORMAT}, json=body,
        )
        if not resp.content:
            raise DubbingError("PROVIDER_ERROR", "ElevenLabs text-to-speech returned no audio.")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(resp.content)
        return out_path

    def cleanup(self) -> None:
        while self.cloned:
            voice_id = self.cloned.pop()
            try:
                self.client.request("DELETE", f"/v1/voices/{voice_id}",
                                    what="deleting a temporary cloned voice", attempts=2)
            except DubbingError as exc:
                log.warning("could not delete cloned voice %s: %s", voice_id, exc.message)
