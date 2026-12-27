"""Cross-platform local web server (FastAPI + Uvicorn) for CueKey DJ Inspector.

Designed Windows-first (works identically on Windows 10/11, macOS, and Linux):
serves the Turkish DJ Inspector web UI at `/` and exposes REST endpoints for
drag-and-drop uploads, zero-copy local folder queuing, parallel track analysis,
BPM override / Tap Tempo, non-destructive 1-click audio fixes, and HTTP Range
audio streaming for the built-in deck preview.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, replace
import json
import logging
import mimetypes
import os
import re
import shutil
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from cuekey import __version__
from cuekey.analysis.loop_check import analyze_loop
from cuekey import report
from cuekey.analyzer import (
    _default_log_dir,
    _isolate_numba_cache,
    analyze_file,
    analyze_many,
    enable_crash_diagnostics,
)
from cuekey.audio import SUPPORTED_EXTENSIONS, is_supported, load_audio
from cuekey.cache import AnalysisCache
from cuekey.desktop import log_path
from cuekey.feedback import build_feedback
from cuekey.models import RhythmMetrics, TrackAnalysis
from cuekey.prep import apply_fix, fix_loop_bars
from cuekey.silence import cut_audio, inspect_silence, preview_wav
from cuekey.tagging import write_tags

AnalysisMode = Literal["auto", "track", "loop"]
KeyNotation = Literal["camelot", "openkey", "standard"]
FixAction = Literal["trim_silence", "convert_cbr", "convert_wav", "trim_loop_bars"]

log = logging.getLogger("cuekey.server")

_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def ui_dir() -> Path:
    if getattr(sys, "frozen", False):  # PyInstaller bundle support
        return Path(sys._MEIPASS) / "cuekey" / "ui"  # type: ignore[attr-defined]
    return Path(__file__).parent / "ui"


def default_upload_dir() -> Path:
    override = os.environ.get("CUEKEY_UPLOAD_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
        return base / "CueKey" / "Uploads"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "cuekey" / "uploads"
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg_cache) if xdg_cache else (Path.home() / ".cache")) / "cuekey" / "uploads"


def _sanitize_filename(raw_name: str) -> str:
    # Browsers uploading via webkitdirectory pass relative paths like "Loops/kick.wav"
    normalized = raw_name.replace("\\", "/").split("/")[-1].strip()
    cleaned = _UNSAFE_FILENAME_RE.sub("_", normalized).lstrip(".")
    return cleaned or "track.wav"


def _unique_staging_path(directory: Path, filename: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    base = Path(filename)
    stem = base.stem or "track"
    suffix = base.suffix
    candidate = directory / f"{stem}{suffix}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{stem}_{counter}{suffix}"
        counter += 1
    return candidate


def _load_loop_waveform(path: Path) -> tuple[Any, int]:
    """Read native sample rate waveform for short clips so zero-crossing checks stay sample-exact."""
    try:
        import soundfile as sf

        info = sf.info(str(path))
        if info.frames > 0 and (info.frames / info.samplerate) <= 40.0:
            native_y, native_sr = sf.read(str(path), dtype="float32", always_2d=False)
            if native_y.size > 0:
                return native_y, int(native_sr)
    except Exception:
        pass
    return load_audio(path)


def rich_track_payload(
    analysis: TrackAnalysis,
    track_id: str,
    name: str | None = None,
    notation: str = "camelot",
) -> dict[str, Any]:
    """Serialize TrackAnalysis into the full DJ Inspector JSON payload."""
    key = analysis.key.key
    runner_up = analysis.key.runner_up
    display_name = name or analysis.path.name
    return {
        "id": track_id,
        "name": display_name,
        "path": str(analysis.path),
        "standard": key.standard,
        "camelot": key.camelot,
        "openkey": key.openkey,
        "key_notation": key.notation(notation),
        "wheel": key.wheel_number,
        "mode": key.mode,
        "key_confidence": round(analysis.key.confidence, 3),
        "key_runner_up": runner_up.camelot if runner_up else None,
        "key_runner_up_standard": runner_up.standard if runner_up else None,
        "bpm": round(analysis.bpm, 2),
        "energy": analysis.energy,
        "cues": [round(c.seconds, 3) for c in analysis.cues],
        "duration": round(analysis.duration, 3),
        "rhythm": asdict(analysis.rhythm) if analysis.rhythm is not None else None,
        "loop": asdict(analysis.loop) if analysis.loop is not None else None,
        "structure": asdict(analysis.structure) if analysis.structure is not None else None,
        "quality": asdict(analysis.quality) if analysis.quality is not None else None,
        "feedback": asdict(analysis.feedback) if analysis.feedback is not None else None,
    }


class QueuePathsRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)


class PickNativeRequest(BaseModel):
    kind: Literal["files", "folder"] = "files"


class AnalyzeTrackRequest(BaseModel):
    track_id: str
    mode: AnalysisMode = "auto"
    notation: KeyNotation = "camelot"
    write_tags: bool = False


class AnalyzeBatchRequest(BaseModel):
    track_ids: list[str] = Field(default_factory=list)
    mode: AnalysisMode = "auto"
    notation: KeyNotation = "camelot"
    write_tags: bool = False


class RecomputeFeedbackRequest(BaseModel):
    track_ids: list[str] | None = None
    mode: AnalysisMode = "auto"
    notation: KeyNotation = "camelot"


class OverrideBpmRequest(BaseModel):
    track_id: str
    bpm: float = Field(..., gt=0.0, le=400.0)
    mode: AnalysisMode = "auto"
    notation: KeyNotation = "camelot"


class FixTrackRequest(BaseModel):
    track_id: str
    action: FixAction
    bars: int | None = Field(default=None, ge=1, le=128)
    mode: AnalysisMode = "auto"
    notation: KeyNotation = "camelot"


class TrimRequest(BaseModel):
    track_id: str
    start: float = Field(default=0.0, ge=0.0)
    end: float | None = Field(default=None, gt=0.0)


class ReportRequest(BaseModel):
    events: list[str] = Field(default_factory=list, max_length=100)


class Presence:
    """How many pages are open; lets the windowless process know when to quit."""

    def __init__(self) -> None:
        self.count = 0
        self.last_seen: float | None = None  # monotonic time of the last change

    def enter(self) -> None:
        self.count += 1
        self.last_seen = time.monotonic()

    def leave(self) -> None:
        self.count -= 1
        self.last_seen = time.monotonic()


class ServerState:
    """In-memory session registry mapping queued track IDs to paths and analyses."""

    def __init__(self, upload_dir: Path | None = None, use_cache: bool = True) -> None:
        self.upload_dir = Path(upload_dir) if upload_dir is not None else default_upload_dir()
        self.cache_db_path: Path | None = (
            (self.upload_dir / ".analysis_cache.sqlite") if upload_dir is not None else None
        )
        self.use_cache = use_cache
        self.lock = threading.RLock()
        self._counter = 0
        self.queued: dict[str, Path] = {}
        self.names: dict[str, str] = {}
        self.analyses: dict[str, TrackAnalysis] = {}
        self._path_to_id: dict[Path, str] = {}

        # Optional batch worker + SSE event history
        self.events: list[dict[str, Any]] = []
        self.event_cond = threading.Condition()
        self._batch_worker: threading.Thread | None = None
        self._batch_cancel = threading.Event()

    def register_file(self, path: Path, display_name: str | None = None) -> dict[str, str]:
        resolved = path.resolve()
        with self.lock:
            existing_id = self._path_to_id.get(resolved)
            if existing_id is not None:
                return {
                    "id": existing_id,
                    "name": self.names[existing_id],
                    "path": str(self.queued[existing_id]),
                }
            self._counter += 1
            track_id = f"t{self._counter}"
            name = display_name or path.name
            self.queued[track_id] = resolved
            self.names[track_id] = name
            self._path_to_id[resolved] = track_id
            return {"id": track_id, "name": name, "path": str(resolved)}

    def push_event(self, event: dict[str, Any]) -> None:
        with self.event_cond:
            self.events.append(event)
            self.event_cond.notify_all()

    def analyze_one(
        self,
        track_id: str,
        mode: AnalysisMode = "auto",
        notation: KeyNotation = "camelot",
        write_tags_flag: bool = False,
    ) -> dict[str, Any]:
        with self.lock:
            path = self.queued.get(track_id)
            name = self.names.get(track_id)
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail=f"Parça bulunamadı: {track_id}")

        analysis: TrackAnalysis | None = None
        cache: AnalysisCache | None = None
        if self.use_cache and not os.environ.get("CUEKEY_NO_CACHE"):
            try:
                self.upload_dir.mkdir(parents=True, exist_ok=True)
                cache = AnalysisCache(db_path=self.cache_db_path)
                analysis = cache.get(path, require_cues=True)
            except Exception:
                analysis = None

        try:
            if analysis is None:
                analysis = analyze_file(path, with_cues=True, mode=mode)
                if cache is not None:
                    try:
                        cache.put(path, analysis, has_cues=True)
                    except Exception:
                        pass
            else:
                analysis = _apply_mode_to_analysis(analysis, mode=mode)
        finally:
            if cache is not None:
                try:
                    cache.close()
                except Exception:
                    pass

        if write_tags_flag:
            try:
                write_tags(path, analysis, notation=notation)
            except Exception:
                pass

        with self.lock:
            self.analyses[track_id] = analysis
        return rich_track_payload(analysis, track_id, name=name, notation=notation)


def _apply_mode_to_analysis(analysis: TrackAnalysis, mode: AnalysisMode) -> TrackAnalysis:
    """Refresh loop candidate flag and Turkish coaching feedback for the chosen mode."""
    loop = analysis.loop
    if loop is not None:
        if mode == "loop" and not loop.is_loop_candidate:
            loop = replace(loop, is_loop_candidate=True)
        elif mode == "auto":
            is_cand = bool(analysis.duration <= 34.0 and loop.estimated_bars <= 18.0)
            if loop.is_loop_candidate != is_cand:
                loop = replace(loop, is_loop_candidate=is_cand)
        analysis.loop = loop
    analysis.feedback = build_feedback(analysis, mode=mode)
    return analysis


def _try_native_dialog(kind: Literal["files", "folder"]) -> tuple[bool, list[str]]:
    """Attempt to open a native OS file/folder dialog via tkinter on desktop environments."""
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("CUEKEY_HEADLESS"):
        return False, []
    if sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        return False, []

    result_holder: dict[str, Any] = {"supported": False, "paths": []}

    def _run_tk() -> None:
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass

            if kind == "folder":
                chosen = filedialog.askdirectory(title="CueKey — Klasör Seç")
                paths = [chosen] if chosen else []
            else:
                exts = " ".join(f"*{ext}" for ext in sorted(SUPPORTED_EXTENSIONS))
                chosen_files = filedialog.askopenfilenames(
                    title="CueKey — Ses Dosyalarını Seç",
                    filetypes=[("Ses Dosyaları", exts), ("Tüm Dosyalar", "*.*")],
                )
                paths = list(chosen_files or [])
            root.destroy()
            result_holder["supported"] = True
            result_holder["paths"] = paths
        except Exception:
            result_holder["supported"] = False
            result_holder["paths"] = []

    worker = threading.Thread(target=_run_tk, daemon=True)
    worker.start()
    worker.join(timeout=120.0)
    return bool(result_holder["supported"]), list(result_holder["paths"])


class FfmpegUpdateRequest(BaseModel):
    confirmed: bool = False


def _get_ffmpeg_version() -> tuple[bool, str | None, str | None]:
    """Return (available, version_text, executable_path) for ffmpeg."""
    import subprocess

    exe = shutil.which("ffmpeg")
    if not exe:
        return False, None, None
    try:
        proc = subprocess.run(
            [exe, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        first_line = (proc.stdout or proc.stderr or "").splitlines()[0].strip() if (proc.stdout or proc.stderr) else ""
        match = re.search(r"ffmpeg\s+version\s+([^\s]+)", first_line, re.IGNORECASE)
        return True, (match.group(1) if match else first_line or "bilinmiyor"), exe
    except Exception:
        return True, "bilinmiyor", exe


def _check_ffmpeg_update_via_winget() -> tuple[bool, str | None, str]:
    """Read-only check via winget whether a newer Gyan.FFmpeg version exists."""
    import subprocess

    if shutil.which("winget") is None:
        return False, None, "Bu sistemde winget bulunamadı; güncellemeyi manuel kontrol edebilirsiniz."
    try:
        proc = subprocess.run(
            ["winget", "list", "--id", "Gyan.FFmpeg", "--exact", "--upgrade-available", "--accept-source-agreements"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if "Gyan.FFmpeg" in out:
            for line in out.splitlines():
                if "Gyan.FFmpeg" in line:
                    tokens = line.split()
                    # Typical winget table ends with: <installed_ver> <available_ver> winget
                    if len(tokens) >= 3 and tokens[-1].lower() == "winget":
                        return True, tokens[-2], f"Yeni FFmpeg sürümü mevcut: {tokens[-2]}"
                    return True, None, "FFmpeg için yeni bir güncelleme mevcut."
        return False, None, "FFmpeg güncel görünüyor."
    except Exception as exc:
        return False, None, f"Güncelleme denetimi yapılamadı: {exc}"


def create_app(upload_dir: Path | None = None, use_cache: bool = True) -> FastAPI:
    """Create and configure the CueKey DJ Inspector FastAPI application."""
    app = FastAPI(
        title="CueKey DJ Inspector",
        version=__version__,
        description="Local DJ Track & Loop Inspector API",
    )
    state = ServerState(upload_dir=upload_dir, use_cache=use_cache)
    app.state.cuekey = state
    presence = Presence()
    app.state.presence = presence

    @app.exception_handler(HTTPException)
    async def log_failures(request: Request, exc: HTTPException) -> Response:
        # Handled errors reach the user as one sentence; keep the cause for reports.
        if exc.__cause__ is not None:
            log.error("%s %s: %s", request.method, request.url.path, exc.detail, exc_info=exc.__cause__)
        return await http_exception_handler(request, exc)

    @app.get("/api/alive")
    async def api_alive() -> StreamingResponse:
        async def beat():
            presence.enter()
            try:
                while True:
                    yield ": ok\n\n"
                    await asyncio.sleep(5)
            finally:
                presence.leave()

        return StreamingResponse(beat(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.post("/api/report")
    def api_report(req: ReportRequest) -> dict[str, str]:
        """Text for the user to read; sending it is entirely up to them."""
        with state.lock:
            names = list(state.names.values())
        return {"text": report.build_report(req.events, names, log_path(), _default_log_dir())}

    @app.post("/api/open-issues")
    def api_open_issues() -> dict[str, bool]:
        # Opened from here so that it lands in the user's normal, signed-in browser.
        import webbrowser

        return {"opened": webbrowser.open(report.ISSUES_URL)}

    @app.get("/api/info")
    def api_info() -> dict[str, Any]:
        ff_ok, ff_ver, _ = _get_ffmpeg_version()
        return {
            "app": "cuekey",
            "version": __version__,
            "platform": sys.platform,
            "ffmpeg_available": ff_ok,
            "ffmpeg_version": ff_ver,
            "winget_available": shutil.which("winget") is not None,
            "supported_extensions": sorted(SUPPORTED_EXTENSIONS),
        }

    @app.get("/api/ffmpeg/status")
    def api_ffmpeg_status(check_updates: bool = False) -> dict[str, Any]:
        ff_ok, ff_ver, ff_path = _get_ffmpeg_version()
        winget_ok = shutil.which("winget") is not None
        update_available = False
        latest_version: str | None = None
        if not ff_ok:
            message = "FFmpeg kurulu değil. MP3/M4A desteği için onayınızla winget üzerinden kurulabilir."
        elif check_updates:
            update_available, latest_version, message = _check_ffmpeg_update_via_winget()
        else:
            message = f"FFmpeg kurulu (sürüm: {ff_ver})."
        return {
            "available": ff_ok,
            "version": ff_ver,
            "path": ff_path,
            "winget_available": winget_ok,
            "update_available": update_available,
            "latest_version": latest_version,
            "message": message,
        }

    @app.post("/api/ffmpeg/update")
    def api_ffmpeg_update(req: FfmpegUpdateRequest) -> dict[str, Any]:
        import subprocess

        if not req.confirmed:
            raise HTTPException(
                status_code=400,
                detail="FFmpeg güncellemesi/kurulumu için açık kullanıcı onayı gereklidir (confirmed=true).",
            )
        if shutil.which("winget") is None:
            raise HTTPException(
                status_code=400,
                detail="Bu sistemde winget bulunamadı. Manuel kurulum: https://www.gyan.dev/ffmpeg/builds/",
            )
        ff_ok, _, _ = _get_ffmpeg_version()
        action_verb = "upgrade" if ff_ok else "install"
        cmd = [
            "winget",
            action_verb,
            "--id",
            "Gyan.FFmpeg",
            "--exact",
            "--accept-package-agreements",
            "--accept-source-agreements",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
            new_ok, new_ver, new_path = _get_ffmpeg_version()
            if proc.returncode != 0:
                raise HTTPException(
                    status_code=500,
                    detail=f"winget {action_verb} hatası (kod {proc.returncode}).",
                )
            return {
                "ok": True,
                "action": action_verb,
                "available": new_ok,
                "version": new_ver,
                "path": new_path,
                "message": f"FFmpeg başarıyla {'güncellendi' if ff_ok else 'kuruldu'} ({new_ver or 'PATH yenilemesi için uygulamayı yeniden başlatın'}).",
            }
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"FFmpeg işlemi başarısız: {exc}") from exc

    @app.get("/api/tracks")
    def api_tracks(notation: KeyNotation = "camelot") -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        with state.lock:
            for tid, path in state.queued.items():
                analysis = state.analyses.get(tid)
                if analysis is not None:
                    items.append(
                        rich_track_payload(
                            analysis, tid, name=state.names.get(tid), notation=notation
                        )
                    )
                else:
                    items.append(
                        {
                            "id": tid,
                            "name": state.names.get(tid, path.name),
                            "path": str(path),
                        }
                    )
        return {"tracks": items}

    @app.post("/api/upload")
    async def api_upload(files: list[UploadFile] = File(...)) -> dict[str, Any]:
        added: list[dict[str, str]] = []
        skipped = 0
        state.upload_dir.mkdir(parents=True, exist_ok=True)

        for upload in files:
            safe_name = _sanitize_filename(upload.filename or "track.wav")
            if not is_supported(Path(safe_name)):
                skipped += 1
                await upload.close()
                continue
            dest = _unique_staging_path(state.upload_dir, safe_name)
            try:
                with open(dest, "wb") as out_file:
                    while True:
                        chunk = await upload.read(1024 * 1024)
                        if not chunk:
                            break
                        out_file.write(chunk)
            finally:
                await upload.close()
            added.append(state.register_file(dest, display_name=safe_name))

        return {"tracks": added, "skipped": skipped}

    @app.post("/api/queue-paths")
    def api_queue_paths(req: QueuePathsRequest) -> dict[str, Any]:
        added: list[dict[str, str]] = []
        missing: list[str] = []
        for raw in req.paths:
            cleaned = raw.strip().strip('"').strip("'")
            if not cleaned:
                continue
            target = Path(cleaned).expanduser()
            if not target.exists():
                missing.append(cleaned)
                continue
            candidates = (
                sorted(p for p in target.rglob("*") if p.is_file())
                if target.is_dir()
                else [target]
            )
            for candidate in candidates:
                if is_supported(candidate):
                    added.append(state.register_file(candidate))
        return {"tracks": added, "missing": missing}

    @app.post("/api/pick-native")
    def api_pick_native(req: PickNativeRequest) -> dict[str, Any]:
        supported, paths = _try_native_dialog(req.kind)
        if not supported or not paths:
            return {"supported": supported, "paths": [], "tracks": []}
        queued = api_queue_paths(QueuePathsRequest(paths=paths))
        return {
            "supported": True,
            "paths": paths,
            "tracks": queued["tracks"],
        }

    @app.post("/api/analyze-track")
    def api_analyze_track(req: AnalyzeTrackRequest) -> dict[str, Any]:
        try:
            return state.analyze_one(
                req.track_id,
                mode=req.mode,
                notation=req.notation,
                write_tags_flag=req.write_tags,
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Analiz hatası: {exc}") from exc

    @app.post("/api/analyze")
    def api_analyze_batch(req: AnalyzeBatchRequest) -> dict[str, Any]:
        with state.lock:
            pending: list[tuple[str, Path]] = [
                (tid, state.queued[tid]) for tid in req.track_ids if tid in state.queued
            ]
            if state._batch_worker is not None and state._batch_worker.is_alive():
                raise HTTPException(status_code=409, detail="Analiz zaten devam ediyor.")
            state._batch_cancel.clear()

            def _worker() -> None:
                id_by_path = {path: tid for tid, path in pending}
                state.push_event({"type": "total", "total": len(pending)})

                def on_result(
                    path: Path, analysis: TrackAnalysis | None, error: Exception | None
                ) -> None:
                    tid = id_by_path[path]
                    if error is not None or analysis is None:
                        state.push_event(
                            {
                                "type": "row_error",
                                "id": tid,
                                "name": state.names.get(tid, path.name),
                                "message": str(error),
                            }
                        )
                        return
                    if req.write_tags:
                        try:
                            write_tags(path, analysis, notation=req.notation)
                        except Exception:
                            pass
                    with state.lock:
                        state.analyses[tid] = analysis
                    payload = rich_track_payload(
                        analysis, tid, name=state.names.get(tid), notation=req.notation
                    )
                    state.push_event({"type": "row", "track": payload})

                count = analyze_many(
                    [path for _, path in pending],
                    on_result=on_result,
                    should_stop=state._batch_cancel.is_set,
                    mode=req.mode,
                )
                state.push_event(
                    {
                        "type": "done",
                        "analyzed": count,
                        "total": len(pending),
                        "message": f"{count} / {len(pending)} parça analiz edildi.",
                    }
                )

            state._batch_worker = threading.Thread(target=_worker, daemon=True)
            state._batch_worker.start()

        return {"started": True, "total": len(pending)}

    @app.get("/api/events")
    def api_events(since: int = 0) -> StreamingResponse:
        def _stream():
            idx = max(0, since)
            while True:
                with state.event_cond:
                    if idx >= len(state.events):
                        state.event_cond.wait(timeout=15.0)
                    batch = state.events[idx:]
                    idx = len(state.events)
                if not batch:
                    yield ": keep-alive\n\n"
                    continue
                for ev in batch:
                    yield f"data: {json.dumps(ev)}\n\n"
                    if ev.get("type") == "done":
                        return

        return StreamingResponse(_stream(), media_type="text/event-stream")

    @app.post("/api/recompute-feedback")
    def api_recompute_feedback(req: RecomputeFeedbackRequest) -> dict[str, Any]:
        updated: list[dict[str, Any]] = []
        with state.lock:
            target_ids = req.track_ids if req.track_ids is not None else list(state.analyses.keys())
            for tid in target_ids:
                analysis = state.analyses.get(tid)
                if analysis is None:
                    continue
                _apply_mode_to_analysis(analysis, mode=req.mode)
                updated.append(
                    rich_track_payload(
                        analysis, tid, name=state.names.get(tid), notation=req.notation
                    )
                )
        return {"tracks": updated}

    @app.post("/api/override-bpm")
    def api_override_bpm(req: OverrideBpmRequest) -> dict[str, Any]:
        with state.lock:
            path = state.queued.get(req.track_id)
            name = state.names.get(req.track_id)
            analysis = state.analyses.get(req.track_id)

        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail=f"Parça bulunamadı: {req.track_id}")

        if analysis is None:
            state.analyze_one(req.track_id, mode=req.mode, notation=req.notation)
            with state.lock:
                analysis = state.analyses[req.track_id]

        new_bpm = round(float(req.bpm), 2)
        snapped_bpm = (
            float(round(new_bpm)) if abs(new_bpm - round(new_bpm)) <= 0.05 else new_bpm
        )

        if analysis.rhythm is not None:
            new_rhythm = replace(
                analysis.rhythm,
                bpm_raw=new_bpm,
                bpm_snapped=snapped_bpm,
                bpm_half=round(new_bpm / 2.0, 2),
                bpm_double=round(new_bpm * 2.0, 2),
            )
        else:
            new_rhythm = RhythmMetrics(
                bpm_raw=new_bpm,
                bpm_snapped=snapped_bpm,
                bpm_half=round(new_bpm / 2.0, 2),
                bpm_double=round(new_bpm * 2.0, 2),
            )

        loop_y, loop_sr = _load_loop_waveform(path)
        new_loop = analyze_loop(
            loop_y,
            loop_sr,
            new_bpm,
            force_loop=(req.mode == "loop"),
        )

        new_structure = analysis.structure
        if new_structure is not None and new_bpm > 0:
            new_structure = replace(
                new_structure,
                intro_bars=round((new_structure.intro_seconds * new_bpm / 60.0) / 4.0, 2),
                outro_bars=round((new_structure.outro_seconds * new_bpm / 60.0) / 4.0, 2),
            )

        analysis.bpm = snapped_bpm
        analysis.rhythm = new_rhythm
        analysis.loop = new_loop
        analysis.structure = new_structure
        analysis.feedback = build_feedback(analysis, mode=req.mode)

        with state.lock:
            state.analyses[req.track_id] = analysis

        return rich_track_payload(analysis, req.track_id, name=name, notation=req.notation)

    def queued_path(track_id: str) -> Path:
        with state.lock:
            path = state.queued.get(track_id)
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail=f"Parça bulunamadı: {track_id}")
        return path

    def prepared_dir(path: Path) -> Path:
        preferred = path.parent / "Prepared_DJ_Files"
        try:
            preferred.mkdir(parents=True, exist_ok=True)
            return preferred
        except OSError:
            fallback = state.upload_dir / "Prepared_DJ_Files"
            fallback.mkdir(parents=True, exist_ok=True)
            return fallback

    @app.get("/api/silence/{track_id}")
    def api_inspect_silence(track_id: str) -> dict[str, Any]:
        """Detect only: nothing is written until the user confirms via /api/trim."""
        path = queued_path(track_id)
        try:
            return inspect_silence(path)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Sessizlik ölçülemedi: {exc}") from exc

    @app.get("/api/silence/{track_id}/preview")
    def api_preview_cut(
        track_id: str, start: float, end: float, fade_in: bool = False, fade_out: bool = False
    ) -> Response:
        path = queued_path(track_id)
        try:
            clip = preview_wav(path, start, end, fade_in=fade_in, fade_out=fade_out)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Önizleme hazırlanamadı: {exc}") from exc
        return Response(clip, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.post("/api/trim")
    def api_trim(req: TrimRequest) -> dict[str, Any]:
        path = queued_path(req.track_id)
        try:
            out_path = cut_audio(path, req.start, req.end, output_dir=prepared_dir(path))
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Kesilemedi: {exc}") from exc
        return {
            "track": state.register_file(out_path, display_name=out_path.name),
            "output_path": str(out_path),
        }

    @app.post("/api/fix")
    def api_fix_track(req: FixTrackRequest) -> dict[str, Any]:
        with state.lock:
            path = state.queued.get(req.track_id)
            analysis = state.analyses.get(req.track_id)

        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail=f"Parça bulunamadı: {req.track_id}")

        if analysis is None:
            state.analyze_one(req.track_id, mode=req.mode, notation=req.notation)
            with state.lock:
                analysis = state.analyses.get(req.track_id)

        if req.action in ("convert_cbr", "convert_wav") and shutil.which("ffmpeg") is None:
            raise HTTPException(
                status_code=400,
                detail="Bu dönüşüm için FFmpeg gerekli. Kurulum: winget install Gyan.FFmpeg",
            )

        output_dir = prepared_dir(path)

        try:
            if req.action == "trim_loop_bars" and req.bars is not None:
                bpm = 0.0
                if analysis is not None:
                    if analysis.rhythm is not None and analysis.rhythm.bpm_snapped > 0:
                        bpm = analysis.rhythm.bpm_snapped
                    elif analysis.bpm > 0:
                        bpm = analysis.bpm
                if bpm <= 0:
                    bpm = 120.0
                out_path = fix_loop_bars(
                    path, bpm=bpm, bars=req.bars, output_dir=output_dir
                )
            else:
                out_path = apply_fix(
                    path,
                    action=req.action,
                    analysis=analysis,
                    output_dir=output_dir,
                )
        except Exception as exc:
            raise HTTPException(
                status_code=422, detail=f"Hazırlık / düzeltme hatası: {exc}"
            ) from exc

        reg = state.register_file(out_path, display_name=out_path.name)
        new_id = reg["id"]
        fixed_analysis = analyze_file(out_path, with_cues=True, mode=req.mode)
        with state.lock:
            state.analyses[new_id] = fixed_analysis

        return {
            "new_track": rich_track_payload(
                fixed_analysis, new_id, name=out_path.name, notation=req.notation
            ),
            "output_path": str(out_path),
        }

    @app.get("/api/audio/{track_id}")
    def api_stream_audio(track_id: str) -> FileResponse:
        with state.lock:
            path = state.queued.get(track_id)
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail="Ses dosyası bulunamadı.")
        media_type, _ = mimetypes.guess_type(str(path))
        return FileResponse(path, media_type=media_type or "audio/wav")

    @app.get("/api/download/{track_id}")
    def api_download_audio(track_id: str) -> FileResponse:
        with state.lock:
            path = state.queued.get(track_id)
            name = state.names.get(track_id)
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail="İndirilecek dosya bulunamadı.")
        return FileResponse(
            path,
            filename=name or path.name,
            media_type="application/octet-stream",
        )

    static_root = ui_dir()
    if static_root.exists():
        app.mount("/", StaticFiles(directory=str(static_root), html=True), name="ui")

    return app


def run_server(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    """Start the local Uvicorn web server and optionally launch the default browser."""
    enable_crash_diagnostics()
    _isolate_numba_cache()

    browser_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{browser_host}:{port}"
    print(f"CueKey DJ Inspector v{__version__} başlatılıyor -> {url}")

    if open_browser:

        def _open_browser() -> None:
            # First launch can take a while (cold disk, antivirus scan), so wait
            # until the port really answers instead of showing an error page.
            deadline = time.monotonic() + 60.0
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection((browser_host, port), timeout=1.0):
                        break
                except OSError:
                    time.sleep(0.2)
            try:
                import webbrowser

                webbrowser.open(url)
            except Exception:
                pass

        threading.Thread(target=_open_browser, daemon=True).start()

    import uvicorn

    # The classic Windows console prints ANSI colour codes as garbage.
    uvicorn.run(
        create_app(),
        host=host,
        port=port,
        log_level="info",
        use_colors=sys.platform != "win32",
    )


def main(argv: list[str] | None = None) -> None:
    """CLI entrypoint for `cuekey-web` / `python -m cuekey.server`."""
    parser = argparse.ArgumentParser(
        prog="cuekey-web",
        description="CueKey DJ Inspector — Yerel Web Uygulaması (Windows / macOS / Linux)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Dinlenecek adres (varsayılan: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Dinlenecek port (varsayılan: 8765)")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Varsayılan tarayıcıyı otomatik açma",
    )
    args = parser.parse_args(argv)
    run_server(host=args.host, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
