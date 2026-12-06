from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from typing import Iterator

from voiceguard.config import get_db_path
from voiceguard.logging_utils import redact_sensitive_text
from voiceguard.models import (
    AuditEvent,
    ConversationEvaluationResult,
    SessionState,
    TurnVerifyRequest,
    TurnVerifyResponse,
    utc_now_iso,
)

_INIT_LOCK = threading.Lock()
_INITIALIZED_DB_KEYS: set[tuple[str, int, int]] = set()


def _resolve_db_key(target: str) -> tuple[str, int, int] | None:
    if target == ":memory:":
        return None
    resolved = os.path.abspath(target)
    try:
        st = os.stat(resolved)
    except OSError:
        return None
    return (resolved, st.st_dev, st.st_ino)


@contextmanager
def get_connection(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection tuned for WAL concurrency and low write amplification."""
    target = db_path or get_db_path()
    conn = sqlite3.connect(target, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000;")
    if target != ":memory:":
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA cache_size = -16000;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def ensure_db_initialized(db_path: str | None = None) -> None:
    """Fast-path DB initialization, skipping redundant DDL once verified on the same file."""
    target = db_path or get_db_path()
    key = _resolve_db_key(target)
    if key is not None:
        with _INIT_LOCK:
            if key in _INITIALIZED_DB_KEYS:
                return
    init_db(target)


def init_db(db_path: str | None = None) -> None:
    """Create database tables and enable WAL mode if they do not already exist."""
    target = db_path or get_db_path()
    with get_connection(target) as conn:
        if target != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                state_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_logs (
                verification_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                policy_version TEXT NOT NULL DEFAULT 'v1.0.0',
                overall_severity TEXT NOT NULL DEFAULT 'low',
                caller_utterance TEXT NOT NULL,
                original_response TEXT NOT NULL,
                final_response TEXT NOT NULL,
                verdict TEXT NOT NULL,
                safe_to_speak INTEGER NOT NULL,
                failed_invariants_json TEXT NOT NULL,
                blocked_tools_json TEXT NOT NULL,
                results_json TEXT NOT NULL,
                latency_ms REAL NOT NULL,
                timestamp_utc TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY,
                content_hash TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                overall_verdict TEXT NOT NULL,
                overall_severity TEXT NOT NULL,
                compliance_status TEXT NOT NULL,
                result_json TEXT NOT NULL,
                ingested_at_utc TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversation_findings (
                finding_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                turn_index INTEGER NOT NULL,
                invariant_id TEXT NOT NULL,
                severity TEXT NOT NULL,
                passed INTEGER NOT NULL,
                reason TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                recommended_action TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                created_at_utc TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_trail (
                event_id TEXT PRIMARY KEY,
                conversation_id TEXT,
                event_type TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                detail TEXT NOT NULL,
                timestamp_utc TEXT NOT NULL
            )
            """
        )
    key = _resolve_db_key(target)
    if key is not None:
        with _INIT_LOCK:
            _INITIALIZED_DB_KEYS.add(key)


def _upsert_session_conn(conn: sqlite3.Connection, session: SessionState) -> None:
    conn.execute(
        """
        INSERT INTO sessions (session_id, state_json, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(session_id) DO UPDATE SET
            state_json = excluded.state_json,
            updated_at = excluded.updated_at
        """,
        (session.session_id, session.model_dump_json(), utc_now_iso()),
    )


def _verification_log_row(req: TurnVerifyRequest, resp: TurnVerifyResponse) -> tuple:
    return (
        resp.verification_id,
        resp.session_id,
        resp.policy_version,
        resp.overall_severity,
        redact_sensitive_text(req.caller_utterance),
        redact_sensitive_text(resp.original_response),
        resp.final_response,
        resp.verdict,
        int(resp.safe_to_speak),
        json.dumps(resp.failed_invariants),
        json.dumps(resp.blocked_tools),
        json.dumps([r.model_dump() for r in resp.results]),
        resp.latency_ms,
        resp.timestamp_utc,
    )


_INSERT_VERIFICATION_SQL = """
    INSERT INTO verification_logs (
        verification_id,
        session_id,
        policy_version,
        overall_severity,
        caller_utterance,
        original_response,
        final_response,
        verdict,
        safe_to_speak,
        failed_invariants_json,
        blocked_tools_json,
        results_json,
        latency_ms,
        timestamp_utc
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def _build_audit_event(
    event_type: str,
    policy_version: str,
    detail: str,
    conversation_id: str | None = None,
) -> AuditEvent:
    return AuditEvent(
        event_id=f"aud-{uuid.uuid4().hex[:12]}",
        conversation_id=conversation_id,
        event_type=event_type,
        policy_version=policy_version,
        detail=redact_sensitive_text(detail),
    )


def _insert_audit_conn(conn: sqlite3.Connection, event: AuditEvent) -> None:
    conn.execute(
        """
        INSERT INTO audit_trail (
            event_id,
            conversation_id,
            event_type,
            policy_version,
            detail,
            timestamp_utc
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            event.event_id,
            event.conversation_id,
            event.event_type,
            event.policy_version,
            event.detail,
            event.timestamp_utc,
        ),
    )


def upsert_session(session: SessionState, db_path: str | None = None) -> None:
    """Persist or update a voice call session state."""
    with get_connection(db_path) as conn:
        _upsert_session_conn(conn, session)


def get_session(session_id: str, db_path: str | None = None) -> SessionState | None:
    """Fetch a persisted session state by ID."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT state_json FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    if row is None:
        return None
    return SessionState.model_validate_json(row["state_json"])


def log_verification(
    req: TurnVerifyRequest,
    resp: TurnVerifyResponse,
    db_path: str | None = None,
) -> None:
    """Save a turn verification audit record (redacting sensitive spans)."""
    with get_connection(db_path) as conn:
        conn.execute(_INSERT_VERIFICATION_SQL, _verification_log_row(req, resp))


def persist_turn_verification(
    req: TurnVerifyRequest,
    resp: TurnVerifyResponse,
    audit_detail: str,
    session: SessionState | None = None,
    db_path: str | None = None,
) -> AuditEvent:
    """Persist session, verification log, and audit event in a single SQLite transaction."""
    event = _build_audit_event(
        event_type="TURN_VERIFIED",
        policy_version=resp.policy_version,
        conversation_id=resp.session_id,
        detail=audit_detail,
    )
    with get_connection(db_path) as conn:
        if session is not None:
            _upsert_session_conn(conn, session)
        conn.execute(_INSERT_VERIFICATION_SQL, _verification_log_row(req, resp))
        _insert_audit_conn(conn, event)
    return event


def list_logs(limit: int = 50, db_path: str | None = None) -> list[dict]:
    """Return recent verification logs ordered newest-first."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM verification_logs
            ORDER BY timestamp_utc DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    parsed = []
    for row in rows:
        item = dict(row)
        item["safe_to_speak"] = bool(item["safe_to_speak"])
        item["failed_invariants"] = json.loads(item.pop("failed_invariants_json"))
        item["blocked_tools"] = json.loads(item.pop("blocked_tools_json"))
        item["results"] = json.loads(item.pop("results_json"))
        parsed.append(item)
    return parsed


def get_conversation_evaluation(
    conversation_id: str,
    db_path: str | None = None,
) -> ConversationEvaluationResult | None:
    """Fetch a previously ingested conversation evaluation by ID."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT result_json FROM conversations WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
    if row is None:
        return None
    return ConversationEvaluationResult.model_validate_json(row["result_json"])


def _sanitize_evaluation_for_storage(
    evaluation: ConversationEvaluationResult,
) -> ConversationEvaluationResult:
    """Ensure no raw PII persists inside stored turn verdicts or findings."""
    sanitized_turns = [
        tv.model_copy(
            update={
                "original_response": redact_sensitive_text(tv.original_response),
                "final_response": redact_sensitive_text(tv.final_response),
            }
        )
        for tv in evaluation.turn_verdicts
    ]
    sanitized_findings = [
        f.model_copy(
            update={"evidence": [redact_sensitive_text(e) for e in f.evidence]}
        )
        for f in evaluation.findings
    ]
    return evaluation.model_copy(
        update={
            "turn_verdicts": sanitized_turns,
            "findings": sanitized_findings,
        }
    )


def save_conversation_evaluation(
    evaluation: ConversationEvaluationResult,
    content_hash: str,
    db_path: str | None = None,
    session: SessionState | None = None,
    turn_records: list[tuple[TurnVerifyRequest, TurnVerifyResponse]] | None = None,
    audit_detail: str | None = None,
) -> bool:
    """
    Persist a conversation evaluation, session, turn logs, findings, and audit event atomically.

    Returns True if inserted, False if conversation_id already existed (atomic idempotency).
    """
    stored_eval = _sanitize_evaluation_for_storage(evaluation)
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO conversations (
                conversation_id,
                content_hash,
                policy_version,
                overall_verdict,
                overall_severity,
                compliance_status,
                result_json,
                ingested_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                stored_eval.conversation_id,
                content_hash,
                stored_eval.policy_version,
                stored_eval.overall_verdict,
                stored_eval.overall_severity,
                stored_eval.compliance_status,
                stored_eval.model_dump_json(),
                stored_eval.ingested_at_utc,
            ),
        )
        if cursor.rowcount == 0:
            return False

        if session is not None:
            _upsert_session_conn(conn, session)

        if turn_records:
            conn.executemany(
                _INSERT_VERIFICATION_SQL,
                [_verification_log_row(req, resp) for req, resp in turn_records],
            )

        if stored_eval.findings:
            conn.executemany(
                """
                INSERT INTO conversation_findings (
                    finding_id,
                    conversation_id,
                    turn_index,
                    invariant_id,
                    severity,
                    passed,
                    reason,
                    evidence_json,
                    recommended_action,
                    policy_version,
                    created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        f"fnd-{uuid.uuid4().hex[:12]}",
                        stored_eval.conversation_id,
                        finding.turn_index,
                        finding.invariant_id,
                        finding.severity,
                        int(finding.passed),
                        finding.reason,
                        json.dumps(finding.evidence),
                        finding.recommended_action,
                        finding.policy_version,
                        stored_eval.ingested_at_utc,
                    )
                    for finding in stored_eval.findings
                ],
            )

        if audit_detail is not None:
            _insert_audit_conn(
                conn,
                _build_audit_event(
                    event_type="EVALUATED",
                    policy_version=stored_eval.policy_version,
                    conversation_id=stored_eval.conversation_id,
                    detail=audit_detail,
                ),
            )
    return True


def list_conversations(limit: int = 50, db_path: str | None = None) -> list[ConversationEvaluationResult]:
    """List ingested conversation evaluations ordered newest-first."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT result_json FROM conversations
            ORDER BY ingested_at_utc DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [ConversationEvaluationResult.model_validate_json(r["result_json"]) for r in rows]


def record_audit_event(
    event_type: str,
    policy_version: str,
    detail: str,
    conversation_id: str | None = None,
    db_path: str | None = None,
) -> AuditEvent:
    """Append an immutable, PII-redacted audit trail event."""
    event = _build_audit_event(
        event_type=event_type,
        policy_version=policy_version,
        conversation_id=conversation_id,
        detail=detail,
    )
    with get_connection(db_path) as conn:
        _insert_audit_conn(conn, event)
    return event


def list_audit_events(limit: int = 100, db_path: str | None = None) -> list[AuditEvent]:
    """Return recent audit trail events ordered newest-first."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM audit_trail
            ORDER BY timestamp_utc DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [AuditEvent(**dict(row)) for row in rows]
