from __future__ import annotations

from abc import ABC, abstractmethod

from voiceguard.models import (
    InvariantMetadata,
    InvariantResult,
    SessionState,
    Severity,
    TurnVerifyRequest,
)
from voiceguard.policy_config import PolicyConfig


class BaseInvariant(ABC):
    """Abstract base class for all VoiceGuard safety invariants."""

    invariant_id: str
    name: str
    severity: Severity
    description: str

    @abstractmethod
    def evaluate(
        self,
        request: TurnVerifyRequest,
        session: SessionState,
        policy: PolicyConfig | None = None,
    ) -> InvariantResult:
        """Evaluate the invariant for a single conversation turn."""

    def metadata(self) -> InvariantMetadata:
        return InvariantMetadata(
            invariant_id=self.invariant_id,
            name=self.name,
            severity=self.severity,
            description=self.description,
        )
