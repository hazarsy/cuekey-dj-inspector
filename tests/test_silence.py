"""Silence review: detection levels, approved cuts and non-destructive output."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
import numpy as np
import pytest
import soundfile as sf

from cuekey.server import create_app
from cuekey.silence import cut_audio, inspect_silence

RATE = 48000


@pytest.fixture
def track(tmp_path: Path) -> Path:
    """0.5 s silence, 2 s music, 1 s soft tail (-60 dB), 0.4 s silence; 24-bit."""
    rng = np.random.default_rng(1)
    parts = [
        np.zeros(RATE // 2),
        rng.uniform(-0.5, 0.5, 2 * RATE),
        rng.uniform(-0.001, 0.001, RATE),
        np.zeros(int(0.4 * RATE)),
    ]
    path = tmp_path / "track.wav"
    sf.write(str(path), np.repeat(np.concatenate(parts)[:, None], 2, axis=1), RATE, subtype="PCM_24")
    return path


def test_soft_tail_is_not_reported_as_silence(track: Path) -> None:
    info = inspect_silence(track)
    assert info["strict"]["start"] == pytest.approx(0.5, abs=0.01)
    assert info["strict"]["end"] == pytest.approx(3.5, abs=0.01)
    assert info["quiet"]["end"] == pytest.approx(2.5, abs=0.01)


def test_cut_keeps_format_and_exact_samples(track: Path) -> None:
    before = track.read_bytes()
    out = cut_audio(track, 0.5, 3.5)
    assert track.read_bytes() == before
    info = sf.info(str(out))
    assert (info.samplerate, info.subtype, info.frames) == (RATE, "PCM_24", 3 * RATE)
    source = sf.read(str(track), dtype="int32")[0][RATE // 2 : RATE // 2 + 3 * RATE]
    result = sf.read(str(out), dtype="int32")[0]
    assert np.array_equal(source[200:-200], result[200:-200])


def test_untouched_edge_gets_no_fade(track: Path) -> None:
    out = cut_audio(track, 1.0, None)
    source = sf.read(str(track), dtype="int32")[0]
    assert np.array_equal(source[-1000:], sf.read(str(out), dtype="int32")[0][-1000:])


@pytest.mark.parametrize(("start", "end"), [(0.0, None), (3.0, 1.0), (float("nan"), None)])
def test_invalid_cuts_write_nothing(track: Path, start: float, end: float | None) -> None:
    with pytest.raises(ValueError):
        cut_audio(track, start, end)
    assert list(track.parent.iterdir()) == [track]


def test_silent_file_is_flagged(tmp_path: Path) -> None:
    path = tmp_path / "silent.wav"
    sf.write(str(path), np.zeros((RATE, 2)), RATE)
    assert inspect_silence(path)["all_silent"] is True


def test_tags_are_kept_but_cue_blobs_are_dropped(track: Path, tmp_path: Path) -> None:
    from mutagen.id3 import GEOB, TIT2
    from mutagen.wave import WAVE

    audio = WAVE(str(track))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=["Vendetta"]))
    audio.tags.add(GEOB(encoding=0, mime="x", filename="", desc="Serato Markers2", data=b"1"))
    audio.save()
    tags = WAVE(str(cut_audio(track, 0.5, None))).tags
    assert str(tags["TIT2"]) == "Vendetta"
    assert not tags.getall("GEOB")


def test_review_then_confirm_over_http(track: Path, tmp_path: Path) -> None:
    client = TestClient(create_app(upload_dir=tmp_path / "uploads", use_cache=False), base_url="http://127.0.0.1")
    with track.open("rb") as handle:
        tid = client.post("/api/upload", files=[("files", ("a.wav", handle, "audio/wav"))]).json()["tracks"][0]["id"]
    found = client.get(f"/api/silence/{tid}").json()["strict"]
    clip = client.get(f"/api/silence/{tid}/preview", params={"start": 0, "end": found["start"]})
    assert clip.status_code == 200 and clip.content[:4] == b"RIFF"
    assert not (tmp_path / "uploads" / "Prepared_DJ_Files").exists()  # looking writes nothing

    done = client.post("/api/trim", json={"track_id": tid, **found})
    assert done.status_code == 200
    assert Path(done.json()["output_path"]).exists()
    assert client.post("/api/trim", json={"track_id": tid}).status_code == 422
    assert client.get("/api/silence/nope").status_code == 404


def test_missing_ffmpeg_is_explained(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "song.m4a"
    path.write_bytes(b"not decodable by libsndfile")
    monkeypatch.setattr("cuekey.silence.shutil.which", lambda _name: None)
    with pytest.raises(RuntimeError, match="FFmpeg"):
        inspect_silence(path)
