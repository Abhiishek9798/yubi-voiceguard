from __future__ import annotations

from fastapi.testclient import TestClient

from voiceguard.api import app


def test_health_endpoint(temp_db: str) -> None:
    client = TestClient(app)
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["service"] == "yubi-voiceguard"
    assert body["invariants_loaded"] == 7


def test_list_invariants_endpoint(temp_db: str) -> None:
    client = TestClient(app)
    res = client.get("/invariants")
    assert res.status_code == 200
    items = res.json()
    assert len(items) == 7
    ids = {item["invariant_id"] for item in items}
    assert ids == {f"INV-00{i}" for i in range(1, 8)}
