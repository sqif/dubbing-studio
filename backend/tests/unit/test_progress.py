"""Stage weights and monotonic overall progress (app/progress.py)."""
import pytest

from app.progress import PIPELINE_STAGES, STAGE_WEIGHTS, ProgressTracker, overall_progress, stage_offset


def test_weights_match_the_contract():
    assert STAGE_WEIGHTS == {"extracting_audio": 0.03, "separating_audio": 0.10, "transcribing": 0.12,
                             "translating": 0.08, "generating_voice": 0.25, "syncing_lips": 0.37,
                             "merging": 0.05}
    assert sum(STAGE_WEIGHTS.values()) == pytest.approx(1.0)


def test_overall_progress():
    assert overall_progress("extracting_audio", 0.0) == 0.0
    assert overall_progress("transcribing", 0.5) == pytest.approx(0.03 + 0.10 + 0.06)
    assert overall_progress("merging", 1.0) == pytest.approx(1.0)
    assert overall_progress("completed", 0.0) == 1.0
    assert overall_progress("queued", 0.7) == 0.0
    assert stage_offset("syncing_lips") == pytest.approx(0.58)


def test_progress_never_goes_backwards():
    tracker = ProgressTracker()
    values = []
    for stage in PIPELINE_STAGES:
        for p in (0.0, 0.6, 0.3, 1.0):
            values.append(tracker.update(stage, p))
    assert values == sorted(values)
    assert values[-1] == pytest.approx(1.0)
