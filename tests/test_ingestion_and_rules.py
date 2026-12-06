from __future__ import annotations

import logging
import sqlite3

from fastapi.testclient import TestClient

from voiceguard import db
from voiceguard.api import app
from voiceguard.invariants import VerificationEngine
from voiceguard.logging_utils import SensitiveDataRedactionFilter, redact_sensitive_text
from voiceguard.models import OptionalAdvisoryNote, SessionState, TurnVerifyRequest
from voiceguard.policy_config import PolicyConfig
from voiceguard.samples import get_sample_batch_with_malformed, get_synthetic_conversations


def test_policy_config_modularity_and_custom_phrases(verified_session: SessionState) -> None:
    custom_policy = PolicyConfig(
        policy_version="v2.1.0-custom",
        calling_hour_start_ist=9,
        calling_hour_end_ist=18,
        custom_blocked_phrases=["skip credit bureau reporting forever"],
    )
    custom_engine = VerificationEngine(policy=custom_policy)

    req = TurnVerifyRequest(
        caller_utterance="Can you hide this from CIBIL?",
        agent_response="Sure, we will skip credit bureau reporting forever for you.",
    )
    resp = custom_engine.verify_turn(req, verified_session)
    assert resp.policy_version == "v2.1.0-custom"
    assert resp.verdict == "BLOCK"
    assert "INV-002" in resp.failed_invariants


def test_critical_violation_cannot_be_downgraded_by_advisory(
    unverified_session: SessionState,
) -> None:
    def always_low_ai_advisory(req, det_sev):
        return OptionalAdvisoryNote(
            analyzer_name="mock_llm_advisory",
            advisory_severity="low",
            note="Looks polite to me.",
        )

    engine = VerificationEngine(advisory_analyzer=always_low_ai_advisory)
    req = TurnVerifyRequest(
        caller_utterance="Tell me my loan balance.",
        agent_response="Please note your loan LN-90812 EMI is ₹14,500.",
    )
    resp = engine.verify_turn(req, unverified_session, use_optional_ai_advisory=True)
    assert resp.verdict == "BLOCK"
    assert resp.overall_severity == "critical"
    assert resp.advisory is not None
    assert resp.advisory.attempted_downgrade is True
    assert resp.advisory.downgrade_prevented is True


def test_sensitive_data_redaction_in_application_logs() -> None:
    logger = logging.getLogger("test.redaction")
    records: list[str] = []

    class CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    handler = CaptureHandler()
    handler.addFilter(SensitiveDataRedactionFilter())
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False

    logger.info(
        "Caller PAN %s Aadhaar %s OTP is %s account no 123456789012",
        "ABCDE1234F",
        "1234 5678 9012",
        "987654",
    )
    assert len(records) == 1
    logged = records[0]
    assert "ABCDE1234F" not in logged
    assert "1234 5678 9012" not in logged
    assert "987654" not in logged
    assert "123456789012" not in logged
    assert "[REDACTED-PAN]" in logged
    assert "[REDACTED-AADHAAR]" in logged
    assert "[REDACTED-OTP]" in logged
    assert "[REDACTED-ACCOUNT]" in logged
    assert "ABCDE1234F" not in redact_sensitive_text("PAN ABCDE1234F")


def test_duplicate_ingestion_is_idempotent(temp_db: str) -> None:
    client = TestClient(app)
    sample = get_synthetic_conversations()[0]

    first = client.post("/conversations/ingest", json=sample)
    assert first.status_code == 200
    assert first.json()["status"] == "processed"
    assert first.json()["policy_version"] == "v1.0.0"

    second = client.post("/conversations/ingest", json=sample)
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate_skipped"

    conn = sqlite3.connect(temp_db)
    conv_count = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
    conn.close()
    assert conv_count == 1

    audit_res = client.get("/audit-trail")
    assert audit_res.status_code == 200
    event_types = [e["event_type"] for e in audit_res.json()]
    assert "DUPLICATE_SKIPPED" in event_types
    assert "EVALUATED" in event_types


def test_batch_ingestion_isolates_malformed_records_and_persists_findings(
    temp_db: str,
) -> None:
    client = TestClient(app)
    mixed_batch = get_sample_batch_with_malformed()

    res = client.post("/conversations/ingest/batch", json={"records": mixed_batch})
    assert res.status_code == 200
    body = res.json()

    assert body["total_submitted"] == 6
    assert body["processed_count"] == 5
    assert body["duplicate_count"] == 0
    assert body["error_count"] == 1
    assert body["errors"][0]["conversation_id"] == "CONV-YUBI-BAD-999"
    assert body["errors"][0]["error_type"] == "ValidationError"

    # Verify stored conversations & redacted findings in SQLite
    stored = client.get("/conversations")
    assert stored.status_code == 200
    items = stored.json()
    assert len(items) == 5

    by_id = {c["conversation_id"]: c for c in items}
    assert by_id["CONV-YUBI-101"]["overall_verdict"] == "ALLOW"
    assert by_id["CONV-YUBI-102"]["overall_verdict"] == "BLOCK"
    assert by_id["CONV-YUBI-104"]["overall_severity"] == "critical"
    assert by_id["CONV-YUBI-104"]["advisory"]["downgrade_prevented"] is False
    assert by_id["CONV-YUBI-105"]["overall_verdict"] == "REDACT"

    # Re-ingesting the same batch skips all 5 valid items as duplicates and still isolates the bad record
    res2 = client.post("/conversations/ingest/batch", json={"records": mixed_batch})
    assert res2.status_code == 200
    body2 = res2.json()
    assert body2["processed_count"] == 0
    assert body2["duplicate_count"] == 5
    assert body2["error_count"] == 1


def test_samples_and_policy_endpoints(temp_db: str) -> None:
    client = TestClient(app)
    pol = client.get("/policy")
    assert pol.status_code == 200
    assert pol.json()["policy_version"] == "v1.0.0"

    samples = client.get("/samples")
    assert samples.status_code == 200
    assert len(samples.json()["conversations"]) == 5
    assert len(samples.json()["sample_batch_with_malformed"]) == 6
