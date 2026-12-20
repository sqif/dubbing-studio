"""Words -> subtitle-sized lines (app/segments.py)."""
from app.segments import Word, build_segments, join_words, mock_segments, speaker_labels


def words(spec, speaker=None):
    return [Word(t, a, b, speaker) for t, a, b in spec]


def test_join_words_has_no_space_before_punctuation():
    assert join_words(["Hello", ",", "world", "!"]) == "Hello, world!"
    assert join_words(["مرحبا", "،", "كيف", "حالك", "؟"]) == "مرحبا، كيف حالك؟"


def test_splits_on_sentence_end_pause_and_speaker():
    ws = words([("Hello", 0.0, 0.4), ("there.", 0.45, 0.8), ("How", 0.85, 1.0), ("are", 1.05, 1.2),
                ("you", 1.25, 1.4), ("doing", 2.2, 2.5), ("today", 2.55, 2.9)], "a")
    ws[-1].speaker = "b"
    segs = build_segments(ws)
    assert [s.text for s in segs] == ["Hello there.", "How are you", "doing", "today"]
    assert [s.speaker for s in segs] == ["S1", "S1", "S1", "S2"]
    assert segs[0].start == 0.0 and segs[0].end == 0.8
    assert [s.index for s in segs] == [0, 1, 2, 3]


def test_abbreviations_do_not_end_a_sentence():
    segs = build_segments(words([("Mr.", 0.0, 0.2), ("Smith", 0.25, 0.6), ("came.", 0.65, 1.0)]))
    assert [s.text for s in segs] == ["Mr. Smith came."]


def test_long_lines_are_split_under_the_cap():
    ws = [Word(f"w{i}", i * 0.5, i * 0.5 + 0.45) for i in range(40)]  # 20 s, no punctuation
    ws[15] = Word("w15,", 7.5, 7.95)
    segs = build_segments(ws, max_len=12.0)
    assert len(segs) >= 2
    assert all(s.duration <= 12.0 for s in segs)
    assert segs[0].text.endswith("w15,")


def test_drops_lines_without_letters_and_empty_input():
    assert build_segments([]) == []
    assert build_segments(words([("...", 0.0, 0.5)])) == []


def test_speaker_labels_use_natural_order():
    assert speaker_labels(["speaker_10", "speaker_2", "speaker_2"]) == {"speaker_2": "S1", "speaker_10": "S2"}


def test_mock_segments_follow_the_contract():
    three = mock_segments([(1.0, 2.0), (3.0, 4.0), (5.0, 6.0)])
    assert [s.text for s in three] == ["Line 1", "Line 2", "Line 3"]
    assert {s.speaker for s in three} == {"S1"}
    six = mock_segments([(i, i + 0.5) for i in range(6)])
    assert [s.speaker for s in six] == ["S2", "S1", "S2", "S1", "S2", "S1"]
