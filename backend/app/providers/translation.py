"""Translation with Claude (Anthropic SDK, structured JSON output)."""
from __future__ import annotations

import json
import logging
from typing import Any

from ..errors import DubbingError
from ..languages import language_name
from .base import TranslationLine, TranslationProvider

log = logging.getLogger(__name__)

TRANSLATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "translations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "text": {"type": "string"},
                },
                "required": ["index", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["translations"],
    "additionalProperties": False,
}

REWRITE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """\
You are a professional dubbing translator and adapter. You translate the dialogue of a video so a \
voice actor can speak it in the target language within the time slot of each original line.

Rules:
- Translate the meaning, intent and tone naturally and idiomatically, the way a native speaker \
would say it out loud. Never translate word for word.
- Keep each speaker's register (formal or casual), emotion and style. Keep names, brands, numbers \
and facts exactly right; write names in the target script only when that is the usual convention.
- Every line has a max_chars budget: how many characters fit its time slot at a natural speaking \
pace. Stay within it. If the full meaning does not fit, condense: drop filler and repetition and \
use shorter wording, but keep the core message.
- Return exactly one translation per input line, with the same index. Never merge, split, reorder \
or skip lines, even when a sentence continues over several lines; then translate each fragment so \
the lines still read naturally in sequence.
- Write only the words to be spoken: no notes, brackets, speaker labels, stage directions or \
quotation marks around the line.
- Use the target language's normal script and punctuation. For Arabic use Modern Standard Arabic \
(unless the source is clearly colloquial) with Arabic punctuation such as ، and ؟.
- Use the full transcript for context: who is speaking, what comes before and after, and \
consistent terminology."""

REWRITE_SYSTEM_PROMPT = """\
You adapt single lines of dubbed dialogue so they fit a time slot. You receive one line in the \
target language, the original line it translates, and a character target. Keep the meaning, tone \
and register; keep it natural to say out loud; never add facts that are not in the original; \
write only the words to be spoken, in the same language and script as the line."""


def _short(text: str, limit: int = 300) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class _BadOutput(Exception):
    pass


class AnthropicTranslator(TranslationProvider):
    name = "anthropic"

    def __init__(self, model: str, api_key: str | None = None) -> None:
        import anthropic

        self._anthropic = anthropic
        kwargs: dict[str, Any] = {"max_retries": 3, "timeout": 600.0}
        if api_key:
            kwargs["api_key"] = api_key
        # Without an explicit key the SDK reads ANTHROPIC_API_KEY or an `ant auth login` profile.
        self.client = anthropic.Anthropic(**kwargs)
        self.model = model

    # --- one request ---------------------------------------------------------------------
    def _request(self, system: str, payload: str, schema: dict, what: str) -> dict:
        anthropic = self._anthropic
        try:
            resp = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
                system=system,
                messages=[{"role": "user", "content": payload}],
            )
        except anthropic.AuthenticationError as exc:
            raise DubbingError(
                "MISSING_API_KEY",
                "Anthropic rejected the API key (authentication failed). Set a valid ANTHROPIC_API_KEY "
                "in backend/.env.",
            ) from exc
        except anthropic.RateLimitError as exc:
            raise DubbingError(
                "PROVIDER_ERROR",
                f"Anthropic ({what}) is rate-limiting requests after several retries; try again in a minute.",
            ) from exc
        except anthropic.APIStatusError as exc:
            raise DubbingError(
                "PROVIDER_ERROR",
                f"Anthropic ({what}) returned an error (HTTP {exc.status_code}): {_short(exc.message)}",
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise DubbingError(
                "PROVIDER_ERROR", f"Could not reach Anthropic ({what}). Check the internet connection."
            ) from exc
        except TypeError as exc:
            if "authentication" in str(exc).lower():
                raise DubbingError(
                    "MISSING_API_KEY",
                    "No Anthropic credentials found. Set ANTHROPIC_API_KEY in backend/.env "
                    "(or sign in with `ant auth login`).",
                ) from exc
            raise
        except anthropic.AnthropicError as exc:  # e.g. credential/profile problems
            raise DubbingError("MISSING_API_KEY",
                               f"Anthropic credentials could not be used: {_short(exc)}. "
                               "Set ANTHROPIC_API_KEY in backend/.env.") from exc

        if resp.stop_reason == "refusal":
            raise DubbingError("PROVIDER_ERROR",
                               f"Anthropic declined the {what} request for this video's transcript.")
        if resp.stop_reason == "max_tokens":
            raise _BadOutput("the answer was cut off (max_tokens)")
        text = next((b.text for b in resp.content if getattr(b, "type", None) == "text"), None)
        if text is None:
            raise _BadOutput("no text block in the answer")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise _BadOutput(f"invalid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise _BadOutput("the JSON answer is not an object")
        return data

    # --- translate -----------------------------------------------------------------------
    def translate(self, lines: list[TranslationLine], source_language: str | None,
                  target_language: str) -> list[str]:
        source_name = language_name(source_language) if source_language else "the detected language"
        target_name = language_name(target_language)
        payload = json.dumps(
            {
                "task": f"Translate every line from {source_name} into {target_name} for dubbing.",
                "source_language": source_name,
                "target_language": target_name,
                "full_transcript": "\n".join(f"[{ln.speaker}] {ln.text}" for ln in lines),
                "lines": [
                    {"index": ln.index, "speaker": ln.speaker, "text": ln.text,
                     "seconds": round(ln.seconds, 2), "max_chars": ln.max_chars}
                    for ln in lines
                ],
            },
            ensure_ascii=False,
            indent=1,
        )
        wanted = [ln.index for ln in lines]
        last_problem = ""
        for attempt in range(2):
            try:
                data = self._request(SYSTEM_PROMPT, payload, TRANSLATION_SCHEMA, "translation")
            except _BadOutput as exc:
                last_problem = str(exc)
                log.warning("translation attempt %d: %s", attempt + 1, exc)
                continue
            by_index: dict[int, str] = {}
            for item in data.get("translations") or []:
                try:
                    by_index[int(item["index"])] = str(item["text"]).strip()
                except (KeyError, TypeError, ValueError):
                    continue
            missing = [i for i in wanted if i not in by_index]
            if not missing:
                return [by_index[i] for i in wanted]
            last_problem = f"{len(missing)} of {len(wanted)} lines missing"
            log.warning("translation attempt %d: %s", attempt + 1, last_problem)
        raise DubbingError("PROVIDER_ERROR",
                           f"Anthropic (translation) returned an incomplete answer ({last_problem}).")

    # --- rewrites used by the timing fitter ---------------------------------------------
    def _rewrite(self, instruction: str, text: str, target_language: str, chars: int,
                 source_text: str | None, what: str) -> str:
        payload = json.dumps(
            {
                "task": instruction,
                "language": language_name(target_language),
                "line": text,
                "current_characters": len(text),
                "target_characters": chars,
                "original_line": source_text or "",
            },
            ensure_ascii=False,
            indent=1,
        )
        try:
            data = self._request(REWRITE_SYSTEM_PROMPT, payload, REWRITE_SCHEMA, what)
        except _BadOutput as exc:
            log.warning("%s: %s; keeping the line", what, exc)
            return text
        return str(data.get("text") or "").strip() or text

    def shorten(self, text: str, max_chars: int, target_language: str,
                source_text: str | None = None) -> str:
        return self._rewrite(
            f"Rewrite the line shorter, at most {max_chars} characters, with the same meaning.",
            text, target_language, max_chars, source_text, "shortening a line",
        )

    def expand(self, text: str, min_chars: int, target_language: str,
               source_text: str | None = None) -> str:
        return self._rewrite(
            f"Rewrite the line slightly fuller and more natural, about {min_chars} characters, with "
            "the same meaning and no new facts.",
            text, target_language, min_chars, source_text, "expanding a line",
        )
