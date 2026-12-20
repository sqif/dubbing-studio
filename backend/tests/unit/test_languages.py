from app.languages import LANGUAGES, chars_per_second, is_rtl, iso639_2, normalize_language


def test_language_list():
    assert [lang["code"] for lang in LANGUAGES] == ["ar", "fr", "ru", "es", "en"]
    assert [lang["code"] for lang in LANGUAGES if lang["rtl"]] == ["ar"]


def test_normalize_language():
    for raw, code in [("en", "en"), ("eng", "en"), ("en-US", "en"), ("English", "en"), ("ara", "ar"),
                      ("arb", "ar"), ("fra", "fr"), ("fre", "fr"), ("rus", "ru"), ("spa", "es"),
                      ("es_419", "es"), ("deu", "de"), (None, None), ("", None)]:
        assert normalize_language(raw) == code, raw


def test_helpers():
    assert is_rtl("ar") and not is_rtl("fr") and not is_rtl(None)
    assert iso639_2("ar") == "ara" and iso639_2("es") == "spa" and iso639_2("xx") == "und"
    assert chars_per_second("ru") == 13 and chars_per_second("de") == 14
