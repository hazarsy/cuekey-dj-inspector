import pytest

from cuekey.analysis import tempo
from cuekey.analysis.tempo import (
    BeatGrid,
    _supported_windows,
    _window_tempo,
    detect_tempo,
    fold_bpm,
    pick_metrical_level,
    refine_bpm,
    snap_bpm,
)
from tests.conftest import click_track

import numpy as np


@pytest.mark.parametrize(
    ("raw", "folded"),
    [
        (128.0, 128.0),
        (64.0, 128.0),   # half-tempo error doubled
        (256.0, 128.0),  # double-tempo error halved
        (60.0, 120.0),
        (174.0, 174.0),  # drum & bass stays put
        (180.0, 180.0),  # 180 is a real tempo (double-time urban/mambo)
        (360.0, 180.0),
        (200.0, 100.0),
    ],
)
def test_fold_bpm(raw: float, folded: float) -> None:
    assert fold_bpm(raw) == pytest.approx(folded)


def test_detects_click_track_tempo_exactly(sr: int) -> None:
    audio = click_track(bpm=120.0, duration_s=20.0, sr=sr)
    grid = detect_tempo(audio, sr)
    # Beat-grid refinement + integer snapping should land on the exact value,
    # not a quantized tempogram bin like 120.19.
    assert grid.bpm == 120.0
    assert grid.beat_times.size > 10


def test_refine_bpm_uses_mean_beat_interval() -> None:
    beat_times = np.arange(64) * (60.0 / 128.0)  # perfect 128 BPM grid
    assert refine_bpm(999.0, beat_times) == pytest.approx(128.0)
    # Too few beats to trust: fall back to the original estimate.
    assert refine_bpm(125.0, beat_times[:4]) == 125.0


@pytest.mark.parametrize(
    ("raw", "snapped"),
    [
        (127.93, 128.0),   # near-integer -> integer
        (128.14, 128.0),
        (87.46, 87.5),     # near-half -> half
        (126.34, 126.34),  # genuinely fractional -> untouched
    ],
)
def test_snap_bpm(raw: float, snapped: float) -> None:
    assert snap_bpm(raw) == pytest.approx(snapped)


def test_metrical_level_recovers_from_two_thirds_lock(sr: int) -> None:
    import librosa

    audio = click_track(bpm=120.0, duration_s=30.0, sr=sr)
    onset_env = librosa.onset.onset_strength(y=audio, sr=sr, hop_length=512)
    # A tracker locked at 2/3 of the true tempo (80 BPM) must be corrected.
    assert pick_metrical_level(80.0, onset_env, sr) == pytest.approx(120.0)
    # The true tempo must be kept as-is.
    assert pick_metrical_level(120.0, onset_env, sr) == pytest.approx(120.0)


def test_backbeat_accents_do_not_halve_the_tempo(sr: int) -> None:
    """Techno pattern: kick every beat at 140 plus a stronger clap every 2nd
    beat. The clap makes the half-tempo level autocorrelate strongly; the
    tempo prior must keep the detector on the club level (140, not 70)."""
    kicks = click_track(bpm=140.0, duration_s=25.0, sr=sr)
    claps = click_track(bpm=70.0, duration_s=25.0, sr=sr) * 1.6
    grid = detect_tempo(kicks + claps, sr)
    assert grid.bpm == pytest.approx(140.0, abs=1.0)


def test_downbeats_are_every_fourth_beat() -> None:
    grid = BeatGrid(bpm=120.0, beat_times=np.arange(16, dtype=float))
    assert list(grid.downbeat_times) == [0.0, 4.0, 8.0, 12.0]


def _pulse_envelope(bpm: float, sr: int, seconds: float = 8.0) -> np.ndarray:
    env = np.zeros(int(seconds * sr / 512))
    for beat in np.arange(0.0, seconds, 60.0 / bpm):
        index = int(round(beat * sr / 512))
        if index < env.size:
            env[index] = 1.0
    return env


def test_window_tempo_follows_a_real_tempo_change(sr: int) -> None:
    assert abs(_window_tempo(_pulse_envelope(150.0, sr), sr, ref_bpm=120.0) - 150.0) < 1.5


def test_window_tempo_prefers_track_tempo_on_a_near_tie(sr: int, monkeypatch) -> None:
    monkeypatch.setattr(tempo, "estimate_bpm", lambda env, rate: 152.0)
    monkeypatch.setattr(tempo, "pick_metrical_level", lambda bpm, env, rate: bpm)
    assert abs(_window_tempo(_pulse_envelope(120.0, sr), sr, ref_bpm=119.0) - 120.0) < 1.0


def test_lone_misreadings_do_not_count_as_drift() -> None:
    bpms = [146.0, 158.6, 176.0, 150.0, 150.0, 150.1, 156.8, 150.0, 149.9]
    assert _supported_windows(bpms) == [150.0, 150.0, 150.1, 150.0, 149.9]


def test_sustained_tempo_change_is_kept() -> None:
    bpms = [120.0, 120.1, 120.0, 132.0, 132.1, 131.9]
    assert _supported_windows(bpms) == bpms


def test_lone_spike_between_agreeing_windows_is_dropped() -> None:
    assert _supported_windows([153.35, 155.69, 153.1, 152.98, 153.09, 152.95]) == [153.35, 153.1, 152.98, 153.09, 152.95]
    # Also at the end of a track.
    assert _supported_windows([153.5, 153.4, 153.5, 153.36, 152.53]) == [153.5, 153.4, 153.5, 153.36]


def test_real_change_and_slide_are_kept() -> None:
    step = [150.0, 150.0, 150.0, 152.0, 152.0, 152.0]
    slide = [150.0, 150.4, 150.8, 151.2, 151.6, 152.0]
    assert _supported_windows(step) == step
    assert _supported_windows(slide) == slide
