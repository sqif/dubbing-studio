"""Stage weights and the overall progress number (0-1, never decreasing)."""
from __future__ import annotations

# From docs/API_CONTRACT.md. They add up to 1.0.
STAGE_WEIGHTS: dict[str, float] = {
    "extracting_audio": 0.03,
    "separating_audio": 0.10,
    "transcribing": 0.12,
    "translating": 0.08,
    "generating_voice": 0.25,
    "syncing_lips": 0.37,
    "merging": 0.05,
}
PIPELINE_STAGES: tuple[str, ...] = tuple(STAGE_WEIGHTS)
ALL_STAGES: tuple[str, ...] = ("queued", *PIPELINE_STAGES, "completed", "failed")


def _clamp01(value: float) -> float:
    if value != value:  # NaN
        return 0.0
    return max(0.0, min(1.0, float(value)))


def stage_offset(stage: str) -> float:
    """Overall progress at the moment ``stage`` starts."""
    total = 0.0
    for name in PIPELINE_STAGES:
        if name == stage:
            return total
        total += STAGE_WEIGHTS[name]
    return total


def overall_progress(stage: str, stage_progress: float) -> float:
    if stage == "completed":
        return 1.0
    if stage not in STAGE_WEIGHTS:
        return 0.0
    value = stage_offset(stage) + STAGE_WEIGHTS[stage] * _clamp01(stage_progress)
    return round(min(1.0, value), 4)


class ProgressTracker:
    """Keeps overall progress monotonic even if a caller reports a lower stage_progress."""

    def __init__(self) -> None:
        self.value = 0.0

    def update(self, stage: str, stage_progress: float) -> float:
        self.value = max(self.value, overall_progress(stage, stage_progress))
        return self.value
