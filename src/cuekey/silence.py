"""Detect silence at both ends of a track and cut it only where the user approved.

Two levels are reported because they mean different things: "strict" is real
digital-grade silence, "quiet" also covers very soft sound such as a reverb
tail or vinyl hiss, which may be music the user wants to keep.
"""

from __future__ import annotations

import io
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

STRICT_DB = -70.0
QUIET_DB = -50.0
_EDGE_PAD_SEC = 0.003  # kept before the first / after the last sound
_FADE_SEC = 0.002
MIN_REMAINING_SEC = 0.25
_WINDOW_MIN_SEC = 2.0
_ENVELOPE_POINTS = 600
_FLOOR_DB = -100.0
_PREVIEW_MAX_SEC = 15.0
# Same format in, same format out; everything else becomes WAV so that lossy
# audio is not compressed a second time.
_LOSSLESS_EXTENSIONS = {".wav", ".flac", ".aif", ".aiff"}


def decode_with_ffmpeg(path: Path, codec: str = "pcm_f32le") -> tuple[np.ndarray, int]:
    """Decode formats libsndfile cannot read (M4A/AAC).

    A directory is used instead of NamedTemporaryFile because Windows refuses
    to let ffmpeg write to a file that Python still holds open.
    """
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "dosya doğrudan okunamadı. M4A/AAC için FFmpeg gerekir (winget install Gyan.FFmpeg); "
            "WAV, FLAC veya MP3 ise dosya bozuk olabilir."
        )
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "decoded.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-vn", "-acodec", codec, str(target)],
            check=True,
            timeout=120,
        )
        return sf.read(str(target), dtype="float32", always_2d=True)


def _read(path: Path, start: int = 0, stop: int | None = None, dtype: str = "float32") -> tuple[np.ndarray, int]:
    try:
        samples, sr = sf.read(str(path), start=start, stop=stop, dtype=dtype, always_2d=True)
    except (sf.LibsndfileError, RuntimeError):
        samples, sr = decode_with_ffmpeg(path)
        samples = samples[start:stop]
    return samples, int(sr)


def _suggest(peaks: np.ndarray, sr: int, threshold_db: float) -> tuple[int, int]:
    active = np.flatnonzero(peaks > 10.0 ** (threshold_db / 20.0))
    if active.size == 0:
        return 0, int(peaks.size)
    pad = int(round(_EDGE_PAD_SEC * sr))
    return max(0, int(active[0]) - pad), min(int(peaks.size), int(active[-1]) + 1 + pad)


def _envelope_db(peaks: np.ndarray) -> list[float]:
    if peaks.size == 0:
        return []
    points = min(_ENVELOPE_POINTS, peaks.size)
    edges = np.linspace(0, peaks.size, points, endpoint=False).astype(int)
    level = np.maximum.reduceat(peaks, edges)
    db = 20.0 * np.log10(np.maximum(level, 10.0 ** (_FLOOR_DB / 20.0)))
    return [round(float(v), 1) for v in db]


def inspect_silence(path: Path) -> dict[str, Any]:
    """Suggested cut points plus a zoomed level curve of each end."""
    samples, sr = _read(Path(path))
    if samples.shape[0] == 0:
        raise ValueError(f"Empty audio file: {path}")
    peaks = np.max(np.abs(samples), axis=1)
    total = int(peaks.size)
    strict = _suggest(peaks, sr, STRICT_DB)
    quiet = _suggest(peaks, sr, QUIET_DB)

    def window(cut: int) -> int:
        return min(total, max(int(_WINDOW_MIN_SEC * sr), int(cut * 1.6)))

    head = window(quiet[0])
    tail = window(total - quiet[1])
    return {
        "duration": total / sr,
        "sample_rate": sr,
        "all_silent": bool(np.max(peaks) <= 10.0 ** (STRICT_DB / 20.0)),
        "min_remaining": MIN_REMAINING_SEC,
        "strict": {"start": strict[0] / sr, "end": strict[1] / sr},
        "quiet": {"start": quiet[0] / sr, "end": quiet[1] / sr},
        "head": {"from": 0.0, "to": head / sr, "db": _envelope_db(peaks[:head])},
        "tail": {"from": (total - tail) / sr, "to": total / sr, "db": _envelope_db(peaks[total - tail:])},
        "output_format": _output_suffix(Path(path)).lstrip(".").upper(),
        "keeps_format": Path(path).suffix.lower() in _LOSSLESS_EXTENSIONS,
    }


def _output_suffix(path: Path) -> str:
    suffix = path.suffix.lower()
    return suffix if suffix in _LOSSLESS_EXTENSIONS else ".wav"


def _fade_edges(samples: np.ndarray, sr: int, fade_in: bool, fade_out: bool) -> np.ndarray:
    n = min(int(round(_FADE_SEC * sr)), samples.shape[0] // 2)
    if n < 2:
        return samples
    ramp = np.linspace(0.0, 1.0, n)[:, np.newaxis]
    if fade_in:
        samples[:n] = (samples[:n] * ramp).astype(samples.dtype)
    if fade_out:
        samples[-n:] = (samples[-n:] * ramp[::-1]).astype(samples.dtype)
    return samples


def _bounds(total: int, sr: int, start_sec: float, end_sec: float | None) -> tuple[int, int]:
    end_sec = total / sr if end_sec is None else end_sec
    if not (math.isfinite(start_sec) and math.isfinite(end_sec)):
        raise ValueError("Kesim noktası geçersiz.")
    start = max(0, int(round(start_sec * sr)))
    end = min(total, int(round(end_sec * sr)))
    if end - start < min(total, int(MIN_REMAINING_SEC * sr)):
        raise ValueError("Kesimden sonra geriye yeterli ses kalmıyor.")
    return start, end


def cut_audio(path: Path, start_sec: float, end_sec: float | None, output_dir: Path | None = None) -> Path:
    """Write path[start:end] to a new file; the source is only ever read.

    Lossless sources keep their format, sample rate and bit depth, and every
    sample between the two short edge fades is copied unchanged.
    """
    from cuekey.prep import _unique_output_path

    src = Path(path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")

    suffix = _output_suffix(src)
    container, subtype, dtype = None, "PCM_16", "float32"
    if src.suffix.lower() in _LOSSLESS_EXTENSIONS:
        info = sf.info(str(src))
        if sf.check_format(info.format, info.subtype):
            container, subtype = info.format, info.subtype
            # Integer PCM goes through int32: a float round trip is not bit exact.
            if subtype.startswith("PCM"):
                dtype = "int32"
            elif subtype == "DOUBLE":
                dtype = "float64"

    samples, sr = _read(src, dtype=dtype)
    total = samples.shape[0]
    start, end = _bounds(total, sr, start_sec, end_sec)
    if start == 0 and end == total:
        raise ValueError("Silinecek bir bölüm seçilmedi.")
    kept = _fade_edges(samples[start:end].copy(), sr, fade_in=start > 0, fade_out=end < total)

    out_path = _unique_output_path(src, "_trimmed", suffix, output_dir)
    sf.write(str(out_path), kept, sr, subtype=subtype, format=container)
    copy_tags(src, out_path)
    return out_path


def preview_wav(path: Path, start_sec: float, end_sec: float, fade_in: bool, fade_out: bool) -> bytes:
    """Short WAV clip with the same edge fades as the real cut."""
    src = Path(path)
    try:
        info = sf.info(str(src))
        sr, total = int(info.samplerate), int(info.frames)
        full = None
    except (sf.LibsndfileError, RuntimeError):
        full, sr = decode_with_ffmpeg(src)
        total = full.shape[0]
    start = min(total, max(0, int(round(start_sec * sr))))
    end = min(total, int(round(end_sec * sr)), start + int(_PREVIEW_MAX_SEC * sr))
    if end <= start:
        raise ValueError("Dinlenecek bölüm boş.")
    clip = full[start:end] if full is not None else _read(src, start, end)[0]
    buffer = io.BytesIO()
    sf.write(buffer, _fade_edges(clip.copy(), sr, fade_in, fade_out), sr, format="WAV", subtype="PCM_16")
    return buffer.getvalue()


def copy_tags(source: Path, target: Path) -> None:
    """Carry title, artist, cover art etc. over; never fail the cut because of tags.

    DJ software blobs (GEOB/PRIV frames, serato_* fields) hold cue points and
    beat grids measured from the old start, so they are deliberately dropped.
    """
    try:
        import mutagen

        old = mutagen.File(str(source))
        new = mutagen.File(str(target))
        if old is None or new is None or not old.tags:
            return
        if target.suffix.lower() == ".flac":
            for name, values in old.tags.as_dict().items():
                if not name.lower().startswith("serato"):
                    new[name] = values
            for picture in getattr(old, "pictures", []):
                new.add_picture(picture)
        else:
            from mutagen.id3 import ID3

            if not isinstance(old.tags, ID3):
                return
            if new.tags is None:
                new.add_tags()
            for frame in old.tags.values():
                if frame.FrameID not in ("GEOB", "PRIV", "TLEN"):
                    new.tags.add(frame)
        new.save()
    except Exception:
        pass
