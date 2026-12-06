from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = str(BASE_DIR / "voiceguard.db")
DEFAULT_POLICY_PATH = str(BASE_DIR / "policies.json")

# Regulatory calling window defaults in IST (RBI Fair Practices Code: 8 AM - 7 PM)
CALLING_HOUR_START_IST = 8
CALLING_HOUR_END_IST = 19


def get_db_path() -> str:
    """Return the configured SQLite database path."""
    return os.getenv("VOICEGUARD_DB_PATH", DEFAULT_DB_PATH)


def get_policy_path() -> str:
    """Return the configured policy JSON path."""
    return os.getenv("VOICEGUARD_POLICY_PATH", DEFAULT_POLICY_PATH)
