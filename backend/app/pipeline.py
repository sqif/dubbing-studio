"""The dubbing pipeline for one job.

extract audio -> separate voice/background -> speech-to-text -> translate -> TTS fitted to each
line's time slot -> mix with the background -> find faces -> lip-sync the face spans -> stitch
and mux the final MP4 (+ subtitles). Progress, warnings and errors go to the job store.
"""
from __future__ import annotations

import itertools
import json
import logging
import os
import shutil
import threading
import traceback
from fractions import Fraction
from pathlib import Path

import numpy as np

from . import audio, faces, media, subtitles, timing, voice_match
from .config import Settings
from .errors import DubbingError, brief_message
from .languages import is_rtl, iso639_2, language_name, normalize_language
from .providers import Providers, build_providers
from .providers.base import TranslationLine
from .queue import JobStore
from .segments import Segment, build_segments, renumber

log = logging.getLogger(__name__)

SR = audio.SR
CLONE_MIN_SEC = 10.0
CLONE_MAX_SEC = 90.0


def _short(text: str, limit: int = 200) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _speaker_key(label: str) -> tuple:
    digits = "".join(ch for ch in label if ch.isdigit())
    return (int(digits) if digits else 0, label)


class _ThreadFilter(logging.Filter):
    def __init__(self, ident: int) -> None:
        super().__init__()
        self.ident = ident

    def filter(self, record: logging.LogRecord) -> bool:
        return record.thread == self.ident


def _write_text(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))  # UTF-8, no BOM, "\n" line ends on every OS
    return path


class JobRunner:
    def __init__(self, job_id: str, store: JobStore, settings: Settings) -> None:
        self.job_id = job_id
        self.store = store
        self.settings = settings

    # --- progress ------------------------------------------------------------------------
    def progress(self, stage: str, fraction: float, message: str | None = None) -> None:
        self.store.update_progress(self.job_id, stage, fraction, message)

    def warn(self, text: str) -> None:
        log.info("warning: %s", text)
        self.store.add_warning(self.job_id, text)

    # --- entry point ---------------------------------------------------------------------
    def run(self) -> None:
        job = self.store.get(self.job_id)
        if job is None:
            return
        job_dir = self.settings.jobs_dir / self.job_id
        work = job_dir / "work"
        work.mkdir(parents=True, exist_ok=True)

        handler = logging.FileHandler(job_dir / "job.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler.setLevel(logging.DEBUG)
        handler.addFilter(_ThreadFilter(threading.get_ident()))
        app_logger = logging.getLogger("app")
        if app_logger.getEffectiveLevel() > logging.INFO:
            app_logger.setLevel(logging.INFO)
        app_logger.addHandler(handler)

        providers: Providers | None = None
        try:
            log.info("job %s: %s -> %s", self.job_id, job["filename"], job["target_language"])
            self.progress("extracting_audio", 0.0, "Starting")
            providers = build_providers(self.settings, self.job_id)  # MISSING_API_KEY up front
            log.info("providers: %s", providers.names)
            self._run(job, job_dir, work, providers)
        except DubbingError as exc:
            log.warning("job failed: %s: %s", exc.code, exc.message)
            self.store.fail(self.job_id, exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001 - every failure must reach the job row
            log.error("job crashed:\n%s", traceback.format_exc())
            self.store.fail(
                self.job_id, "INTERNAL_ERROR",
                f"Processing failed unexpectedly ({type(exc).__name__}: {_short(exc)}). "
                "Details are in job.log in the job folder.",
            )
        finally:
            if providers is not None:
                try:
                    providers.tts.cleanup()
                except Exception:  # noqa: BLE001
                    log.exception("cleaning up voices failed")
            app_logger.removeHandler(handler)
            handler.close()

    # --- the steps -----------------------------------------------------------------------
    def _run(self, job: dict, job_dir: Path, work: Path, providers: Providers) -> None:
        target = job["target_language"]
        input_path = job_dir / job["input_name"]
        media.require_ffmpeg()
        duration = float(job.get("duration_sec") or 0) or media.media_duration(input_path)
        width, height = int(job["width"]), int(job["height"])
        fps_str = job.get("fps_str") or "25/1"
        n_samples = max(1, int(round(duration * SR)))

        # 1. audio
        self.progress("extracting_audio", 0.1, "Extracting the audio")
        audio_wav = media.extract_audio(input_path, work / "audio.wav")
        self.progress("extracting_audio", 1.0)

        # 2. voice / background
        self.progress("separating_audio", 0.0, "Separating the voice from the background sound")
        sep = providers.separation.separate(audio_wav, work)
        for text in sep.warnings:
            self.warn(text)
        self.progress("separating_audio", 1.0)

        # 3. speech-to-text
        self.progress("transcribing", 0.0, "Transcribing the speech")
        stt = providers.stt.transcribe(sep.voice, work)
        segments: list[Segment] = (renumber(stt.segments) if stt.segments is not None
                                   else build_segments(stt.words))
        segments = renumber([s for s in segments if s.start < duration and s.end > s.start])
        if not segments:
            raise DubbingError("NO_SPEECH",
                               "No speech was found in the video's audio, so there is nothing to translate.")
        source = normalize_language(stt.language)
        speakers = sorted({s.speaker for s in segments}, key=_speaker_key)
        self.store.update_fields(self.job_id, source_language=source, speakers=len(speakers))
        log.info("transcript: %d lines, %d speakers, language %s (raw %r)",
                 len(segments), len(speakers), source, stt.language)
        if source and source == target:
            raise DubbingError(
                "SAME_LANGUAGE",
                f"The video is already in {language_name(target)}. Pick a different target language.",
            )
        n = len(segments)
        self.progress("transcribing", 1.0,
                      f"Found {n} line{'s' if n != 1 else ''} from {len(speakers)} "
                      f"speaker{'s' if len(speakers) != 1 else ''} ({language_name(source)})")

        # 4. translation
        self.progress("translating", 0.0, f"Translating {n} lines into {language_name(target)}")
        lines_in = [
            TranslationLine(index=s.index, speaker=s.speaker, text=s.text, seconds=s.duration,
                            max_chars=timing.char_budget(s.duration, target))
            for s in segments
        ]
        translations = providers.translation.translate(lines_in, source, target)
        if len(translations) != n:
            raise DubbingError("PROVIDER_ERROR", "The translation did not return one line per line.")
        self.progress("translating", 1.0)

        # 5. voices + timing fit
        records, dub = self._generate_voice(providers, segments, translations, speakers, sep.voice,
                                            work, target, duration, n_samples)
        transcript = {"source_language": source, "target_language": target, "rtl": is_rtl(target),
                      "segments": records}
        _write_text(job_dir / "transcript.json", json.dumps(transcript, ensure_ascii=False, indent=1))

        self.progress("generating_voice", 0.93, "Mixing the new voice with the background sound")
        voice_ref = audio.load(sep.voice, SR, 1)
        regions = [(r["start"], r["end"]) for r in records if r["dub_end"] is not None]
        dub *= audio.loudness_gain(dub, voice_ref, regions)
        del voice_ref
        background = audio.load(sep.background, SR, 2) if sep.background else None
        mixed = audio.peak_normalize(audio.mix(dub, background, n_samples))
        mix_wav = audio.save_wav(work / "mix.wav", mixed)
        del background, mixed
        self.progress("generating_voice", 1.0)
        providers.tts.cleanup()  # delete cloned voices as soon as they're no longer needed

        # 6. faces + lip-sync
        voiced = [(r["dub_start"], r["dub_end"]) for r in records if r["dub_end"] is not None]
        video_for_mux, copy_video, synced_spans = input_path, job.get("video_codec") == "h264", []
        self.progress("syncing_lips", 0.0, "Looking for faces")
        if providers.lipsync is None:
            self.warn("Lip-sync is turned off (LIPSYNC_PROVIDER=none), so only the audio was replaced.")
        else:
            try:
                times, flags = faces.detect_faces(
                    input_path, width, height, duration,
                    progress=lambda f: self.progress("syncing_lips", 0.15 * f, "Looking for faces"),
                )
            except faces.FaceDetectionUnavailable as exc:
                log.warning("face detection unavailable: %s", exc)
                self.warn("Face detection is not available on the server, so lip-sync was skipped "
                          "and only the audio was replaced.")
                times, flags = None, None
            face_spans = (faces.detections_to_spans(times, flags, 1.0 / faces.SAMPLE_FPS,
                                                    duration=duration) if times is not None else [])
            log.info("face spans: %s", [(round(s.start, 2), round(s.end, 2)) for s in face_spans])
            if times is None:
                pass
            elif not face_spans:
                self.warn(faces.NO_FACES_WARNING)
            else:
                sync_spans = faces.spans_overlapping(face_spans, voiced)
                for stretch in faces.no_face_stretches(voiced, sync_spans):
                    self.warn(faces.no_face_warning(stretch))
                if sync_spans:
                    video_for_mux, synced_spans = self._lipsync(
                        providers, input_path, work, dub, sync_spans, voiced, width, height,
                        fps_str, duration)
                    copy_video = True
        coverage = faces.coverage(voiced, synced_spans)
        self.progress("syncing_lips", 1.0)

        # 7. subtitles + final MP4
        self.progress("merging", 0.0, "Merging video, audio and subtitles")
        cues = subtitles.build_cues(records, target)
        srt_path = _write_text(job_dir / "subtitles.srt", subtitles.to_srt(cues))
        _write_text(job_dir / "subtitles.vtt", subtitles.to_vtt(cues))
        burn_name = None
        if job.get("burn_subtitles") and cues:
            shutil.copyfile(srt_path, work / "burn.srt")
            burn_name = "burn.srt"
        part = job_dir / "result.part.mp4"
        media.mux_final(
            video_for_mux, mix_wav, part,
            copy_video=copy_video, width=width, height=height,
            soft_subtitles=srt_path if (job.get("subtitles") and cues) else None,
            burn_subtitles_name=burn_name, language3=iso639_2(target), cwd=work,
        )
        os.replace(part, job_dir / "result.mp4")
        metrics = timing.summarize_metrics(records, coverage)
        log.info("metrics: %s", metrics)
        self.store.complete(self.job_id, metrics)
        self._cleanup(work)

    def _generate_voice(self, providers: Providers, segments: list[Segment], translations: list[str],
                        speakers: list[str], voice_path: Path, work: Path, target: str,
                        duration: float, n_samples: int) -> tuple[list[dict], np.ndarray]:
        n = len(segments)
        self.progress("generating_voice", 0.0, "Preparing the voices")
        samples: dict[str, Path] = {}
        profiles: dict[str, voice_match.VoiceProfile] = {}
        real_tts = providers.names["tts"] != "mock"
        stem: np.ndarray | None = None
        speaker_rms: dict[str, float] = {}
        if self.settings.pitch_match and real_tts:
            stem = audio.load(voice_path, SR, 1)
            for spk in speakers:
                speaker_rms[spk] = audio.rms_in(stem, [(s.start, s.end) for s in segments if s.speaker == spk])
                prof = voice_match.speaker_profile(
                    stem, [(s.start, s.end) for s in segments if s.speaker == spk], SR)
                if prof is not None:
                    profiles[spk] = prof
                    log.info("voice profile %s: %s", spk, prof.to_dict())
        if self.settings.voice_cloning and real_tts:
            voice_stem = audio.load(voice_path, SR, 1)
            for spk in speakers:
                regions = [(s.start, s.end) for s in segments if s.speaker == spk]
                if sum(b - a for a, b in regions) >= CLONE_MIN_SEC:
                    clip = audio.speaker_sample(voice_stem, regions, max_sec=CLONE_MAX_SEC)
                    wav = audio.save_wav(work / f"voice_sample_{spk}.wav", clip)
                    samples[spk] = media.convert_audio(
                        wav, work / f"voice_sample_{spk}.mp3", sample_rate=44100, channels=1,
                        codec_args=["-c:a", "libmp3lame", "-b:a", "192k"])
                else:
                    self.warn(f"{spk} speaks for less than 10 seconds, so a stock voice was used "
                              "instead of a clone of their voice.")
            del voice_stem
        for text in providers.tts.prepare_voices(speakers, samples, target, profiles=profiles):
            self.warn(text)
        # The original voice of each line: its pitch and loudness are copied onto the dub.
        line_targets: dict[int, voice_match.VoiceProfile | None] = {}
        line_rms: dict[int, float] = {}
        if stem is not None:
            for seg in segments:
                a, b = int(seg.start * SR), int(seg.end * SR)
                line_targets[seg.index] = voice_match.profile(stem[a:b], SR)
                line_rms[seg.index] = audio.rms_in(stem, [(seg.start, seg.end)])
            del stem

        tts_dir = work / "tts"
        tts_dir.mkdir(exist_ok=True)
        counter = itertools.count()
        native = providers.tts.speed_range if providers.tts.supports_speed else None
        dub = np.zeros(n_samples, dtype=np.float32)
        records: list[dict] = []
        for i, (seg, text) in enumerate(zip(segments, translations)):
            self.progress("generating_voice", 0.05 + 0.85 * i / n, f"Generating voice: line {i + 1} of {n}")
            record = {
                "index": seg.index, "speaker": seg.speaker, "start": seg.start, "end": seg.end,
                "source_text": seg.text, "translated_text": text, "dub_start": None,
                "dub_end": None, "start_offset": None, "end_offset": None, "tempo": None,
            }
            records.append(record)
            if not text.strip():
                self.warn(f"Line {i + 1} ({seg.start:.1f} s) has no translation and was left silent.")
                continue
            next_start = segments[i + 1].start if i + 1 < n else None
            if hasattr(providers.tts, "line_context"):
                providers.tts.line_context = (translations[i - 1] if i > 0 else None,
                                              translations[i + 1] if i + 1 < n else None)
            room = timing.room_for_line(seg.start, seg.end, next_start, duration)

            def synthesize(line_text: str, speed: float, _seg: Segment = seg) -> np.ndarray:
                path = tts_dir / f"line_{_seg.index:04d}_{next(counter)}.{providers.tts.file_extension}"
                providers.tts.synthesize(line_text, _seg.speaker, target, path, speed=speed)
                clip = audio.trim_silence(audio.load(path, SR, 1))
                spk = _seg.speaker
                if spk in profiles and providers.tts.uses_stock_voice(spk):
                    produced = voice_match.profile(clip, SR)
                    target_line = line_targets.get(_seg.index)
                    # "fixed" (default): every line goes to the speaker's average pitch, so it stays constant;
                    # "line": this line's own pitch when it can be measured
                    follow_line = self.settings.pitch_mode == "line"
                    target_prof = (target_line if follow_line and target_line is not None and target_line.voiced_frames >= 15
                                   else profiles[spk])
                    ratio = voice_match.shift_ratio(target_prof, produced) if produced else None
                    if produced:
                        log.info("pitch match line %d: voice %.0f Hz -> original %.0f Hz (ratio %s)",
                                 _seg.index, produced.f0, target_prof.f0, ratio)
                    if ratio:
                        k = next(counter)
                        src = audio.save_wav(tts_dir / f"pitch_{k}_in.wav", clip)
                        out = voice_match.pitch_shift(src, tts_dir / f"pitch_{k}_out.wav", ratio, SR)
                        clip = audio.load(out, SR, 1)
                # loudness: quiet lines stay quiet, loud lines stay loud (overall level is set later)
                ref_rms, got_rms = speaker_rms.get(spk, 0.0), float(np.sqrt(np.mean(clip ** 2))) if len(clip) else 0.0
                if ref_rms > 1e-5 and got_rms > 1e-5 and _seg.index in line_rms:
                    rel = max(0.5, min(2.0, line_rms[_seg.index] / ref_rms))
                    clip = (clip * (0.1 * rel / got_rms)).astype(np.float32)
                return clip

            def change_tempo(clip: np.ndarray, tempo: float) -> np.ndarray:
                k = next(counter)
                src = audio.save_wav(tts_dir / f"stretch_{k}_in.wav", clip)
                out = media.time_stretch(src, tts_dir / f"stretch_{k}_out.wav", tempo)
                return audio.load(out, SR, 1)

            fit = timing.fit_line(
                text, seg.duration, room,
                synthesize=synthesize,
                duration_of=audio.duration,
                change_tempo=change_tempo,
                shorten=lambda t, m, _seg=seg: providers.translation.shorten(t, m, target, source_text=_seg.text),
                expand=lambda t, m, _seg=seg: providers.translation.expand(t, m, target, source_text=_seg.text),
                trim_to=audio.trim_to,
                language=target,
                native_speed=native,
            )
            log.info("line %d [%s] %.2f-%.2f slot %.2fs room %.2fs -> %.2fs tempo %.3f rewrites %d %s",
                     i + 1, seg.speaker, seg.start, seg.end, seg.duration, room, fit.duration,
                     fit.tempo, fit.rewrites, "; ".join(fit.steps))
            if fit.duration < 0.05:
                self.warn(f"Line {i + 1} ({seg.start:.1f} s) produced no audible speech and was left silent.")
                continue
            used_start, used_end = audio.place(dub, fit.clip, seg.start, limit_sec=seg.start + room)
            record.update(translated_text=fit.text, tempo=fit.tempo,
                          **timing.line_timing(seg.start, seg.end, used_end - used_start))
            if fit.trimmed:
                self.warn(f"Line {i + 1} ({seg.start:.1f} s) was too long for its time slot even "
                          "after shortening and speeding up, so its end was cut.")
        return records, dub

    def _lipsync(self, providers: Providers, input_path: Path, work: Path, dub: np.ndarray,
                 spans: list, voiced: list, width: int, height: int, fps_str: str,
                 duration: float) -> tuple[Path, list]:
        assert providers.lipsync is not None
        spans = faces.split_long_spans(spans, voiced, max_len=self.settings.lipsync_max_chunk_sec)
        self.progress("syncing_lips", 0.17, "Preparing the video")
        cfr = media.make_cfr_video(input_path, work / "video_cfr.mp4", fps_str, width, height)
        fps = float(Fraction(fps_str))
        total_frames = media.count_frames(cfr) or int(round(duration * fps))
        chunks = faces.plan_chunks(spans, fps, total_frames)
        chunk_dir = work / "chunks"
        chunk_dir.mkdir(exist_ok=True)
        sync_total = sum(b - a for a, b, s in chunks if s) or 1
        n_sync = sum(1 for _, _, s in chunks if s)
        done_frames, part, synced = 0, 0, []
        outputs: list[Path] = []
        for k, (a, b, do_sync) in enumerate(chunks):
            frames = b - a
            out = chunk_dir / f"chunk_{k:04d}.mp4"
            if not do_sync:
                media.cut_frames(cfr, out, a, frames, fps_str, width, height)
                outputs.append(out)
                continue
            part += 1
            self.progress("syncing_lips", 0.2 + 0.8 * done_frames / sync_total,
                          f"Syncing lips: part {part} of {n_sync}")
            t0, t1 = a / fps, b / fps
            cut = media.cut_frames(cfr, chunk_dir / f"cut_{k:04d}.mp4", a, frames, fps_str, width, height)
            voice = audio.fit_length(dub[int(round(t0 * SR)):], int(round((t1 - t0) * SR)))
            wav = audio.save_wav(chunk_dir / f"voice_{k:04d}.wav", audio.peak_normalize(voice))
            try:
                raw = providers.lipsync.sync(cut, wav, chunk_dir / f"synced_{k:04d}.mp4")
                media.normalize_chunk(raw, out, frames, fps_str, width, height)
                synced.append(faces.Span(t0, t1))
            except DubbingError as exc:
                if exc.code == "MISSING_API_KEY":
                    raise
                log.warning("lip-sync failed for %.2f-%.2f: %s", t0, t1, exc.message)
                shutil.copyfile(cut, out)
                self.warn(f"Lip-sync failed from {t0:.1f} s to {t1:.1f} s ({brief_message(exc.message)}); "
                          "that part keeps the original picture.")
            outputs.append(out)
            done_frames += frames
        self.progress("syncing_lips", 0.98, "Joining the video parts")
        joined = media.concat_videos(outputs, work / "video_lipsync.mp4", chunk_dir / "list.txt")
        return joined, synced

    @staticmethod
    def _cleanup(work: Path) -> None:
        for name in ("chunks", "tts"):
            shutil.rmtree(work / name, ignore_errors=True)
        for name in ("video_cfr.mp4", "separation_input.flac", "stt_input.wav"):
            try:
                (work / name).unlink()
            except OSError:
                pass


def run_job(job_id: str, store: JobStore, settings: Settings) -> None:
    JobRunner(job_id, store, settings).run()
