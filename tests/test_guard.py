"""Only CueKey's own page may use the local server."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cuekey.server import create_app


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(upload_dir=tmp_path / "up", use_cache=False), base_url="http://127.0.0.1:8765")


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "evil.example"},
        {"host": "evil.example:8765"},
        {"origin": "https://evil.example"},
        {"origin": "null"},
        {"origin": "http://127.0.0.1:9999"},
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},
    ],
)
def test_foreign_requests_are_refused(client: TestClient, headers) -> None:
    assert client.post("/api/report", json={}, headers=headers).status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"origin": "http://127.0.0.1:8765", "sec-fetch-site": "same-origin"},
        {"host": "localhost:8765"},
        {"host": "[::1]:8765"},
    ],
)
def test_own_page_is_served(client: TestClient, headers) -> None:
    assert client.post("/api/report", json={}, headers=headers).status_code == 200
