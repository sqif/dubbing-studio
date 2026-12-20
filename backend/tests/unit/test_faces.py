"""Face spans -> what gets lip-synced (pure parts of app/faces.py)."""
import pytest

from app import faces
from app.faces import Span


def samples(duration, face_ranges, fps=4.0):
    times = [i / fps for i in range(int(duration * fps))]
    flags = [any(a <= t < b for a, b in face_ranges) for t in times]
    return times, flags


def test_spans_are_merged_padded_and_short_ones_dropped():
    times, flags = samples(20, [(2.0, 5.0), (5.5, 7.0), (10.0, 10.5), (15.0, 19.0)])
    spans = faces.detections_to_spans(times, flags, 0.25, duration=20.0)
    assert spans == [Span(1.8, 7.2), Span(14.8, 19.2)]  # 10.0-10.5 is 0.9 s after padding


def test_single_sample_hits_are_ignored():
    times = [i / 4 for i in range(80)]
    flags = [False] * 80
    flags[58] = True  # one false detection at 14.5 s
    assert faces.detections_to_spans(times, flags, 0.25, duration=20.0) == []
    assert faces.consecutive_only([True, False, True, True, False, True]) == [False, False, True, True, False, False]


def test_padding_is_clamped_to_the_video():
    times, flags = samples(4, [(0.0, 4.0)])
    assert faces.detections_to_spans(times, flags, 0.25, duration=4.0) == [Span(0.0, 4.0)]


def test_overlap_and_no_face_stretches():
    face_spans = [Span(0.0, 10.0), Span(20.0, 25.0)]
    lines = [(1.0, 3.0), (4.0, 9.0), (12.0, 15.0), (16.0, 18.5)]
    synced = faces.spans_overlapping(face_spans, lines)
    assert synced == [Span(0.0, 10.0)]
    stretches = faces.no_face_stretches(lines, synced)
    assert stretches == [Span(12.0, 18.5)]
    assert faces.no_face_warning(stretches[0]) == \
        "No face visible from 12.0 s to 18.5 s; audio replaced only there."
    assert faces.coverage(lines, synced) == pytest.approx(7.0 / 12.5)


def test_subtract_spans():
    assert faces.subtract_spans([(0, 10)], [(2, 3), (5, 6)]) == [Span(0, 2), Span(3, 5), Span(6, 10)]


def test_split_long_spans_cuts_in_pauses():
    lines = [(i * 5.0, i * 5.0 + 4.0) for i in range(20)]  # 4 s lines, 1 s pauses, 100 s
    parts = faces.split_long_spans([Span(0.0, 100.0)], lines, max_len=30.0)
    assert all(p.duration <= 30.0 + 1e-9 for p in parts)
    assert parts[0].end == pytest.approx(29.5)  # middle of the 29-30 s pause
    assert parts[-1].end == 100.0


def test_plan_chunks_covers_every_frame():
    chunks = faces.plan_chunks([Span(1.0, 2.0), Span(2.02, 3.0), Span(5.0, 6.0)], 25.0, 200)
    assert chunks[0] == (0, 25, False)
    assert chunks[1] == (25, 50, True)
    assert chunks[2][0] == 50 and chunks[2][2] is True  # the 1-frame gap is absorbed
    covered = [f for a, b, _ in chunks for f in range(a, b)]
    assert covered == list(range(200))


def test_missing_opencv_detector_is_reported_softly(monkeypatch):
    import cv2

    monkeypatch.delattr(cv2, "CascadeClassifier", raising=False)
    with pytest.raises(faces.FaceDetectionUnavailable):
        faces._load_cascades()
