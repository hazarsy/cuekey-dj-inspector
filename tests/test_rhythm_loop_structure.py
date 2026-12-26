"""Tests for rhythm/drift diagnostics, loop seam inspection, and structure/vocal risk."""

from __future__ import annotations

import numpy as np
import pytest

from cuekey.analysis.loop_check import analyze_loop
from cuekey.analysis.structure_vocal import analyze_structure_and_vocals
from cuekey.analysis.tempo import analyze_rhythm
from cuekey.models import CuePoint
from tests.conftest import click_track, sine


def test_steady_click_track_and_leading_silence(sr: int) -> None:
    lead_silence = np.zeros(int(0.5 * sr), dtype=np.float32)
    tail_silence = np.zeros(int(0.3 * sr), dtype=np.float32)
    clicks = click_track(bpm=124.0, duration_s=20.0, sr=sr)
    audio = np.concatenate([lead_silence, clicks, tail_silence])

    grid, rhythm = analyze_rhythm(audio, sr)

    assert grid.bpm == pytest.approx(124.0)
    assert rhythm.bpm_raw == pytest.approx(124.0, abs=0.25)
    assert rhythm.bpm_snapped == pytest.approx(124.0)
    assert rhythm.bpm_half == pytest.approx(62.0, abs=0.15)
    assert rhythm.bpm_double == pytest.approx(248.0, abs=0.5)
    assert rhythm.bpm_confidence > 0.85
    assert rhythm.is_steady_tempo is True
    assert rhythm.drift_bpm_range <= 1.2
    assert rhythm.leading_silence_sec == pytest.approx(0.5, abs=0.025)
    assert rhythm.trailing_silence_sec >= 0.25
    assert rhythm.first_beat_sec == pytest.approx(0.5, abs=0.04)


def test_drifting_click_track_detected_as_unsteady(sr: int) -> None:
    first_half = click_track(bpm=118.0, duration_s=12.0, sr=sr)
    second_half = click_track(bpm=130.0, duration_s=12.0, sr=sr)
    audio = np.concatenate([first_half, second_half])

    _, rhythm = analyze_rhythm(audio, sr)

    assert rhythm.is_steady_tempo is False
    assert rhythm.drift_bpm_range >= 6.0
    assert len(rhythm.window_bpms) >= 3


def test_exact_four_bar_faded_loop_is_seamless(sr: int) -> None:
    # 4 bars at 120 BPM = 16 beats = 8.000s exact
    audio = click_track(bpm=120.0, duration_s=8.0, sr=sr)
    fade_samples = max(4, int(0.005 * sr))
    fade = np.linspace(0.0, 1.0, fade_samples, dtype=np.float32)
    audio[:fade_samples] *= fade
    audio[-fade_samples:] *= fade[::-1]

    metrics = analyze_loop(audio, sr, bpm_raw=120.0)

    assert metrics.is_loop_candidate is True
    assert metrics.nearest_clean_bars == 4
    assert metrics.bar_error_ms == pytest.approx(0.0, abs=1.0)
    assert metrics.is_clean_bar_length is True
    assert metrics.start_zero_crossing_ok is True
    assert metrics.end_zero_crossing_ok is True
    assert metrics.boundary_jump <= 0.03
    assert metrics.seamless_loop_ok is True

    # Also verify 2D stereo (samples, channels) orientation handling
    stereo_samples_first = np.column_stack([audio, audio])
    stereo_metrics = analyze_loop(stereo_samples_first, sr, bpm_raw=120.0)
    assert stereo_metrics.seamless_loop_ok is True
    assert stereo_metrics.nearest_clean_bars == 4


def test_bad_length_dc_offset_loop_flagged(sr: int) -> None:
    # 8.35s at 120 BPM (+350ms error) with 0.3 DC offset at boundaries
    audio = click_track(bpm=120.0, duration_s=8.35, sr=sr) + np.float32(0.3)

    metrics = analyze_loop(audio, sr, bpm_raw=120.0)

    assert metrics.is_loop_candidate is True
    assert metrics.nearest_clean_bars == 4
    assert metrics.is_clean_bar_length is False
    assert metrics.start_zero_crossing_ok is False
    assert metrics.end_zero_crossing_ok is False
    assert metrics.seamless_loop_ok is False


def test_structure_and_vocal_risk_distinguishes_drum_vs_harmonic_intro(sr: int) -> None:
    # At 120 BPM, 1 bar = 2.0s, 8 bars = 16.0s. Build 24s tracks (12 bars).
    drums = click_track(bpm=120.0, duration_s=24.0, sr=sr)
    cues = [CuePoint(seconds=0.0, label="Cue 1"), CuePoint(seconds=16.0, label="Cue 2")]

    drum_metrics = analyze_structure_and_vocals(drums, sr, bpm=120.0, cues=cues)
    assert drum_metrics.intro_seconds == pytest.approx(16.0)
    assert drum_metrics.intro_bars == pytest.approx(8.0)
    assert drum_metrics.intro_vocal_risk is False
    assert drum_metrics.intro_is_drum_friendly is True

    # Sustained 600 Hz + 1200 Hz harmonic chord during the first 16s intro
    harmonic_intro = sine(600.0, 16.0, sr=sr, amp=0.35) + sine(1200.0, 16.0, sr=sr, amp=0.35)
    vocal_track = drums.copy()
    vocal_track[: harmonic_intro.size] += harmonic_intro

    vocal_metrics = analyze_structure_and_vocals(vocal_track, sr, bpm=120.0, cues=cues)
    assert vocal_metrics.intro_vocal_risk is True
    assert vocal_metrics.intro_is_drum_friendly is False
    assert vocal_metrics.vocal_presence_ratio > drum_metrics.vocal_presence_ratio
    # Last 8s is pure drums, while 8-bar outro window spans 8..24s (half harmonic, half drums)
    # Test pure harmonic intro + long drum tail (36s total -> last 16s pure drums)
    long_drums = click_track(bpm=120.0, duration_s=36.0, sr=sr)
    long_vocal_intro = long_drums.copy()
    long_vocal_intro[: harmonic_intro.size] += harmonic_intro
    long_metrics = analyze_structure_and_vocals(long_vocal_intro, sr, bpm=120.0, cues=cues)
    assert long_metrics.intro_vocal_risk is True
    assert long_metrics.outro_vocal_risk is False
    assert long_metrics.outro_is_drum_friendly is True
