"""Self-check of the sample media, without the backend: if these fail, the other failures are
about the fixtures, not the app."""
from __future__ import annotations

import make_samples
import media_tools
from test_background_audio import LOW_BAND


def test_samples_match_the_mock_pipeline_assumptions(media):
    problems = make_samples.verify_samples(media)
    assert not problems, "\n".join(problems)


def test_background_is_below_the_mock_silence_threshold_after_the_band_split(media):
    edges = [0.0] + [v for iv in make_samples.SPEECH_INTERVALS for v in iv] + [make_samples.SAMPLE_DURATION]
    for a, b in zip(edges[0::2], edges[1::2]):
        peak = media_tools.max_volume(media.sample_mp4, a + 0.05, b - 0.05, "highpass=f=300")
        # measured -41.9 dBFS with FFmpeg 9.1: ~12 dB below the -30 dB mock threshold
        assert peak < make_samples.MOCK_NOISE_DB - 6, f"gap {a}-{b} s: voice-stem peak {peak} dBFS"


def test_background_level_used_by_the_background_test(media):
    level = media_tools.mean_volume(media.sample_mp4, *make_samples.BACKGROUND_ONLY_WINDOW, filters=LOW_BAND)
    assert -33 < level < -27, f"110 Hz background through LOW_BAND: {level} dBFS (expected about -30)"


def test_upload_fixtures_have_the_right_shape(media, text_media):
    assert media.sample_mp4.stat().st_size > 1.5 * 1024 * 1024  # bigger than MAX_UPLOAD_MB=1
    assert media_tools.probe(media.long_12s).duration > 10  # longer than MAX_DURATION_SEC=10
    assert not media_tools.probe(media.no_audio).has_audio
    assert text_media.fake_mp4.read_bytes().startswith(b"Not really an MP4")
