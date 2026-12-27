"""Integration tests for the cross-platform FastAPI local web server."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
import numpy as np
import soundfile as sf

from cuekey.server import create_app
from tests.conftest import SR, chord, click_track


def _make_wav_bytes(bpm: float = 124.0, duration_s: float = 8.0, lead_silence_s: float = 0.0) -> bytes:
    beats = click_track(bpm=bpm, duration_s=duration_s, sr=SR)
    harm = chord(["A3", "C4", "E4"], duration_s=duration_s, sr=SR, amp=0.15)
    y = np.clip(beats * 0.65 + harm * 0.35, -0.9, 0.9).astype(np.float32)
    if lead_silence_s > 0:
        pad = np.zeros(int(lead_silence_s * SR), dtype=np.float32)
        y = np.concatenate([pad, y])
    buf = io.BytesIO()
    sf.write(buf, y, SR, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def test_root_ui_and_info_endpoint(tmp_path: Path) -> None:
    client = TestClient(create_app(upload_dir=tmp_path / "uploads", use_cache=False), base_url="http://127.0.0.1")

    ui_res = client.get("/")
    assert ui_res.status_code == 200
    assert "CueKey DJ Inspector" in ui_res.text

    info_res = client.get("/api/info")
    assert info_res.status_code == 200
    info = info_res.json()
    assert "version" in info
    assert ".wav" in info["supported_extensions"]


def test_upload_analyze_override_bpm_and_stream(tmp_path: Path) -> None:
    client = TestClient(create_app(upload_dir=tmp_path / "uploads", use_cache=False), base_url="http://127.0.0.1")

    wav_bytes = _make_wav_bytes(bpm=120.0, duration_s=8.0)
    up_res = client.post(
        "/api/upload",
        files=[("files", ("test_loop_120.wav", wav_bytes, "audio/wav"))],
    )
    assert up_res.status_code == 200
    tracks = up_res.json()["tracks"]
    assert len(tracks) == 1
    tid = tracks[0]["id"]

    an_res = client.post(
        "/api/analyze-track",
        json={"track_id": tid, "mode": "loop", "notation": "camelot"},
    )
    assert an_res.status_code == 200
    payload = an_res.json()
    assert payload["id"] == tid
    assert payload["rhythm"] is not None
    assert payload["loop"] is not None
    assert payload["quality"] is not None
    assert payload["feedback"] is not None
    assert 0 <= payload["feedback"]["readiness_score"] <= 100
    assert len(payload["feedback"]["items"]) >= 6

    # Override BPM (e.g. ÷2 -> 60 BPM) and confirm loop bars & feedback recompute
    ov_res = client.post(
        "/api/override-bpm",
        json={"track_id": tid, "bpm": 60.0, "mode": "loop", "notation": "camelot"},
    )
    assert ov_res.status_code == 200
    ov_payload = ov_res.json()
    assert ov_payload["bpm"] == 60.0
    assert abs(ov_payload["loop"]["estimated_bars"] - 2.0) < 0.05

    # Stream audio for deck preview
    audio_res = client.get(f"/api/audio/{tid}")
    assert audio_res.status_code == 200
    assert len(audio_res.content) > 1000


def test_one_click_fix_creates_prepared_track(tmp_path: Path) -> None:
    client = TestClient(create_app(upload_dir=tmp_path / "uploads", use_cache=False), base_url="http://127.0.0.1")

    # Track with 0.55s leading silence and sloppy 8.28s loop length at 120 BPM
    wav_bytes = _make_wav_bytes(bpm=120.0, duration_s=8.28, lead_silence_s=0.55)
    up_res = client.post(
        "/api/upload",
        files=[("files", ("sloppy_loop.wav", wav_bytes, "audio/wav"))],
    )
    tid = up_res.json()["tracks"][0]["id"]

    client.post("/api/analyze-track", json={"track_id": tid, "mode": "loop"})
    client.post("/api/override-bpm", json={"track_id": tid, "bpm": 120.0, "mode": "loop"})

    fix_res = client.post(
        "/api/fix",
        json={"track_id": tid, "action": "trim_loop_bars", "bars": 4, "mode": "loop"},
    )
    assert fix_res.status_code == 200
    body = fix_res.json()
    assert Path(body["output_path"]).exists()
    fixed_track = body["new_track"]
    assert fixed_track["id"] != tid
    assert fixed_track["loop"]["is_clean_bar_length"] is True
    assert fixed_track["loop"]["seamless_loop_ok"] is True


def test_ffmpeg_status_and_update_requires_confirmation(tmp_path: Path) -> None:
    client = TestClient(create_app(upload_dir=tmp_path / "uploads", use_cache=False), base_url="http://127.0.0.1")

    status_res = client.get("/api/ffmpeg/status?check_updates=false")
    assert status_res.status_code == 200
    body = status_res.json()
    assert "available" in body
    assert "update_available" in body
    assert "message" in body

    # Without explicit confirmation, update endpoint must reject with 400
    deny_res = client.post("/api/ffmpeg/update", json={"confirmed": False})
    assert deny_res.status_code == 400

