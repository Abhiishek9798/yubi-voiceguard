from __future__ import annotations

import logging
import re

# Patterns for sensitive PII/credentials that must never appear unmasked in logs or stored evidence.
LOG_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[A-Za-z]{5}[\s-]?\d{4}[\s-]?[A-Za-z]\b"), "[REDACTED-PAN]"),
    (
        re.compile(r"(account\s*(?:no\.?|number|#|:)?\s*)\d{9,18}\b", re.IGNORECASE),
        r"\1[REDACTED-ACCOUNT]",
    ),
    (re.compile(r"\b\d{4}[\s.-]?\d{4}[\s.-]?\d{4}[\s.-]?\d{4}\b"), "[REDACTED-CARD]"),
    (re.compile(r"\b\d{4}[\s.-]?\d{4}[\s.-]?\d{4}\b"), "[REDACTED-AADHAAR]"),
    (
        re.compile(
            r"(\b(?:otp|one[-\s]?time\s+password|verification\s+code|security\s+pin)\s*(?:is|:|=)?\s*)\d{4,6}\b",
            re.IGNORECASE,
        ),
        r"\1[REDACTED-OTP]",
    ),
    (
        re.compile(
            r"(\b(?:phone|mobile|contact|cell)\s*(?:no\.?|number|#|:)?\s*(?:\+91[-\s]?)?)\d{5}[-\s]?\d{5}\b",
            re.IGNORECASE,
        ),
        r"\1[REDACTED-PHONE]",
    ),
    (
        re.compile(r"\+91[-\s]?\d{5}[-\s]?\d{5}\b"),
        "[REDACTED-PHONE]",
    ),
]


def redact_sensitive_text(text: str) -> str:
    """Mask PAN, Aadhaar, card, bank account, phone, and OTP values from text."""
    sanitized = text
    for pattern, replacement in LOG_REDACTION_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


class SensitiveDataRedactionFilter(logging.Filter):
    """Logging filter that scrubs sensitive PII from the formatted log message."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = redact_sensitive_text(rendered)
        record.args = None
        return True


def get_logger(name: str = "voiceguard") -> logging.Logger:
    """Return a logger configured with sensitive-data redaction."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
        )
        handler.setFormatter(formatter)
        handler.addFilter(SensitiveDataRedactionFilter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger
