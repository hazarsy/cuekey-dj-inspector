"""Result types shared across analysis, feedback, tagging, and UI/export modules."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from cuekey.camelot import Key


@dataclass(frozen=True)
class KeyResult:
    key: Key
    confidence: float  # 0..1, margin between best and runner-up correlation
    runner_up: Key | None = None


@dataclass(frozen=True)
class CuePoint:
    seconds: float
    label: str = ""


@dataclass(frozen=True)
class RhythmMetrics:
    bpm_raw: float  # unsnapped floating-point BPM (e.g. 123.72)
    bpm_snapped: float  # snapped BPM when within tolerance (e.g. 124.0)
    bpm_half: float  # bpm / 2 candidate
    bpm_double: float  # bpm * 2 candidate
    bpm_confidence: float = 0.0  # 0..1 confidence of tempo regularity
    drift_bpm_std: float = 0.0  # std dev across sliding tempo windows
    drift_bpm_range: float = 0.0  # max - min BPM across sliding windows
    window_bpms: list[float] = field(default_factory=list)
    is_steady_tempo: bool = True
    first_beat_sec: float = 0.0  # timestamp of the first detected beat / kick
    leading_silence_sec: float = 0.0  # silence at start below -50 dBFS
    trailing_silence_sec: float = 0.0  # silence at end below -50 dBFS


@dataclass(frozen=True)
class LoopMetrics:
    is_loop_candidate: bool = False  # True when short duration (<= 32s or <= 16 bars) or explicit loop mode
    estimated_beats: float = 0.0
    estimated_bars: float = 0.0  # 4/4 assumption (beats / 4)
    nearest_clean_bars: int = 0  # nearest of (1, 2, 4, 8, 16, 32)
    bar_error_bars: float = 0.0  # abs(estimated_bars - nearest_clean_bars)
    bar_error_ms: float = 0.0  # duration error in ms relative to clean bar length
    is_clean_bar_length: bool = False
    start_zero_crossing_ok: bool = True
    end_zero_crossing_ok: bool = True
    boundary_jump: float = 0.0  # abs(y[-1] - y[0]) seam click amplitude
    seamless_loop_ok: bool = False


@dataclass(frozen=True)
class StructureVocalMetrics:
    intro_bars: float = 0.0
    intro_seconds: float = 0.0
    outro_bars: float = 0.0
    outro_seconds: float = 0.0
    intro_is_drum_friendly: bool = True  # low harmonic/mid energy in intro
    outro_is_drum_friendly: bool = True
    vocal_presence_ratio: float = 0.0  # 0..1 overall mid-band harmonic ratio
    intro_vocal_risk: bool = False  # high vocal/melodic density in first 8 bars
    outro_vocal_risk: bool = False  # high vocal/melodic density in last 8 bars


@dataclass(frozen=True)
class QualityMetrics:
    format_name: str = ""  # WAV, MP3, FLAC, etc.
    sample_rate: int = 0  # native file sample rate (e.g. 44100, 48000)
    channels: int = 0
    bitrate_kbps: int | None = None
    bitrate_mode: str = "UNKNOWN"  # "LOSSLESS" | "CBR" | "VBR" | "ABR" | "UNKNOWN"
    integrated_lufs: float | None = None
    sample_peak_dbfs: float = -120.0
    dynamic_range_lu: float | None = None
    clipped_samples: int = 0
    has_clipping: bool = False
    spectral_cutoff_hz: float = 0.0  # approximate high-frequency rolloff
    is_fake_high_quality: bool = False  # e.g. lossless/320kbps file cut off <= 16.5 kHz
    recommended_gain_db: float = 0.0  # suggested trim adjustment toward -9 LUFS DJ reference


@dataclass(frozen=True)
class FeedbackItem:
    category: str  # "rhythm" | "drift" | "offset" | "key" | "loop" | "structure" | "vocal" | "loudness" | "quality"
    title: str
    status: str  # "ok" | "warn" | "bad"
    message: str
    fix_action: str | None = None  # optional action id: "trim_silence" | "convert_cbr" | "convert_wav" | "trim_loop_bars"


@dataclass(frozen=True)
class FeedbackReport:
    readiness_score: int  # 0..100
    difficulty_badge: str  # "Başlangıç Dostu" | "Orta Seviye" | "Zor / Hazırlık Gerekli"
    overall_status: str  # "ok" | "warn" | "bad"
    summary_tr: str
    compatible_camelot: list[str] = field(default_factory=list)
    recommended_fixes: list[str] = field(default_factory=list)
    items: list[FeedbackItem] = field(default_factory=list)


@dataclass
class TrackAnalysis:
    path: Path
    duration: float
    bpm: float
    key: KeyResult
    energy: int  # 1..10
    cues: list[CuePoint] = field(default_factory=list)
    rhythm: RhythmMetrics | None = None
    loop: LoopMetrics | None = None
    structure: StructureVocalMetrics | None = None
    quality: QualityMetrics | None = None
    feedback: FeedbackReport | None = None

    def summary_comment(self, notation: str = "camelot") -> str:
        """Comment-field string, e.g. '8A - Energy 7'."""
        return f"{self.key.key.notation(notation)} - Energy {self.energy}"

    def to_dict(self, notation: str = "camelot") -> dict[str, Any]:
        payload: dict[str, Any] = {
            "path": str(self.path),
            "duration": round(self.duration, 3),
            "bpm": round(self.bpm, 2),
            "key": self.key.key.standard,
            "key_notation": self.key.key.notation(notation),
            "key_confidence": round(self.key.confidence, 3),
            "key_runner_up": self.key.runner_up.notation(notation) if self.key.runner_up else None,
            "energy": self.energy,
            "cues": [round(c.seconds, 3) for c in self.cues],
        }
        if self.rhythm is not None:
            payload["rhythm"] = asdict(self.rhythm)
        if self.loop is not None:
            payload["loop"] = asdict(self.loop)
        if self.structure is not None:
            payload["structure"] = asdict(self.structure)
        if self.quality is not None:
            payload["quality"] = asdict(self.quality)
        if self.feedback is not None:
            payload["feedback"] = asdict(self.feedback)
        return payload
