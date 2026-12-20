"""The full mock pipeline, once per target language.

sample_30s.mp4 (six tone "lines", no face) is dubbed into ar, fr, ru, es and en on the shared
server (MOCK_SOURCE_LANGUAGE=de, so no target equals the source). Each language's job runs once
(`dub_runs` caches it); the tests below look at different parts of the same job.
"""
from __future__ import annotations

import json
import re

import pytest

import make_samples
import media_tools
from api_helpers import (
    ISO639_2,
    LANGS,
    MOCK_FILLERS,
    OFFSET_LIMIT,
    RLM,
    STAGE_ORDER,
    assert_error,
    content_disposition_filename,
    matches_mock_translation,
    mock_translation,
    parse_srt,
    parse_vtt,
    strip_bidi,
)

per_language = pytest.mark.parametrize("lang", LANGS)

INTERVAL_TOLERANCE = 0.35  # mock STT boundaries vs the fixture's speech intervals
DURATION_TOLERANCE = 0.25  # result duration vs input duration
JOB_URL_KEYS = ("original_url", "result_url", "subtitles_vtt_url", "subtitles_srt_url", "transcript_url")
METRIC_KEYS = ("lines", "max_start_offset", "max_end_offset", "mean_end_offset", "lipsync_coverage")


def _dedupe(items):
    out = []
    for item in items:
        if not out or out[-1] != item:
            out.append(item)
    return out


def _segments(entry) -> list:
    return entry.transcript.get("segments") or []


def _brief(segments) -> str:
    keys = ("index", "speaker", "start", "end", "dub_start", "dub_end", "start_offset",
            "end_offset", "source_text", "translated_text")
    return json.dumps([{k: s.get(k) for k in keys} for s in segments], ensure_ascii=False, indent=1)


@per_language
def test_upload_returns_a_queued_job(dub_runs, lang):
    entry = dub_runs(lang)
    entry.job  # noqa: B018  (raises if the run itself failed)
    created = entry.run.created
    assert created.get("status") == "queued", created
    assert created.get("stage") == "queued", created
    assert created.get("target_language") == lang, created
    assert created.get("filename") == make_samples.SAMPLE_MP4, created
    assert created.get("error") is None, created
    assert created.get("original_url"), created
    assert isinstance(created.get("progress"), (int, float)) and 0 <= created["progress"] <= 1, created


@per_language
def test_job_completes_with_expected_metadata(dub_runs, lang):
    job = dub_runs(lang).require_completed()
    assert job.get("stage") == "completed", job
    assert job.get("progress") == pytest.approx(1.0, abs=1e-6), job
    assert job.get("error") is None, job
    assert job.get("source_language") == "de", "MOCK_SOURCE_LANGUAGE=de must be the detected language"
    assert job.get("target_language") == lang
    assert job.get("rtl") is (lang == "ar")
    assert job.get("filename") == make_samples.SAMPLE_MP4
    assert job.get("duration_sec") == pytest.approx(make_samples.SAMPLE_DURATION, abs=DURATION_TOLERANCE)
    assert (job.get("width"), job.get("height")) == (make_samples.WIDTH, make_samples.HEIGHT)
    assert job.get("speakers") == 2, "6 mock lines -> speakers S1 and S2"
    missing = [k for k in JOB_URL_KEYS if not job.get(k)]
    assert not missing, f"completed job lacks {missing}"
    assert isinstance(job.get("warnings"), list)
    metrics = job.get("metrics") or {}
    missing = [k for k in METRIC_KEYS if k not in metrics]
    assert not missing, f"metrics lacks {missing}: {metrics}"


@per_language
def test_progress_never_decreases_and_stages_follow_contract_order(dub_runs, lang):
    entry = dub_runs(lang)
    entry.require_completed()
    obs = entry.run.observations
    progress = [o.progress for o in obs]
    assert all(isinstance(p, (int, float)) and 0 <= p <= 1 for p in progress), progress
    backwards = [(a, b) for a, b in zip(progress, progress[1:]) if b < a - 1e-9]
    assert not backwards, f"progress went backwards {backwards}; all observed: {progress}"
    stages = [o.stage for o in obs]
    unknown = sorted({s for s in stages if s not in STAGE_ORDER})
    assert not unknown, f"stages not in the contract: {unknown}"
    order = [STAGE_ORDER.index(s) for s in stages]
    assert order == sorted(order), f"stages out of contract order: {_dedupe(stages)}"
    assert stages[-1] == "completed"
    statuses = _dedupe(o.status for o in obs)
    allowed = ["queued", "processing", "completed"]
    assert all(s in allowed for s in statuses), statuses
    assert [allowed.index(s) for s in statuses] == sorted(allowed.index(s) for s in statuses), statuses


@per_language
def test_transcript_lines_match_the_speech_intervals(dub_runs, lang):
    entry = dub_runs(lang)
    entry.require_completed()
    t = entry.transcript
    assert t.get("source_language") == "de"
    assert t.get("target_language") == lang
    assert t.get("rtl") is (lang == "ar")
    segments = _segments(entry)
    expected = make_samples.SPEECH_INTERVALS
    assert len(segments) == len(expected), \
        f"expected {len(expected)} lines at {list(expected)}, got:\n{_brief(segments)}"
    problems = []
    for i, (seg, (start, end)) in enumerate(zip(segments, expected)):
        if seg.get("index") != i:
            problems.append(f"line {i}: index {seg.get('index')}")
        if abs(seg["start"] - start) > INTERVAL_TOLERANCE or abs(seg["end"] - end) > INTERVAL_TOLERANCE:
            problems.append(f"line {i}: {seg['start']:.2f}-{seg['end']:.2f} s, fixture {start}-{end} s")
    assert not problems, "\n".join(problems) + "\n" + _brief(segments)


@per_language
def test_dubbed_lines_start_and_end_within_0_3_s(dub_runs, lang):
    entry = dub_runs(lang)
    job = entry.require_completed()
    segments = _segments(entry)
    assert segments
    problems = []
    for seg in segments:
        i, so, eo = seg.get("index"), seg.get("start_offset"), seg.get("end_offset")
        if so is None or eo is None or so > OFFSET_LIMIT or eo > OFFSET_LIMIT:
            problems.append(f"line {i}: start_offset={so} end_offset={eo} (limit {OFFSET_LIMIT} s)")
            continue
        if abs(so - abs(seg["dub_start"] - seg["start"])) > 0.011:
            problems.append(f"line {i}: start_offset {so} != |dub_start - start|")
        if abs(eo - abs(seg["dub_end"] - seg["end"])) > 0.011:
            problems.append(f"line {i}: end_offset {eo} != |dub_end - end|")
    assert not problems, "\n".join(problems) + "\n" + _brief(segments)
    metrics = job["metrics"]
    assert metrics["lines"] == len(segments)
    assert metrics["max_end_offset"] <= OFFSET_LIMIT, metrics
    assert metrics["max_start_offset"] <= OFFSET_LIMIT, metrics
    assert metrics["max_end_offset"] == pytest.approx(max(s["end_offset"] for s in segments), abs=0.011)
    assert metrics["max_start_offset"] == pytest.approx(max(s["start_offset"] for s in segments), abs=0.011)


@per_language
def test_translations_and_speakers_follow_the_mock_rules(dub_runs, lang):
    entry = dub_runs(lang)
    job = entry.require_completed()
    segments = _segments(entry)
    numbers, problems = [], []
    for seg in segments:
        m = re.fullmatch(r"Line (\d+)", (seg.get("source_text") or "").strip())
        if not m:
            problems.append(f"line {seg.get('index')}: source_text {seg.get('source_text')!r} is not 'Line N'")
            continue
        n = int(m.group(1))
        numbers.append(n)
        want = mock_translation(lang, n)
        got = strip_bidi(seg.get("translated_text") or "")
        if not matches_mock_translation(lang, n, got):
            problems.append(f"line {seg.get('index')}: translated {got!r}, mock gives {want!r} "
                            f"optionally followed by ' {MOCK_FILLERS[lang]}' fillers")
        speaker = "S2" if n % 2 == 1 else "S1"  # S2 for odd N once there are >= 4 lines
        if seg.get("speaker") != speaker:
            problems.append(f"line {seg.get('index')} (N={n}): speaker {seg.get('speaker')}, expected {speaker}")
    assert not problems, "\n".join(problems)
    assert numbers and numbers[0] in (0, 1) and numbers == list(range(numbers[0], numbers[0] + len(numbers))), \
        f"line numbers should count up from 1: {numbers}"
    assert job.get("speakers") == 2


@per_language
def test_result_mp4_keeps_resolution_fps_and_has_audio_and_subtitle_tracks(dub_runs, lang):
    entry = dub_runs(lang)
    entry.require_completed()
    src = media_tools.probe(entry.source)
    res = media_tools.probe(entry.result_path)
    assert res.has_video, "result has no video stream"
    assert (res.width, res.height) == (src.width, src.height)
    assert res.fps == pytest.approx(src.fps, abs=0.01), f"fps {res.fps} vs input {src.fps}"
    assert abs(res.duration - src.duration) <= DURATION_TOLERANCE, \
        f"duration {res.duration:.3f} s vs input {src.duration:.3f} s"
    assert any(a.codec_name == "aac" for a in res.audio_streams), \
        f"no AAC audio stream: {[a.codec_name for a in res.audio_streams]}"
    assert res.subtitle_streams, "no soft subtitle track in the result"
    tags = {s.language for s in res.subtitle_streams}
    assert tags & ISO639_2[lang], f"subtitle language tags {tags}, expected one of {ISO639_2[lang]}"


@per_language
def test_subtitle_files_carry_the_translation_and_rtl_marks(dub_runs, lang):
    entry = dub_runs(lang)
    job = entry.require_completed()
    client = entry.server.client
    expected = [strip_bidi(s["translated_text"]) for s in _segments(entry)]
    for url_key, parser in (("subtitles_vtt_url", parse_vtt), ("subtitles_srt_url", parse_srt)):
        r = client.get(job[url_key])
        assert r.status_code == 200, f"{job[url_key]} -> {r.status_code}: {r.text[:300]}"
        try:
            text = r.content.decode("utf-8")
        except UnicodeDecodeError:
            pytest.fail(f"{job[url_key]} is not UTF-8")
        cues = parser(text)
        assert len(cues) >= len(expected), f"{url_key}: {len(cues)} cues for {len(expected)} lines"
        lines = [line.strip(" \t") for cue in cues for line in cue if line.strip()]
        if lang == "ar":
            bad = [line for line in lines if not (line.startswith(RLM) and line.endswith(RLM))]
            assert not bad, f"{url_key}: Arabic cue lines must start and end with U+200F: {bad!r}"
        else:
            bad = [line for line in lines if RLM in line]
            assert not bad, f"{url_key}: unexpected U+200F in a left-to-right language: {bad!r}"
        joined = " ".join(strip_bidi(line) for line in lines)
        missing = [t for t in expected if t not in joined]
        assert not missing, f"{url_key}: translated lines missing from the cues: {missing}"


@per_language
def test_warns_that_no_face_was_visible_and_skips_lipsync(dub_runs, lang):
    job = dub_runs(lang).require_completed()
    warnings = job.get("warnings") or []
    assert any("face" in str(w).lower() for w in warnings), \
        f"testsrc2 has no face: a warning should say so, got {warnings}"
    assert job["metrics"]["lipsync_coverage"] == pytest.approx(0.0, abs=1e-9)


@per_language
def test_download_header_and_range_requests(dub_runs, lang):
    entry = dub_runs(lang)
    job = entry.require_completed()
    client = entry.server.client
    with client.stream("GET", job["result_url"], params={"download": "1"}) as r:
        assert r.status_code == 200
        disposition = r.headers.get("content-disposition", "")
        content_type = r.headers.get("content-type", "")
    assert disposition.lower().startswith("attachment"), f"Content-Disposition: {disposition!r}"
    filename = content_disposition_filename(disposition)
    assert filename and filename.endswith(f"_{lang}.mp4"), f"filename {filename!r}"
    assert filename == f"{entry.source.stem}_{lang}.mp4", f"filename {filename!r}"
    assert content_type.startswith("video/mp4"), f"Content-Type: {content_type!r}"

    data = entry.result_path.read_bytes()
    r = client.get(job["result_url"], headers={"Range": "bytes=0-1023"})
    assert r.status_code == 206, f"Range on /result -> {r.status_code}"
    assert r.content == data[:1024]
    assert r.headers.get("content-range", "").replace(" ", "") == f"bytes0-1023/{len(data)}", r.headers
    r = client.get(job["result_url"], headers={"Range": f"bytes={len(data) - 100}-"})
    assert r.status_code == 206 and r.content == data[-100:], "open-ended Range on /result"

    r = client.get(job["original_url"], headers={"Range": "bytes=0-99"})
    assert r.status_code == 206, f"Range on /original -> {r.status_code}"
    assert r.content == entry.source.read_bytes()[:100]


@per_language
def test_result_is_not_ready_before_completion(dub_runs, lang):
    entry = dub_runs(lang)
    entry.job  # noqa: B018
    if entry.run.not_ready is None:
        pytest.skip("the job was already completed in the upload response")
    assert_error(entry.run.not_ready, 409, "RESULT_NOT_READY")
