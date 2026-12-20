"""A QuickTime .mov upload goes through the same pipeline and comes back as MP4."""
from __future__ import annotations

import pytest

import make_samples
import media_tools
from api_helpers import content_disposition_filename

LANG = "ru"


def test_mov_upload_completes_and_returns_an_mp4(dub_runs):
    entry = dub_runs(LANG, video="mov")
    job = entry.require_completed()
    assert job.get("filename") == make_samples.SAMPLE_MOV
    assert job.get("source_language") == "de"
    assert len(entry.transcript.get("segments") or []) == len(make_samples.SPEECH_INTERVALS)

    src = media_tools.probe(entry.source)
    res = media_tools.probe(entry.result_path)
    assert (res.width, res.height) == (src.width, src.height)
    assert res.fps == pytest.approx(src.fps, abs=0.01)
    assert abs(res.duration - src.duration) <= 0.25
    brand = ((res.raw.get("format") or {}).get("tags") or {}).get("major_brand", "")
    assert brand.strip() != "qt", f"result should be an MP4, major_brand is {brand!r}"

    with entry.server.client.stream("GET", job["result_url"], params={"download": "1"}) as r:
        assert r.status_code == 200
        filename = content_disposition_filename(r.headers.get("content-disposition"))
    assert filename == f"{entry.source.stem}_{LANG}.mp4", filename
