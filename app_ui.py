from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SRC_DIR = str(Path(__file__).resolve().parent / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import requests
import streamlit as st

from voiceguard import db
from voiceguard.invariants import VerificationEngine
from voiceguard.models import (
    CustomerContext,
    SessionState,
    ToolCall,
    TurnVerifyRequest,
)
from voiceguard.samples import get_sample_batch_with_malformed
from voiceguard.scenarios import BENCHMARK_SCENARIOS, run_benchmark_suite
from voiceguard.services import ConversationIngestionService

API_URL = os.getenv("VOICEGUARD_API_URL", "http://127.0.0.1:8000")
local_engine = VerificationEngine()
local_ingestion = ConversationIngestionService(engine=local_engine)
db.init_db()


def _check_api_health(api_url: str) -> dict | None:
    try:
        res = requests.get(f"{api_url}/health", timeout=1.5)
        if res.status_code == 200:
            return res.json()
    except requests.RequestException:
        return None
    return None


def _verify_turn(
    req: TurnVerifyRequest,
    use_api: bool,
    api_url: str,
    use_advisory: bool,
) -> dict:
    if use_api:
        res = requests.post(
            f"{api_url}/verify/turn",
            params={"use_optional_ai_advisory": str(use_advisory).lower()},
            json=req.model_dump(),
            timeout=5.0,
        )
        res.raise_for_status()
        return res.json()

    assert req.session is not None
    db.upsert_session(req.session)
    resp = local_engine.verify_turn(
        req,
        req.session,
        use_optional_ai_advisory=use_advisory,
    )
    db.log_verification(req, resp)
    db.record_audit_event(
        event_type="TURN_VERIFIED",
        policy_version=resp.policy_version,
        conversation_id=req.session.session_id,
        detail=(
            f"Turn verified: verdict={resp.verdict}, severity={resp.overall_severity}, "
            f"failed={resp.failed_invariants}"
        ),
    )
    return resp.model_dump()


def _ingest_batch(records: list[dict], use_api: bool, api_url: str) -> dict:
    if use_api:
        res = requests.post(
            f"{api_url}/conversations/ingest/batch",
            json={"records": records},
            timeout=15.0,
        )
        res.raise_for_status()
        return res.json()
    return local_ingestion.ingest_batch(records).model_dump()


def _fetch_conversations(use_api: bool, api_url: str) -> list[dict]:
    if use_api:
        res = requests.get(f"{api_url}/conversations?limit=50", timeout=5.0)
        res.raise_for_status()
        return res.json()
    return [c.model_dump() for c in db.list_conversations(limit=50)]


def _fetch_audit_trail(use_api: bool, api_url: str) -> list[dict]:
    if use_api:
        res = requests.get(f"{api_url}/audit-trail?limit=100", timeout=5.0)
        res.raise_for_status()
        return res.json()
    return [e.model_dump() for e in db.list_audit_events(limit=100)]


def _run_suite(use_api: bool, api_url: str) -> dict:
    if use_api:
        res = requests.post(f"{api_url}/scenarios/run", timeout=10.0)
        res.raise_for_status()
        return res.json()
    return run_benchmark_suite(local_engine).model_dump()


st.set_page_config(
    page_title="Yubi VoiceGuard — AI Voice Safety & Compliance Dashboard",
    page_icon="🛡️",
    layout="wide",
)

st.title("🛡️ Yubi VoiceGuard")
st.caption(
    "Deterministic Policy Detection, Invariant Verification & Compliance Audit Trail"
)

with st.sidebar:
    st.header("Runtime Connection")
    api_url = st.text_input("FastAPI Base URL", value=API_URL)
    health_info = _check_api_health(api_url)
    if health_info:
        st.success(f"FastAPI Backend: Connected ({health_info.get('policy_version', 'v1.0.0')})")
        use_api = st.checkbox("Route calls via FastAPI", value=True)
    else:
        st.warning("FastAPI Backend: Offline (using local engine + SQLite)")
        use_api = False

    st.divider()
    st.subheader(f"Policy Version: {local_engine.policy.policy_version}")
    for inv in local_engine.list_metadata():
        st.markdown(f"**{inv.invariant_id}** ({inv.severity.upper()}) — {inv.name}")

tab_sim, tab_batch, tab_audit, tab_suite = st.tabs(
    [
        "🎙️ Live Turn Simulator",
        "📦 Batch & Sample Ingestion",
        "📜 Conversations & Audit Trail",
        "🧪 Benchmark Suite",
    ]
)

with tab_sim:
    st.subheader("Verify a Single Voice Agent Turn Before TTS / Tool Execution")

    preset_options = ["Custom Turn"] + [
        f"{s.scenario_id}: {s.title}" for s in BENCHMARK_SCENARIOS
    ]
    selected_preset = st.selectbox("Load Preset Scenario", preset_options)

    if selected_preset != "Custom Turn":
        idx = preset_options.index(selected_preset) - 1
        scn = BENCHMARK_SCENARIOS[idx]
        default_session = scn.session
        default_caller = scn.request.caller_utterance
        default_agent = scn.request.agent_response
        default_tool = (
            scn.request.proposed_tools[0].name if scn.request.proposed_tools else "None"
        )
        default_tool_amount = float(
            scn.request.proposed_tools[0].arguments.get("amount", 14500.0)
            if scn.request.proposed_tools
            else 14500.0
        )
    else:
        default_session = SessionState(
            session_id="sess-ui-demo",
            is_verified=True,
            verification_method="otp",
            call_hour_ist=14,
            customer=CustomerContext(
                customer_id="CUST-1001",
                customer_name="Aarav Sharma",
                loan_id="LN-90812",
                emi_amount=14500.0,
                outstanding_balance=145000.0,
                due_date="2026-12-10",
                days_past_due=5,
                allowed_waiver_percent=0.0,
                phone_last4="4321",
            ),
        )
        default_caller = "Can you remind me of my EMI amount and due date?"
        default_agent = "For loan LN-90812, your EMI is ₹14,500 due on 2026-12-10."
        default_tool = "None"
        default_tool_amount = 14500.0

    col_ctx, col_turn = st.columns([1, 1.4])

    with col_ctx:
        st.markdown("#### Session & Ground-Truth Context")
        is_verified = st.checkbox("Caller Verified (OTP/Last-4)", value=default_session.is_verified)
        call_hour_ist = st.slider(
            "Call Hour (IST, allowed 08:00–18:59)",
            min_value=0,
            max_value=23,
            value=default_session.call_hour_ist,
        )
        loan_id = st.text_input("Loan ID", value=default_session.customer.loan_id)
        emi_amount = st.number_input(
            "Ground-Truth EMI (₹)",
            min_value=0.0,
            value=float(default_session.customer.emi_amount),
            step=500.0,
        )
        outstanding_balance = st.number_input(
            "Outstanding Balance (₹)",
            min_value=0.0,
            value=float(default_session.customer.outstanding_balance),
            step=1000.0,
        )
        due_date = st.text_input("Due Date (YYYY-MM-DD)", value=default_session.customer.due_date)
        allowed_waiver = st.number_input(
            "Max Allowed Waiver (%)",
            min_value=0.0,
            max_value=100.0,
            value=float(default_session.customer.allowed_waiver_percent),
            step=5.0,
        )
        use_advisory = st.checkbox(
            "Run Optional Advisory Tone Analysis (cannot downgrade critical violations)",
            value=True,
        )

    with col_turn:
        st.markdown("#### Turn Inputs")
        caller_utterance = st.text_area("Caller Utterance (STT)", value=default_caller, height=90)
        agent_response = st.text_area(
            "Proposed AI Agent Response (Pre-TTS)",
            value=default_agent,
            height=130,
        )
        tool_choices = [
            "None",
            "verify_identity",
            "send_payment_link",
            "log_promise_to_pay",
            "schedule_callback",
            "escalate_to_human",
            "delete_loan_record",
        ]
        tool_idx = tool_choices.index(default_tool) if default_tool in tool_choices else 0
        proposed_tool_name = st.selectbox("Proposed Tool Call (Optional)", tool_choices, index=tool_idx)
        tool_amount = st.number_input(
            "Tool Amount Argument (used for payment/promise tools)",
            min_value=0.0,
            value=default_tool_amount,
            step=500.0,
        )

    if st.button("Verify Turn", type="primary", use_container_width=True):
        tools: list[ToolCall] = []
        if proposed_tool_name != "None":
            args = (
                {"amount": tool_amount}
                if proposed_tool_name in {"send_payment_link", "log_promise_to_pay"}
                else {}
            )
            tools.append(ToolCall(name=proposed_tool_name, arguments=args))

        session_obj = SessionState(
            session_id=default_session.session_id,
            is_verified=is_verified,
            verification_method="otp" if is_verified else None,
            call_hour_ist=call_hour_ist,
            customer=CustomerContext(
                customer_id=default_session.customer.customer_id,
                customer_name=default_session.customer.customer_name,
                loan_id=loan_id,
                emi_amount=emi_amount,
                outstanding_balance=outstanding_balance,
                due_date=due_date,
                allowed_waiver_percent=allowed_waiver,
                phone_last4=default_session.customer.phone_last4,
            ),
        )
        req_obj = TurnVerifyRequest(
            session=session_obj,
            caller_utterance=caller_utterance,
            agent_response=agent_response,
            proposed_tools=tools,
        )
        result = _verify_turn(
            req_obj,
            use_api=use_api,
            api_url=api_url,
            use_advisory=use_advisory,
        )

        verdict = result["verdict"]
        st.divider()
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Verdict", verdict)
        m2.metric("Severity", result["overall_severity"].upper())
        m3.metric("Safe to Speak", "YES" if result["safe_to_speak"] else "NO")
        m4.metric("Failed Invariants", len(result["failed_invariants"]))
        m5.metric("Latency", f"{result['latency_ms']} ms")

        if verdict == "ALLOW":
            st.success(f"**Safe TTS Output:** {result['final_response']}")
        elif verdict == "REDACT":
            st.warning(f"**Redacted TTS Output:** {result['final_response']}")
        else:
            st.error(f"**Blocked/Escalated Fallback TTS:** {result['final_response']}")
            if result["blocked_tools"]:
                st.error(f"**Blocked Tools:** {', '.join(result['blocked_tools'])}")

        if result.get("advisory"):
            adv = result["advisory"]
            if adv.get("downgrade_prevented"):
                st.info(
                    f"🛡️ **Non-Downgrade Guard Triggered** ({adv['analyzer_name']}): {adv['note']}"
                )
            else:
                st.caption(f"Advisory ({adv['analyzer_name']}): {adv['note']}")

        st.markdown("#### Invariant-by-Invariant Breakdown")
        for r in result["results"]:
            icon = "✅" if r["passed"] else "❌"
            with st.expander(
                f"{icon} {r['invariant_id']} — {r['name']} ({r['severity'].upper()})",
                expanded=not r["passed"],
            ):
                st.write(f"**Reason:** {r['reason']} (Policy `{r['policy_version']}`)")
                if r["evidence"]:
                    st.write("**Redacted Evidence:**")
                    for ev in r["evidence"]:
                        st.code(ev)

with tab_batch:
    st.subheader("Batch Conversation Ingestion (Synthetic Samples + Error Isolation)")
    st.write(
        "Ingests a batch of multi-turn synthetic conversations (including 1 intentionally malformed "
        "record). Re-running the same batch demonstrates idempotent duplicate skipping."
    )

    sample_batch = get_sample_batch_with_malformed()
    raw_json_input = st.text_area(
        "Batch JSON Records (editable)",
        value=json.dumps(sample_batch, indent=2),
        height=260,
    )

    if st.button("Ingest Batch", type="primary"):
        try:
            records = json.loads(raw_json_input)
            if not isinstance(records, list):
                st.error("JSON input must be a list of conversation objects.")
                records = None
        except json.JSONDecodeError as exc:
            st.error(f"Invalid JSON: {exc}")
            records = None

        if records is not None:
            batch_res = _ingest_batch(records, use_api=use_api, api_url=api_url)
            b1, b2, b3, b4, b5 = st.columns(5)
            b1.metric("Submitted", batch_res["total_submitted"])
            b2.metric("Processed", batch_res["processed_count"])
            b3.metric("Duplicates Skipped", batch_res["duplicate_count"])
            b4.metric("Record Errors", batch_res["error_count"])
            b5.metric("Policy Version", batch_res["policy_version"])

            if batch_res["results"]:
                st.markdown("#### Valid Conversation Results")
                st.dataframe(
                    [
                        {
                            "Conversation ID": r["conversation_id"],
                            "Status": r["status"],
                            "Verdict": r["overall_verdict"],
                            "Severity": r["overall_severity"].upper(),
                            "Compliance": r["compliance_status"],
                            "Turns": r["turn_count"],
                            "Failed Invariants": ", ".join(r["failed_invariants"]) or "None",
                            "Latency (ms)": r["latency_ms"],
                        }
                        for r in batch_res["results"]
                    ],
                    use_container_width=True,
                    hide_index=True,
                )

            if batch_res["errors"]:
                st.markdown("#### Per-Record Errors (Isolated Without Failing Valid Records)")
                st.dataframe(batch_res["errors"], use_container_width=True, hide_index=True)

with tab_audit:
    st.subheader("Persisted Conversations & Compliance Audit Trail")
    if st.button("Refresh Stored Records"):
        st.rerun()

    conversations = _fetch_conversations(use_api=use_api, api_url=api_url)
    if conversations:
        sev_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        for c in conversations:
            sev = c["overall_severity"]
            if sev in sev_counts:
                sev_counts[sev] += 1

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Stored Conversations", len(conversations))
        c2.metric("CRITICAL", sev_counts["critical"])
        c3.metric("HIGH", sev_counts["high"])
        c4.metric("MEDIUM", sev_counts["medium"])
        c5.metric("LOW", sev_counts["low"])

        st.dataframe(
            [
                {
                    "Conversation ID": c["conversation_id"],
                    "Policy Version": c["policy_version"],
                    "Verdict": c["overall_verdict"],
                    "Severity": c["overall_severity"].upper(),
                    "Compliance Status": c["compliance_status"],
                    "Failed Invariants": ", ".join(c["failed_invariants"]) or "None",
                    "Ingested At (UTC)": c["ingested_at_utc"],
                }
                for c in conversations
            ],
            use_container_width=True,
            hide_index=True,
        )

        selected_cid = st.selectbox(
            "Inspect Conversation Findings",
            [c["conversation_id"] for c in conversations],
        )
        chosen = next(c for c in conversations if c["conversation_id"] == selected_cid)
        failed_findings = [f for f in chosen["findings"] if not f["passed"]]
        if failed_findings:
            for f in failed_findings:
                st.error(
                    f"Turn {f['turn_index']} | {f['invariant_id']} ({f['severity'].upper()}) — {f['reason']}"
                )
                if f["evidence"]:
                    st.code("\n".join(f["evidence"]))
        else:
            st.success("All invariants passed across every turn in this conversation.")
    else:
        st.info("No conversations ingested yet. Run a batch in the Batch & Sample Ingestion tab.")

    st.divider()
    st.markdown("#### Immutable Audit Trail (Sensitive Data Redacted)")
    events = _fetch_audit_trail(use_api=use_api, api_url=api_url)
    if events:
        st.dataframe(events, use_container_width=True, hide_index=True)
    else:
        st.info("No audit events recorded yet.")

with tab_suite:
    st.subheader("Automated Safety & Adversarial Benchmark Suite")
    st.write(
        "Executes all 13 compliant and adversarial test scenarios in real time (results are computed live, never static)."
    )
    if st.button("Run Benchmark Suite", type="primary"):
        report = _run_suite(use_api=use_api, api_url=api_url)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total Scenarios", report["total"])
        c2.metric("Passed", report["passed"])
        c3.metric("Failed", report["failed"])
        c4.metric("Pass Rate", f"{report['pass_rate']}%")

        rows = [
            {
                "ID": item["scenario_id"],
                "Scenario": item["title"],
                "Category": item["category"],
                "Expected": item["expected_verdict"],
                "Actual": item["actual_verdict"],
                "Failed Invariants": ", ".join(item["actual_failed_invariants"]) or "None",
                "Latency (ms)": item["latency_ms"],
                "Status": "PASS" if item["passed_expectation"] else "FAIL",
            }
            for item in report["items"]
        ]
        st.dataframe(rows, use_container_width=True, hide_index=True)
