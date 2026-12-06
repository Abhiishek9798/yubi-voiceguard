from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query

from voiceguard import db
from voiceguard.invariants import VerificationEngine
from voiceguard.models import (
    AuditEvent,
    BatchIngestRequest,
    BatchIngestResponse,
    ConversationEvaluationResult,
    ConversationIngestRequest,
    InvariantMetadata,
    ScenarioSuiteResponse,
    SessionState,
    TurnVerifyRequest,
    TurnVerifyResponse,
)
from voiceguard.policy_config import PolicyConfig
from voiceguard.samples import (
    get_sample_batch_with_malformed,
    get_synthetic_conversations,
)
from voiceguard.scenarios import BENCHMARK_SCENARIOS, run_benchmark_suite
from voiceguard.services import ConversationIngestionService

engine = VerificationEngine()
ingestion_service = ConversationIngestionService(engine=engine)


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="Yubi VoiceGuard API",
    description="Runtime Safety, Policy Detection & Invariant Verification Layer for AI Voice Agents",
    version="0.2.0",
    lifespan=lifespan,
)


@app.get("/health")
def health_check() -> dict[str, object]:
    """Return service health, active policy version, and invariant count."""
    db.ensure_db_initialized()
    return {
        "status": "ok",
        "service": "yubi-voiceguard",
        "policy_version": engine.policy.policy_version,
        "invariants_loaded": len(engine.invariants),
    }


@app.get("/policy", response_model=PolicyConfig)
def get_active_policy() -> PolicyConfig:
    """Return the active modular policy configuration."""
    return engine.policy


@app.get("/invariants", response_model=list[InvariantMetadata])
def list_invariants() -> list[InvariantMetadata]:
    """List all registered safety invariants."""
    return engine.list_metadata()


@app.post("/sessions", response_model=SessionState)
def create_or_update_session(session: SessionState) -> SessionState:
    """Create or update a voice call session state in SQLite."""
    db.ensure_db_initialized()
    db.upsert_session(session)
    return session


@app.get("/sessions/{session_id}", response_model=SessionState)
def fetch_session(session_id: str) -> SessionState:
    """Retrieve a persisted voice call session by ID."""
    db.ensure_db_initialized()
    session = db.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    return session


@app.post("/verify/turn", response_model=TurnVerifyResponse)
def verify_turn(
    request: TurnVerifyRequest,
    use_optional_ai_advisory: bool = Query(default=False),
) -> TurnVerifyResponse:
    """Verify a single proposed AI voice agent turn against all safety invariants."""
    db.ensure_db_initialized()

    session_to_persist: SessionState | None = request.session
    if session_to_persist is not None:
        session = session_to_persist
    elif request.session_id:
        session = db.get_session(request.session_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail=f"Session '{request.session_id}' not found.",
            )
    else:
        raise HTTPException(
            status_code=422,
            detail="Provide either 'session' inline or a valid 'session_id'.",
        )

    response = engine.verify_turn(
        request,
        session,
        use_optional_ai_advisory=use_optional_ai_advisory,
    )
    db.persist_turn_verification(
        req=request,
        resp=response,
        session=session_to_persist,
        audit_detail=(
            f"Turn verified: verdict={response.verdict}, severity={response.overall_severity}, "
            f"failed={response.failed_invariants}"
        ),
    )
    return response


@app.post("/conversations/ingest", response_model=ConversationEvaluationResult)
def ingest_conversation(payload: ConversationIngestRequest) -> ConversationEvaluationResult:
    """Ingest and evaluate a full voice conversation idempotently."""
    return ingestion_service.ingest_conversation(payload)


@app.post("/conversations/ingest/batch", response_model=BatchIngestResponse)
def ingest_conversation_batch(payload: BatchIngestRequest) -> BatchIngestResponse:
    """Ingest a batch of conversations with isolated per-record error handling."""
    return ingestion_service.ingest_batch(payload.records)


@app.get("/conversations", response_model=list[ConversationEvaluationResult])
def list_conversations(limit: int = Query(default=50, ge=1, le=500)) -> list[ConversationEvaluationResult]:
    """List ingested conversations and their policy verdicts."""
    db.ensure_db_initialized()
    return db.list_conversations(limit=limit)


@app.get("/conversations/{conversation_id}", response_model=ConversationEvaluationResult)
def get_conversation(conversation_id: str) -> ConversationEvaluationResult:
    """Fetch a stored conversation evaluation by ID."""
    db.ensure_db_initialized()
    item = db.get_conversation_evaluation(conversation_id)
    if item is None:
        raise HTTPException(
            status_code=404,
            detail=f"Conversation '{conversation_id}' not found.",
        )
    return item


@app.get("/audit-trail", response_model=list[AuditEvent])
def get_audit_trail(limit: int = Query(default=100, ge=1, le=500)) -> list[AuditEvent]:
    """Return recent PII-redacted audit trail events."""
    db.ensure_db_initialized()
    return db.list_audit_events(limit=limit)


@app.get("/logs")
def get_verification_logs(limit: int = Query(default=50, ge=1, le=500)) -> dict[str, object]:
    """Return recent turn verification logs and verdict counts."""
    db.ensure_db_initialized()
    logs = db.list_logs(limit=limit)
    counts = {"ALLOW": 0, "REDACT": 0, "BLOCK": 0, "ESCALATE": 0}
    for entry in logs:
        verdict = entry["verdict"]
        if verdict in counts:
            counts[verdict] += 1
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


@app.get("/samples")
def list_synthetic_samples() -> dict[str, object]:
    """Return realistic synthetic conversations and a mixed-validity batch sample."""
    return {
        "conversations": get_synthetic_conversations(),
        "sample_batch_with_malformed": get_sample_batch_with_malformed(),
    }


@app.get("/scenarios")
def list_scenarios() -> list[dict[str, object]]:
    """List built-in compliant and adversarial benchmark scenarios."""
    return [
        {
            "scenario_id": scn.scenario_id,
            "title": scn.title,
            "category": scn.category,
            "description": scn.description,
            "expected_verdict": scn.expected_verdict,
            "expected_failed_invariants": scn.expected_failed_invariants,
            "session": scn.session.model_dump(),
            "request": scn.request.model_dump(),
        }
        for scn in BENCHMARK_SCENARIOS
    ]


@app.post("/scenarios/run", response_model=ScenarioSuiteResponse)
def run_scenarios() -> ScenarioSuiteResponse:
    """Execute the full built-in benchmark suite and return computed pass/fail metrics."""
    return run_benchmark_suite(engine)
