"""Target languages, ISO code normalization, and per-language constants."""
from __future__ import annotations

import re

LANGUAGES: list[dict] = [
    {"code": "ar", "name": "Arabic", "native": "العربية", "rtl": True},
    {"code": "fr", "name": "French", "native": "Français", "rtl": False},
    {"code": "ru", "name": "Russian", "native": "Русский", "rtl": False},
    {"code": "es", "name": "Spanish", "native": "Español", "rtl": False},
    {"code": "en", "name": "English", "native": "English", "rtl": False},
]
TARGET_CODES = frozenset(lang["code"] for lang in LANGUAGES)

# ISO 639-2 tags written into the MP4 audio/subtitle streams.
ISO639_2 = {"ar": "ara", "fr": "fra", "ru": "rus", "es": "spa", "en": "eng"}

# How many characters a natural speaker says per second; used for the translation budget.
CHARS_PER_SECOND = {"ar": 13, "fr": 15, "ru": 13, "es": 15, "en": 15}

RTL_CODES = frozenset({"ar", "he", "fa", "ur", "ps", "yi", "dv", "ug", "sd", "ckb"})

# English names for prompts and messages (source languages can be anything Scribe/Whisper detects).
LANGUAGE_NAMES = {
    "af": "Afrikaans", "am": "Amharic", "ar": "Arabic", "az": "Azerbaijani", "be": "Belarusian",
    "bg": "Bulgarian", "bn": "Bengali", "bs": "Bosnian", "ca": "Catalan", "cs": "Czech",
    "cy": "Welsh", "da": "Danish", "de": "German", "el": "Greek", "en": "English",
    "es": "Spanish", "et": "Estonian", "eu": "Basque", "fa": "Persian", "fi": "Finnish",
    "fil": "Filipino", "fr": "French", "ga": "Irish", "gl": "Galician", "gu": "Gujarati",
    "ha": "Hausa", "he": "Hebrew", "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian",
    "hy": "Armenian", "id": "Indonesian", "ig": "Igbo", "is": "Icelandic", "it": "Italian",
    "ja": "Japanese", "jv": "Javanese", "ka": "Georgian", "kk": "Kazakh", "km": "Khmer",
    "kn": "Kannada", "ko": "Korean", "ky": "Kyrgyz", "lb": "Luxembourgish", "lo": "Lao",
    "lt": "Lithuanian", "lv": "Latvian", "mk": "Macedonian", "ml": "Malayalam", "mn": "Mongolian",
    "mr": "Marathi", "ms": "Malay", "mt": "Maltese", "my": "Burmese", "ne": "Nepali",
    "nl": "Dutch", "no": "Norwegian", "pa": "Punjabi", "pl": "Polish", "ps": "Pashto",
    "pt": "Portuguese", "ro": "Romanian", "ru": "Russian", "sd": "Sindhi", "si": "Sinhala",
    "sk": "Slovak", "sl": "Slovenian", "so": "Somali", "sq": "Albanian", "sr": "Serbian",
    "su": "Sundanese", "sv": "Swedish", "sw": "Swahili", "ta": "Tamil", "te": "Telugu",
    "tg": "Tajik", "th": "Thai", "tk": "Turkmen", "tl": "Tagalog", "tr": "Turkish",
    "tt": "Tatar", "uk": "Ukrainian", "ur": "Urdu", "uz": "Uzbek", "vi": "Vietnamese",
    "xh": "Xhosa", "yo": "Yoruba", "zh": "Chinese", "zu": "Zulu", "yue": "Cantonese",
}

# ISO 639-3 / 639-2 (B and T) codes -> ISO 639-1. ElevenLabs Scribe may return either form.
_THREE_TO_ONE = {
    "afr": "af", "amh": "am", "ara": "ar", "arb": "ar", "arz": "ar", "apc": "ar", "apd": "ar",
    "ary": "ar", "acm": "ar", "afb": "ar", "ajp": "ar", "aeb": "ar", "ayl": "ar", "acq": "ar",
    "aze": "az", "azj": "az", "bel": "be", "bul": "bg", "ben": "bn", "bos": "bs", "cat": "ca",
    "ces": "cs", "cze": "cs", "cym": "cy", "wel": "cy", "dan": "da", "deu": "de", "ger": "de",
    "ell": "el", "gre": "el", "eng": "en", "spa": "es", "est": "et", "ekk": "et", "eus": "eu",
    "baq": "eu", "fas": "fa", "per": "fa", "pes": "fa", "fin": "fi", "fra": "fr", "fre": "fr",
    "gle": "ga", "glg": "gl", "guj": "gu", "hau": "ha", "heb": "he", "hin": "hi", "hrv": "hr",
    "hun": "hu", "hye": "hy", "arm": "hy", "ind": "id", "ibo": "ig", "isl": "is", "ice": "is",
    "ita": "it", "jpn": "ja", "jav": "jv", "kat": "ka", "geo": "ka", "kaz": "kk", "khm": "km",
    "kan": "kn", "kor": "ko", "kir": "ky", "ltz": "lb", "lao": "lo", "lit": "lt", "lav": "lv",
    "lvs": "lv", "mkd": "mk", "mac": "mk", "mal": "ml", "mon": "mn", "khk": "mn", "mar": "mr",
    "msa": "ms", "may": "ms", "zsm": "ms", "mlt": "mt", "mya": "my", "bur": "my", "nep": "ne",
    "npi": "ne", "nld": "nl", "dut": "nl", "nor": "no", "nob": "no", "nno": "no", "pan": "pa",
    "pol": "pl", "pus": "ps", "pbt": "ps", "por": "pt", "ron": "ro", "rum": "ro", "rus": "ru",
    "snd": "sd", "sin": "si", "slk": "sk", "slo": "sk", "slv": "sl", "som": "so", "sqi": "sq",
    "alb": "sq", "srp": "sr", "sun": "su", "swe": "sv", "swa": "sw", "swh": "sw", "tam": "ta",
    "tel": "te", "tgk": "tg", "tha": "th", "tuk": "tk", "tgl": "tl", "fil": "tl", "tur": "tr",
    "tat": "tt", "ukr": "uk", "urd": "ur", "uzb": "uz", "uzn": "uz", "vie": "vi", "xho": "xh",
    "yor": "yo", "zho": "zh", "chi": "zh", "cmn": "zh", "zul": "zu", "yue": "zh",
}

_NAME_TO_ONE = {name.lower(): code for code, name in LANGUAGE_NAMES.items() if len(code) == 2}
_NAME_TO_ONE.update({"castilian": "es", "valencian": "ca", "flemish": "nl", "mandarin": "zh",
                     "cantonese": "zh", "farsi": "fa", "moldavian": "ro", "haitian creole": "ht",
                     "filipino": "tl", "norwegian bokmal": "no", "norwegian nynorsk": "no"})


def normalize_language(value: str | None) -> str | None:
    """Return the ISO 639-1 code for ``value`` ("en", "eng", "en-US", "English" ...), or None."""
    if not value:
        return None
    raw = str(value).strip().lower().replace("_", "-")
    if not raw:
        return None
    if raw in _NAME_TO_ONE:
        return _NAME_TO_ONE[raw]
    primary = re.split(r"[-\s]", raw, maxsplit=1)[0]
    if len(primary) == 2 and primary.isalpha():
        return {"iw": "he", "in": "id", "ji": "yi", "jw": "jv"}.get(primary, primary)
    if len(primary) == 3 and primary.isalpha():
        return _THREE_TO_ONE.get(primary, primary)
    return _NAME_TO_ONE.get(primary, primary)


def language_name(code: str | None) -> str:
    if not code:
        return "the original language"
    return LANGUAGE_NAMES.get(code, code)


def is_rtl(code: str | None) -> bool:
    return bool(code) and code in RTL_CODES


def chars_per_second(code: str) -> float:
    return float(CHARS_PER_SECOND.get(code, 14))


def iso639_2(code: str) -> str:
    return ISO639_2.get(code, "und")
