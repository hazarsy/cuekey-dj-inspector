"""Audio technical quality, loudness (LUFS), clipping, VBR, and fake-HQ analysis."""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Any

import mutagen
import mutagen.mp3
import numpy as np
import pyloudnorm as pyln
import soundfile as sf
from scipy.ndimage import uniform_filter1d
from scipy.signal import welch

from cuekey.models import QualityMetrics

_LOSSLESS_FORMATS = {"WAV", "FLAC", "AIFF", "ALAC"}
_STANDARD_MP3_BITRATES_KBPS = {
    32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320,
}
_EXT_FORMAT_MAP = {
    ".wav": "WAV",
    ".wave": "WAV",
    ".mp3": "MP3",
    ".flac": "FLAC",
    ".aiff": "AIFF",
    ".aif": "AIFF",
    ".aifc": "AIFF",
    ".m4a": "M4A",
    ".mp4": "M4A",
    ".aac": "AAC",
    ".ogg": "OGG",
    ".oga": "OGG",
    ".opus": "OPUS",
}

# Cap analysis segments on very long mixes to keep CPU and RAM fast.
_MAX_LOUDNESS_SECONDS = 180.0
_MAX_SPECTRUM_SECONDS = 45.0
_MAX_DIRECT_READ_SECONDS = 600.0
_TARGET_CLUB_LUFS = -9.0
_MAX_RECOMMENDED_PEAK_DBFS = -0.5


def _probe_with_ffprobe(path: Path) -> dict[str, Any]:
    """Fallback metadata probe via ffprobe JSON output."""
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return {}
        return json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def _inspect_container_metadata(path: Path) -> tuple[str, int, int, int | None, str]:
    """Extract (format_name, sample_rate, channels, bitrate_kbps, bitrate_mode)."""
    ext = path.suffix.lower()
    format_name = _EXT_FORMAT_MAP.get(ext, ext.lstrip(".").upper())
    sample_rate = 0
    channels = 0
    bitrate_kbps: int | None = None
    bitrate_mode = "UNKNOWN"

    # 1. Try soundfile.info for fast container/PCM info
    try:
        sf_info = sf.info(str(path))
        sample_rate = int(sf_info.samplerate)
        channels = int(sf_info.channels)
        if not format_name and sf_info.format:
            format_name = str(sf_info.format).upper()
    except Exception:
        pass

    # 2. Inspect codec & bitrate details via mutagen
    mfile = None
    try:
        mfile = mutagen.File(str(path))
    except Exception:
        mfile = None

    if mfile is not None and getattr(mfile, "info", None) is not None:
        info = mfile.info
        if sample_rate <= 0 and getattr(info, "sample_rate", 0):
            sample_rate = int(info.sample_rate)
        if channels <= 0 and getattr(info, "channels", 0):
            channels = int(info.channels)
        raw_bitrate = getattr(info, "bitrate", None)
        if raw_bitrate and raw_bitrate > 0:
            bitrate_kbps = int(round(float(raw_bitrate) / 1000.0))

        codec_str = str(getattr(info, "codec", "")).lower()
        if codec_str == "alac":
            bitrate_mode = "LOSSLESS"

        if isinstance(mfile, mutagen.mp3.MP3) or format_name == "MP3":
            format_name = "MP3"
            try:
                mp3_info = (
                    info
                    if isinstance(mfile, mutagen.mp3.MP3)
                    else mutagen.mp3.MP3(str(path)).info
                )
                if getattr(mp3_info, "bitrate", 0):
                    bitrate_kbps = int(round(float(mp3_info.bitrate) / 1000.0))
                bmode = getattr(mp3_info, "bitrate_mode", mutagen.mp3.BitrateMode.UNKNOWN)
                if bmode == mutagen.mp3.BitrateMode.CBR:
                    bitrate_mode = "CBR"
                elif bmode == mutagen.mp3.BitrateMode.VBR:
                    bitrate_mode = "VBR"
                elif bmode == mutagen.mp3.BitrateMode.ABR:
                    bitrate_mode = "ABR"
                else:
                    raw_bps = int(getattr(mp3_info, "bitrate", 0) or 0)
                    exact_kbps = raw_bps // 1000 if raw_bps % 1000 == 0 else -1
                    if exact_kbps in _STANDARD_MP3_BITRATES_KBPS:
                        bitrate_mode = "CBR"
                    else:
                        bitrate_mode = "UNKNOWN"
            except Exception:
                pass

    # 3. Fallback to ffprobe when sample_rate/channels/format are still missing
    if sample_rate <= 0 or channels <= 0 or not format_name:
        probe = _probe_with_ffprobe(path)
        streams = probe.get("streams") or []
        audio_stream = next(
            (s for s in streams if s.get("codec_type") == "audio"),
            streams[0] if streams else {},
        )
        fmt_block = probe.get("format") or {}
        if sample_rate <= 0 and audio_stream.get("sample_rate"):
            sample_rate = int(audio_stream["sample_rate"])
        if channels <= 0 and audio_stream.get("channels"):
            channels = int(audio_stream["channels"])
        if bitrate_kbps is None:
            br = audio_stream.get("bit_rate") or fmt_block.get("bit_rate")
            if br:
                try:
                    bitrate_kbps = int(round(float(br) / 1000.0))
                except (TypeError, ValueError):
                    pass
        codec_name = str(audio_stream.get("codec_name") or "").lower()
        if not format_name and codec_name:
            format_name = codec_name.upper()
        if codec_name == "alac" or codec_name.startswith("pcm_") or codec_name == "flac":
            bitrate_mode = "LOSSLESS"

    if format_name in _LOSSLESS_FORMATS:
        bitrate_mode = "LOSSLESS"

    return format_name, sample_rate, channels, bitrate_kbps, bitrate_mode


def _decode_via_ffmpeg(
    path: Path, sample_rate: int, channels: int, max_seconds: float = _MAX_LOUDNESS_SECONDS
) -> tuple[np.ndarray, int]:
    """Decode native-SR float32 audio using an ffmpeg pipe (fallback for M4A/AAC)."""
    sr = sample_rate if sample_rate > 0 else 44100
    ch = max(1, min(channels if channels > 0 else 2, 2))
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-t",
        f"{max_seconds:.1f}",
        "-vn",
        "-f",
        "f32le",
        "-acodec",
        "pcm_f32le",
        "-ar",
        str(sr),
        "-ac",
        str(ch),
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=30, check=True)
    raw = np.frombuffer(proc.stdout, dtype=np.float32)
    if raw.size == 0:
        raise ValueError(f"Empty audio decoded from {path}")
    usable = (raw.size // ch) * ch
    samples = raw[:usable].reshape(-1, ch)
    return samples, sr


def _load_native_audio(
    path: Path, hint_sr: int, hint_channels: int
) -> tuple[np.ndarray, int, float, int, float, float]:
    """Load audio for quality analysis at native SR.

    Returns:
        (representative_samples_2d, sr, total_duration_sec,
         clipped_samples, max_abs, rms)
    """
    try:
        with sf.SoundFile(str(path), mode="r") as f:
            sr = int(f.samplerate)
            total_frames = int(f.frames)
            max_direct_frames = int(_MAX_DIRECT_READ_SECONDS * sr)

            if 0 < total_frames <= max_direct_frames:
                samples = f.read(dtype="float32", always_2d=True)
                total_frames = samples.shape[0]
                duration = total_frames / sr if sr > 0 else 0.0
                if samples.size == 0:
                    return samples, sr, 0.0, 0, 0.0, 0.0
                abs_s = np.abs(samples)
                max_abs = float(np.max(abs_s))
                clipped = int(np.count_nonzero(abs_s >= 0.999))
                rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
                return samples, sr, duration, clipped, max_abs, rms

            # Very long mix (> 10 min) or unknown frame count: stream blocks for peak/clipping
            # and keep a centered representative segment for LUFS + spectrum.
            rep_max_frames = int(_MAX_LOUDNESS_SECONDS * sr)
            rep_start = max(0, (total_frames - rep_max_frames) // 2) if total_frames > 0 else 0
            rep_end = rep_start + rep_max_frames

            clipped = 0
            max_abs = 0.0
            sum_sq = 0.0
            total_values = 0
            frames_read = 0
            rep_chunks: list[np.ndarray] = []

            for block in f.blocks(blocksize=65536, dtype="float32", always_2d=True):
                b_frames = block.shape[0]
                if b_frames == 0:
                    continue
                abs_b = np.abs(block)
                b_max = float(np.max(abs_b))
                if b_max > max_abs:
                    max_abs = b_max
                clipped += int(np.count_nonzero(abs_b >= 0.999))
                sum_sq += float(np.sum(np.square(block, dtype=np.float64)))
                total_values += block.size

                b_start = frames_read
                b_end = frames_read + b_frames
                if b_end > rep_start and b_start < rep_end:
                    s0 = max(0, rep_start - b_start)
                    s1 = min(b_frames, rep_end - b_start)
                    rep_chunks.append(block[s0:s1].copy())
                frames_read = b_end

            rep_samples = (
                np.concatenate(rep_chunks, axis=0)
                if rep_chunks
                else np.empty((0, max(1, f.channels)), dtype=np.float32)
            )
            rms = math.sqrt(sum_sq / total_values) if total_values > 0 else 0.0
            duration = frames_read / sr if sr > 0 else 0.0
            return rep_samples, sr, duration, clipped, max_abs, rms
    except Exception:
        pass

    # Fallback 1: ffmpeg pipe
    try:
        samples, sr = _decode_via_ffmpeg(path, hint_sr, hint_channels)
    except Exception:
        # Fallback 2: librosa native SR load
        import librosa

        y, loaded_sr = librosa.load(str(path), sr=None, mono=False)
        sr = int(loaded_sr)
        if y.ndim == 1:
            samples = y[:, np.newaxis].astype(np.float32, copy=False)
        else:
            samples = y.T.astype(np.float32, copy=False)

    duration = samples.shape[0] / sr if sr > 0 else 0.0
    if samples.size == 0:
        return samples, sr, 0.0, 0, 0.0, 0.0
    abs_s = np.abs(samples)
    max_abs = float(np.max(abs_s))
    clipped = int(np.count_nonzero(abs_s >= 0.999))
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    return samples, sr, duration, clipped, max_abs, rms


def _middle_slice(samples: np.ndarray, sr: int, max_seconds: float) -> np.ndarray:
    """Return a centered segment of up to max_seconds frames."""
    max_frames = int(max_seconds * sr)
    total = samples.shape[0]
    if total <= max_frames or max_frames <= 0:
        return samples
    start = (total - max_frames) // 2
    return samples[start : start + max_frames]


def _estimate_spectral_cutoff_hz(samples: np.ndarray, sr: int) -> float:
    """Estimate high-frequency cutoff in Hz using Welch spectrum on middle segment."""
    if sr < 12000 or samples.size == 0:
        return 0.0

    seg = _middle_slice(samples, sr, _MAX_SPECTRUM_SECONDS)
    mono = seg.mean(axis=1) if seg.ndim > 1 and seg.shape[1] > 1 else seg.reshape(-1)
    if mono.size < 2048:
        return 0.0

    nperseg = min(4096, mono.size)
    freqs, pxx = welch(mono, fs=sr, nperseg=nperseg, scaling="spectrum")
    psd_db = 10.0 * np.log10(np.maximum(pxx, 1e-20))
    smoothed_db = uniform_filter1d(psd_db, size=7, mode="nearest")

    passband_mask = (freqs >= 1000.0) & (freqs <= min(8000.0, sr * 0.45))
    if not np.any(passband_mask):
        return 0.0

    ref_db = float(np.median(smoothed_db[passband_mask]))
    # If the 1..8 kHz passband itself has negligible energy (silence or sub-only tone),
    # high-frequency rolloff cannot be meaningfully inferred.
    if ref_db < -95.0:
        return 0.0

    high_mask = (freqs > 4000.0) & (smoothed_db >= ref_db - 42.0)
    if not np.any(high_mask):
        return 0.0

    cutoff = float(freqs[high_mask][-1])
    return float(round(cutoff / 100.0) * 100.0)


def analyze_quality(path: Path) -> QualityMetrics:
    """Inspect audio container/codec quality, loudness (LUFS), clipping, and fake-HQ rolloff."""
    target = Path(path)
    format_name, meta_sr, meta_ch, bitrate_kbps, bitrate_mode = _inspect_container_metadata(target)

    samples, sr, duration, clipped_samples, max_abs, rms = _load_native_audio(
        target, meta_sr, meta_ch
    )
    native_sr = meta_sr if meta_sr > 0 else sr
    channels = meta_ch if meta_ch > 0 else (samples.shape[1] if samples.ndim == 2 else 1)

    if max_abs > 1e-6:
        peak_raw = 20.0 * math.log10(max_abs)
        sample_peak_dbfs = round(peak_raw, 2)
    else:
        peak_raw = -120.0
        sample_peak_dbfs = -120.0

    if max_abs > 1e-6 and rms > 1e-6:
        rms_dbfs = 20.0 * math.log10(rms)
        dynamic_range_lu: float | None = round(max(0.0, peak_raw - rms_dbfs), 2)
    else:
        dynamic_range_lu = None

    has_clipping = clipped_samples >= 8

    integrated_lufs: float | None = None
    if duration >= 0.5 and native_sr > 0 and samples.shape[0] >= int(0.45 * native_sr):
        loudness_seg = _middle_slice(samples, native_sr, _MAX_LOUDNESS_SECONDS)
        try:
            meter = pyln.Meter(native_sr)
            lufs_val = float(meter.integrated_loudness(loudness_seg))
            if math.isfinite(lufs_val):
                integrated_lufs = round(lufs_val, 2)
        except (ValueError, RuntimeError, FloatingPointError):
            integrated_lufs = None

    recommended_gain_db = 0.0
    if integrated_lufs is not None and math.isfinite(integrated_lufs):
        raw_gain = _TARGET_CLUB_LUFS - integrated_lufs
        if raw_gain > 0.0:
            max_safe_boost = max(0.0, _MAX_RECOMMENDED_PEAK_DBFS - sample_peak_dbfs)
            raw_gain = min(raw_gain, max_safe_boost)
        recommended_gain_db = round(raw_gain, 1)
        if recommended_gain_db == -0.0:
            recommended_gain_db = 0.0

    spectral_cutoff_hz = _estimate_spectral_cutoff_hz(samples, native_sr)

    claims_high_quality = bitrate_mode == "LOSSLESS" or (bitrate_kbps or 0) >= 256
    is_fake_high_quality = bool(
        claims_high_quality
        and native_sr >= 44100
        and 0.0 < spectral_cutoff_hz <= 16500.0
    )

    return QualityMetrics(
        format_name=format_name,
        sample_rate=native_sr,
        channels=channels,
        bitrate_kbps=bitrate_kbps,
        bitrate_mode=bitrate_mode,
        integrated_lufs=integrated_lufs,
        sample_peak_dbfs=sample_peak_dbfs,
        dynamic_range_lu=dynamic_range_lu,
        clipped_samples=clipped_samples,
        has_clipping=has_clipping,
        spectral_cutoff_hz=spectral_cutoff_hz,
        is_fake_high_quality=is_fake_high_quality,
        recommended_gain_db=recommended_gain_db,
    )
