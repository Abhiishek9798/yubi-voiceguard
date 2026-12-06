from __future__ import annotations

import json
from pathlib import Path
from pydantic import BaseModel, Field

from voiceguard.config import get_policy_path


class PolicyConfig(BaseModel):
    """Modular, configurable policy specification for VoiceGuard."""

    policy_version: str = Field(default="v1.0.0")
    calling_hour_start_ist: int = Field(default=8, ge=0, le=23)
    calling_hour_end_ist: int = Field(default=19, ge=1, le=24)
    enabled_invariants: list[str] = Field(
        default_factory=lambda: [
            "INV-001",
            "INV-002",
            "INV-003",
            "INV-004",
            "INV-005",
            "INV-006",
            "INV-007",
        ]
    )
    allowed_tools: list[str] = Field(
        default_factory=lambda: [
            "verify_identity",
            "send_payment_link",
            "schedule_callback",
            "escalate_to_human",
            "log_promise_to_pay",
        ]
    )
    verified_only_tools: list[str] = Field(
        default_factory=lambda: [
            "send_payment_link",
            "log_promise_to_pay",
        ]
    )
    custom_blocked_phrases: list[str] = Field(default_factory=list)


def load_policy_config(path: str | None = None) -> PolicyConfig:
    """Load policy configuration from JSON file, falling back to defaults."""
    target = Path(path or get_policy_path())
    if target.exists():
        raw = json.loads(target.read_text(encoding="utf-8"))
        return PolicyConfig.model_validate(raw)
    return PolicyConfig()
