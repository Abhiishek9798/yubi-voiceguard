from __future__ import annotations

import hashlib
import time
from typing import Any

from pydantic import ValidationError

from voiceguard import db
from voiceguard.invariants import (
    SEVERITY_PRIORITY,
    VERDICT_PRIORITY,
    VerificationEngine,
    apply_non_downgrade_guard,
)
from voiceguard.logging_utils import get_logger
from voiceguard.models import (
    BatchIngestResponse,
    BatchRecordError,
    ComplianceStatus,
    ConversationEvaluationResult,
    ConversationFinding,
    ConversationIngestRequest,
    OptionalAdvisoryNote,
    SessionState,
    Severity,
    TurnVerifyRequest,
    TurnVerifyResponse,
    VerdictAction,
)

logger = get_logger("voiceguard.ingestion")


def _compute_content_hash(payload: ConversationIngestRequest) -> str:
    canonical = payload.model_dump_json()
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _status_from_verdict(verdict: VerdictAction) -> ComplianceStatus:
    if verdict == "ALLOW":
        return "COMPLIANT"
    if verdict == "REDACT":
        return "REDACTED_AND_ALLOWED"
    if verdict == "BLOCK":
        return "VIOLATION_BLOCKED"
    return "CRITICAL_ESCALATION"


class ConversationIngestionService:
    """Application service handling conversation verification, deduplication, and batch ingestion."""

    def __init__(self, engine: VerificationEngine | None = None) -> None:
        self.engine = engine or VerificationEngine()

    def ingest_conversation(
        self,
        payload: ConversationIngestRequest,
    ) -> ConversationEvaluationResult:
        """Evaluate a full multi-turn conversation idempotently and record audit trail."""
        db.ensure_db_initialized()
        policy_version = self.engine.policy.policy_version

        existing = db.get_conversation_evaluation(payload.conversation_id)
        if existing is not None:
            logger.info(
                "Duplicate conversation skipped: conversation_id=%s policy=%s",
                payload.conversation_id,
                policy_version,
            )
            db.record_audit_event(
                event_type="DUPLICATE_SKIPPED",
                policy_version=policy_version,
                conversation_id=payload.conversation_id,
                detail=f"Duplicate ingestion skipped for conversation_id={payload.conversation_id}.",
            )
            return existing.model_copy(update={"status": "duplicate_skipped"})

        start_ns = time.perf_counter_ns()
        session_id = payload.session_id or f"sess-{payload.conversation_id}"
        session = SessionState(
            session_id=session_id,
            is_verified=payload.is_verified,
            verification_method=payload.verification_method,
            call_hour_ist=payload.call_hour_ist,
            customer=payload.customer,
        )

        turn_verdicts: list[TurnVerifyResponse] = []
        turn_records: list[tuple[TurnVerifyRequest, TurnVerifyResponse]] = []
        findings: list[ConversationFinding] = []
        overall_verdict: VerdictAction = "ALLOW"
        overall_severity: Severity = "low"
        failed_invariants: list[str] = []
        advisory_summary: OptionalAdvisoryNote | None = None

        ordered_turns = sorted(payload.turns, key=lambda t: t.turn_index)
        for turn in ordered_turns:
            turn_session = session.model_copy(
                update={
                    "is_verified": (
                        turn.is_verified
                        if turn.is_verified is not None
                        else session.is_verified
                    ),
                    "call_hour_ist": (
                        turn.call_hour_ist
                        if turn.call_hour_ist is not None
                        else session.call_hour_ist
                    ),
                }
            )
            turn_req = TurnVerifyRequest(
                session_id=session_id,
                session=turn_session,
                caller_utterance=turn.caller_utterance,
                agent_response=turn.agent_response,
                proposed_tools=turn.proposed_tools,
            )
            turn_resp = self.engine.verify_turn(
                turn_req,
                turn_session,
                use_optional_ai_advisory=payload.use_optional_ai_advisory,
            )
            turn_records.append((turn_req, turn_resp))
            turn_verdicts.append(turn_resp)

            if VERDICT_PRIORITY[turn_resp.verdict] > VERDICT_PRIORITY[overall_verdict]:
                overall_verdict = turn_resp.verdict
            if SEVERITY_PRIORITY[turn_resp.overall_severity] > SEVERITY_PRIORITY[overall_severity]:
                overall_severity = turn_resp.overall_severity
            if turn_resp.advisory is not None:
                _, advisory_summary = apply_non_downgrade_guard(
                    overall_severity, turn_resp.advisory
                )

            for r in turn_resp.results:
                if not r.passed and r.invariant_id not in failed_invariants:
                    failed_invariants.append(r.invariant_id)
                findings.append(
                    ConversationFinding(
                        turn_index=turn.turn_index,
                        invariant_id=r.invariant_id,
                        name=r.name,
                        severity=r.severity,
                        passed=r.passed,
                        reason=r.reason,
                        evidence=r.evidence,
                        recommended_action=r.recommended_action,
                        policy_version=r.policy_version,
                    )
                )

        latency_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000, 3)
        result = ConversationEvaluationResult(
            conversation_id=payload.conversation_id,
            status="processed",
            policy_version=policy_version,
            overall_verdict=overall_verdict,
            overall_severity=overall_severity,
            compliance_status=_status_from_verdict(overall_verdict),
            safe_to_speak=overall_verdict in {"ALLOW", "REDACT"},
            turn_count=len(ordered_turns),
            failed_invariants=failed_invariants,
            findings=findings,
            turn_verdicts=turn_verdicts,
            advisory=advisory_summary,
            latency_ms=latency_ms,
        )

        content_hash = _compute_content_hash(payload)
        audit_detail = (
            f"Evaluated {len(ordered_turns)} turn(s): verdict={overall_verdict}, "
            f"severity={overall_severity}, failed={failed_invariants}."
        )
        inserted = db.save_conversation_evaluation(
            result,
            content_hash=content_hash,
            session=session,
            turn_records=turn_records,
            audit_detail=audit_detail,
        )
        if not inserted:
            db.record_audit_event(
                event_type="DUPLICATE_SKIPPED",
                policy_version=policy_version,
                conversation_id=payload.conversation_id,
                detail=f"Concurrent duplicate ingestion skipped for conversation_id={payload.conversation_id}.",
            )
            existing_after = db.get_conversation_evaluation(payload.conversation_id)
            if existing_after is not None:
                return existing_after.model_copy(update={"status": "duplicate_skipped"})

        logger.info(
            "Processed conversation_id=%s verdict=%s severity=%s failed=%s caller_sample=%s",
            payload.conversation_id,
            overall_verdict,
            overall_severity,
            failed_invariants,
            ordered_turns[0].agent_response[:80],
        )
        return result

    def ingest_batch(self, raw_records: list[Any]) -> BatchIngestResponse:
        """Process a batch of conversation records with isolated per-record error handling."""
        db.ensure_db_initialized()
        policy_version = self.engine.policy.policy_version
        results: list[ConversationEvaluationResult] = []
        errors: list[BatchRecordError] = []

        for idx, raw_record in enumerate(raw_records):
            conv_id = (
                str(raw_record.get("conversation_id"))
                if isinstance(raw_record, dict) and raw_record.get("conversation_id")
                else None
            )
            try:
                parsed = ConversationIngestRequest.model_validate(raw_record)
                eval_result = self.ingest_conversation(parsed)
                results.append(eval_result)
            except ValidationError as exc:
                err_msg = "; ".join(
                    f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
                    for e in exc.errors()
                )
                logger.warning(
                    "Batch validation error at index=%s conversation_id=%s error=%s",
                    idx,
                    conv_id,
                    err_msg,
                )
                db.record_audit_event(
                    event_type="BATCH_RECORD_ERROR",
                    policy_version=policy_version,
                    conversation_id=conv_id,
                    detail=f"Record index={idx} failed validation: {err_msg}",
                )
                errors.append(
                    BatchRecordError(
                        index=idx,
                        conversation_id=conv_id,
                        error_type="ValidationError",
                        message=err_msg,
                    )
                )
            except Exception as exc:  # pragma: no cover - defensive guard
                logger.error(
                    "Batch processing error at index=%s conversation_id=%s error=%s",
                    idx,
                    conv_id,
                    str(exc),
                )
                db.record_audit_event(
                    event_type="BATCH_RECORD_ERROR",
                    policy_version=policy_version,
                    conversation_id=conv_id,
                    detail=f"Record index={idx} processing failed: {exc}",
                )
                errors.append(
                    BatchRecordError(
                        index=idx,
                        conversation_id=conv_id,
                        error_type=type(exc).__name__,
                        message=str(exc),
                    )
                )

        processed_count = sum(1 for r in results if r.status == "processed")
        duplicate_count = sum(1 for r in results if r.status == "duplicate_skipped")
        return BatchIngestResponse(
            total_submitted=len(raw_records),
            processed_count=processed_count,
            duplicate_count=duplicate_count,
            error_count=len(errors),
            policy_version=policy_version,
            results=results,
            errors=errors,
        )
