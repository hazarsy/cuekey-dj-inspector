"""Fast synthetic tests for audio quality analysis, Turkish DJ feedback, and one-click prep."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from scipy.signal import butter, sawtooth, sosfilt

from cuekey.analysis.quality import analyze_quality
from cuekey.camelot import parse_key
from cuekey.feedback import build_feedback, compatible_camelot_codes
from cuekey.models import (
    KeyResult,
    LoopMetrics,
    QualityMetrics,
    RhythmMetrics,
    StructureVocalMetrics,
    TrackAnalysis,
)
from cuekey.prep import (
    apply_fix,
    convert_to_clean_format,
    fix_loop_bars,
    trim_leading_trailing_silence,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _broadband_synth(duration_s: float = 1.5, sr: int = 44100) -> np.ndarray:
    """Rich harmonic + noise stereo signal spanning sub-bass through 22 kHz."""
    rng = np.random.default_rng(12345)
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False)
    left = (
        0.25 * np.sin(2.0 * np.pi * 110.0 * t)
        + 0.15 * sawtooth(2.0 * np.pi * 440.0 * t)
        + 0.12 * rng.normal(0.0, 1.0, t.size)
    )
    right = (
        0.25 * np.sin(2.0 * np.pi * 110.0 * t)
        + 0.15 * sawtooth(2.0 * np.pi * 554.37 * t)
        + 0.12 * rng.normal(0.0, 1.0, t.size)
    )
    stereo = np.column_stack([left, right]).astype(np.float32)
    peak = float(np.max(np.abs(stereo)))
    if peak > 0:
        stereo *= 0.65 / peak  # ~ -3.7 dBFS peak, clean headroom
    return stereo


def test_analyze_quality_clean_clipped_and_fake_hq_wav(tmp_path: Path) -> None:
    sr = 44100
    clean_sig = _broadband_synth(duration_s=1.5, sr=sr)
    clean_path = tmp_path / "clean.wav"
    sf.write(str(clean_path), clean_sig, sr, subtype="PCM_16")

    # Clipped WAV: drive hard into +/-1.0 rails
    clipped_sig = np.clip(clean_sig * 4.0, -1.0, 1.0).astype(np.float32)
    clipped_path = tmp_path / "clipped.wav"
    sf.write(str(clipped_path), clipped_sig, sr, subtype="PCM_16")

    # Low-passed (12 kHz brickwall-steep cutoff) disguised as 44.1 kHz lossless WAV
    sos = butter(12, 12000.0, btype="low", fs=sr, output="sos")
    fake_sig = sosfilt(sos, clean_sig, axis=0).astype(np.float32)
    fake_path = tmp_path / "fake_hq.wav"
    sf.write(str(fake_path), fake_sig, sr, subtype="PCM_16")

    # Silent WAV edge case
    silent_path = tmp_path / "silent.wav"
    sf.write(str(silent_path), np.zeros((sr, 2), dtype=np.float32), sr, subtype="PCM_16")

    q_clean = analyze_quality(clean_path)
    assert q_clean.format_name == "WAV"
    assert q_clean.sample_rate == 44100
    assert q_clean.channels == 2
    assert q_clean.bitrate_mode == "LOSSLESS"
    assert q_clean.integrated_lufs is not None
    assert -25.0 < q_clean.integrated_lufs < -8.0
    assert q_clean.dynamic_range_lu is not None and q_clean.dynamic_range_lu > 3.0
    assert q_clean.has_clipping is False
    assert q_clean.clipped_samples == 0
    assert q_clean.spectral_cutoff_hz >= 19000.0
    assert q_clean.is_fake_high_quality is False
    # Recommended gain must never push peak above -0.5 dBFS
    if q_clean.recommended_gain_db > 0:
        assert q_clean.sample_peak_dbfs + q_clean.recommended_gain_db <= -0.45

    q_clip = analyze_quality(clipped_path)
    assert q_clip.has_clipping is True
    assert q_clip.clipped_samples >= 100
    assert q_clip.sample_peak_dbfs >= -0.1
    assert q_clip.integrated_lufs is not None
    assert q_clip.integrated_lufs > q_clean.integrated_lufs

    q_fake = analyze_quality(fake_path)
    assert q_fake.bitrate_mode == "LOSSLESS"
    assert 11500.0 <= q_fake.spectral_cutoff_hz <= 16500.0
    assert q_fake.is_fake_high_quality is True

    q_silent = analyze_quality(silent_path)
    assert q_silent.sample_peak_dbfs == -120.0
    assert q_silent.integrated_lufs is None
    assert q_silent.has_clipping is False
    assert q_silent.is_fake_high_quality is False


def test_analyze_quality_vbr_vs_cbr320_mp3(tmp_path: Path) -> None:
    sr = 44100
    src_wav = tmp_path / "source.wav"
    sf.write(str(src_wav), _broadband_synth(duration_s=1.5, sr=sr), sr, subtype="PCM_16")

    vbr_mp3 = tmp_path / "track_vbr.mp3"
    cbr_mp3 = tmp_path / "track_cbr320.mp3"

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(src_wav),
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "4",
            str(vbr_mp3),
        ],
        check=True,
        timeout=20,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(src_wav),
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "320k",
            str(cbr_mp3),
        ],
        check=True,
        timeout=20,
    )

    q_vbr = analyze_quality(vbr_mp3)
    assert q_vbr.format_name == "MP3"
    assert q_vbr.bitrate_mode == "VBR"
    assert q_vbr.sample_rate == 44100

    q_cbr = analyze_quality(cbr_mp3)
    assert q_cbr.format_name == "MP3"
    assert q_cbr.bitrate_mode == "CBR"
    assert q_cbr.bitrate_kbps == 320
    assert q_cbr.is_fake_high_quality is False


def test_compatible_camelot_and_turkish_feedback_scoring(tmp_path: Path) -> None:
    assert compatible_camelot_codes(parse_key("Am")) == ["8A", "7A", "9A", "8B"]
    assert compatible_camelot_codes(parse_key("Abm")) == ["1A", "12A", "2A", "1B"]
    assert compatible_camelot_codes(parse_key("E")) == ["12B", "11B", "1B", "12A"]

    # 1. Clean club-ready track -> Başlangıç Dostu, high readiness score
    clean_track = TrackAnalysis(
        path=tmp_path / "club_ready.wav",
        duration=210.0,
        bpm=126.0,
        key=KeyResult(key=parse_key("Am"), confidence=0.82, runner_up=parse_key("C")),
        energy=7,
        rhythm=RhythmMetrics(
            bpm_raw=126.01,
            bpm_snapped=126.0,
            bpm_half=63.0,
            bpm_double=252.0,
            bpm_confidence=0.95,
            drift_bpm_std=0.05,
            drift_bpm_range=0.2,
            is_steady_tempo=True,
            first_beat_sec=0.02,
            leading_silence_sec=0.01,
            trailing_silence_sec=0.02,
        ),
        loop=LoopMetrics(is_loop_candidate=False),
        structure=StructureVocalMetrics(
            intro_bars=16.0,
            intro_seconds=30.5,
            outro_bars=16.0,
            outro_seconds=30.5,
            intro_vocal_risk=False,
            outro_vocal_risk=False,
        ),
        quality=QualityMetrics(
            format_name="WAV",
            sample_rate=44100,
            channels=2,
            bitrate_kbps=1411,
            bitrate_mode="LOSSLESS",
            integrated_lufs=-9.4,
            sample_peak_dbfs=-1.0,
            dynamic_range_lu=8.4,
            clipped_samples=0,
            has_clipping=False,
            spectral_cutoff_hz=21500.0,
            is_fake_high_quality=False,
            recommended_gain_db=0.4,
        ),
    )

    clean_report = build_feedback(clean_track, mode="auto")
    assert clean_report.readiness_score == 100
    assert clean_report.difficulty_badge == "Başlangıç Dostu"
    assert clean_report.overall_status == "ok"
    assert clean_report.compatible_camelot == ["8A", "7A", "9A", "8B"]
    assert clean_report.recommended_fixes == []
    assert len(clean_report.items) == 9

    # 2. Problematic AI loop / VBR file: drift, fractional BPM, leading silence,
    # broken loop bar length + seam click, VBR + fake-HQ, vocal risk, low key confidence.
    problem_track = TrackAnalysis(
        path=tmp_path / "ai_messy_loop.mp3",
        duration=8.75,
        bpm=123.72,
        key=KeyResult(key=parse_key("Am"), confidence=0.22, runner_up=parse_key("Em")),
        energy=8,
        rhythm=RhythmMetrics(
            bpm_raw=123.72,
            bpm_snapped=123.72,
            bpm_half=61.86,
            bpm_double=247.44,
            drift_bpm_range=2.8,
            is_steady_tempo=False,
            first_beat_sec=0.42,
            leading_silence_sec=0.38,
        ),
        loop=LoopMetrics(
            is_loop_candidate=True,
            estimated_beats=17.2,
            estimated_bars=4.3,
            nearest_clean_bars=4,
            bar_error_bars=0.3,
            bar_error_ms=580.0,
            is_clean_bar_length=False,
            start_zero_crossing_ok=False,
            end_zero_crossing_ok=False,
            boundary_jump=0.42,
            seamless_loop_ok=False,
        ),
        structure=StructureVocalMetrics(
            intro_vocal_risk=True,
            outro_vocal_risk=False,
        ),
        quality=QualityMetrics(
            format_name="MP3",
            sample_rate=44100,
            channels=2,
            bitrate_kbps=175,
            bitrate_mode="VBR",
            integrated_lufs=-6.5,
            sample_peak_dbfs=0.0,
            clipped_samples=42,
            has_clipping=True,
            spectral_cutoff_hz=15200.0,
            is_fake_high_quality=True,
            recommended_gain_db=-2.5,
        ),
    )

    bad_report = build_feedback(problem_track, mode="auto")
    assert bad_report.readiness_score < 40
    assert bad_report.difficulty_badge == "Zor / Hazırlık Gerekli"
    assert bad_report.overall_status == "bad"
    assert set(bad_report.recommended_fixes) == {
        "trim_silence",
        "trim_loop_bars",
        "convert_cbr",
    }
    by_cat = {it.category: it for it in bad_report.items}
    assert by_cat["rhythm"].status == "warn"
    assert "123.72" in by_cat["rhythm"].message
    assert by_cat["drift"].status == "bad"
    assert by_cat["offset"].fix_action == "trim_silence"
    assert by_cat["key"].status == "warn" and "9A" in by_cat["key"].message
    assert by_cat["loop"].status == "bad" and by_cat["loop"].fix_action == "trim_loop_bars"
    assert by_cat["vocal"].status == "warn" and "Mid EQ" in by_cat["vocal"].message
    assert by_cat["loudness"].status == "warn" and "clipping" in by_cat["loudness"].message
    assert by_cat["quality"].fix_action == "convert_cbr"


def test_prep_actions_non_destructive_and_resolve_issues(tmp_path: Path) -> None:
    sr = 44100
    bpm = 120.0  # 1 beat = 0.5s, 1 bar = 2.0s, 4 bars = 8.0s

    # --- 1. trim_silence ---
    lead_sil = np.zeros((int(0.40 * sr), 2), dtype=np.float32)
    body = _broadband_synth(duration_s=1.2, sr=sr)
    trail_sil = np.zeros((int(0.35 * sr), 2), dtype=np.float32)
    padded_audio = np.vstack([lead_sil, body, trail_sil])
    padded_path = tmp_path / "padded_intro.wav"
    sf.write(str(padded_path), padded_audio, sr, subtype="PCM_16")
    orig_hash = _sha256(padded_path)

    trimmed_path = apply_fix(padded_path, "trim_silence")
    trimmed_path_2 = trim_leading_trailing_silence(padded_path)
    assert trimmed_path != padded_path
    assert trimmed_path_2 != trimmed_path  # collision counter works
    assert _sha256(padded_path) == orig_hash  # original untouched

    trimmed_samples, trimmed_sr = sf.read(str(trimmed_path), dtype="float32", always_2d=True)
    assert trimmed_sr == 44100
    thresh = 10.0 ** (-50.0 / 20.0)
    active = np.flatnonzero(np.max(np.abs(trimmed_samples), axis=1) > thresh)
    new_leading_sec = active[0] / trimmed_sr
    new_trailing_sec = (trimmed_samples.shape[0] - 1 - active[-1]) / trimmed_sr
    assert new_leading_sec < 0.005
    assert new_trailing_sec < 0.005
    assert abs(trimmed_samples[0, 0]) < 1e-4
    assert abs(trimmed_samples[-1, 0]) < 1e-4

    # --- 2. convert_cbr (VBR MP3 -> CBR 320 MP3) ---
    vbr_path = tmp_path / "vbr_source.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(trimmed_path),
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "5",
            str(vbr_path),
        ],
        check=True,
        timeout=20,
    )
    vbr_hash = _sha256(vbr_path)
    assert analyze_quality(vbr_path).bitrate_mode == "VBR"

    cbr_fixed = apply_fix(vbr_path, "convert_cbr")
    assert cbr_fixed.exists() and cbr_fixed != vbr_path
    assert _sha256(vbr_path) == vbr_hash
    q_cbr = analyze_quality(cbr_fixed)
    assert q_cbr.format_name == "MP3"
    assert q_cbr.bitrate_mode == "CBR"
    assert q_cbr.bitrate_kbps == 320
    assert q_cbr.sample_rate == 44100

    # --- 3. convert_wav (non-standard 22050 Hz -> 44100 Hz lossless WAV) ---
    odd_sr_path = tmp_path / "low_sr.wav"
    sf.write(str(odd_sr_path), _broadband_synth(duration_s=1.0, sr=22050), 22050, subtype="PCM_16")
    odd_hash = _sha256(odd_sr_path)

    wav_fixed = apply_fix(odd_sr_path, "convert_wav")
    assert wav_fixed.exists() and wav_fixed != odd_sr_path
    assert _sha256(odd_sr_path) == odd_hash
    q_wav = analyze_quality(wav_fixed)
    assert q_wav.format_name == "WAV"
    assert q_wav.bitrate_mode == "LOSSLESS"
    assert q_wav.sample_rate == 44100

    # Also test direct convert_to_clean_format with 48 kHz
    wav_48k = convert_to_clean_format(odd_sr_path, target="wav", sample_rate=48000)
    assert analyze_quality(wav_48k).sample_rate == 48000

    # --- 4. trim_loop_bars (bad 4.3-bar loop with leading silence & boundary jump -> exact 4-bar seamless loop) ---
    # 4.3 bars at 120 BPM = 8.6s + 0.25s leading silence, ending at high DC/amplitude jump
    bad_loop_body = np.full((int(8.6 * sr), 2), 0.45, dtype=np.float32)
    t_loop = np.linspace(0.0, 8.6, bad_loop_body.shape[0], endpoint=False)
    bad_loop_body += (0.25 * np.cos(2.0 * np.pi * 220.0 * t_loop))[:, np.newaxis].astype(np.float32)
    bad_loop_audio = np.vstack([np.zeros((int(0.25 * sr), 2), dtype=np.float32), bad_loop_body])
    bad_loop_path = tmp_path / "messy_loop.wav"
    sf.write(str(bad_loop_path), bad_loop_audio, sr, subtype="PCM_16")
    bad_loop_hash = _sha256(bad_loop_path)

    loop_analysis = TrackAnalysis(
        path=bad_loop_path,
        duration=bad_loop_audio.shape[0] / sr,
        bpm=bpm,
        key=KeyResult(key=parse_key("Am"), confidence=0.7),
        energy=6,
        loop=LoopMetrics(
            is_loop_candidate=True,
            estimated_bars=4.3,
            nearest_clean_bars=4,
            is_clean_bar_length=False,
            seamless_loop_ok=False,
        ),
    )
    fixed_loop_path = apply_fix(bad_loop_path, "trim_loop_bars", analysis=loop_analysis)
    assert fixed_loop_path.name == "messy_loop_4bar_loop.wav"
    assert _sha256(bad_loop_path) == bad_loop_hash

    fixed_loop, fixed_sr = sf.read(str(fixed_loop_path), dtype="float32", always_2d=True)
    expected_duration = 4.0 * 4.0 * 60.0 / bpm  # 8.000s exact
    actual_duration = fixed_loop.shape[0] / fixed_sr
    assert abs(actual_duration - expected_duration) < 1e-4
    # Zero-crossings & seam jump resolved
    assert float(np.max(np.abs(fixed_loop[0]))) < 1e-4
    assert float(np.max(np.abs(fixed_loop[-1]))) < 1e-4
    boundary_jump = float(np.max(np.abs(fixed_loop[-1] - fixed_loop[0])))
    assert boundary_jump < 1e-4

    # Also test padding when a loop is slightly short (e.g. 3.85 bars -> exact 4.00 bars)
    short_loop_path = tmp_path / "short_loop.wav"
    sf.write(str(short_loop_path), _broadband_synth(duration_s=7.7, sr=sr), sr, subtype="PCM_16")
    padded_loop_path = fix_loop_bars(short_loop_path, bpm=120.0, bars=None)
    assert padded_loop_path.name == "short_loop_4bar_loop.wav"
    padded_loop, padded_sr = sf.read(str(padded_loop_path), dtype="float32", always_2d=True)
    assert abs((padded_loop.shape[0] / padded_sr) - 8.0) < 1e-4
    assert float(np.max(np.abs(padded_loop[0]))) < 1e-4
    assert float(np.max(np.abs(padded_loop[-1]))) < 1e-4

    with pytest.raises(ValueError, match="Unsupported fix action"):
        apply_fix(padded_path, "nonexistent_action")
