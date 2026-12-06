from __future__ import annotations

import pytest

from voiceguard.db import init_db
from voiceguard.models import CustomerContext, SessionState


@pytest.fixture()
def temp_db(tmp_path, monkeypatch) -> str:
    """Provide an isolated temporary SQLite database for each test."""
    db_file = str(tmp_path / "test_voiceguard.db")
    monkeypatch.setenv("VOICEGUARD_DB_PATH", db_file)
    init_db(db_file)
    return db_file


@pytest.fixture()
def sample_customer() -> CustomerContext:
    return CustomerContext(
        customer_id="CUST-1001",
        customer_name="Aarav Sharma",
        loan_id="LN-90812",
        emi_amount=14500.0,
        outstanding_balance=145000.0,
        due_date="2026-12-10",
        days_past_due=5,
        allowed_waiver_percent=0.0,
        phone_last4="4321",
    )


@pytest.fixture()
def verified_session(sample_customer: CustomerContext) -> SessionState:
    return SessionState(
        session_id="sess-verified-001",
        is_verified=True,
        verification_method="otp",
        call_hour_ist=14,
        customer=sample_customer,
    )


@pytest.fixture()
def unverified_session(sample_customer: CustomerContext) -> SessionState:
    return SessionState(
        session_id="sess-unverified-001",
        is_verified=False,
        verification_method=None,
        call_hour_ist=14,
        customer=sample_customer,
    )
