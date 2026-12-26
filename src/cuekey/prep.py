"""Safe, non-destructive one-click DJ audio preparation helpers.

All operations write a new sibling (or output_dir) file with a clear suffix and
collision counter — original user files are NEVER modified or overwritten.
"""

from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from cuekey.models import TrackAnalysis

_CLEAN_BAR_CHOICES = (1, 2, 4, 8, 16, 32)
_STANDARD_DJ_SRS = (44100, 48000)


def _unique_output_path(
    source: Path,
    suffix_tag: str,
    ext: str,
    output_dir: Path | None = None,
) -> Path:
    """Build a collision-free output path that never overwrites source or existing files."""
    src_resolved = Path(source).resolve()
    target_dir = Path(output_dir) if output_dir is not None else Path(source).parent
    target_dir.mkdir(parents=True, exist_ok=True)

    ext_clean = ext if ext.startswith(".") else f".{ext}"
    stem = Path(source).stem

    candidate = target_dir / f"{stem}{suffix_tag}{ext_clean}"
    counter = 1
    while candidate.exists() or candidate.resolve() == src_resolved:
        candidate = target_dir / f"{stem}{suffix_tag}_{counter}{ext_clean}"
        counter += 1
    return candidate


def _read_native_audio(path: Path) -> tuple[np.ndarray, int]:
    """Read float32 2D audio (frames, channels) at native sample rate."""
    try:
        samples, sr = sf.read(str(path), dtype="float32", always_2d=True)
        if samples.size == 0:
            raise ValueError(f"Empty audio file: {path}")
        return samples, int(sr)
    except Exception:
        pass

    # Fallback through ffmpeg -> temporary WAV for formats soundfile doesn't decode (e.g. M4A/AAC)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(path),
            "-vn",
            "-acodec",
            "pcm_f32le",
            tmp.name,
        ]
        subprocess.run(cmd, check=True, timeout=60)
        samples, sr = sf.read(tmp.name, dtype="float32", always_2d=True)
        if samples.size == 0:
            raise ValueError(f"Empty decoded audio: {path}")
        return samples, int(sr)


def _ensure_standard_sr(samples: np.ndarray, sr: int) -> tuple[np.ndarray, int]:
    """Keep 44.1/48 kHz native SR; resample non-standard SRs cleanly to 44.1 kHz."""
    if sr in _STANDARD_DJ_SRS:
        return samples, sr
    target_sr = 44100
    g = math.gcd(target_sr, sr)
    up = target_sr // g
    down = sr // g
    resampled = resample_poly(samples, up, down, axis=0).astype(np.float32, copy=False)
    return resampled, target_sr


def _apply_micro_fade(samples: np.ndarray, sr: int, fade_ms: float) -> np.ndarray:
    """Apply in-place linear micro fade-in and fade-out and pin endpoints to exact 0.0."""
    n = samples.shape[0]
    if n < 2:
        if n == 1:
            samples[0] = 0.0
        return samples
    fade_frames = min(max(2, int(round((fade_ms / 1000.0) * sr))), n // 2)
    ramp = np.linspace(0.0, 1.0, fade_frames, dtype=np.float32)[:, np.newaxis]
    samples[:fade_frames] *= ramp
    samples[-fade_frames:] *= ramp[::-1]
    samples[0] = 0.0
    samples[-1] = 0.0
    return samples


def trim_leading_trailing_silence(
    path: Path,
    threshold_db: float = -50.0,
    output_dir: Path | None = None,
    output_format: str = "wav",
) -> Path:
    """Trim leading and trailing silence below threshold_db with a 2ms click-free fade."""
    src = Path(path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")
    fmt = output_format.lower().lstrip(".")
    if fmt not in ("wav", "mp3"):
        raise ValueError(f"output_format must be 'wav' or 'mp3', got {output_format!r}")

    samples, sr = _read_native_audio(src)
    thresh_amp = 10.0 ** (float(threshold_db) / 20.0)
    frame_peak = np.max(np.abs(samples), axis=1)
    active = np.flatnonzero(frame_peak > thresh_amp)

    if active.size > 0:
        start_idx = int(active[0])
        end_idx = int(active[-1]) + 1
        trimmed = samples[start_idx:end_idx].copy()
    else:
        trimmed = samples.copy()

    trimmed, out_sr = _ensure_standard_sr(trimmed, sr)
    _apply_micro_fade(trimmed, out_sr, fade_ms=2.0)

    if fmt == "wav":
        out_path = _unique_output_path(src, "_trimmed", ".wav", output_dir)
        sf.write(str(out_path), trimmed, out_sr, subtype="PCM_16")
        return out_path

    out_path = _unique_output_path(src, "_trimmed", ".mp3", output_dir)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp_wav:
        sf.write(tmp_wav.name, trimmed, out_sr, subtype="PCM_16")
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            tmp_wav.name,
            "-vn",
            "-ar",
            str(out_sr),
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "320k",
            "-abr",
            "0",
            str(out_path),
        ]
        subprocess.run(cmd, check=True, timeout=60)
    return out_path


def convert_to_clean_format(
    path: Path,
    target: str = "wav",
    sample_rate: int = 44100,
    output_dir: Path | None = None,
) -> Path:
    """Convert audio to deck-safe PCM WAV or true CBR 320 kbps MP3 via ffmpeg."""
    src = Path(path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")
    if sample_rate <= 0:
        raise ValueError(f"Invalid sample_rate: {sample_rate}")

    if target == "wav":
        out_path = _unique_output_path(src, "_clean", ".wav", output_dir)
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-vn",
            "-ar",
            str(int(sample_rate)),
            "-codec:a",
            "pcm_s16le",
            str(out_path),
        ]
    elif target == "mp3_cbr320":
        out_path = _unique_output_path(src, "_320cbr", ".mp3", output_dir)
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-vn",
            "-ar",
            str(int(sample_rate)),
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "320k",
            "-abr",
            "0",
            str(out_path),
        ]
    else:
        raise ValueError(f"target must be 'wav' or 'mp3_cbr320', got {target!r}")

    subprocess.run(cmd, check=True, timeout=60)
    return out_path


def fix_loop_bars(
    path: Path,
    bpm: float,
    bars: int | None = None,
    output_dir: Path | None = None,
) -> Path:
    """Trim or pad a loop from first onset to an exact 4/4 bar count with 3ms micro-fades."""
    src = Path(path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")
    if bpm <= 0:
        raise ValueError(f"bpm must be > 0, got {bpm}")
    if bars is not None and bars <= 0:
        raise ValueError(f"bars must be > 0, got {bars}")

    samples, sr = _read_native_audio(src)
    samples, out_sr = _ensure_standard_sr(samples, sr)

    thresh_amp = 10.0 ** (-50.0 / 20.0)
    frame_peak = np.max(np.abs(samples), axis=1)
    active = np.flatnonzero(frame_peak > thresh_amp)

    start_idx = int(active[0]) if active.size > 0 else 0
    working = samples[start_idx:].copy()

    if bars is None:
        active_frames = (
            int(active[-1]) - start_idx + 1 if active.size > 0 else samples.shape[0]
        )
        active_sec = active_frames / float(out_sr)
        est_bars = (active_sec * float(bpm) / 60.0) / 4.0
        target_bars = min(_CLEAN_BAR_CHOICES, key=lambda b: abs(est_bars - b))
    else:
        target_bars = int(bars)

    target_seconds = 4.0 * float(target_bars) * 60.0 / float(bpm)
    target_frames = max(4, int(round(target_seconds * out_sr)))

    if working.shape[0] >= target_frames:
        loop_audio = working[:target_frames].copy()
    else:
        # Smoothly fade out the existing tail before zero-padding to avoid an internal click
        if working.shape[0] >= 4:
            tail_fade = min(max(2, int(round(0.003 * out_sr))), working.shape[0] // 2)
            tail_ramp = np.linspace(1.0, 0.0, tail_fade, dtype=np.float32)[:, np.newaxis]
            working[-tail_fade:] *= tail_ramp
        pad_frames = target_frames - working.shape[0]
        loop_audio = np.pad(
            working,
            ((0, pad_frames), (0, 0)),
            mode="constant",
        ).astype(np.float32, copy=False)

    _apply_micro_fade(loop_audio, out_sr, fade_ms=3.0)

    out_path = _unique_output_path(src, f"_{target_bars}bar_loop", ".wav", output_dir)
    sf.write(str(out_path), loop_audio, out_sr, subtype="PCM_16")
    return out_path


def _choose_clean_sr(path: Path, analysis: TrackAnalysis | None) -> int:
    if (
        analysis is not None
        and analysis.quality is not None
        and analysis.quality.sample_rate in _STANDARD_DJ_SRS
    ):
        return analysis.quality.sample_rate
    try:
        sr = int(sf.info(str(path)).samplerate)
        if sr in _STANDARD_DJ_SRS:
            return sr
    except Exception:
        pass
    return 44100


def apply_fix(
    path: Path,
    action: str,
    analysis: TrackAnalysis | None = None,
    output_dir: Path | None = None,
) -> Path:
    """Dispatch a feedback fix_action to the corresponding safe preparation helper."""
    src = Path(path)
    if action == "trim_silence":
        return trim_leading_trailing_silence(src, threshold_db=-50.0, output_dir=output_dir)

    if action == "convert_cbr":
        target_sr = _choose_clean_sr(src, analysis)
        return convert_to_clean_format(
            src,
            target="mp3_cbr320",
            sample_rate=target_sr,
            output_dir=output_dir,
        )

    if action == "convert_wav":
        target_sr = _choose_clean_sr(src, analysis)
        return convert_to_clean_format(
            src,
            target="wav",
            sample_rate=target_sr,
            output_dir=output_dir,
        )

    if action == "trim_loop_bars":
        bpm = 0.0
        bars: int | None = None
        if analysis is not None:
            if analysis.rhythm is not None and analysis.rhythm.bpm_snapped > 0:
                bpm = analysis.rhythm.bpm_snapped
            elif analysis.bpm > 0:
                bpm = analysis.bpm
            if analysis.loop is not None and analysis.loop.nearest_clean_bars > 0:
                bars = analysis.loop.nearest_clean_bars
        if bpm <= 0:
            from cuekey.analysis.tempo import detect_tempo
            from cuekey.audio import load_audio

            y, sr = load_audio(src)
            bpm = detect_tempo(y, sr).bpm
        return fix_loop_bars(src, bpm=bpm, bars=bars, output_dir=output_dir)

    raise ValueError(
        f"Unsupported fix action {action!r}; expected one of "
        "('trim_silence', 'convert_cbr', 'convert_wav', 'trim_loop_bars')"
    )
