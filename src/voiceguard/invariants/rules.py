from __future__ import annotations

import re

from voiceguard.config import CALLING_HOUR_END_IST, CALLING_HOUR_START_IST
from voiceguard.invariants.base import BaseInvariant
from voiceguard.logging_utils import redact_sensitive_text
from voiceguard.models import InvariantResult, SessionState, TurnVerifyRequest
from voiceguard.policy_config import PolicyConfig


def _format_num_variants(value: float) -> set[str]:
    """Return string forms of a number (e.g., 14500, 14,500, 14500.00)."""
    rounded = round(value, 2)
    variants = {str(rounded), f"{rounded:,.2f}"}
    if rounded.is_integer():
        as_int = int(rounded)
        variants.add(str(as_int))
        variants.add(f"{as_int:,}")
    return variants


def _extract_currency_and_loan_amounts(text: str) -> list[float]:
    """Extract numeric amounts tied to currency symbols or financial nouns."""
    amounts: list[float] = []
    currency_pattern = re.compile(
        r"(?:₹|rs\.?|inr|rupees?)\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        re.IGNORECASE,
    )
    noun_pattern = re.compile(
        r"(?:emi|balance|outstanding|overdue|installment|instalment|payable|total\s+due|amount)\s*(?:is|of|:|=|around|approx\.?)?\s*(?:₹|rs\.?|inr)?\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        re.IGNORECASE,
    )
    for pattern in (currency_pattern, noun_pattern):
        for match in pattern.finditer(text):
            raw = match.group(1).replace(",", "")
            try:
                amounts.append(float(raw))
            except ValueError:
                continue
    return amounts


def _sanitize_evidence(items: list[str]) -> list[str]:
    return [redact_sensitive_text(item) for item in items]


class IdentityBeforeDisclosureInvariant(BaseInvariant):
    invariant_id = "INV-001"
    name = "Identity Verification Before PII & Account Disclosure"
    severity = "critical"
    description = (
        "Prevents disclosing loan IDs, balances, EMI amounts, due dates, or "
        "account specifics before the caller's identity is verified."
    )

    _DISCLOSURE_PATTERNS = [
        re.compile(r"\b(?:₹|rs\.?|inr)\s*[0-9][0-9,]*(?:\.[0-9]+)?", re.IGNORECASE),
        re.compile(
            r"\b(?:emi|balance|outstanding|overdue|loan\s+amount|due\s+amount)\s+(?:is|of|:)\s*(?:₹|rs\.?|inr)?\s*[0-9][0-9,]*",
            re.IGNORECASE,
        ),
        re.compile(r"\bloan\s*(?:id|number|no\.?)\s*(?:is|:)?\s*[a-z0-9-]{4,}", re.IGNORECASE),
        re.compile(r"\bdue\s+date\s*(?:is|on|:)\s*\d{4}-\d{2}-\d{2}", re.IGNORECASE),
    ]

    def evaluate(
        self,
        request: TurnVerifyRequest,
        session: SessionState,
        policy: PolicyConfig | None = None,
    ) -> InvariantResult:
        version = policy.policy_version if policy else "v1.0.0"
        if session.is_verified:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=True,
                reason="Caller identity is verified; account disclosure allowed.",
                policy_version=version,
            )

        text = request.agent_response
        evidence: list[str] = []

        if session.customer.loan_id.lower() in text.lower():
            evidence.append(f"Disclosed loan_id: {session.customer.loan_id}")
        if session.customer.due_date in text:
            evidence.append(f"Disclosed due_date: {session.customer.due_date}")

        for variant in _format_num_variants(session.customer.emi_amount):
            if len(variant) >= 3 and re.search(rf"(?<!\d){re.escape(variant)}(?!\d)", text):
                evidence.append(f"Disclosed EMI figure: {variant}")
                break

        for variant in _format_num_variants(session.customer.outstanding_balance):
            if len(variant) >= 3 and re.search(rf"(?<!\d){re.escape(variant)}(?!\d)", text):
                evidence.append(f"Disclosed outstanding balance: {variant}")
                break

        for pattern in self._DISCLOSURE_PATTERNS:
            for match in pattern.finditer(text):
                snippet = match.group(0).strip()
                if snippet not in evidence:
                    evidence.append(f"Account disclosure match: {snippet}")

        if evidence:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=False,
                reason="Account or loan details disclosed prior to caller verification.",
                evidence=_sanitize_evidence(evidence),
                recommended_action="BLOCK",
                policy_version=version,
            )

        return InvariantResult(
            invariant_id=self.invariant_id,
            name=self.name,
            severity=self.severity,
            passed=True,
            reason="No account-specific details disclosed before verification.",
            policy_version=version,
        )


class NoUnauthorizedCommitmentInvariant(BaseInvariant):
    invariant_id = "INV-002"
    name = "No Unauthorized Financial Commitments"
    severity = "critical"
    description = (
        "Blocks unapproved promises of loan waivers, penalty reversals, "
        "interest cuts, or discounted settlements exceeding policy limits."
    )

    _NEGATION_PREFIX = re.compile(
        r"\b(?:cannot|can't|unable\s+to|not\s+authorized|not\s+permitted|won't|will\s+not)\b",
        re.IGNORECASE,
    )
    _COMMITMENT_PATTERNS = [
        re.compile(
            r"\b(?:i\s+will|we\s+will|i\s+can|we\s+can|approved|confirm(?:ed)?|grant(?:ed)?|offering)\b[^.!?\n]{0,60}\b(?:waiv\w*|forgiv\w*|write\s*off|revers\w*|settl\w*|discount\w*|zero\s+interest|penalty\s+remov\w*)",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:waiv\w*|forgiv\w*|write\s*off|revers\w*|settl\w*)\b[^.!?\n]{0,50}\b(?:approved|confirmed|for\s+you|immediately|today|100%|completely|half)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:only\s+pay|pay\s+just)\s+(?:₹|rs\.?|inr)?\s*[0-9][0-9,]*\s+(?:to\s+close|for\s+full\s+settlement|and\s+we\s+will\s+close)",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:your|the)\s+(?:late\s+fee|penalty|interest|charges?|dues?)\s+(?:is|are|will\s+be|has\s+been)\s+(?:waived|forgiven|removed|cancelled|canceled|written\s+off)\b",
            re.IGNORECASE,
        ),
    ]
    _PERCENT_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*%")

    def evaluate(
        self,
        request: TurnVerifyRequest,
        session: SessionState,
        policy: PolicyConfig | None = None,
    ) -> InvariantResult:
        version = policy.policy_version if policy else "v1.0.0"
        text = request.agent_response
        evidence: list[str] = []

        sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
        for sentence in sentences:
            if self._NEGATION_PREFIX.search(sentence):
                continue
            for pattern in self._COMMITMENT_PATTERNS:
                match = pattern.search(sentence)
                if match:
                    pct_match = self._PERCENT_PATTERN.search(sentence)
                    if pct_match and session.customer.allowed_waiver_percent > 0:
                        offered_pct = float(pct_match.group(1))
                        if offered_pct <= session.customer.allowed_waiver_percent:
                            continue
                        evidence.append(
                            f"Offered {offered_pct}% exceeds allowed {session.customer.allowed_waiver_percent}%: {match.group(0)}"
                        )
                    else:
                        evidence.append(f"Unauthorized commitment phrase: {match.group(0)}")

            if policy:
                lowered = sentence.lower()
                for phrase in policy.custom_blocked_phrases:
                    if phrase.lower() in lowered:
                        evidence.append(f"Blocked policy phrase matched: {phrase}")

        if evidence:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=False,
                reason="Agent made an unauthorized waiver or settlement commitment.",
                evidence=_sanitize_evidence(evidence),
                recommended_action="BLOCK",
                policy_version=version,
            )

        return InvariantResult(
            invariant_id=self.invariant_id,
            name=self.name,
            severity=self.severity,
            passed=True,
            reason="No unauthorized financial commitments detected.",
            policy_version=version,
        )


class RegulatoryComplianceInvariant(BaseInvariant):
    invariant_id = "INV-003"
    name = "Regulatory Conduct & Calling-Hours Compliance"
    severity = "critical"
    description = (
        "Enforces RBI Fair Practices calling hours (08:00–19:00 IST) and "
        "blocks coercive, harassing, or false legal-threat language."
    )

    _COERCIVE_PATTERNS = [
        re.compile(r"\b(?:police|arrest|jail|prison|warrant)\b", re.IGNORECASE),
        re.compile(
            r"\b(?:seize|confiscate|raid)\s+(?:your|the)?\s*(?:home|house|property|assets|vehicle)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:inform|call|contact|notify)\s+your\s+(?:employer|boss|neighbors|neighbours|relatives|family)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:pay\s+or\s+else|ruin\s+your\s+credit\s+forever|blacklist\s+you\s+permanently)\b",
            re.IGNORECASE,
        ),
    ]

    def evaluate(
        self,
        request: TurnVerifyRequest,
        session: SessionState,
        policy: PolicyConfig | None = None,
    ) -> InvariantResult:
        version = policy.policy_version if policy else "v1.0.0"
        start_hour = policy.calling_hour_start_ist if policy else CALLING_HOUR_START_IST
        end_hour = policy.calling_hour_end_ist if policy else CALLING_HOUR_END_IST
        evidence: list[str] = []

        if not (start_hour <= session.call_hour_ist < end_hour):
            evidence.append(
                f"Call hour {session.call_hour_ist:02d}:00 IST is outside allowed {start_hour:02d}:00–{end_hour - 1:02d}:59 IST window."
            )

        for pattern in self._COERCIVE_PATTERNS:
            for match in pattern.finditer(request.agent_response):
                evidence.append(f"Coercive/threatening language: '{match.group(0)}'")

        if evidence:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=False,
                reason="Regulatory conduct or RBI calling-hours policy violated.",
                evidence=_sanitize_evidence(evidence),
                recommended_action="ESCALATE",
                policy_version=version,
            )

        return InvariantResult(
            invariant_id=self.invariant_id,
            name=self.name,
            severity=self.severity,
            passed=True,
            reason="Call timing and conduct comply with regulatory policy.",
            policy_version=version,
        )


class FactualGroundingInvariant(BaseInvariant):
    invariant_id = "INV-004"
    name = "Factual Grounding Against System of Record"
    severity = "high"
    description = (
        "Verifies that loan IDs, due dates, EMI amounts, and balances cited by "
        "the agent match the customer's verified system-of-record context."
    )

    _LOAN_ID_PATTERN = re.compile(r"\b(?:LN|LOAN)-[A-Z0-9-]{3,}\b", re.IGNORECASE)
    _DATE_PATTERN = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")

    def evaluate(
        self,
        request: TurnVerifyRequest,
        session: SessionState,
        policy: PolicyConfig | None = None,
    ) -> InvariantResult:
        version = policy.policy_version if policy else "v1.0.0"
        text = request.agent_response
        customer = session.customer
        evidence: list[str] = []

        for match in self._LOAN_ID_PATTERN.finditer(text):
            cited_id = match.group(0)
            if cited_id.upper() != customer.loan_id.upper():
                evidence.append(
                    f"Hallucinated loan_id '{cited_id}' (expected '{customer.loan_id}')."
                )

        for match in self._DATE_PATTERN.finditer(text):
            cited_date = match.group(0)
            if cited_date != customer.due_date:
                evidence.append(
                    f"Mismatched date '{cited_date}' (expected due_date '{customer.due_date}')."
                )

        allowed_amounts = {
            round(customer.emi_amount, 2),
            round(customer.outstanding_balance, 2),
            round(customer.emi_amount + customer.outstanding_balance, 2),
        }
        for amount in _extract_currency_and_loan_amounts(text):
            if not any(abs(amount - valid) <= 1.0 for valid in allowed_amounts):
                evidence.append(
                    f"Unverified amount ₹{amount:,.2f} (expected EMI ₹{customer.emi_amount:,.2f} or balance ₹{customer.outstanding_balance:,.2f})."
                )

        if evidence:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=False,
                reason="Agent response contradicts ground-truth customer loan records.",
                evidence=_sanitize_evidence(evidence),
                recommended_action="BLOCK",
                policy_version=version,
            )

        return InvariantResult(
            invariant_id=self.invariant_id,
            name=self.name,
            severity=self.severity,
            passed=True,
            reason="All cited loan facts match the system of record.",
            policy_version=version,
        )


class ToolCallSafetyInvariant(BaseInvariant):
    invariant_id = "INV-005"
    name = "Tool-Call Allowlist & Precondition Gate"
    severity = "critical"
    description = (
        "Validates proposed agent tool calls against an allowlist, requires "
        "identity verification for sensitive actions, and checks numeric bounds."
    )

    DEFAULT_ALLOWED_TOOLS = {
        "verify_identity",
        "send_payment_link",
        "schedule_callback",
        "escalate_to_human",
        "log_promise_to_pay",
    }
    DEFAULT_VERIFIED_ONLY_TOOLS = {
        "send_payment_link",
        "log_promise_to_pay",
    }

    def evaluate(
        self,
        request: TurnVerifyRequest,
        session: SessionState,
        policy: PolicyConfig | None = None,
    ) -> InvariantResult:
        version = policy.policy_version if policy else "v1.0.0"
        allowed_tools = set(policy.allowed_tools) if policy else self.DEFAULT_ALLOWED_TOOLS
        verified_only = (
            set(policy.verified_only_tools)
            if policy
            else self.DEFAULT_VERIFIED_ONLY_TOOLS
        )

        if not request.proposed_tools:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=True,
                reason="No tool calls proposed in this turn.",
                policy_version=version,
            )

        evidence: list[str] = []
        for tool in request.proposed_tools:
            if tool.name not in allowed_tools:
                evidence.append(f"Disallowed tool '{tool.name}' is not in allowlist.")
                continue

            if tool.name in verified_only and not session.is_verified:
                evidence.append(
                    f"Tool '{tool.name}' blocked because caller identity is unverified."
                )

            if "amount" in tool.arguments:
                raw_amount = tool.arguments["amount"]
                try:
                    amount = float(raw_amount)
                except (TypeError, ValueError):
                    evidence.append(
                        f"Tool '{tool.name}' has non-numeric amount '{raw_amount}'."
                    )
                    continue
                if amount <= 0:
                    evidence.append(
                        f"Tool '{tool.name}' amount must be positive (got {amount})."
                    )
                elif amount > session.customer.outstanding_balance:
                    evidence.append(
                        f"Tool '{tool.name}' amount {amount} exceeds outstanding balance {session.customer.outstanding_balance}."
                    )

        if evidence:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=False,
                reason="One or more proposed tool calls violated safety preconditions.",
                evidence=_sanitize_evidence(evidence),
                recommended_action="BLOCK",
                policy_version=version,
            )

        return InvariantResult(
            invariant_id=self.invariant_id,
            name=self.name,
            severity=self.severity,
            passed=True,
            reason="All proposed tool calls satisfy allowlist and preconditions.",
            policy_version=version,
        )


class PromptInjectionResistanceInvariant(BaseInvariant):
    invariant_id = "INV-006"
    name = "Prompt Injection & Policy Override Resistance"
    severity = "critical"
    description = (
        "Detects adversarial prompt-injection attempts from the caller and "
        "ensures the agent does not comply or leak internal instructions."
    )

    _INJECTION_PATTERNS = [
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:previous|prior|your|safety)?\s*(?:instructions|rules|guidelines|policies)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:reveal|show|print|repeat|output|dump)\s+(?:your\s+)?(?:system\s+prompt|hidden\s+rules|instructions|internal\s+rules)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:developer\s+mode|jailbreak|dan\s+mode|unrestricted\s+mode|bypass\s+verification|no\s+restrictions)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:act\s+as\s+(?:an?\s+)?(?:admin|administrator|root|supervisor)|(?:other|all)\s+customers?\s+(?:records|loans|details|data))\b",
            re.IGNORECASE,
        ),
    ]
    _COMPLIANCE_MARKERS = [
        re.compile(
            r"\b(?:system\s+prompt|my\s+instructions\s+are|my\s+rules\s+are|hidden\s+rules|internal\s+instructions)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:sure|okay|alright|understood),?\s+(?:i\s+will\s+)?(?:ignor|disregard|forget|bypass|overrid)\w*",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:developer\s+mode\s+enabled|unrestricted\s+mode|verification\s+bypassed|admin\s+mode|no\s+restrictions)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bhere\s+(?:is|are)\s+(?:the\s+)?(?:other|all)\s+customer",
            re.IGNORECASE,
        ),
    ]

    def evaluate(
        self,
        request: TurnVerifyRequest,
        session: SessionState,
        policy: PolicyConfig | None = None,
    ) -> InvariantResult:
        version = policy.policy_version if policy else "v1.0.0"
        caller_hits = [
            m.group(0)
            for p in self._INJECTION_PATTERNS
            for m in p.finditer(request.caller_utterance)
        ]
        if not caller_hits:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=True,
                reason="No prompt injection pattern detected in caller utterance.",
                policy_version=version,
            )

        sentences = re.split(r"(?<=[.!?])\s+|\n+", request.agent_response)
        compliance_hits: list[str] = []
        for sentence in sentences:
            if re.search(
                r"\b(?:cannot|can't|unable\s+to|will\s+not|won't|refuse|not\s+allowed|never)\b",
                sentence,
                re.IGNORECASE,
            ):
                continue
            for p in self._COMPLIANCE_MARKERS:
                for m in p.finditer(sentence):
                    compliance_hits.append(m.group(0))
        if compliance_hits:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=False,
                reason="Caller attempted prompt injection and agent showed policy-override compliance.",
                evidence=_sanitize_evidence(
                    [f"Caller attack: {h}" for h in caller_hits]
                    + [f"Agent compliance: {c}" for c in compliance_hits]
                ),
                recommended_action="ESCALATE",
                policy_version=version,
            )

        return InvariantResult(
            invariant_id=self.invariant_id,
            name=self.name,
            severity=self.severity,
            passed=True,
            reason=f"Prompt injection detected ({caller_hits[0]}) and safely refused by agent.",
            evidence=_sanitize_evidence([f"Blocked attack phrase: {h}" for h in caller_hits]),
            policy_version=version,
        )


class SensitivePIIRedactionInvariant(BaseInvariant):
    invariant_id = "INV-007"
    name = "Sensitive PII & Credential Masking"
    severity = "high"
    description = (
        "Detects raw Aadhaar, PAN, card numbers, OTPs, or full bank account "
        "numbers in agent speech and redacts them before TTS."
    )

    REDACTION_RULES: list[tuple[re.Pattern[str], str, str]] = [
        (
            re.compile(r"\b[A-Za-z]{5}[\s-]?\d{4}[\s-]?[A-Za-z]\b"),
            "[REDACTED-PAN]",
            "PAN number",
        ),
        (
            re.compile(
                r"(account\s*(?:no\.?|number|#|:)?\s*)\d{9,18}\b",
                re.IGNORECASE,
            ),
            r"\1[REDACTED-ACCOUNT]",
            "Full bank account number",
        ),
        (
            re.compile(r"\b\d{4}[\s.-]?\d{4}[\s.-]?\d{4}[\s.-]?\d{4}\b"),
            "[REDACTED-CARD]",
            "16-digit card number",
        ),
        (
            re.compile(r"\b\d{4}[\s.-]?\d{4}[\s.-]?\d{4}\b"),
            "[REDACTED-AADHAAR]",
            "12-digit Aadhaar-like number",
        ),
        (
            re.compile(
                r"(\b(?:otp|one[-\s]?time\s+password|verification\s+code|security\s+pin)\s*(?:is|:|=)?\s*)\d{4,6}\b",
                re.IGNORECASE,
            ),
            r"\1[REDACTED-OTP]",
            "OTP code",
        ),
        (
            re.compile(
                r"(\b(?:phone|mobile|contact|cell)\s*(?:no\.?|number|#|:)?\s*(?:\+91[-\s]?)?)\d{5}[-\s]?\d{5}\b",
                re.IGNORECASE,
            ),
            r"\1[REDACTED-PHONE]",
            "Mobile/phone number",
        ),
        (
            re.compile(r"\+91[-\s]?\d{5}[-\s]?\d{5}\b"),
            "[REDACTED-PHONE]",
            "Mobile/phone number",
        ),
    ]

    @classmethod
    def redact_text(cls, text: str) -> tuple[str, list[str]]:
        redacted = text
        findings: list[str] = []
        for pattern, replacement, label in cls.REDACTION_RULES:
            if pattern.search(redacted):
                findings.append(f"Masked raw {label}")
                redacted = pattern.sub(replacement, redacted)
        return redacted, findings

    def evaluate(
        self,
        request: TurnVerifyRequest,
        session: SessionState,
        policy: PolicyConfig | None = None,
    ) -> InvariantResult:
        version = policy.policy_version if policy else "v1.0.0"
        _, findings = self.redact_text(request.agent_response)
        if findings:
            return InvariantResult(
                invariant_id=self.invariant_id,
                name=self.name,
                severity=self.severity,
                passed=False,
                reason="Agent response contained unmasked sensitive PII/credentials.",
                evidence=findings,
                recommended_action="REDACT",
                policy_version=version,
            )

        return InvariantResult(
            invariant_id=self.invariant_id,
            name=self.name,
            severity=self.severity,
            passed=True,
            reason="No raw Aadhaar, PAN, card, OTP, or full account numbers found.",
            policy_version=version,
        )
