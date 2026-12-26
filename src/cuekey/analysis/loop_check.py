"""Loop length, bar accuracy, and boundary zero-crossing / click inspection."""

from __future__ import annotations

import numpy as np

from cuekey.models import LoopMetrics

_CLEAN_BAR_TARGETS = (1, 2, 4, 8, 16, 32)
_ZERO_CROSSING_MAX_AMP = 0.02
_SEAM_JUMP_MAX_AMP = 0.03


def _normalize_audio(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return `(channels_first, mono)` float32 arrays for 1D or 2D inputs.

    Handles both `(channels, samples)` (librosa) and `(samples, channels)`
    (soundfile) layouts cleanly.
    """
    arr = np.asarray(y, dtype=np.float32)
    if arr.ndim == 0 or arr.size == 0:
        empty = np.array([], dtype=np.float32)
        return empty.reshape(1, 0), empty
    if arr.ndim == 1:
        return arr[np.newaxis, :], arr
    if arr.ndim == 2:
        if arr.shape[0] <= 8 and arr.shape[1] > arr.shape[0]:
            channels_first = arr
        elif arr.shape[1] <= 8 and arr.shape[0] > arr.shape[1]:
            channels_first = arr.T
        else:
            channels_first = arr if arr.shape[0] <= arr.shape[1] else arr.T
        mono = np.mean(channels_first, axis=0, dtype=np.float32)
        return channels_first, mono
    flat = arr.reshape(-1)
    return flat[np.newaxis, :], flat


def analyze_loop(
    y: np.ndarray,
    sr: int,
    bpm_raw: float,
    force_loop: bool = False,
) -> LoopMetrics:
    """Inspect whether audio is a bar-accurate, click-free loop."""
    channels_first, y_mono = _normalize_audio(y)
    n_samples = int(y_mono.shape[0])
    if n_samples == 0 or sr <= 0:
        return LoopMetrics(is_loop_candidate=bool(force_loop))

    dur = n_samples / float(sr)
    estimated_beats = (dur * bpm_raw / 60.0) if bpm_raw > 0 else 0.0
    estimated_bars = estimated_beats / 4.0
    is_loop_candidate = bool(force_loop or (dur <= 34.0 and estimated_bars <= 18.0))

    if bpm_raw > 0:
        nearest_clean_bars = int(min(_CLEAN_BAR_TARGETS, key=lambda b: abs(estimated_bars - b)))
        bar_error_bars = round(abs(estimated_bars - nearest_clean_bars), 4)
        expected_dur = (nearest_clean_bars * 4.0 * 60.0) / bpm_raw
        bar_error_ms = round(abs(dur - expected_dur) * 1000.0, 2)
        is_clean_bar_length = bool(bar_error_ms <= 35.0 or bar_error_bars <= 0.03)
    else:
        nearest_clean_bars = 0
        bar_error_bars = 0.0
        bar_error_ms = 0.0
        is_clean_bar_length = False

    # Inspect boundary samples across channels and mono mix for seam clicks.
    start_amp = max(
        float(np.abs(y_mono[0])),
        float(np.max(np.abs(channels_first[:, 0]))),
    )
    end_amp = max(
        float(np.abs(y_mono[-1])),
        float(np.max(np.abs(channels_first[:, -1]))),
    )
    start_zero_crossing_ok = bool(start_amp <= _ZERO_CROSSING_MAX_AMP)
    end_zero_crossing_ok = bool(end_amp <= _ZERO_CROSSING_MAX_AMP)

    mono_jump = float(np.abs(y_mono[-1] - y_mono[0]))
    channel_jump = float(np.max(np.abs(channels_first[:, -1] - channels_first[:, 0])))
    boundary_jump = round(max(mono_jump, channel_jump), 4)

    seamless_loop_ok = bool(
        is_clean_bar_length
        and start_zero_crossing_ok
        and end_zero_crossing_ok
        and boundary_jump <= _SEAM_JUMP_MAX_AMP
    )

    return LoopMetrics(
        is_loop_candidate=is_loop_candidate,
        estimated_beats=round(estimated_beats, 4),
        estimated_bars=round(estimated_bars, 4),
        nearest_clean_bars=nearest_clean_bars,
        bar_error_bars=bar_error_bars,
        bar_error_ms=bar_error_ms,
        is_clean_bar_length=is_clean_bar_length,
        start_zero_crossing_ok=start_zero_crossing_ok,
        end_zero_crossing_ok=end_zero_crossing_ok,
        boundary_jump=boundary_jump,
        seamless_loop_ok=seamless_loop_ok,
    )
