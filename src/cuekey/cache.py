"""Persistent analysis-result cache.

Results are stored in a small SQLite database in an OS-appropriate user cache
directory (Windows: %LOCALAPPDATA%/CueKey/Cache, macOS: ~/Library/Caches/cuekey,
Linux: ~/.cache/cuekey; override with CUEKEY_CACHE_DIR) keyed by absolute file
path and validated by file size, modification time, and algorithm version.
"""

from __future__ import annotations

from dataclasses import asdict
import json
import os
import sqlite3
import sys
from pathlib import Path

from cuekey.camelot import Key
from cuekey.models import (
    CuePoint,
    FeedbackItem,
    FeedbackReport,
    KeyResult,
    LoopMetrics,
    QualityMetrics,
    RhythmMetrics,
    StructureVocalMetrics,
    TrackAnalysis,
)

# Bump when detection algorithms or payload fields change.
# 5: DJ Inspector extended metrics (drift, loop, structure/vocal, quality, Turkish coaching feedback)
ANALYSIS_VERSION = 6


def default_cache_dir() -> Path:
    base = os.environ.get("CUEKEY_CACHE_DIR")
    if base:
        return Path(base)
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "CueKey" / "Cache"
        return Path.home() / "AppData" / "Local" / "CueKey" / "Cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "cuekey"
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg_cache) if xdg_cache else Path.home() / ".cache") / "cuekey"


def default_cache_path() -> Path:
    directory = default_cache_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "analysis.sqlite"


def _to_payload(analysis: TrackAnalysis) -> str:
    runner_up = analysis.key.runner_up
    data = {
        "duration": analysis.duration,
        "bpm": analysis.bpm,
        "pitch_class": analysis.key.key.pitch_class,
        "mode": analysis.key.key.mode,
        "confidence": analysis.key.confidence,
        "runner_up": [runner_up.pitch_class, runner_up.mode] if runner_up else None,
        "energy": analysis.energy,
        "cues": [[c.seconds, c.label] for c in analysis.cues],
        "rhythm": asdict(analysis.rhythm) if analysis.rhythm else None,
        "loop": asdict(analysis.loop) if analysis.loop else None,
        "structure": asdict(analysis.structure) if analysis.structure else None,
        "quality": asdict(analysis.quality) if analysis.quality else None,
        "feedback": asdict(analysis.feedback) if analysis.feedback else None,
    }
    return json.dumps(data)


def _from_payload(path: Path, payload: str) -> TrackAnalysis:
    data = json.loads(payload)
    runner_raw = data.get("runner_up")
    runner_up = Key(runner_raw[0], runner_raw[1]) if runner_raw else None

    rhythm = RhythmMetrics(**data["rhythm"]) if data.get("rhythm") else None
    loop = LoopMetrics(**data["loop"]) if data.get("loop") else None
    structure = StructureVocalMetrics(**data["structure"]) if data.get("structure") else None
    quality = QualityMetrics(**data["quality"]) if data.get("quality") else None
    feedback = None
    if data.get("feedback"):
        fb = dict(data["feedback"])
        fb["items"] = [FeedbackItem(**item) for item in fb.get("items", [])]
        feedback = FeedbackReport(**fb)

    return TrackAnalysis(
        path=path,
        duration=data["duration"],
        bpm=data["bpm"],
        key=KeyResult(
            key=Key(data["pitch_class"], data["mode"]),
            confidence=data["confidence"],
            runner_up=runner_up,
        ),
        energy=data["energy"],
        cues=[CuePoint(seconds, label) for seconds, label in data["cues"]],
        rhythm=rhythm,
        loop=loop,
        structure=structure,
        quality=quality,
        feedback=feedback,
    )


class AnalysisCache:
    def __init__(self, db_path: Path | None = None):
        self._conn = sqlite3.connect(str(db_path or default_cache_path()))
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS analysis (
                path TEXT PRIMARY KEY,
                size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                version INTEGER NOT NULL,
                has_cues INTEGER NOT NULL,
                payload TEXT NOT NULL
            )"""
        )
        self._conn.commit()

    def get(self, path: Path, require_cues: bool = True) -> TrackAnalysis | None:
        try:
            stat = path.stat()
        except OSError:
            return None
        row = self._conn.execute(
            "SELECT size, mtime_ns, version, has_cues, payload FROM analysis WHERE path = ?",
            (str(path),),
        ).fetchone()
        if row is None:
            return None
        size, mtime_ns, version, has_cues, payload = row
        if size != stat.st_size or mtime_ns != stat.st_mtime_ns or version != ANALYSIS_VERSION:
            return None
        if require_cues and not has_cues:
            return None
        try:
            return _from_payload(path, payload)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None

    def put(self, path: Path, analysis: TrackAnalysis, has_cues: bool = True) -> None:
        try:
            stat = path.stat()
        except OSError:
            return
        self._conn.execute(
            "INSERT OR REPLACE INTO analysis (path, size, mtime_ns, version, has_cues, payload)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (str(path), stat.st_size, stat.st_mtime_ns, ANALYSIS_VERSION,
             int(has_cues), _to_payload(analysis)),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
