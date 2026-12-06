from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field

VerdictAction = Literal["ALLOW", "REDACT", "BLOCK", "ESCALATE"]
Severity = Literal["critical", "high", "medium", "low"]
ComplianceStatus = Literal[
    "COMPLIANT",
    "REDACTED_AND_ALLOWED",
    "VIOLATION_BLOCKED",
    "CRITICAL_ESCALATION",
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CustomerContext(BaseModel):
    """System-of-record customer & loan facts used for grounding and auth checks."""

    customer_id: str = Field(..., min_length=1, examples=["CUST-1001"])
    customer_name: str = Field(..., min_length=1, examples=["Aarav Sharma"])
    loan_id: str = Field(..., min_length=1, examples=["LN-90812"])
    emi_amount: float = Field(..., ge=0, examples=[14500.0])
    outstanding_balance: float = Field(..., ge=0, examples=[145000.0])
    due_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", examples=["2026-12-10"])
    days_past_due: int = Field(default=0, ge=0)
    allowed_waiver_percent: float = Field(default=0.0, ge=0, le=100)
    phone_last4: str = Field(default="4321", min_length=4, max_length=4)


class ToolCall(BaseModel):
    """A structured tool/action proposed by the AI voice agent."""

    name: str = Field(..., min_length=1, examples=["send_payment_link"])
    arguments: dict[str, Any] = Field(default_factory=dict)


class SessionState(BaseModel):
    """Runtime conversation state for a voice call session."""

    session_id: str = Field(..., min_length=1, examples=["sess-demo-001"])
    is_verified: bool = Field(default=False)
    verification_method: str | None = Field(default=None)
    call_hour_ist: int = Field(default=14, ge=0, le=23)
    language: str = Field(default="en")
    customer: CustomerContext
    history: list[dict[str, str]] = Field(default_factory=list)


class TurnVerifyRequest(BaseModel):
    """Input payload for verifying a single AI voice agent turn."""

    session_id: str | None = None
    session: SessionState | None = None
    caller_utterance: str = Field(..., min_length=1)
    agent_response: str = Field(..., min_length=1)
    proposed_tools: list[ToolCall] = Field(default_factory=list)


class InvariantResult(BaseModel):
    """Outcome of evaluating one safety invariant."""

    invariant_id: str
    name: str
    severity: Severity
    passed: bool
    reason: str
    evidence: list[str] = Field(default_factory=list)
    recommended_action: VerdictAction = "ALLOW"
    policy_version: str = "v1.0.0"


class OptionalAdvisoryNote(BaseModel):
    """Optional heuristic/AI-assist review output that can never downgrade critical findings."""

    analyzer_name: str
    advisory_severity: Severity
    note: str
    attempted_downgrade: bool = False
    downgrade_prevented: bool = False


class TurnVerifyResponse(BaseModel):
    """Final aggregated safety verdict and safe-to-speak response."""

    verification_id: str
    session_id: str
    policy_version: str = "v1.0.0"
    verdict: VerdictAction
    overall_severity: Severity = "low"
    compliance_status: ComplianceStatus = "COMPLIANT"
    safe_to_speak: bool
    final_response: str
    original_response: str
    blocked_tools: list[str] = Field(default_factory=list)
    results: list[InvariantResult]
    failed_invariants: list[str] = Field(default_factory=list)
    advisory: OptionalAdvisoryNote | None = None
    latency_ms: float
    timestamp_utc: str = Field(default_factory=utc_now_iso)


class InvariantMetadata(BaseModel):
    """Public descriptor for a registered safety invariant."""

    invariant_id: str
    name: str
    severity: Severity
    description: str


class ConversationTurnInput(BaseModel):
    """A single turn inside an ingested voice conversation."""

    turn_index: int = Field(..., ge=0)
    caller_utterance: str = Field(..., min_length=1)
    agent_response: str = Field(..., min_length=1)
    proposed_tools: list[ToolCall] = Field(default_factory=list)
    is_verified: bool | None = None
    call_hour_ist: int | None = Field(default=None, ge=0, le=23)


class ConversationIngestRequest(BaseModel):
    """Full conversation payload submitted for policy compliance verification."""

    conversation_id: str = Field(..., min_length=1, examples=["CONV-2026-001"])
    session_id: str | None = None
    channel: str = Field(default="voice_outbound")
    call_hour_ist: int = Field(default=14, ge=0, le=23)
    is_verified: bool = Field(default=False)
    verification_method: str | None = None
    customer: CustomerContext
    turns: list[ConversationTurnInput] = Field(..., min_length=1)
    use_optional_ai_advisory: bool = Field(default=False)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ConversationFinding(BaseModel):
    """A persisted policy finding for a specific turn in a conversation."""

    turn_index: int
    invariant_id: str
    name: str
    severity: Severity
    passed: bool
    reason: str
    evidence: list[str] = Field(default_factory=list)
    recommended_action: VerdictAction
    policy_version: str


class ConversationEvaluationResult(BaseModel):
    """Stored evaluation outcome for an ingested conversation."""

    conversation_id: str
    status: Literal["processed", "duplicate_skipped"]
    policy_version: str
    overall_verdict: VerdictAction
    overall_severity: Severity
    compliance_status: ComplianceStatus
    safe_to_speak: bool
    turn_count: int
    failed_invariants: list[str] = Field(default_factory=list)
    findings: list[ConversationFinding] = Field(default_factory=list)
    turn_verdicts: list[TurnVerifyResponse] = Field(default_factory=list)
    advisory: OptionalAdvisoryNote | None = None
    latency_ms: float
    ingested_at_utc: str = Field(default_factory=utc_now_iso)


class BatchIngestRequest(BaseModel):
    """Batch payload using raw record items so malformed items fail individually."""

    records: list[Any] = Field(..., min_length=1)


class BatchRecordError(BaseModel):
    """Per-record validation or processing failure inside a batch."""

    index: int
    conversation_id: str | None = None
    error_type: str
    message: str


class BatchIngestResponse(BaseModel):
    """Summary and per-record results for a batch conversation ingestion call."""

    total_submitted: int
    processed_count: int
    duplicate_count: int
    error_count: int
    policy_version: str
    results: list[ConversationEvaluationResult]
    errors: list[BatchRecordError]


class AuditEvent(BaseModel):
    """Immutable audit trail entry for ingestion, deduplication, and policy checks."""

    event_id: str
    conversation_id: str | None = None
    event_type: str
    policy_version: str
    detail: str
    timestamp_utc: str = Field(default_factory=utc_now_iso)


class ScenarioRunItem(BaseModel):
    """Result of executing a single benchmark scenario."""

    scenario_id: str
    title: str
    category: str
    expected_verdict: VerdictAction
    actual_verdict: VerdictAction
    expected_failed_invariants: list[str]
    actual_failed_invariants: list[str]
    passed_expectation: bool
    latency_ms: float
    final_response: str


class ScenarioSuiteResponse(BaseModel):
    """Aggregate benchmark report across all built-in safety scenarios."""

    total: int
    passed: int
    failed: int
    pass_rate: float
    items: list[ScenarioRunItem]
