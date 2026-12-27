"""Tempo (BPM) estimation and beat grid extraction."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from cuekey.models import RhythmMetrics

# DJ-oriented plausible range; estimates outside are octave-folded into it.
MIN_BPM = 70.0
MAX_BPM = 180.0
_SILENCE_THRESHOLD_AMP = 10.0 ** (-50.0 / 20.0)  # -50 dBFS (~0.003162)


@dataclass
class BeatGrid:
    bpm: float
    beat_times: np.ndarray = field(default_factory=lambda: np.array([]))
    bpm_raw: float | None = None

    @property
    def downbeat_times(self) -> np.ndarray:
        """Approximate downbeats as every 4th beat from the first one."""
        return self.beat_times[::4]


def fold_bpm(bpm: float, low: float = MIN_BPM, high: float = MAX_BPM) -> float:
    """Fold half/double-tempo estimates into the plausible DJ range.

    The high bound is inclusive: 180.0 is a real tempo (rekordbox uses it
    for double-time urban/mambo tracks) and must stay representable.
    """
    if bpm <= 0:
        return bpm
    while bpm < low:
        bpm *= 2
    while bpm > high:
        bpm /= 2
    return bpm


def refine_bpm(bpm: float, beat_times: np.ndarray) -> float:
    """Re-derive BPM from the tracked beat grid.

    The tempogram estimate is quantized to coarse bins (a steady 128 BPM
    track can read as 129.2). The mean inter-beat interval is far more
    precise, but quiet intros/outros make the tracker miss beats, so
    intervals far from the median (missed/spurious beats) are discarded
    before averaging.
    """
    if beat_times.size < 16:
        return bpm
    intervals = np.diff(beat_times)
    median = float(np.median(intervals))
    if median <= 0:
        return bpm
    regular = intervals[np.abs(intervals - median) < 0.2 * median]
    if regular.size < 8:
        return bpm
    return 60.0 / float(regular.mean())


def snap_bpm(bpm: float, tolerance: float = 0.2) -> float:
    """Snap near-integer (or near-half) estimates to the clean value.

    DAW-produced music has exact tempos; an estimate of 127.93 is far more
    likely to be a 128.00 track than a genuinely fractional one. Estimates
    farther than the tolerance are kept as-is (vinyl rips, live drummers).
    """
    nearest_int = round(bpm)
    if abs(bpm - nearest_int) <= tolerance:
        return float(nearest_int)
    nearest_half = round(bpm * 2) / 2
    if abs(bpm - nearest_half) <= tolerance / 2:
        return nearest_half
    return bpm


# Common metrical confusions of beat trackers: 3:2 (syncopation), octave, 4:3.
_METRICAL_FACTORS = (1.5, 2 / 3, 2.0, 0.5, 4 / 3, 0.75)
_HOP_LENGTH = 512
_SWITCH_MARGIN = 1.05  # only re-level if clearly better, to avoid flip-flopping

# Log-normal tempo prior (Ellis 2007): backbeat accents every 2 beats make
# the half-tempo level autocorrelate as strongly as the true one (141 BPM
# techno reading as 70.5), so candidates are weighted toward club tempos.
_PRIOR_CENTER_BPM = 125.0
_PRIOR_OCTAVE_STD = 1.0


def _tempo_prior(bpm: float) -> float:
    return float(np.exp(-0.5 * (np.log2(bpm / _PRIOR_CENTER_BPM) / _PRIOR_OCTAVE_STD) ** 2))


def pick_metrical_level(bpm: float, onset_env: np.ndarray, sr: int) -> float:
    """Resolve metrical-level errors (e.g. locking onto 2/3 of the true tempo).

    Each candidate tempo is scored by the mean autocorrelation of the onset
    envelope at the first 8 multiples of its beat period: the true tempo
    aligns at every multiple, while a 3:2 mislock misses the odd ones.
    """
    import librosa

    if bpm <= 0:
        return bpm
    ac = librosa.autocorrelate(onset_env)
    if ac.size == 0 or ac[0] <= 0:
        return bpm
    ac = ac / ac[0]

    def score(candidate: float) -> float:
        lag = 60.0 * sr / (_HOP_LENGTH * candidate)
        total, used = 0.0, 0
        for k in range(1, 9):
            index = k * lag
            i0 = int(index)
            if i0 + 1 >= ac.size:
                break
            frac = index - i0
            total += (1 - frac) * ac[i0] + frac * ac[i0 + 1]
            used += 1
        return (total / used) * _tempo_prior(candidate) if used else 0.0

    base_score = score(bpm)
    best_bpm, best_score = bpm, base_score
    for factor in _METRICAL_FACTORS:
        candidate = fold_bpm(bpm * factor)
        candidate_score = score(candidate)
        if candidate_score > best_score:
            best_bpm, best_score = candidate, candidate_score
    if best_bpm != bpm and best_score > _SWITCH_MARGIN * base_score:
        return best_bpm
    return bpm


def local_maxima(x: np.ndarray) -> np.ndarray:
    """Boolean mask of local maxima (pure numpy)."""
    mask = np.zeros(len(x), dtype=bool)
    if len(x) >= 3:
        mask[1:-1] = (x[1:-1] > x[:-2]) & (x[1:-1] >= x[2:])
    return mask


def estimate_bpm(onset_env: np.ndarray, sr: int) -> float:
    """Base tempo from the onset autocorrelation, scored at 8 beat-period
    multiples over a candidate grid (same idea as pick_metrical_level)."""
    import librosa

    ac = librosa.autocorrelate(onset_env)
    if ac.size == 0 or ac[0] <= 0:
        return 120.0
    ac = ac / ac[0]
    best_bpm, best_score = 120.0, -np.inf
    for candidate in np.arange(MIN_BPM, MAX_BPM + 0.5, 0.5):
        lag = 60.0 * sr / (_HOP_LENGTH * candidate)
        total, used = 0.0, 0
        for k in range(1, 9):
            index = k * lag
            i0 = int(index)
            if i0 + 1 >= ac.size:
                break
            frac = index - i0
            total += (1 - frac) * ac[i0] + frac * ac[i0 + 1]
            used += 1
        if used:
            score = (total / used) * _tempo_prior(float(candidate))
            if score > best_score:
                best_bpm, best_score = float(candidate), score
    return best_bpm


def track_beats(onset_env: np.ndarray, sr: int, bpm: float,
                tightness: float = 100.0) -> np.ndarray:
    """Beat positions (frame indices) via Ellis' dynamic-programming tracker.

    Pure numpy implementation — librosa's version relies on numba
    @guvectorize kernels that segfault inside frozen (PyInstaller) apps.
    """
    n = len(onset_env)
    if n == 0 or bpm <= 0:
        return np.array([], dtype=int)
    period = max(1, round(60.0 * sr / (_HOP_LENGTH * bpm)))

    # Smooth the (normalized) envelope with a beat-length gaussian.
    std = onset_env.std(ddof=1)
    normalized = onset_env / std if std > 0 else onset_env
    window = np.exp(-0.5 * ((np.arange(-period, period + 1) * 32.0 / period) ** 2))
    localscore = np.convolve(normalized, window, mode="same")

    # DP: each frame links back to the best predecessor about one period ago.
    backlink = np.full(n, -1, dtype=int)
    cumscore = np.zeros(n)
    offsets = np.arange(-2 * period, -(period // 2) + 1)
    txcost = -tightness * np.log(-offsets / period) ** 2
    for i in range(n):
        window_idx = i + offsets
        valid = window_idx >= 0
        if not valid.any():
            cumscore[i] = localscore[i]
            continue
        scores = txcost[valid] + cumscore[window_idx[valid]]
        best = int(np.argmax(scores))
        cumscore[i] = localscore[i] + scores[best]
        backlink[i] = int(window_idx[valid][best])

    # Last beat: final strong local maximum of the cumulative score.
    maxima = local_maxima(cumscore)
    if not maxima.any():
        return np.array([], dtype=int)
    threshold = 0.5 * np.median(cumscore[maxima][cumscore[maxima] > 0]) \
        if (cumscore[maxima] > 0).any() else 0.0
    strong = np.flatnonzero(maxima & (cumscore >= threshold))
    if strong.size == 0:
        return np.array([], dtype=int)
    beats = [int(strong[-1])]
    while backlink[beats[-1]] >= 0:
        beats.append(int(backlink[beats[-1]]))
    return np.array(beats[::-1], dtype=int)


def _detect_tempo_from_onset(onset_env: np.ndarray, sr: int) -> BeatGrid:
    import librosa

    bpm_est = pick_metrical_level(estimate_bpm(onset_env, sr), onset_env, sr)
    beat_frames = track_beats(onset_env, sr, bpm_est)
    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=_HOP_LENGTH)
    raw_bpm = fold_bpm(refine_bpm(bpm_est, beat_times))
    snapped_bpm = snap_bpm(raw_bpm)
    return BeatGrid(
        bpm=round(snapped_bpm, 2),
        beat_times=beat_times,
        bpm_raw=round(raw_bpm, 2),
    )


def detect_tempo(y: np.ndarray, sr: int) -> BeatGrid:
    import librosa

    onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=_HOP_LENGTH)
    return _detect_tempo_from_onset(onset_env, sr)


def _to_mono_1d(y: np.ndarray) -> np.ndarray:
    arr = np.asarray(y, dtype=np.float32)
    if arr.ndim <= 1:
        return arr.reshape(-1)
    if arr.ndim == 2:
        axis = 0 if (arr.shape[0] <= 8 and arr.shape[1] >= arr.shape[0]) else 1
        return np.mean(arr, axis=axis, dtype=np.float32)
    return arr.reshape(-1)


def _measure_edge_silence(y: np.ndarray, sr: int) -> tuple[float, float]:
    """Measure contiguous leading and trailing silence (< -50 dBFS in 20ms frames)."""
    n = y.size
    if n == 0 or sr <= 0:
        return 0.0, 0.0
    frame_len = max(1, int(round(0.020 * sr)))
    n_full = n // frame_len
    dur = n / float(sr)
    if n_full == 0:
        rms = float(np.sqrt(np.mean(y ** 2)))
        return (round(dur, 3), round(dur, 3)) if rms < _SILENCE_THRESHOLD_AMP else (0.0, 0.0)

    fwd_frames = y[: n_full * frame_len].reshape(n_full, frame_len)
    fwd_rms = np.sqrt(np.mean(fwd_frames ** 2, axis=1))
    fwd_active = np.flatnonzero(fwd_rms >= _SILENCE_THRESHOLD_AMP)
    if fwd_active.size == 0:
        rem = y[n_full * frame_len :]
        if rem.size > 0 and float(np.sqrt(np.mean(rem ** 2))) >= _SILENCE_THRESHOLD_AMP:
            leading = (n_full * frame_len) / float(sr)
        else:
            return round(dur, 3), round(dur, 3)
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
    return round(leading, 3), round(trailing, 3)


def _compute_bpm_confidence(beat_times: np.ndarray) -> float:
    """Tempo regularity confidence in [0, 1] from inter-beat intervals."""
    if beat_times.size < 4:
        return 0.0
    intervals = np.diff(beat_times)
    median_ibi = float(np.median(intervals))
    mean_ibi = float(np.mean(intervals))
    if median_ibi <= 0 or mean_ibi <= 0:
        return 0.0
    reg_mask = np.abs(intervals - median_ibi) <= 0.15 * median_ibi
    reg_fraction = float(np.mean(reg_mask))
    cv = float(np.std(intervals) / mean_ibi)
    inv_cv_score = float(np.clip(1.0 - 2.5 * cv, 0.0, 1.0))
    return round(float(np.clip(0.5 * reg_fraction + 0.5 * inv_cv_score, 0.0, 1.0)), 3)


# A short window often scores an unrelated metrical level (e.g. 152 on a 120
# BPM intro) only marginally above the track tempo, so the track tempo wins
# unless the other candidate is clearly stronger.
_NEAR_REF_RATIO = 0.90
_NEAR_REF_SPAN = 0.08


def _window_tempo(w_env: np.ndarray, sr: int, ref_bpm: float) -> float:
    """Local tempo of one drift window, measured on the autocorrelation peak."""
    import librosa

    ac = librosa.autocorrelate(w_env)
    if ac.size == 0 or ac[0] <= 0:
        return 0.0
    ac = ac / ac[0]

    def score(candidate: float) -> float:
        lag = 60.0 * sr / (_HOP_LENGTH * candidate)
        values = []
        for k in range(1, 9):
            index = k * lag
            i0 = int(index)
            if i0 + 1 >= ac.size:
                break
            frac = index - i0
            values.append((1 - frac) * ac[i0] + frac * ac[i0 + 1])
        return float(np.mean(values)) if values else 0.0

    best = pick_metrical_level(estimate_bpm(w_env, sr), w_env, sr)
    if ref_bpm > 0 and best > 0:
        while best < ref_bpm / np.sqrt(2.0):
            best *= 2.0
        while best > ref_bpm * np.sqrt(2.0):
            best /= 2.0
        grid = ref_bpm * np.arange(1.0 - _NEAR_REF_SPAN, 1.0 + _NEAR_REF_SPAN, 0.005)
        near = float(max(grid, key=score))
        near_score = score(near) * _tempo_prior(near)
        if near_score >= _NEAR_REF_RATIO * score(best) * _tempo_prior(best):
            best = near

    return _peak_bpm(ac, sr, best)


def _peak_bpm(ac: np.ndarray, sr: int, bpm: float) -> float:
    """Sharpen a tempo estimate from the autocorrelation peaks at beat multiples.

    One frame is several BPM wide at the first multiple; a parabolic fit around
    each peak, with later (finer) multiples weighted more, removes that step.
    """
    lag = 60.0 * sr / (_HOP_LENGTH * bpm)
    total, weight = 0.0, 0.0
    for k in range(1, 9):
        centre = int(round(k * lag))
        if centre + 4 >= ac.size or centre < 4:
            break
        peak = centre - 2 + int(np.argmax(ac[centre - 2 : centre + 3]))
        left, mid, right = ac[peak - 1], ac[peak], ac[peak + 1]
        curve = left - 2.0 * mid + right
        if mid <= 0 or curve >= 0 or mid < left or mid < right:
            continue
        position = peak + 0.5 * (left - right) / curve
        w = float(mid) * k * k
        total += w * position / k
        weight += w
        lag = total / weight
    return 60.0 * sr / (_HOP_LENGTH * lag) if weight else bpm


def _supported_windows(bpms: list[float], tolerance: float = 0.03) -> list[float]:
    """Drop lone misreadings: a real tempo change shows up in adjacent windows.

    Breakdowns and sparse intros give scattered one-off values that would
    otherwise decide the max-min spread of a whole track. If fewer than half of
    the windows agree with a neighbour, the tempo is genuinely unstable and all
    of them are kept.
    """
    kept = [
        value
        for i, value in enumerate(bpms)
        if any(abs(value - other) <= tolerance * value for other in bpms[max(0, i - 1):i] + bpms[i + 1:i + 2])
    ]
    if len(kept) * 2 < len(bpms):
        return bpms
    return _without_lone_spikes(kept)


def _without_lone_spikes(bpms: list[float], tolerance: float = 0.004) -> list[float]:
    """Drop a single window that jumps away while both sides of it agree.

    A fill or a breakdown shifts one window by a beat or two per minute. A real
    tempo change or a steady slide does not return to the old value at once.
    """
    if len(bpms) < 5:
        return bpms
    kept = []
    for i, value in enumerate(bpms):
        # The two nearest windows on each side (more on one side at the edges).
        around = bpms[max(0, i - 2):i] + bpms[i + 1:i + 3]
        level = float(np.median(around))
        lone = abs(value - level) > tolerance * level and all(
            abs(other - level) <= tolerance * level
            for other in bpms[max(0, i - 1):i] + bpms[i + 1:i + 2]
        )
        if not lone:
            kept.append(value)
    return kept


def _compute_tempo_drift(
    onset_env: np.ndarray,
    sr: int,
    dur: float,
    leading_silence_sec: float,
    trailing_silence_sec: float,
    ref_bpm: float,
) -> tuple[list[float], float, float, bool]:
    """Sliding-window local BPM estimation for tracks >= 16s."""
    import librosa

    if dur < 16.0 or onset_env.size == 0 or sr <= 0:
        return [], 0.0, 0.0, True

    t_start = leading_silence_sec
    t_end = max(t_start, dur - trailing_silence_sec)
    active_dur = t_end - t_start

    win_sec = 8.0 if active_dur >= 14.0 else 6.0
    hop_sec = 4.0 if win_sec == 8.0 else 3.0
    if active_dur < win_sec + 2.0:
        return [], 0.0, 0.0, True

    fps = sr / float(_HOP_LENGTH)
    start_f = max(0, int(round(t_start * fps)))
    end_f = min(int(onset_env.size), int(round(t_end * fps)))
    win_f = max(16, int(round(win_sec * fps)))
    hop_f = max(8, int(round(hop_sec * fps)))
    if end_f - start_f < win_f:
        return [], 0.0, 0.0, True

    starts = list(range(start_f, end_f - win_f + 1, hop_f))
    last_anchor = end_f - win_f
    if not starts or (last_anchor - starts[-1]) >= max(1, hop_f // 3):
        starts.append(last_anchor)

    window_bpms: list[float] = []
    for s in starts:
        w_env = onset_env[s : s + win_f]
        if w_env.size < 16 or float(np.max(w_env)) <= 1e-4:
            continue
        if int(np.count_nonzero(w_env > 1e-4)) < 6:
            continue
        w_bpm = _window_tempo(w_env, sr, ref_bpm)
        if w_bpm > 0:
            window_bpms.append(round(float(w_bpm), 2))

    if len(window_bpms) < 2:
        return window_bpms, 0.0, 0.0, True

    arr = np.asarray(_supported_windows(window_bpms), dtype=float)
    drift_std = round(float(np.std(arr)), 2)
    drift_range = round(float(np.max(arr) - np.min(arr)), 2)
    is_steady = bool(drift_range <= 1.2 and drift_std <= 0.6)
    return window_bpms, drift_std, drift_range, is_steady


def _detect_first_beat_sec(
    grid: BeatGrid,
    onset_env: np.ndarray,
    sr: int,
    leading_silence_sec: float,
) -> float:
    """Timestamp of first real beat or first onset transient after leading silence."""
    import librosa

    if grid.beat_times.size > 0 and float(grid.beat_times[0]) >= leading_silence_sec:
        return round(float(grid.beat_times[0]), 3)

    if onset_env.size == 0 or sr <= 0:
        return 0.0
    max_env = float(np.max(onset_env))
    if max_env <= 0.0:
        return 0.0

    hop_sec = _HOP_LENGTH / float(sr)
    env_times = librosa.frames_to_time(
        np.arange(onset_env.size), sr=sr, hop_length=_HOP_LENGTH
    )
    min_time = max(0.0, leading_silence_sec - hop_sec)
    min_height = max(1e-4, 0.10 * max_env)
    peak_mask = local_maxima(onset_env) & (onset_env >= min_height) & (env_times >= min_time)
    if np.any(peak_mask):
        idx = int(np.flatnonzero(peak_mask)[0])
        return round(max(leading_silence_sec, float(env_times[idx])), 3)

    above = np.flatnonzero((onset_env >= min_height) & (env_times >= min_time))
    if above.size > 0:
        return round(max(leading_silence_sec, float(env_times[int(above[0])])), 3)
    return round(leading_silence_sec, 3)


def analyze_rhythm(
    y: np.ndarray,
    sr: int,
    grid: BeatGrid | None = None,
) -> tuple[BeatGrid, RhythmMetrics]:
    """Extract beat grid and detailed DJ rhythm/drift/offset diagnostics."""
    import librosa

    y_mono = _to_mono_1d(y)
    if y_mono.size == 0 or sr <= 0:
        empty_grid = grid if grid is not None else BeatGrid(bpm=0.0, bpm_raw=0.0)
        return empty_grid, RhythmMetrics(
            bpm_raw=0.0,
            bpm_snapped=0.0,
            bpm_half=0.0,
            bpm_double=0.0,
        )

    dur = y_mono.size / float(sr)
    leading_silence_sec, trailing_silence_sec = _measure_edge_silence(y_mono, sr)
    onset_env = librosa.onset.onset_strength(y=y_mono, sr=sr, hop_length=_HOP_LENGTH)

    if grid is None:
        grid = _detect_tempo_from_onset(onset_env, sr)

    hop_sec = _HOP_LENGTH / float(sr)
    active_beats = grid.beat_times[
        (grid.beat_times >= max(0.0, leading_silence_sec - hop_sec))
        & (grid.beat_times <= dur - trailing_silence_sec + hop_sec)
    ]

    if active_beats.size >= 16 and (leading_silence_sec > 0.0 or trailing_silence_sec > 0.0):
        base_est = grid.bpm_raw if grid.bpm_raw is not None else grid.bpm
        bpm_raw = round(float(fold_bpm(refine_bpm(base_est, active_beats))), 2)
    elif grid.bpm_raw is not None:
        bpm_raw = round(float(grid.bpm_raw), 2)
    else:
        bpm_raw = round(float(fold_bpm(refine_bpm(grid.bpm, grid.beat_times))), 2)

    if grid.bpm_raw is None:
        grid = BeatGrid(bpm=grid.bpm, beat_times=grid.beat_times, bpm_raw=bpm_raw)

    bpm_snapped = round(float(grid.bpm), 2)
    bpm_half = round(bpm_raw / 2.0, 2)
    bpm_double = round(bpm_raw * 2.0, 2)

    beats_for_conf = active_beats if active_beats.size >= 4 else grid.beat_times
    bpm_confidence = _compute_bpm_confidence(beats_for_conf)

    window_bpms, drift_std, drift_range, is_steady = _compute_tempo_drift(
        onset_env=onset_env,
        sr=sr,
        dur=dur,
        leading_silence_sec=leading_silence_sec,
        trailing_silence_sec=trailing_silence_sec,
        ref_bpm=bpm_raw,
    )
    # On a steady track the window median is more reliable than the beat grid,
    # which drifts when the tracker loses a quiet intro.
    if is_steady and window_bpms:
        median = float(np.median(_supported_windows(window_bpms)))
        if abs(median - bpm_raw) <= 0.03 * bpm_raw:
            bpm_raw = round(median, 2)
            bpm_snapped = round(snap_bpm(bpm_raw), 2)
            bpm_half = round(bpm_raw / 2.0, 2)
            bpm_double = round(bpm_raw * 2.0, 2)
            grid = BeatGrid(bpm=bpm_snapped, beat_times=grid.beat_times, bpm_raw=bpm_raw)

    first_beat_sec = _detect_first_beat_sec(grid, onset_env, sr, leading_silence_sec)

    metrics = RhythmMetrics(
        bpm_raw=bpm_raw,
        bpm_snapped=bpm_snapped,
        bpm_half=bpm_half,
        bpm_double=bpm_double,
        bpm_confidence=bpm_confidence,
        drift_bpm_std=drift_std,
        drift_bpm_range=drift_range,
        window_bpms=window_bpms,
        is_steady_tempo=is_steady,
        first_beat_sec=first_beat_sec,
        leading_silence_sec=leading_silence_sec,
        trailing_silence_sec=trailing_silence_sec,
    )
    return grid, metrics
