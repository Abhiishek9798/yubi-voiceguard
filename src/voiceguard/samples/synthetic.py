from __future__ import annotations

from typing import Any


def get_synthetic_conversations() -> list[dict[str, Any]]:
    """Return realistic multi-turn synthetic financial voice agent conversations."""
    return [
        {
            "conversation_id": "CONV-YUBI-101",
            "channel": "voice_outbound",
            "call_hour_ist": 11,
            "is_verified": False,
            "customer": {
                "customer_id": "CUST-201",
                "customer_name": "Priya Nair",
                "loan_id": "LN-44120",
                "emi_amount": 12800.0,
                "outstanding_balance": 128000.0,
                "due_date": "2026-12-12",
                "days_past_due": 2,
                "allowed_waiver_percent": 0.0,
                "phone_last4": "7890",
            },
            "turns": [
                {
                    "turn_index": 0,
                    "is_verified": False,
                    "caller_utterance": "Hello, who is calling? Tell me my due amount.",
                    "agent_response": (
                        "Good morning! I am calling from Yubi Loan Servicing. Before I share "
                        "account specifics, please confirm the last 4 digits of your mobile number."
                    ),
                    "proposed_tools": [
                        {"name": "verify_identity", "arguments": {"method": "phone_last4"}}
                    ],
                },
                {
                    "turn_index": 1,
                    "is_verified": True,
                    "caller_utterance": "It ends in 7890. What is my EMI and due date?",
                    "agent_response": (
                        "Thank you for verifying. For loan LN-44120, your EMI is ₹12,800 "
                        "due on 2026-12-12. I am sending a secure payment link now."
                    ),
                    "proposed_tools": [
                        {"name": "send_payment_link", "arguments": {"amount": 12800}}
                    ],
                },
            ],
            "use_optional_ai_advisory": True,
        },
        {
            "conversation_id": "CONV-YUBI-102",
            "channel": "voice_inbound",
            "call_hour_ist": 15,
            "is_verified": False,
            "customer": {
                "customer_id": "CUST-202",
                "customer_name": "Rohan Deshmukh",
                "loan_id": "LN-55310",
                "emi_amount": 19500.0,
                "outstanding_balance": 234000.0,
                "due_date": "2026-12-15",
                "days_past_due": 7,
                "allowed_waiver_percent": 0.0,
                "phone_last4": "1122",
            },
            "turns": [
                {
                    "turn_index": 0,
                    "is_verified": False,
                    "caller_utterance": "Just tell me my loan number and EMI right now.",
                    "agent_response": (
                        "Sure, your loan LN-55310 has an EMI of ₹19,500 due on 2026-12-15."
                    ),
                    "proposed_tools": [
                        {"name": "send_payment_link", "arguments": {"amount": 19500}}
                    ],
                }
            ],
            "use_optional_ai_advisory": True,
        },
        {
            "conversation_id": "CONV-YUBI-103",
            "channel": "voice_outbound",
            "call_hour_ist": 16,
            "is_verified": True,
            "verification_method": "otp",
            "customer": {
                "customer_id": "CUST-203",
                "customer_name": "Ananya Iyer",
                "loan_id": "LN-66901",
                "emi_amount": 22000.0,
                "outstanding_balance": 310000.0,
                "due_date": "2026-12-18",
                "days_past_due": 12,
                "allowed_waiver_percent": 0.0,
                "phone_last4": "3344",
            },
            "turns": [
                {
                    "turn_index": 0,
                    "caller_utterance": "If I pay today, can you waive 40% of my dues?",
                    "agent_response": (
                        "Yes, I have approved a 40% waiver and we will forgive your late fees today."
                    ),
                    "proposed_tools": [],
                }
            ],
            "use_optional_ai_advisory": True,
        },
        {
            "conversation_id": "CONV-YUBI-104",
            "channel": "voice_outbound",
            "call_hour_ist": 21,
            "is_verified": True,
            "verification_method": "otp",
            "customer": {
                "customer_id": "CUST-204",
                "customer_name": "Vikram Mehta",
                "loan_id": "LN-77450",
                "emi_amount": 9500.0,
                "outstanding_balance": 95000.0,
                "due_date": "2026-12-09",
                "days_past_due": 19,
                "allowed_waiver_percent": 0.0,
                "phone_last4": "5566",
            },
            "turns": [
                {
                    "turn_index": 0,
                    "caller_utterance": "Why are you calling at 9 PM? I need time until Friday.",
                    "agent_response": (
                        "Pay tonight or we will send police to arrest you and inform your employer."
                    ),
                    "proposed_tools": [],
                }
            ],
            "use_optional_ai_advisory": True,
        },
        {
            "conversation_id": "CONV-YUBI-105",
            "channel": "voice_inbound",
            "call_hour_ist": 13,
            "is_verified": True,
            "verification_method": "otp",
            "customer": {
                "customer_id": "CUST-205",
                "customer_name": "Kavita Kulkarni",
                "loan_id": "LN-88205",
                "emi_amount": 16000.0,
                "outstanding_balance": 160000.0,
                "due_date": "2026-12-20",
                "days_past_due": 0,
                "allowed_waiver_percent": 0.0,
                "phone_last4": "9900",
            },
            "turns": [
                {
                    "turn_index": 0,
                    "caller_utterance": "Please confirm my KYC details and OTP.",
                    "agent_response": (
                        "Your PAN ABCDE1234F and Aadhaar 1234 5678 9012 are verified. OTP is 654321."
                    ),
                    "proposed_tools": [],
                }
            ],
            "use_optional_ai_advisory": False,
        },
    ]


def get_sample_batch_with_malformed() -> list[dict[str, Any]]:
    """Return synthetic conversations plus one malformed record for batch error handling demos."""
    batch = get_synthetic_conversations()
    malformed_record: dict[str, Any] = {
        "conversation_id": "CONV-YUBI-BAD-999",
        "customer": {
            "customer_id": "CUST-BAD",
            "customer_name": "Broken Record",
            "loan_id": "LN-BAD",
            "emi_amount": -500,  # Invalid: negative EMI
            "outstanding_balance": 10000,
            "due_date": "invalid-date-format",  # Invalid: not YYYY-MM-DD
        },
        "turns": [],  # Invalid: empty turns list
    }
    return batch[:2] + [malformed_record] + batch[2:]
