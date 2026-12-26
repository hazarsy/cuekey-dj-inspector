"""Intro/outro mix-window estimation and vocal/harmonic clash risk analysis."""

from __future__ import annotations

import numpy as np

from cuekey.models import CuePoint, StructureVocalMetrics

_N_FFT = 2048
_HOP_LENGTH = 512
_VOCAL_MIN_HZ = 300.0
_VOCAL_MAX_HZ = 3400.0
_VOCAL_RISK_THRESHOLD = 0.32
_SILENCE_THRESHOLD_AMP = 10.0 ** (-50.0 / 20.0)


def _to_mono_1d(y: np.ndarray) -> np.ndarray:
    arr = np.asarray(y, dtype=np.float32)
    if arr.ndim <= 1:
        return arr.reshape(-1)
    if arr.ndim == 2:
        if arr.shape[0] <= 8 and arr.shape[1] > arr.shape[0]:
            return np.mean(arr, axis=0, dtype=np.float32)
        if arr.shape[1] <= 8 and arr.shape[0] > arr.shape[1]:
            return np.mean(arr, axis=1, dtype=np.float32)
        axis = 0 if arr.shape[0] <= arr.shape[1] else 1
        return np.mean(arr, axis=axis, dtype=np.float32)
    return arr.reshape(-1)


def _edge_silence_seconds(y: np.ndarray, sr: int) -> tuple[float, float]:
    """Return `(leading_silence_sec, trailing_silence_sec)` below -50 dBFS."""
    frame_len = max(1, int(round(0.020 * sr)))
    n = len(y)
    if n == 0:
        return 0.0, 0.0
    n_full = n // frame_len
    if n_full == 0:
        rms = float(np.sqrt(np.mean(y ** 2)))
        dur = n / float(sr)
        return (dur, dur) if rms < _SILENCE_THRESHOLD_AMP else (0.0, 0.0)

    fwd_frames = y[: n_full * frame_len].reshape(n_full, frame_len)
    fwd_rms = np.sqrt(np.mean(fwd_frames ** 2, axis=1))
    fwd_active = np.flatnonzero(fwd_rms >= _SILENCE_THRESHOLD_AMP)
    if fwd_active.size == 0:
        rem = y[n_full * frame_len :]
        if rem.size > 0 and float(np.sqrt(np.mean(rem ** 2))) >= _SILENCE_THRESHOLD_AMP:
            leading = (n_full * frame_len) / float(sr)
        else:
            dur = n / float(sr)
            return dur, dur
    else:
        leading = (int(fwd_active[0]) * frame_len) / float(sr)

    rev = y[::-1]
    rev_frames = rev[: n_full * frame_len].reshape(n_full, frame_len)
    rev_rms = np.sqrt(np.mean(rev_frames ** 2, axis=1))
    rev_active = np.flatnonzero(rev_rms >= _SILENCE_THRESHOLD_AMP)
    trailing = (
        (int(rev_active[0]) * frame_len) / float(sr)
        if rev_active.size > 0
        else (n_full * frame_len) / float(sr)
    )
    return leading, trailing


def _estimate_intro_outro_seconds(
    S: np.ndarray,
    sr: int,
    dur: float,
    bar_sec: float,
    cues: list[CuePoint],
    leading_silence: float,
    trailing_silence: float,
) -> tuple[float, float]:
    """Estimate intro and outro durations from cues or broadband RMS profile."""
    import librosa

    sorted_cues = sorted(cues, key=lambda c: c.seconds)
    max_intro = min(64.0 * bar_sec, dur * 0.45)
    min_section = 2.0 * bar_sec
    effective_end = max(0.0, dur - trailing_silence)
    default_window = min(dur, 8.0 * bar_sec)

    # Smoothed frame RMS envelope from STFT magnitude.
    frame_rms = np.sqrt(np.mean(S ** 2, axis=0))
    smooth_frames = max(1, int(round(0.5 * bar_sec * sr / _HOP_LENGTH)))
    if frame_rms.size >= smooth_frames and smooth_frames > 1:
        kernel = np.ones(smooth_frames, dtype=np.float32) / float(smooth_frames)
        smooth_rms = np.convolve(frame_rms, kernel, mode="same")
    else:
        smooth_rms = frame_rms
    frame_times = librosa.frames_to_time(
        np.arange(smooth_rms.size), sr=sr, hop_length=_HOP_LENGTH
    )

    active_rms = smooth_rms[smooth_rms > 1e-5]
    if active_rms.size > 0:
        med = float(np.median(active_rms))
        high_ref = float(np.median(active_rms[active_rms >= med]))
    else:
        high_ref = 0.0

    # --- Intro estimation ---
    intro_seconds: float | None = None
    if (
        len(sorted_cues) >= 2
        and min_section <= sorted_cues[1].seconds <= max_intro
        and sorted_cues[1].seconds > sorted_cues[0].seconds
    ):
        intro_seconds = float(sorted_cues[1].seconds - sorted_cues[0].seconds)
    elif high_ref > 0 and dur > 4.0 * bar_sec and max_intro > min_section:
        opening_mask = (frame_times >= leading_silence) & (
            frame_times < leading_silence + min_section
        )
        if np.any(opening_mask) and float(np.mean(smooth_rms[opening_mask])) < 0.75 * high_ref:
            search_mask = (
                (frame_times >= leading_silence + min_section)
                & (frame_times <= max_intro)
                & (smooth_rms >= 0.75 * high_ref)
            )
            if np.any(search_mask):
                rise_time = float(frame_times[int(np.flatnonzero(search_mask)[0])])
                intro_seconds = max(min_section, rise_time - leading_silence)

    if intro_seconds is None:
        intro_seconds = default_window

    # --- Outro estimation ---
    outro_seconds: float | None = None
    max_outro = min(64.0 * bar_sec, dur * 0.45)
    outro_cues = [
        c.seconds
        for c in sorted_cues
        if c.seconds >= dur * 0.60
        and min_section <= (effective_end - c.seconds) <= max_outro
    ]
    if outro_cues:
        outro_seconds = float(effective_end - outro_cues[-1])
    elif high_ref > 0 and dur > 4.0 * bar_sec and max_outro > min_section:
        tail_mask = (frame_times > max(0.0, effective_end - min_section)) & (
            frame_times <= effective_end
        )
        if np.any(tail_mask) and float(np.mean(smooth_rms[tail_mask])) < 0.75 * high_ref:
            high_mask = (
                (frame_times >= dur * 0.55)
                & (frame_times <= effective_end - min_section)
                & (smooth_rms >= 0.75 * high_ref)
            )
            if np.any(high_mask):
                drop_time = float(frame_times[int(np.flatnonzero(high_mask)[-1])])
                cand = effective_end - drop_time
                if min_section <= cand <= max_outro:
                    outro_seconds = cand

    if outro_seconds is None:
        outro_seconds = min(effective_end if effective_end > 0 else dur, 8.0 * bar_sec)

    return float(np.clip(intro_seconds, 0.0, dur)), float(np.clip(outro_seconds, 0.0, dur))


def _hpss_mid_harmonic_power(
    S: np.ndarray,
    mid_mask: np.ndarray,
    kernel_size: int = 31,
) -> np.ndarray:
    """Exact mid-band HPSS harmonic power per frame (Fitzgerald 2010, numba-free).

    Computes the identical ``H[mid_mask, :]`` slice as full-band ``hpss(S)``
    while restricting median filtering to the mid-frequency band plus a
    ``kernel_size // 2`` vertical halo (~3.5x faster on full tracks).
    """
    from scipy.ndimage import median_filter

    mid_indices = np.flatnonzero(mid_mask)
    if mid_indices.size == 0:
        return np.zeros(S.shape[1], dtype=np.float32)

    i_lo = int(mid_indices[0])
    i_hi = int(mid_indices[-1]) + 1
    halo = kernel_size // 2 + 1
    pad_lo = max(0, i_lo - halo)
    pad_hi = min(S.shape[0], i_hi + halo)

    s_mid = S[i_lo:i_hi, :]
    harm = median_filter(s_mid, size=(1, kernel_size), mode="reflect")
    perc_padded = median_filter(S[pad_lo:pad_hi, :], size=(kernel_size, 1), mode="reflect")
    perc = perc_padded[i_lo - pad_lo : i_hi - pad_lo, :]

    h2 = harm.astype(np.float64) ** 2
    p2 = perc.astype(np.float64) ** 2
    denom = h2 + p2
    safe_denom = np.where(denom > 0.0, denom, 1.0)
    mask_harm = np.where(denom > 0.0, h2 / safe_denom, 0.5)
    h_mid = s_mid.astype(np.float64) * mask_harm
    return np.sum(h_mid ** 2, axis=0).astype(np.float32)


def _mid_harmonic_ratio(H_power_mid: np.ndarray, S_power_total: np.ndarray) -> float:
    denom = float(np.sum(S_power_total))
    if denom <= 1e-12:
        return 0.0
    ratio = float(np.sum(H_power_mid)) / denom
    return float(np.clip(ratio, 0.0, 1.0))


def analyze_structure_and_vocals(
    y: np.ndarray,
    sr: int,
    bpm: float,
    cues: list[CuePoint],
) -> StructureVocalMetrics:
    """Estimate intro/outro mix windows and mid-band harmonic/vocal clash risk."""
    import librosa

    y_mono = _to_mono_1d(y)
    if y_mono.size == 0 or sr <= 0:
        return StructureVocalMetrics()

    dur = y_mono.size / float(sr)
    bar_sec = (4.0 * 60.0 / bpm) if bpm > 0 else 2.0
    leading_silence, trailing_silence = _edge_silence_seconds(y_mono, sr)

    S = np.abs(librosa.stft(y_mono, n_fft=_N_FFT, hop_length=_HOP_LENGTH))
    if S.size == 0:
        return StructureVocalMetrics()

    intro_seconds, outro_seconds = _estimate_intro_outro_seconds(
        S=S,
        sr=sr,
        dur=dur,
        bar_sec=bar_sec,
        cues=cues,
        leading_silence=leading_silence,
        trailing_silence=trailing_silence,
    )
    intro_bars = round(intro_seconds / bar_sec, 1) if bar_sec > 0 else 0.0
    outro_bars = round(outro_seconds / bar_sec, 1) if bar_sec > 0 else 0.0

    freqs = np.fft.rfftfreq(_N_FFT, d=1.0 / float(sr))
    mid_mask = (freqs >= _VOCAL_MIN_HZ) & (freqs <= _VOCAL_MAX_HZ)

    H_power_mid = _hpss_mid_harmonic_power(S, mid_mask)
    S_power_total = (S ** 2).sum(axis=0)

    vocal_presence_ratio = round(_mid_harmonic_ratio(H_power_mid, S_power_total), 3)

    n_frames = S.shape[1]
    frame_times = librosa.frames_to_time(np.arange(n_frames), sr=sr, hop_length=_HOP_LENGTH)
    window_sec = min(dur, 8.0 * bar_sec)

    intro_end_t = min(dur, leading_silence + window_sec)
    intro_mask = (frame_times >= leading_silence) & (frame_times <= intro_end_t)
    if not np.any(intro_mask):
        intro_mask = frame_times <= window_sec

    effective_end = max(0.0, dur - trailing_silence)
    outro_start_t = max(0.0, effective_end - window_sec)
    outro_mask = (frame_times >= outro_start_t) & (frame_times <= effective_end)
    if not np.any(outro_mask):
        outro_mask = frame_times >= max(0.0, dur - window_sec)

    intro_mid_harm_ratio = _mid_harmonic_ratio(H_power_mid[intro_mask], S_power_total[intro_mask])
    outro_mid_harm_ratio = _mid_harmonic_ratio(H_power_mid[outro_mask], S_power_total[outro_mask])

    intro_vocal_risk = bool(intro_mid_harm_ratio > _VOCAL_RISK_THRESHOLD)
    outro_vocal_risk = bool(outro_mid_harm_ratio > _VOCAL_RISK_THRESHOLD)

    return StructureVocalMetrics(
        intro_bars=intro_bars,
        intro_seconds=round(intro_seconds, 3),
        outro_bars=outro_bars,
        outro_seconds=round(outro_seconds, 3),
        intro_is_drum_friendly=not intro_vocal_risk,
        outro_is_drum_friendly=not outro_vocal_risk,
        vocal_presence_ratio=vocal_presence_ratio,
        intro_vocal_risk=intro_vocal_risk,
        outro_vocal_risk=outro_vocal_risk,
    )
