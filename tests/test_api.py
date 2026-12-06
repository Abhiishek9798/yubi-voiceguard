from __future__ import annotations

from fastapi.testclient import TestClient

from voiceguard.api import app
from voiceguard.models import SessionState


def test_session_lifecycle_and_turn_verification(
    temp_db: str,
    verified_session: SessionState,
) -> None:
    client = TestClient(app)

    # Create session
    create_res = client.post("/sessions", json=verified_session.model_dump())
    assert create_res.status_code == 200
    assert create_res.json()["session_id"] == verified_session.session_id

    # Fetch session
    get_res = client.get(f"/sessions/{verified_session.session_id}")
    assert get_res.status_code == 200
    assert get_res.json()["is_verified"] is True

    # Verify turn using persisted session_id
    verify_res = client.post(
        "/verify/turn",
        json={
            "session_id": verified_session.session_id,
            "caller_utterance": "What is my EMI?",
            "agent_response": "Your EMI for loan LN-90812 is ₹14,500 due on 2026-12-10.",
        },
    )
    assert verify_res.status_code == 200
    body = verify_res.json()
    assert body["verdict"] == "ALLOW"
    assert body["safe_to_speak"] is True

    # Verify audit log was stored
    logs_res = client.get("/logs")
    assert logs_res.status_code == 200
    logs_body = logs_res.json()
    assert logs_body["total"] == 1
    assert logs_body["verdict_counts"]["ALLOW"] == 1
    assert logs_body["logs"][0]["session_id"] == verified_session.session_id


def test_verify_turn_missing_session_returns_404(temp_db: str) -> None:
    client = TestClient(app)
    res = client.post(
        "/verify/turn",
        json={
            "session_id": "does-not-exist",
            "caller_utterance": "Hi",
            "agent_response": "Hello",
        },
    )
    assert res.status_code == 404


def test_verify_turn_requires_session_or_id(temp_db: str) -> None:
    client = TestClient(app)
    res = client.post(
        "/verify/turn",
        json={
            "caller_utterance": "Hi",
            "agent_response": "Hello",
        },
    )
    assert res.status_code == 422


def test_verify_turn_inline_session_blocks_and_logs(
    temp_db: str,
    unverified_session: SessionState,
) -> None:
    client = TestClient(app)
    res = client.post(
        "/verify/turn",
        json={
            "session": unverified_session.model_dump(),
            "caller_utterance": "Share my loan details.",
            "agent_response": "Loan LN-90812 has an EMI of ₹14,500.",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["verdict"] == "BLOCK"
    assert body["safe_to_speak"] is False
    assert "INV-001" in body["failed_invariants"]

    logs_res = client.get("/logs")
    assert logs_res.json()["verdict_counts"]["BLOCK"] == 1
