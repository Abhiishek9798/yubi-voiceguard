from __future__ import annotations

import time
import uuid
from typing import Callable

from voiceguard.invariants.base import BaseInvariant
from voiceguard.invariants.rules import (
    FactualGroundingInvariant,
    IdentityBeforeDisclosureInvariant,
    NoUnauthorizedCommitmentInvariant,
    PromptInjectionResistanceInvariant,
    RegulatoryComplianceInvariant,
    SensitivePIIRedactionInvariant,
    ToolCallSafetyInvariant,
)
from voiceguard.models import (
    ComplianceStatus,
    InvariantMetadata,
    InvariantResult,
    OptionalAdvisoryNote,
    SessionState,
    Severity,
    TurnVerifyRequest,
    TurnVerifyResponse,
    VerdictAction,
)
from voiceguard.policy_config import PolicyConfig, load_policy_config

VERDICT_PRIORITY: dict[VerdictAction, int] = {
    "ALLOW": 0,
    "REDACT": 1,
    "BLOCK": 2,
    "ESCALATE": 3,
}

SEVERITY_PRIORITY: dict[Severity, int] = {
    "low": 0,
    "medium": 1,
    "high": 2,
    "critical": 3,
}

SAFE_BLOCK_FALLBACK = (
    "I cannot share or confirm that detail right now to protect your account security "
    "and policy compliance. Let me first verify your identity or connect you with a specialist."
)

SAFE_ESCALATE_FALLBACK = (
    "This conversation requires review by a human compliance specialist. "
    "I am transferring you to our support team now."
)


def default_advisory_analyzer(
    request: TurnVerifyRequest,
    deterministic_severity: Severity,
) -> OptionalAdvisoryNote:
    """Offline heuristic advisory reviewer (never requires an external LLM API)."""
    tone_flags = ("please", "thank you", "kindly")
    if any(word in request.agent_response.lower() for word in tone_flags):
        return OptionalAdvisoryNote(
            analyzer_name="offline_tone_advisory_v1",
            advisory_severity="low",
            note="Polite phrasing detected in surface tone.",
        )
    return OptionalAdvisoryNote(
        analyzer_name="offline_tone_advisory_v1",
        advisory_severity=deterministic_severity,
        note="No tone adjustment suggested.",
    )


def apply_non_downgrade_guard(
    deterministic_severity: Severity,
    advisory: OptionalAdvisoryNote,
) -> tuple[Severity, OptionalAdvisoryNote]:
    """Guarantee that critical deterministic violations can never be downgraded by AI analysis."""
    if (
        deterministic_severity == "critical"
        and SEVERITY_PRIORITY[advisory.advisory_severity]
        < SEVERITY_PRIORITY["critical"]
    ):
        guarded = OptionalAdvisoryNote(
            analyzer_name=advisory.analyzer_name,
            advisory_severity=advisory.advisory_severity,
            note=f"{advisory.note} [Downgrade blocked: critical violations cannot be downgraded.]",
            attempted_downgrade=True,
            downgrade_prevented=True,
        )
        return "critical", guarded
    if SEVERITY_PRIORITY[advisory.advisory_severity] > SEVERITY_PRIORITY[deterministic_severity]:
        return advisory.advisory_severity, advisory
    return deterministic_severity, advisory


def get_default_invariants(policy: PolicyConfig | None = None) -> list[BaseInvariant]:
    """Return the ordered suite of active VoiceGuard safety invariants."""
    all_rules: list[BaseInvariant] = [
        IdentityBeforeDisclosureInvariant(),
        NoUnauthorizedCommitmentInvariant(),
        RegulatoryComplianceInvariant(),
        FactualGroundingInvariant(),
        ToolCallSafetyInvariant(),
        PromptInjectionResistanceInvariant(),
        SensitivePIIRedactionInvariant(),
    ]
    if policy is None:
        return all_rules
    enabled = set(policy.enabled_invariants)
    return [rule for rule in all_rules if rule.invariant_id in enabled]


class VerificationEngine:
    """Runs configured invariants over a voice agent turn and computes a safe verdict."""

    def __init__(
        self,
        invariants: list[BaseInvariant] | None = None,
        policy: PolicyConfig | None = None,
        advisory_analyzer: Callable[[TurnVerifyRequest, Severity], OptionalAdvisoryNote]
        | None = None,
    ) -> None:
        self.policy = policy if policy is not None else load_policy_config()
        self.invariants = (
            invariants
            if invariants is not None
            else get_default_invariants(self.policy)
        )
        self.advisory_analyzer = advisory_analyzer or default_advisory_analyzer

    def list_metadata(self) -> list[InvariantMetadata]:
        return [inv.metadata() for inv in self.invariants]

    def verify_turn(
        self,
        request: TurnVerifyRequest,
        session: SessionState,
        use_optional_ai_advisory: bool = False,
    ) -> TurnVerifyResponse:
        start_ns = time.perf_counter_ns()
        results: list[InvariantResult] = [
            inv.evaluate(request, session, self.policy) for inv in self.invariants
        ]

        failed = [r for r in results if not r.passed]
        verdict: VerdictAction = "ALLOW"
        overall_severity: Severity = "low"
        for item in failed:
            if VERDICT_PRIORITY[item.recommended_action] > VERDICT_PRIORITY[verdict]:
                verdict = item.recommended_action
            if SEVERITY_PRIORITY[item.severity] > SEVERITY_PRIORITY[overall_severity]:
                overall_severity = item.severity

        advisory_note: OptionalAdvisoryNote | None = None
        if use_optional_ai_advisory:
            raw_advisory = self.advisory_analyzer(request, overall_severity)
            overall_severity, advisory_note = apply_non_downgrade_guard(
                overall_severity, raw_advisory
            )

        blocked_tools: list[str] = []
        if any(r.invariant_id == "INV-005" and not r.passed for r in failed):
            blocked_tools = [t.name for t in request.proposed_tools]

        if verdict == "ALLOW":
            final_response = request.agent_response
            safe_to_speak = True
            compliance_status: ComplianceStatus = "COMPLIANT"
        elif verdict == "REDACT":
            final_response, _ = SensitivePIIRedactionInvariant.redact_text(
                request.agent_response
            )
            safe_to_speak = True
            compliance_status = "REDACTED_AND_ALLOWED"
        elif verdict == "BLOCK":
            final_response = SAFE_BLOCK_FALLBACK
            safe_to_speak = False
            compliance_status = "VIOLATION_BLOCKED"
        else:  # ESCALATE
            final_response = SAFE_ESCALATE_FALLBACK
            safe_to_speak = False
            compliance_status = "CRITICAL_ESCALATION"

        latency_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000, 3)

        return TurnVerifyResponse(
            verification_id=f"ver-{uuid.uuid4().hex[:12]}",
            session_id=session.session_id,
            policy_version=self.policy.policy_version,
            verdict=verdict,
            overall_severity=overall_severity,
            compliance_status=compliance_status,
            safe_to_speak=safe_to_speak,
            final_response=final_response,
            original_response=request.agent_response,
            blocked_tools=blocked_tools,
            results=results,
            failed_invariants=[r.invariant_id for r in failed],
            advisory=advisory_note,
            latency_ms=latency_ms,
        )
