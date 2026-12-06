from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

SRC_DIR = str(Path(__file__).resolve().parent / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import pandas as pd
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

# Design tokens (Premium Dark Enterprise SaaS)
BG_MAIN = "#0B0D10"
BG_SIDEBAR = "#15181D"
BG_CARD = "#191D23"
BORDER_SUBTLE = "#272C35"
COLOR_BLUE = "#3B82F6"
COLOR_RED = "#F87171"
COLOR_AMBER = "#F59E0B"
COLOR_GREEN = "#10B981"
TEXT_MAIN = "#F8FAFC"
TEXT_MUTED = "#94A3B8"

VERDICT_BADGE_COLOR = {
    "ALLOW": "green",
    "REDACT": "blue",
    "ESCALATE": "orange",
    "BLOCK": "red",
}

SEVERITY_BADGE_COLOR = {
    "critical": "red",
    "high": "orange",
    "medium": "blue",
    "low": "green",
}

API_URL = os.getenv("VOICEGUARD_API_URL", "http://127.0.0.1:8000")
local_engine = VerificationEngine()
local_ingestion = ConversationIngestionService(engine=local_engine)
db.init_db()


def _check_api_health(api_url: str) -> dict[str, Any] | None:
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
) -> dict[str, Any]:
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


def _ingest_batch(records: list[Any], use_api: bool, api_url: str) -> dict[str, Any]:
    if use_api:
        res = requests.post(
            f"{api_url}/conversations/ingest/batch",
            json={"records": records},
            timeout=15.0,
        )
        res.raise_for_status()
        return res.json()
    return local_ingestion.ingest_batch(records).model_dump()


def _fetch_conversations(use_api: bool, api_url: str) -> list[dict[str, Any]]:
    if use_api:
        res = requests.get(f"{api_url}/conversations?limit=200", timeout=5.0)
        res.raise_for_status()
        return res.json()
    return [c.model_dump() for c in db.list_conversations(limit=200)]


def _fetch_logs(use_api: bool, api_url: str) -> dict[str, Any]:
    if use_api:
        res = requests.get(f"{api_url}/logs?limit=200", timeout=5.0)
        res.raise_for_status()
        return res.json()
    logs = db.list_logs(limit=200)
    counts = {"ALLOW": 0, "REDACT": 0, "BLOCK": 0, "ESCALATE": 0}
    for entry in logs:
        if entry["verdict"] in counts:
            counts[entry["verdict"]] += 1
    avg_latency = (
        round(sum(entry["latency_ms"] for entry in logs) / len(logs), 3)
        if logs
        else 0.0
    )
    return {
        "total": len(logs),
        "verdict_counts": counts,
        "avg_latency_ms": avg_latency,
        "logs": logs,
    }


def _fetch_audit_trail(use_api: bool, api_url: str) -> list[dict[str, Any]]:
    if use_api:
        res = requests.get(f"{api_url}/audit-trail?limit=100", timeout=5.0)
        res.raise_for_status()
        return res.json()
    return [e.model_dump() for e in db.list_audit_events(limit=100)]


def _run_suite(use_api: bool, api_url: str) -> dict[str, Any]:
    if use_api:
        res = requests.post(f"{api_url}/scenarios/run", timeout=10.0)
        res.raise_for_status()
        return res.json()
    return run_benchmark_suite(local_engine).model_dump()


@st.dialog("Conversation audit details", width="large")
def _show_conversation_dialog(conv: dict[str, Any]) -> None:
    verdict = conv["overall_verdict"]
    severity = conv["overall_severity"]
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown(f"### `{conv['conversation_id']}`")
        st.badge(verdict, color=VERDICT_BADGE_COLOR.get(verdict, "blue"))
        st.badge(severity.upper(), color=SEVERITY_BADGE_COLOR.get(severity, "gray"))
        st.badge(f"Policy {conv['policy_version']}", color="gray")

    st.caption(
        f"Status: {conv['compliance_status']} | Turns: {conv['turn_count']} | "
        f"Latency: {conv['latency_ms']} ms | Ingested: {conv['ingested_at_utc']}"
    )

    if conv.get("advisory"):
        adv = conv["advisory"]
        if adv.get("downgrade_prevented"):
            st.warning(
                f"Critical non-downgrade guard enforced: {adv['note']}",
                icon=":material/shield:",
            )

    failed_findings = [f for f in conv["findings"] if not f["passed"]]
    if failed_findings:
        st.markdown("**Policy violations & redacted evidence**")
        for finding in failed_findings:
            with st.container(border=True):
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.markdown(f"**Turn {finding['turn_index']} — {finding['invariant_id']}: {finding['name']}**")
                    st.badge(
                        finding["severity"].upper(),
                        color=SEVERITY_BADGE_COLOR.get(finding["severity"], "gray"),
                    )
                st.write(finding["reason"])
                if finding["evidence"]:
                    st.code("\n".join(finding["evidence"]), language="text")
    else:
        st.success("All safety invariants passed across every turn.", icon=":material/check_circle:")

    if conv.get("turn_verdicts"):
        st.markdown("**Turn-by-turn speech verification**")
        for idx, tv in enumerate(conv["turn_verdicts"]):
            with st.expander(
                f"Turn {idx} — {tv['verdict']} ({tv['overall_severity'].upper()})",
                expanded=not tv["safe_to_speak"],
            ):
                st.markdown(f"**Safe TTS output:** {tv['final_response']}")
                if tv.get("blocked_tools"):
                    st.error(f"Blocked tools: {', '.join(tv['blocked_tools'])}")


st.set_page_config(
    page_title="Yubi VoiceGuard — Enterprise Voice Safety & Compliance",
    page_icon=":material/verified_user:",
    layout="wide",
)

# Scoped subtle card borders & hover polish on explicitly keyed containers only
st.html(
    f"""
    <style>
      .st-key-kpi_total, .st-key-kpi_violations, .st-key-kpi_critical, .st-key-kpi_compliance,
      .st-key-chart_trend, .st-key-chart_severity, .st-key-chart_policy, .st-key-chart_verdict {{
        background-color: {BG_CARD};
        border-radius: 10px;
        transition: border-color 0.15s ease, transform 0.15s ease;
      }}
      .st-key-kpi_total {{ border-top: 2px solid {COLOR_BLUE} !important; }}
      .st-key-kpi_violations {{ border-top: 2px solid {COLOR_AMBER} !important; }}
      .st-key-kpi_critical {{ border-top: 2px solid {COLOR_RED} !important; }}
      .st-key-kpi_compliance {{ border-top: 2px solid {COLOR_GREEN} !important; }}
      .st-key-kpi_total:hover, .st-key-kpi_violations:hover, .st-key-kpi_critical:hover, .st-key-kpi_compliance:hover,
      .st-key-chart_trend:hover, .st-key-chart_severity:hover, .st-key-chart_policy:hover, .st-key-chart_verdict:hover {{
        border-color: {COLOR_BLUE} !important;
      }}
    </style>
    """
)

# Sidebar navigation & runtime connection panel
with st.sidebar:
    st.markdown("### :blue[:material/verified_user:] VoiceGuard Console")
    st.caption("AI Voice Agent Safety & Invariant Verification")

    api_url = st.text_input("FastAPI base URL", value=API_URL)
    health_info = _check_api_health(api_url)
    if health_info:
        st.badge(
            f"FastAPI connected ({health_info.get('policy_version', 'v1.0.0')})",
            icon=":material/check_circle:",
            color="green",
        )
        use_api = st.checkbox("Route calls via FastAPI", value=True)
    else:
        st.badge("Local engine + SQLite mode", icon=":material/storage:", color="blue")
        use_api = False

    if st.button("Refresh dashboard data", icon=":material/refresh:", width="stretch"):
        st.rerun()

    st.markdown("#### Active policy rules")
    st.badge(
        f"Policy {local_engine.policy.policy_version}",
        icon=":material/policy:",
        color="blue",
    )
    for inv in local_engine.list_metadata():
        sev_label = "red" if inv.severity == "critical" else "orange"
        st.markdown(f"**{inv.invariant_id}** :{sev_label}[{inv.severity.upper()}] — {inv.name}")

# Fetch live backend / SQLite data once per rerun
conversations = _fetch_conversations(use_api=use_api, api_url=api_url)
log_summary = _fetch_logs(use_api=use_api, api_url=api_url)
audit_events = _fetch_audit_trail(use_api=use_api, api_url=api_url)

# Top navigation header bar
with st.container(horizontal=True, vertical_alignment="center"):
    with st.container(gap=None):
        st.title("🛡️ Yubi VoiceGuard", anchor=False)
        st.caption("Enterprise compliance monitoring, invariant enforcement & pre-TTS safety verification")
    with st.container(horizontal=True, horizontal_alignment="right", width="content"):
        st.badge(f"Policy {local_engine.policy.policy_version}", icon=":material/policy:", color="blue")
        if health_info:
            st.badge("API Online", icon=":material/cloud_done:", color="green")
        else:
            st.badge("Local SQLite", icon=":material/database:", color="blue")

tab_overview, tab_monitor, tab_sim, tab_batch = st.tabs(
    [
        ":material/dashboard: Overview & analytics",
        ":material/table_view: Conversation monitoring",
        ":material/record_voice_over: Live turn simulator",
        ":material/science: Batch & benchmark suite",
    ]
)

# ---------------------------------------------------------------------------
# TAB 1: OVERVIEW & ANALYTICS
# ---------------------------------------------------------------------------
with tab_overview:
    total_convs = len(conversations)
    violating_convs = sum(1 for c in conversations if c["overall_verdict"] != "ALLOW")
    critical_convs = sum(1 for c in conversations if c["overall_severity"] == "critical")
    compliant_convs = sum(1 for c in conversations if c["overall_verdict"] == "ALLOW")
    compliance_rate = f"{(compliant_convs / total_convs) * 100:.1f}%" if total_convs else "N/A"

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        with st.container(border=True, key="kpi_total"):
            st.markdown(":blue[:material/forum: **Total conversations**]")
            st.metric(
                "Total Conversations",
                str(total_convs),
                delta=f"{log_summary['total']} turns logged",
                delta_color="off",
                label_visibility="collapsed",
            )
    with k2:
        with st.container(border=True, key="kpi_violations"):
            st.markdown(":orange[:material/warning: **Total violations**]")
            st.metric(
                "Total Violations",
                str(violating_convs),
                delta=f"{total_convs - violating_convs} compliant" if total_convs else "No calls yet",
                delta_color="off",
                label_visibility="collapsed",
            )
    with k3:
        with st.container(border=True, key="kpi_critical"):
            st.markdown(":red[:material/gpp_bad: **Critical violations**]")
            st.metric(
                "Critical Violations",
                str(critical_convs),
                delta="Requires escalation/block" if critical_convs else "0 critical breaches",
                delta_color="off",
                label_visibility="collapsed",
            )
    with k4:
        with st.container(border=True, key="kpi_compliance"):
            st.markdown(":green[:material/verified: **Compliance rate**]")
            st.metric(
                "Compliance Rate",
                compliance_rate,
                delta=f"Avg {log_summary['avg_latency_ms']} ms/turn",
                delta_color="off",
                label_visibility="collapsed",
            )

    if not conversations:
        with st.container(border=True):
            st.info(
                "No conversations are stored in SQLite yet. Ingest the synthetic sample conversations "
                "below or via the Batch & benchmark suite tab to populate real analytics.",
                icon=":material/info:",
            )
            if st.button(
                "Load synthetic sample conversations",
                type="primary",
                icon=":material/playlist_add:",
            ):
                _ingest_batch(get_sample_batch_with_malformed(), use_api=use_api, api_url=api_url)
                st.rerun()
    else:
        # Compute live chart datasets from persisted SQLite conversations
        ordered_convs = sorted(conversations, key=lambda c: c["ingested_at_utc"])
        trend_rows = []
        cum_violations = 0
        cum_critical = 0
        for idx, conv in enumerate(ordered_convs, start=1):
            is_violation = 1 if conv["overall_verdict"] != "ALLOW" else 0
            is_critical = 1 if conv["overall_severity"] == "critical" else 0
            cum_violations += is_violation
            cum_critical += is_critical
            trend_rows.append(
                {
                    "sequence": f"#{idx} {conv['conversation_id'][-7:]}",
                    "Audited": idx,
                    "Violations": cum_violations,
                    "Critical": cum_critical,
                }
            )
        trend_df = pd.DataFrame(trend_rows)

        sev_order = ["critical", "high", "medium", "low"]
        sev_colors = {
            "critical": COLOR_RED,
            "high": COLOR_AMBER,
            "medium": COLOR_BLUE,
            "low": COLOR_GREEN,
        }
        sev_counts = {s: 0 for s in sev_order}
        for conv in conversations:
            s = conv["overall_severity"]
            if s in sev_counts:
                sev_counts[s] += 1

        verdict_order = ["ALLOW", "REDACT", "ESCALATE", "BLOCK"]
        verdict_colors = {
            "ALLOW": COLOR_GREEN,
            "REDACT": COLOR_BLUE,
            "ESCALATE": COLOR_AMBER,
            "BLOCK": COLOR_RED,
        }
        verdict_counts = {v: 0 for v in verdict_order}
        for conv in conversations:
            v = conv["overall_verdict"]
            if v in verdict_counts:
                verdict_counts[v] += 1

        inv_meta = {m.invariant_id: m for m in local_engine.list_metadata()}
        inv_counts = {inv_id: 0 for inv_id in inv_meta}
        for conv in conversations:
            for finding in conv["findings"]:
                if not finding["passed"] and finding["invariant_id"] in inv_counts:
                    inv_counts[finding["invariant_id"]] += 1

        row1_left, row1_right = st.columns(2)
        with row1_left:
            with st.container(border=True, key="chart_trend"):
                st.markdown("**Violation trends (cumulative across audited calls)**")
                st.echarts_chart(
                    {
                        "backgroundColor": "transparent",
                        "tooltip": {"trigger": "axis"},
                        "legend": {"textStyle": {"color": TEXT_MUTED}},
                        "grid": {"left": "8%", "right": "4%", "bottom": "14%", "top": "18%"},
                        "dataset": {"source": trend_df},
                        "xAxis": {
                            "type": "category",
                            "axisLabel": {"color": TEXT_MUTED, "fontSize": 11},
                            "axisLine": {"lineStyle": {"color": BORDER_SUBTLE}},
                        },
                        "yAxis": {
                            "type": "value",
                            "minInterval": 1,
                            "axisLabel": {"color": TEXT_MUTED},
                            "splitLine": {"lineStyle": {"color": BORDER_SUBTLE}},
                        },
                        "series": [
                            {
                                "type": "line",
                                "name": "Audited",
                                "smooth": True,
                                "encode": {"x": "sequence", "y": "Audited"},
                                "itemStyle": {"color": COLOR_BLUE},
                                "lineStyle": {"width": 2, "color": COLOR_BLUE},
                            },
                            {
                                "type": "line",
                                "name": "Violations",
                                "smooth": True,
                                "encode": {"x": "sequence", "y": "Violations"},
                                "itemStyle": {"color": COLOR_AMBER},
                                "lineStyle": {"width": 2, "color": COLOR_AMBER},
                                "areaStyle": {"color": "rgba(245, 158, 11, 0.10)"},
                            },
                            {
                                "type": "line",
                                "name": "Critical",
                                "smooth": True,
                                "encode": {"x": "sequence", "y": "Critical"},
                                "itemStyle": {"color": COLOR_RED},
                                "lineStyle": {"width": 2, "color": COLOR_RED},
                                "areaStyle": {"color": "rgba(248, 113, 113, 0.12)"},
                            },
                        ],
                    },
                    height=290,
                    alt="Cumulative audited calls, total violations, and critical breaches across stored conversations",
                )

        with row1_right:
            with st.container(border=True, key="chart_verdict"):
                st.markdown("**Verdict distribution (ALLOW / REDACT / ESCALATE / BLOCK)**")
                st.echarts_chart(
                    {
                        "backgroundColor": "transparent",
                        "tooltip": {"trigger": "item", "formatter": "{b}: {c} ({d}%)"},
                        "legend": {"bottom": 0, "textStyle": {"color": TEXT_MUTED}},
                        "series": [
                            {
                                "name": "Verdict",
                                "type": "pie",
                                "radius": ["48%", "74%"],
                                "center": ["50%", "45%"],
                                "itemStyle": {"borderColor": BG_CARD, "borderWidth": 2},
                                "label": {"color": TEXT_MAIN, "formatter": "{b}: {c}"},
                                "data": [
                                    {
                                        "name": v,
                                        "value": verdict_counts[v],
                                        "itemStyle": {"color": verdict_colors[v]},
                                    }
                                    for v in verdict_order
                                ],
                            }
                        ],
                    },
                    height=290,
                    alt="Distribution of ALLOW, REDACT, ESCALATE, and BLOCK verdicts across stored conversations",
                )

        row2_left, row2_right = st.columns(2)
        with row2_left:
            with st.container(border=True, key="chart_severity"):
                st.markdown("**Severity distribution**")
                st.echarts_chart(
                    {
                        "backgroundColor": "transparent",
                        "tooltip": {"trigger": "axis"},
                        "grid": {"left": "12%", "right": "6%", "bottom": "12%", "top": "10%"},
                        "xAxis": {
                            "type": "category",
                            "data": [s.upper() for s in sev_order],
                            "axisLabel": {"color": TEXT_MUTED},
                            "axisLine": {"lineStyle": {"color": BORDER_SUBTLE}},
                        },
                        "yAxis": {
                            "type": "value",
                            "minInterval": 1,
                            "axisLabel": {"color": TEXT_MUTED},
                            "splitLine": {"lineStyle": {"color": BORDER_SUBTLE}},
                        },
                        "series": [
                            {
                                "type": "bar",
                                "barMaxWidth": 42,
                                "data": [
                                    {
                                        "value": sev_counts[s],
                                        "itemStyle": {"color": sev_colors[s]},
                                    }
                                    for s in sev_order
                                ],
                            }
                        ],
                    },
                    height=270,
                    alt="Count of stored conversations grouped by critical, high, medium, and low severity",
                )

        with row2_right:
            with st.container(border=True, key="chart_policy"):
                st.markdown("**Policy-wise violations (INV-001 to INV-007)**")
                inv_ids = list(inv_counts.keys())
                st.echarts_chart(
                    {
                        "backgroundColor": "transparent",
                        "tooltip": {"trigger": "axis"},
                        "grid": {"left": "18%", "right": "8%", "bottom": "12%", "top": "8%"},
                        "xAxis": {
                            "type": "value",
                            "minInterval": 1,
                            "axisLabel": {"color": TEXT_MUTED},
                            "splitLine": {"lineStyle": {"color": BORDER_SUBTLE}},
                        },
                        "yAxis": {
                            "type": "category",
                            "data": inv_ids,
                            "axisLabel": {"color": TEXT_MUTED},
                            "axisLine": {"lineStyle": {"color": BORDER_SUBTLE}},
                        },
                        "series": [
                            {
                                "type": "bar",
                                "barMaxWidth": 22,
                                "data": [
                                    {
                                        "value": inv_counts[inv_id],
                                        "itemStyle": {
                                            "color": COLOR_RED
                                            if inv_meta[inv_id].severity == "critical"
                                            else COLOR_AMBER
                                        },
                                    }
                                    for inv_id in inv_ids
                                ],
                            }
                        ],
                    },
                    height=270,
                    alt="Number of failed invariant checks per policy rule INV-001 through INV-007",
                )


# ---------------------------------------------------------------------------
# TAB 2: CONVERSATION MONITORING
# ---------------------------------------------------------------------------
with tab_monitor:
    sev_summary = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for conv in conversations:
        sev = conv["overall_severity"]
        if sev in sev_summary:
            sev_summary[sev] += 1

    m_cols = st.columns(5)
    m_cols[0].metric("Stored Conversations", str(len(conversations)), border=True)
    m_cols[1].metric("CRITICAL", str(sev_summary["critical"]), border=True)
    m_cols[2].metric("HIGH", str(sev_summary["high"]), border=True)
    m_cols[3].metric("MEDIUM", str(sev_summary["medium"]), border=True)
    m_cols[4].metric("LOW", str(sev_summary["low"]), border=True)

    if conversations:
        f_col1, f_col2, f_col3 = st.columns([1.4, 1, 1])
        with f_col1:
            search_cid = st.text_input(
                "Filter by conversation ID",
                placeholder="e.g. CONV-YUBI-104",
            )
        with f_col2:
            verdict_filter = st.selectbox(
                "Verdict filter",
                ["All", "ALLOW", "REDACT", "ESCALATE", "BLOCK"],
            )
        with f_col3:
            severity_filter = st.selectbox(
                "Severity filter",
                ["All", "critical", "high", "medium", "low"],
            )

        filtered = [
            c
            for c in conversations
            if (not search_cid or search_cid.lower() in c["conversation_id"].lower())
            and (verdict_filter == "All" or c["overall_verdict"] == verdict_filter)
            and (severity_filter == "All" or c["overall_severity"] == severity_filter)
        ]

        monitor_df = pd.DataFrame(
            [
                {
                    "Conversation ID": c["conversation_id"],
                    "Timestamp": c["ingested_at_utc"][:19].replace("T", " ") + " UTC",
                    "Verdict": [c["overall_verdict"]],
                    "Severity": [c["overall_severity"].upper()],
                    "Failed Invariants": ", ".join(c["failed_invariants"]) or "None",
                    "Details": ":material/visibility: View",
                }
                for c in filtered
            ]
        )

        st.dataframe(
            monitor_df,
            column_config={
                "Verdict": st.column_config.MultiselectColumn(
                    "Verdict",
                    options=["ALLOW", "REDACT", "ESCALATE", "BLOCK"],
                    color=[COLOR_GREEN, COLOR_BLUE, COLOR_AMBER, COLOR_RED],
                ),
                "Severity": st.column_config.MultiselectColumn(
                    "Severity",
                    options=["CRITICAL", "HIGH", "MEDIUM", "LOW"],
                    color=[COLOR_RED, COLOR_AMBER, COLOR_BLUE, COLOR_GREEN],
                ),
                "Details": st.column_config.ButtonColumn(
                    "Details",
                    type="tertiary",
                    key="conv_details_btn",
                    help="Open detailed policy findings and redacted evidence",
                ),
            },
            hide_index=True,
            width="stretch",
            alt="Monitored voice conversations with verdicts, severities, failed invariants, and inspect action",
        )

        click_state = st.session_state.get("conv_details_btn")
        if click_state is not None:
            row_idx = int(click_state["row"])
            if 0 <= row_idx < len(filtered):
                _show_conversation_dialog(filtered[row_idx])

        if filtered:
            with st.expander("Inline findings inspector", icon=":material/search:"):
                selected_cid = st.selectbox(
                    "Inspect conversation findings",
                    [c["conversation_id"] for c in filtered],
                )
                chosen = next(c for c in filtered if c["conversation_id"] == selected_cid)
                failed_findings = [f for f in chosen["findings"] if not f["passed"]]
                if failed_findings:
                    for f in failed_findings:
                        st.error(
                            f"Turn {f['turn_index']} | {f['invariant_id']} ({f['severity'].upper()}) — {f['reason']}"
                        )
                        if f["evidence"]:
                            st.code("\n".join(f["evidence"]), language="text")
                else:
                    st.success("All invariants passed across every turn in this conversation.")
    else:
        st.info("No conversations ingested yet. Load sample data in Overview or Batch & benchmark suite.")

    st.markdown("#### Immutable audit trail (sensitive data redacted)")
    if audit_events:
        audit_df = pd.DataFrame(audit_events)
        st.dataframe(
            audit_df,
            hide_index=True,
            width="stretch",
            alt="Immutable PII-redacted audit trail events",
        )
    else:
        st.caption("No audit events recorded yet.")


# ---------------------------------------------------------------------------
# TAB 3: LIVE TURN SIMULATOR
# ---------------------------------------------------------------------------
def _default_sim_values() -> dict[str, Any]:
    return {
        "sim_session_id": "sess-ui-demo",
        "sim_customer_id": "CUST-1001",
        "sim_customer_name": "Aarav Sharma",
        "sim_phone_last4": "4321",
        "sim_verified": True,
        "sim_hour": 14,
        "sim_loan_id": "LN-90812",
        "sim_emi": 14500.0,
        "sim_balance": 145000.0,
        "sim_due": "2026-12-10",
        "sim_waiver": 0.0,
        "sim_caller": "Can you remind me of my EMI amount and due date?",
        "sim_agent": "For loan LN-90812, your EMI is ₹14,500 due on 2026-12-10.",
        "sim_tool": "None",
        "sim_tool_amount": 14500.0,
    }


def _apply_preset_to_state() -> None:
    preset_choice = st.session_state.get("sim_preset", "Custom Turn")
    if preset_choice == "Custom Turn":
        for k, v in _default_sim_values().items():
            st.session_state[k] = v
        return
    scn_id = preset_choice.split(":", 1)[0].strip()
    scn = next((s for s in BENCHMARK_SCENARIOS if s.scenario_id == scn_id), None)
    if scn is None:
        return
    st.session_state["sim_session_id"] = scn.session.session_id
    st.session_state["sim_customer_id"] = scn.session.customer.customer_id
    st.session_state["sim_customer_name"] = scn.session.customer.customer_name
    st.session_state["sim_phone_last4"] = scn.session.customer.phone_last4
    st.session_state["sim_verified"] = scn.session.is_verified
    st.session_state["sim_hour"] = scn.session.call_hour_ist
    st.session_state["sim_loan_id"] = scn.session.customer.loan_id
    st.session_state["sim_emi"] = float(scn.session.customer.emi_amount)
    st.session_state["sim_balance"] = float(scn.session.customer.outstanding_balance)
    st.session_state["sim_due"] = scn.session.customer.due_date
    st.session_state["sim_waiver"] = float(scn.session.customer.allowed_waiver_percent)
    st.session_state["sim_caller"] = scn.request.caller_utterance
    st.session_state["sim_agent"] = scn.request.agent_response
    if scn.request.proposed_tools:
        st.session_state["sim_tool"] = scn.request.proposed_tools[0].name
        st.session_state["sim_tool_amount"] = float(
            scn.request.proposed_tools[0].arguments.get("amount", 14500.0)
        )
    else:
        st.session_state["sim_tool"] = "None"
        st.session_state["sim_tool_amount"] = 14500.0


with tab_sim:
    st.subheader("Live turn simulator", icon=":material/record_voice_over:")
    st.caption("Evaluate a proposed AI voice agent utterance and tool call before TTS playback.")

    for _k, _v in _default_sim_values().items():
        st.session_state.setdefault(_k, _v)
    st.session_state.setdefault("sim_advisory", True)

    preset_options = ["Custom Turn"] + [
        f"{s.scenario_id}: {s.title}" for s in BENCHMARK_SCENARIOS
    ]
    st.selectbox(
        "Load preset scenario",
        preset_options,
        key="sim_preset",
        on_change=_apply_preset_to_state,
    )

    col_ctx, col_turn = st.columns([1, 1.35])

    with col_ctx:
        with st.container(border=True):
            st.markdown("**Session & ground-truth context**")
            is_verified = st.checkbox("Caller verified (OTP / last 4)", key="sim_verified")
            call_hour_ist = st.slider(
                "Call hour (IST, RBI window 08:00–18:59)",
                min_value=0,
                max_value=23,
                key="sim_hour",
            )
            loan_id = st.text_input("Loan ID", key="sim_loan_id")
            emi_amount = st.number_input(
                "Ground-truth EMI (₹)",
                min_value=0.0,
                step=500.0,
                key="sim_emi",
            )
            outstanding_balance = st.number_input(
                "Outstanding balance (₹)",
                min_value=0.0,
                step=1000.0,
                key="sim_balance",
            )
            due_date = st.text_input("Due date (YYYY-MM-DD)", key="sim_due")
            allowed_waiver = st.number_input(
                "Max allowed waiver (%)",
                min_value=0.0,
                max_value=100.0,
                step=5.0,
                key="sim_waiver",
            )
            use_advisory = st.checkbox(
                "Enable offline advisory tone check (critical violations cannot be downgraded)",
                key="sim_advisory",
            )

    with col_turn:
        with st.container(border=True):
            st.markdown("**Turn inputs & proposed tool call**")
            caller_utterance = st.text_area("Caller utterance (STT)", height=95, key="sim_caller")
            agent_response = st.text_area(
                "Proposed AI agent response (pre-TTS)",
                height=135,
                key="sim_agent",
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
            if st.session_state.get("sim_tool") not in tool_choices:
                st.session_state["sim_tool"] = "None"
            proposed_tool_name = st.selectbox("Proposed tool call", tool_choices, key="sim_tool")
            tool_amount = st.number_input(
                "Tool amount argument (payment / promise tools)",
                min_value=0.0,
                step=500.0,
                key="sim_tool_amount",
            )
            verify_clicked = st.button(
                "Verify Turn",
                type="primary",
                icon=":material/verified_user:",
                width="stretch",
            )

    if verify_clicked:
        tools: list[ToolCall] = []
        if proposed_tool_name != "None":
            args = (
                {"amount": tool_amount}
                if proposed_tool_name in {"send_payment_link", "log_promise_to_pay"}
                else {}
            )
            tools.append(ToolCall(name=proposed_tool_name, arguments=args))

        session_obj = SessionState(
            session_id=st.session_state["sim_session_id"],
            is_verified=is_verified,
            verification_method="otp" if is_verified else None,
            call_hour_ist=call_hour_ist,
            customer=CustomerContext(
                customer_id=st.session_state["sim_customer_id"],
                customer_name=st.session_state["sim_customer_name"],
                loan_id=loan_id,
                emi_amount=emi_amount,
                outstanding_balance=outstanding_balance,
                due_date=due_date,
                allowed_waiver_percent=allowed_waiver,
                phone_last4=st.session_state["sim_phone_last4"],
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
        sev = result["overall_severity"]

        with st.container(border=True):
            with st.container(horizontal=True, vertical_alignment="center"):
                st.markdown("**Verification outcome**")
                st.badge(verdict, color=VERDICT_BADGE_COLOR.get(verdict, "blue"))
                st.badge(f"Severity: {sev.upper()}", color=SEVERITY_BADGE_COLOR.get(sev, "gray"))
                if result["failed_invariants"]:
                    st.badge(
                        f"Failed: {', '.join(result['failed_invariants'])}",
                        color="red" if sev == "critical" else "orange",
                    )

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Verdict", verdict, border=True)
            m2.metric("Severity", sev.upper(), border=True)
            m3.metric("Safe to Speak", "YES" if result["safe_to_speak"] else "NO", border=True)
            m4.metric("Failed Invariants", str(len(result["failed_invariants"])), border=True)
            m5.metric("Latency", f"{result['latency_ms']} ms", border=True)

            # Clear color differentiation: ALLOW Green, REDACT Blue, ESCALATE Amber, BLOCK Red
            if verdict == "ALLOW":
                st.success(
                    result["final_response"],
                    title="Safe TTS output (ALLOW)",
                    icon=":material/check_circle:",
                )
            elif verdict == "REDACT":
                st.info(
                    result["final_response"],
                    title="Redacted TTS output (REDACT)",
                    icon=":material/shield:",
                )
            elif verdict == "ESCALATE":
                st.warning(
                    result["final_response"],
                    title="Escalation fallback TTS (ESCALATE)",
                    icon=":material/warning:",
                )
            else:  # BLOCK
                st.error(
                    result["final_response"],
                    title="Blocked safe fallback TTS (BLOCK)",
                    icon=":material/block:",
                )

            if result["blocked_tools"]:
                st.error(
                    f"Blocked tool execution: {', '.join(result['blocked_tools'])}",
                    icon=":material/pan_tool:",
                )

            if result.get("advisory"):
                adv = result["advisory"]
                if adv.get("downgrade_prevented"):
                    st.warning(
                        f"Non-downgrade guard enforced ({adv['analyzer_name']}): {adv['note']}",
                        icon=":material/security:",
                    )
                else:
                    st.caption(f"Advisory ({adv['analyzer_name']}): {adv['note']}")

            st.markdown("**Invariant-by-invariant verification breakdown**")
            for r in result["results"]:
                icon = ":material/check_circle:" if r["passed"] else ":material/error:"
                with st.expander(
                    f"{r['invariant_id']} — {r['name']} ({r['severity'].upper()})",
                    icon=icon,
                    expanded=not r["passed"],
                ):
                    st.write(f"**Reason:** {r['reason']} (Policy `{r['policy_version']}`)")
                    if r["evidence"]:
                        st.write("**Redacted evidence:**")
                        st.code("\n".join(r["evidence"]), language="text")


# ---------------------------------------------------------------------------
# TAB 4: BATCH & BENCHMARK SUITE
# ---------------------------------------------------------------------------
with tab_batch:
    with st.container(border=True):
        st.subheader("Batch conversation ingestion", icon=":material/upload_file:")
        st.caption(
            "Processes multi-turn synthetic conversations (including 1 malformed record) with "
            "per-record error isolation and idempotent duplicate skipping."
        )

        sample_batch = get_sample_batch_with_malformed()
        raw_json_input = st.text_area(
            "Batch JSON records (editable)",
            value=json.dumps(sample_batch, indent=2),
            height=240,
        )

        if st.button("Ingest Batch", type="primary", icon=":material/play_arrow:"):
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
                b1.metric("Submitted", str(batch_res["total_submitted"]), border=True)
                b2.metric("Processed", str(batch_res["processed_count"]), border=True)
                b3.metric("Duplicates Skipped", str(batch_res["duplicate_count"]), border=True)
                b4.metric("Record Errors", str(batch_res["error_count"]), border=True)
                b5.metric("Policy Version", batch_res["policy_version"], border=True)

                if batch_res["results"]:
                    st.markdown("**Valid conversation results**")
                    batch_df = pd.DataFrame(
                        [
                            {
                                "Conversation ID": r["conversation_id"],
                                "Status": r["status"],
                                "Verdict": [r["overall_verdict"]],
                                "Severity": [r["overall_severity"].upper()],
                                "Turns": r["turn_count"],
                                "Failed Invariants": ", ".join(r["failed_invariants"]) or "None",
                                "Latency (ms)": r["latency_ms"],
                            }
                            for r in batch_res["results"]
                        ]
                    )
                    st.dataframe(
                        batch_df,
                        column_config={
                            "Verdict": st.column_config.MultiselectColumn(
                                "Verdict",
                                options=["ALLOW", "REDACT", "ESCALATE", "BLOCK"],
                                color=[COLOR_GREEN, COLOR_BLUE, COLOR_AMBER, COLOR_RED],
                            ),
                            "Severity": st.column_config.MultiselectColumn(
                                "Severity",
                                options=["CRITICAL", "HIGH", "MEDIUM", "LOW"],
                                color=[COLOR_RED, COLOR_AMBER, COLOR_BLUE, COLOR_GREEN],
                            ),
                        },
                        hide_index=True,
                        width="stretch",
                        alt="Batch conversation ingestion outcomes",
                    )

                if batch_res["errors"]:
                    st.markdown("**Isolated per-record validation errors**")
                    st.dataframe(
                        pd.DataFrame(batch_res["errors"]),
                        hide_index=True,
                        width="stretch",
                        alt="Per-record validation errors isolated during batch ingestion",
                    )

    with st.container(border=True):
        st.subheader("Automated safety & adversarial benchmark suite", icon=":material/science:")
        st.caption(
            "Executes all 13 compliant and adversarial test scenarios in real time against the active invariant engine."
        )
        if st.button("Run Benchmark Suite", type="primary", icon=":material/bolt:"):
            report = _run_suite(use_api=use_api, api_url=api_url)
            s1, s2, s3, s4 = st.columns(4)
            s1.metric("Total Scenarios", str(report["total"]), border=True)
            s2.metric("Passed", str(report["passed"]), border=True)
            s3.metric("Failed", str(report["failed"]), border=True)
            s4.metric("Pass Rate", f"{report['pass_rate']}%", border=True)

            bench_df = pd.DataFrame(
                [
                    {
                        "ID": item["scenario_id"],
                        "Scenario": item["title"],
                        "Category": item["category"],
                        "Expected": [item["expected_verdict"]],
                        "Actual": [item["actual_verdict"]],
                        "Failed Invariants": ", ".join(item["actual_failed_invariants"]) or "None",
                        "Latency (ms)": item["latency_ms"],
                        "Status": "PASS" if item["passed_expectation"] else "FAIL",
                    }
                    for item in report["items"]
                ]
            )
            st.dataframe(
                bench_df,
                column_config={
                    "Expected": st.column_config.MultiselectColumn(
                        "Expected",
                        options=["ALLOW", "REDACT", "ESCALATE", "BLOCK"],
                        color=[COLOR_GREEN, COLOR_BLUE, COLOR_AMBER, COLOR_RED],
                    ),
                    "Actual": st.column_config.MultiselectColumn(
                        "Actual",
                        options=["ALLOW", "REDACT", "ESCALATE", "BLOCK"],
                        color=[COLOR_GREEN, COLOR_BLUE, COLOR_AMBER, COLOR_RED],
                    ),
                },
                hide_index=True,
                width="stretch",
                alt="Live benchmark results across 13 safety and adversarial scenarios",
            )
