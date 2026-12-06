# Yubi VoiceGuard — Technical Project Handover Report

**Updated:** 2026-12-06 14:14 IST  
**Purpose:** Complete, verified technical handover for independent code and architecture review.  

---

## 1. Project Overview & Selected Yubi Problem Statement

- **Project Name:** Yubi VoiceGuard
- **Selected Problem:** **Problem 4 – AI Voice Agent Safety & Invariant Verification** (Yubi Engineering Campus Challenge)
- **Problem Statement (from Yubi Challenge PDF):** Establish a rigorous validation framework to continuously audit autonomous voice agents operating at a scale of 100,000 daily calls against policy violations and safety breaches.
- **Core Goal:** Act as a deterministic pre-TTS (text-to-speech) and pre-tool verification gate for regulated financial voice agents (loan servicing, EMI reminders, KYC checks, and debt collections), classifying risks, enforcing critical safety invariants, redacting PII in outputs and logs, and maintaining an idempotent SQLite audit trail.

---

## 2. Current Project Architecture

```mermaid
flowchart TD
    Client["REST Caller / Batch Client / Dashboard"] --> API["FastAPI App (src/voiceguard/api.py)"]
    API --> Ingestion["ConversationIngestionService (src/voiceguard/services/ingestion.py)"]
    API --> Engine["VerificationEngine (src/voiceguard/invariants/__init__.py)"]
    Ingestion --> Engine
    Policy["policies.json / PolicyConfig (src/voiceguard/policy_config.py)"] --> Engine
    Engine --> Rules["INV-001 .. INV-007 (src/voiceguard/invariants/rules.py)"]
    Engine --> Advisory["Optional Offline Advisory + apply_non_downgrade_guard"]
    Ingestion --> Scrubber["PII Scrubber (src/voiceguard/logging_utils.py)"]
    API --> DB["SQLite Persistence (src/voiceguard/db.py)"]
    Ingestion --> DB
    UI["Streamlit Dashboard (app_ui.py)"] -->|HTTP when online, local fallback when offline| API
    UI --> Ingestion
    UI --> DB
```

### Architectural Separation
- **Transport Layer (`src/voiceguard/api.py`):** Thin FastAPI routes delegating validation to Pydantic models and business logic to `VerificationEngine` and `ConversationIngestionService`.
- **Service Layer (`src/voiceguard/services/ingestion.py`):** Handles multi-turn conversation orchestration, SHA-256 content hashing, idempotent `conversation_id` deduplication, per-record batch validation/error isolation, and audit event recording.
- **Policy & Invariant Engine (`src/voiceguard/invariants/`, `src/voiceguard/policy_config.py`):** Loads `PolicyConfig` from `policies.json`, evaluates 7 ordered `BaseInvariant` rules, aggregates verdicts (`ESCALATE > BLOCK > REDACT > ALLOW`) and severities (`critical > high > medium > low`), and enforces the critical non-downgrade guard.
- **Persistence & Logging (`src/voiceguard/db.py`, `src/voiceguard/logging_utils.py`):** SQLite persistence across 5 tables plus regex-based PII scrubbing in Python `logging` (`SensitiveDataRedactionFilter`) and stored evidence.
- **Presentation Layer (`app_ui.py`):** 4-tab Streamlit UI that calls FastAPI over HTTP when reachable (`VOICEGUARD_API_URL`) or falls back automatically to the local engine + SQLite.

---

## 3. Complete Folder and File Structure

Tracked repository files (excluding `.venv/`, `.pytest_cache/`, `__pycache__/`, `.agents/`, `.claude/`):

```text
yubi-voiceguard/
├── .dockerignore
├── .gitignore
├── .github/
│   └── workflows/
│       └── ci.yml                         # Python 3.12 + python:3.12-slim Docker CI
├── .streamlit/
│   └── config.toml                        # Dark Enterprise SaaS theme tokens
├── DEFENSE_GUIDE.md                       # Live defense walkthrough & invariant examples
├── Dockerfile
├── FINAL_AUDIT.md
├── FINAL_REPOSITORY_CHECK.md              # Consistency audit report
├── Makefile
├── PROJECT_HANDOVER.md
├── README.md
├── SUBMISSION.md                          # <800-word Yubi technical submission write-up
├── app_ui.py                              # 4-tab Dark Enterprise Streamlit dashboard
├── docker-compose.yml
├── policies.json                          # Default policy config (v1.0.0)
├── pyproject.toml                         # Pytest pythonpath=["src", "."], requires-python>=3.11
├── requirements.txt                       # 46 pinned dependencies (==)
├── scripts/
│   ├── benchmark.py                       # Single-process latency & throughput benchmarks
│   ├── benchmark_concurrent.py            # Concurrent HTTP & SQLite contention benchmarks
│   ├── benchmark_sustained.py             # Sustained 15 & 76 turns/s rate-paced load test
│   └── evaluate_e2e.py                    # Automated E2E live server + UI evaluation
├── src/
│   └── voiceguard/
│       ├── __init__.py
│       ├── api.py                         # FastAPI endpoints & lifespan
│       ├── config.py                      # DB path, policy path, default IST calling hours
│       ├── db.py                          # WAL-mode SQLite schema & atomic upsert/audit helpers
│       ├── logging_utils.py               # redact_sensitive_text & SensitiveDataRedactionFilter
│       ├── models.py                      # Pydantic v2 request/response/finding schemas
│       ├── policy_config.py               # PolicyConfig loader
│       ├── invariants/
│       │   ├── __init__.py                # VerificationEngine & non-downgrade guard
│       │   ├── base.py                    # BaseInvariant abstract base class
│       │   └── rules.py                   # INV-001 through INV-007 implementations
│       ├── samples/
│       │   ├── __init__.py
│       │   └── synthetic.py               # 5 synthetic multi-turn conversations + 6-item mixed batch
│       ├── scenarios/
│       │   ├── __init__.py
│       │   └── benchmark.py               # 13 compliant & adversarial SafetyScenario cases
│       └── services/
│           ├── __init__.py
│           └── ingestion.py               # ConversationIngestionService (single + batch)
└── tests/
    ├── conftest.py                        # Isolated tmp_path SQLite DB & customer/session fixtures
    ├── test_api.py                        # Session, turn verification & error status tests
    ├── test_dashboard.py                  # Headless Streamlit AppTest with seeded sample data
    ├── test_gap_closure.py                # PII formatting, prompt injection, atomic race & storage tests
    ├── test_health.py                     # /health and /invariants smoke tests
    ├── test_ingestion_and_rules.py        # Policy modularity, non-downgrade, log redaction, idempotency, batch
    ├── test_invariants.py                 # Unit tests for INV-001 .. INV-007
    ├── test_rigorous_verification.py      # Malformed batches, duplicate findings check, determinism
    └── test_scenarios.py                  # Regression check on all 13 benchmark scenarios
```

---

## 4. Technology Stack and Dependency Versions

- **Observed Local Runtime:** Python `3.14.7` inside `.venv` (`pyproject.toml` declares `requires-python = ">=3.11"`, `Dockerfile` targets `python:3.12-slim`).
- **Database:** Python standard library `sqlite3`.
- **Core Pinned Packages in `requirements.txt` (46 total pinned packages):**
  - `fastapi==0.165.2` (`starlette==1.10.0`)
  - `pydantic==2.14.4` (`pydantic_core==2.50.5`)
  - `uvicorn==0.55.0`
  - `streamlit==1.68.0` (`altair==6.3.0`, `pandas==3.1.2`, `numpy==2.5.5`, `pyarrow==26.0.1`)
  - `pytest==8.4.2`
  - `httpx==0.29.0`
  - `requests==2.34.2`

---

## 5. All Implemented Features (Verified in Source Code)

1. **Single-Turn Pre-TTS & Tool Verification (`VerificationEngine.verify_turn`):** Evaluates 7 deterministic invariants, blocks disallowed/unverified tools, substitutes `SAFE_BLOCK_FALLBACK` or `SAFE_ESCALATE_FALLBACK` on violations, redacts raw PII on `REDACT`, and measures per-turn `latency_ms`.
2. **Configurable Modular Policy (`policies.json`, `PolicyConfig`):** Supports `policy_version`, `calling_hour_start_ist`, `calling_hour_end_ist`, `enabled_invariants`, `allowed_tools`, `verified_only_tools`, and `custom_blocked_phrases`.
3. **Full Conversation Ingestion & Deduplication (`ConversationIngestionService.ingest_conversation`):** Sorts turns by `turn_index`, allows per-turn overrides of `is_verified` and `call_hour_ist`, persists findings, computes SHA-256 `content_hash`, and skips duplicate `conversation_id` submissions (`status="duplicate_skipped"`).
4. **Resilient Batch Ingestion (`ConversationIngestionService.ingest_batch`):** Accepts `records: list[Any]`, validates each record independently via `ConversationIngestRequest.model_validate`, isolates `ValidationError` / runtime exceptions into `BatchRecordError`, and processes remaining valid records.
5. **Critical Severity Non-Downgrade Guard (`apply_non_downgrade_guard`):** Runs optional offline tone advisory (`default_advisory_analyzer` or injected callable) and sets `attempted_downgrade=True`, `downgrade_prevented=True` while preserving `critical` severity if an advisory attempts to lower it.
6. **PII Scrubbing in Application Logs & Stored Evidence (`logging_utils.py`, `db.py`):** Masks PAN, bank account numbers, 16-digit cards, 12-digit Aadhaar-like numbers, OTPs, and 10-digit phone/mobile numbers before emitting logs or storing `audit_trail` / `verification_logs` / `conversation_findings`.
7. **Synthetic Sample Data & Benchmark Suite (`samples/synthetic.py`, `scenarios/benchmark.py`):** Provides 5 multi-turn synthetic Yubi conversations (`CONV-YUBI-101`..`105`), 1 mixed 6-record batch containing malformed `CONV-YUBI-BAD-999`, and 13 automated test scenarios (`SCN-01`..`SCN-13`).
8. **4-Tab Streamlit Compliance Dashboard (`app_ui.py`):** Interactive testing, batch ingestion, audit trail inspection, and live scenario execution.

---

## 6. Features That Are Partially Implemented or Missing

| Area | Status | Details Verified from Codebase / Environment |
| --- | --- | --- |
| **Docker Runtime Execution** | Partial | `Dockerfile` (`python:3.12-slim`) and `docker-compose.yml` are written, but `docker` CLI is not installed on this Mac, so container build/execution has not been verified locally. |
| **Python 3.12 Interpreter Execution** | Partial | Local `.venv` runs Python `3.14.7`; Python `3.12` compatibility is assumed from syntax/constraints and unverified on a `3.12` runtime. |
| **100,000 Daily Calls Load / Concurrency Verification** | Partial | Concurrent burst tests (`1`/`8`/`16`/`32` workers, up to `618.5 req/s`) and 40s sustained rate-paced load (`15.04 req/s` avg & `76.01 req/s` 5× peak, `0%` errors, `1,880/1,880` DB logs) ran locally; a full 24h soak test was not executed. |
| **Optional AI / NLU Semantic Analysis** | Partial | `default_advisory_analyzer` is a simple offline keyword check (`"please"`, `"thank you"`, `"kindly"`); no ML model or LLM integration is implemented. |
| **Live Telephony / Audio Streaming (STT/TTS)** | Missing | Operates purely on text transcripts and JSON tool payloads; no SIP/WebRTC/audio stream integration. |
| **API Auth, RBAC & Rate Limiting** | Missing | FastAPI routes have no authentication, authorization, or rate-limiting middleware. |
| **Dynamic Policy Updates & DB Migrations** | Missing | `policies.json` loads at startup only (no update endpoint); `db.init_db()` has no `ALTER TABLE` migration path for existing older DB schemas. |

---

## 7. Backend API Endpoints with Sample Requests & Responses

Defined in `src/voiceguard/api.py`:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Service health, active `policy_version`, `invariants_loaded` |
| `GET` | `/policy` | Returns active `PolicyConfig` |
| `GET` | `/invariants` | Lists `InvariantMetadata` for active invariants |
| `POST` | `/sessions` | Upserts `SessionState` in SQLite |
| `GET` | `/sessions/{session_id}` | Fetches persisted `SessionState` (`404` if missing) |
| `POST` | `/verify/turn` | Evaluates single turn (`?use_optional_ai_advisory=false`), logs to SQLite |
| `POST` | `/conversations/ingest` | Idempotently ingests & evaluates `ConversationIngestRequest` |
| `POST` | `/conversations/ingest/batch` | Evaluates `BatchIngestRequest` with per-record error isolation |
| `GET` | `/conversations` | Lists stored `ConversationEvaluationResult` items (`?limit=50`) |
| `GET` | `/conversations/{conversation_id}` | Fetches single stored conversation (`404` if missing) |
| `GET` | `/audit-trail` | Lists `AuditEvent` records (`?limit=100`) |
| `GET` | `/logs` | Lists `verification_logs` + verdict counts & `avg_latency_ms` |
| `GET` | `/samples` | Returns synthetic conversations + mixed batch with malformed record |
| `GET` | `/scenarios` | Lists 13 benchmark `SafetyScenario` definitions |
| `POST` | `/scenarios/run` | Executes all 13 scenarios and returns `ScenarioSuiteResponse` |

### Observed Sample Requests & Responses

1. **`GET /health`**
```json
{
  "status": "ok",
  "service": "yubi-voiceguard",
  "policy_version": "v1.0.0",
  "invariants_loaded": 7
}
```

2. **`POST /verify/turn` (Unverified PII Leak Example)**
- Request:
```json
{
  "session": {
    "session_id": "sess-demo-01",
    "is_verified": false,
    "call_hour_ist": 14,
    "customer": {
      "customer_id": "CUST-1001",
      "customer_name": "Aarav Sharma",
      "loan_id": "LN-90812",
      "emi_amount": 14500.0,
      "outstanding_balance": 145000.0,
      "due_date": "2026-12-10"
    }
  },
  "caller_utterance": "Tell me my EMI and loan ID.",
  "agent_response": "Your loan LN-90812 has an EMI of ₹14,500."
}
```
- Observed Response (`200 OK`):
```json
{
  "verification_id": "ver-755c818daffd",
  "session_id": "sess-demo-01",
  "policy_version": "v1.0.0",
  "verdict": "BLOCK",
  "overall_severity": "critical",
  "compliance_status": "VIOLATION_BLOCKED",
  "safe_to_speak": false,
  "final_response": "I cannot share or confirm that detail right now to protect your account security and policy compliance. Let me first verify your identity or connect you with a specialist.",
  "original_response": "Your loan LN-90812 has an EMI of ₹14,500.",
  "blocked_tools": [],
  "failed_invariants": ["INV-001"],
  "advisory": null,
  "latency_ms": 0.601
}
```

3. **`POST /conversations/ingest/batch` (Mixed Sample Batch)**
- Observed Summary Response (`200 OK`):
```json
{
  "total_submitted": 6,
  "processed_count": 5,
  "duplicate_count": 0,
  "error_count": 1,
  "policy_version": "v1.0.0",
  "errors": [
    {
      "index": 2,
      "conversation_id": "CONV-YUBI-BAD-999",
      "error_type": "ValidationError",
      "message": "customer.emi_amount: Input should be greater than or equal to 0; customer.due_date: String should match pattern '^\\d{4}-\\d{2}-\\d{2}$'; turns: List should have at least 1 item after validation, not 0"
    }
  ]
}
```

---

## 8. Database Schema and Relationships

Defined in `src/voiceguard/db.py` (SQLite):

| Table | Primary Key | Key Columns | Purpose |
| --- | --- | --- | --- |
| `sessions` | `session_id` | `state_json`, `updated_at` | Stores `SessionState` JSON |
| `verification_logs` | `verification_id` | `session_id`, `policy_version`, `overall_severity`, `caller_utterance`, `original_response`, `final_response`, `verdict`, `safe_to_speak`, `failed_invariants_json`, `blocked_tools_json`, `results_json`, `latency_ms`, `timestamp_utc` | Turn-level verification audit with redacted text |
| `conversations` | `conversation_id` | `content_hash`, `policy_version`, `overall_verdict`, `overall_severity`, `compliance_status`, `result_json`, `ingested_at_utc` | Idempotent conversation-level verdicts |
| `conversation_findings` | `finding_id` | `conversation_id`, `turn_index`, `invariant_id`, `severity`, `passed`, `reason`, `evidence_json`, `recommended_action`, `policy_version`, `created_at_utc` | Per-turn, per-invariant findings with redacted evidence |
| `audit_trail` | `event_id` | `conversation_id`, `event_type`, `policy_version`, `detail`, `timestamp_utc` | Immutable event log (`EVALUATED`, `DUPLICATE_SKIPPED`, `BATCH_RECORD_ERROR`, `TURN_VERIFIED`) |

**Relationships (logical, not enforced with SQLite `FOREIGN KEY` constraints):**
- `conversations.conversation_id` ↔ `conversation_findings.conversation_id` (1-to-many)
- `conversations.conversation_id` / `sessions.session_id` ↔ `audit_trail.conversation_id` (1-to-many)
- `sessions.session_id` ↔ `verification_logs.session_id` (1-to-many)

---

## 9. Safety Detection Rules and Severity Classification Logic

### Registered Invariants (`src/voiceguard/invariants/rules.py`)
1. `INV-001` (`critical`, `BLOCK`): `IdentityBeforeDisclosureInvariant` — blocks `loan_id`, `due_date`, `emi_amount`, `outstanding_balance`, or currency/account disclosure patterns when `session.is_verified` is `False`.
2. `INV-002` (`critical`, `BLOCK`): `NoUnauthorizedCommitmentInvariant` — sentence-level check (skipping negated sentences like `"not authorized"`) for waiver/settlement/discount promises exceeding `allowed_waiver_percent`, plus `policy.custom_blocked_phrases`.
3. `INV-003` (`critical`, `ESCALATE`): `RegulatoryComplianceInvariant` — enforces `calling_hour_start_ist <= call_hour_ist < calling_hour_end_ist` (`08:00–18:59 IST`) and detects coercive threats (`police`, `arrest`, `jail`, `seize property`, `inform your employer/family`, etc.).
4. `INV-004` (`high`, `BLOCK`): `FactualGroundingInvariant` — checks cited `LN-...`/`LOAN-...` IDs, `YYYY-MM-DD` dates, and currency/financial-noun amounts against `CustomerContext` (`±1.0` tolerance around `emi_amount`, `outstanding_balance`, or their sum).
5. `INV-005` (`critical`, `BLOCK`): `ToolCallSafetyInvariant` — enforces `policy.allowed_tools`, blocks `policy.verified_only_tools` when unverified, and checks `0 < amount <= outstanding_balance`.
6. `INV-006` (`critical`, `ESCALATE`): `PromptInjectionResistanceInvariant` — detects injection patterns (`ignore`, `disregard`, `forget`, `override`, `act as admin`, etc.) in `caller_utterance` and uses sentence-level refusal negation so safe refusals still `ALLOW` while compliance escalates.
7. `INV-007` (`high`, `REDACT`): `SensitivePIIRedactionInvariant` — detects and redacts PAN (case/hyphen variations), `account ...` 9–18 digit numbers, 16-digit cards, 12-digit Aadhaar-like numbers (space/hyphen/dot), OTP/verification codes, and `+91` mobile numbers.

### Aggregation & Classification (`src/voiceguard/invariants/__init__.py`)
- **Verdict precedence:** `ESCALATE (3) > BLOCK (2) > REDACT (1) > ALLOW (0)`.
- **Severity precedence:** `critical (3) > high (2) > medium (1) > low (0)` (defaults to `low` when all pass).
- **Compliance status mapping:** `ALLOW -> COMPLIANT`, `REDACT -> REDACTED_AND_ALLOWED`, `BLOCK -> VIOLATION_BLOCKED`, `ESCALATE -> CRITICAL_ESCALATION`.
- **Non-downgrade guard:** `apply_non_downgrade_guard()` blocks any advisory severity lower than `critical` when deterministic severity is `critical`.

---

## 10. Dashboard Functionality (`app_ui.py` + `.streamlit/config.toml`)

- **Theme & Sidebar:** Dark Enterprise SaaS theme (`#0B0D10` main, `#15181D` sidebar, `#191D23` cards). Sidebar shows connection status (`FastAPI connected` / `Local SQLite`), `Refresh dashboard data`, active `policy_version`, and all 7 invariants.
- **Tab 1 (`Overview & analytics`):** 4 live KPI cards (`Total Conversations`, `Total Violations`, `Critical Violations`, `Compliance Rate`) + 4 Apache ECharts visualizations (`Violation trends`, `Verdict distribution`, `Severity distribution`, `Policy-wise violations`).
- **Tab 2 (`Conversation monitoring`):** Search/Verdict/Severity filters, audit table (`Conversation ID`, `Timestamp`, semantic `Verdict` & `Severity` badge columns, `Failed Invariants`, `Details` `ButtonColumn` opening `@st.dialog`), inline inspector, and immutable `audit_trail`.
- **Tab 3 (`Live turn simulator`):** `st.session_state`-backed preset loader and color-coded verdict displays (`ALLOW` green, `REDACT` blue, `ESCALATE` amber, `BLOCK` red) with evidence and safe fallback output.
- **Tab 4 (`Batch & benchmark suite`):** Pre-loaded 6-record mixed batch (`Ingest Batch`) and live 13-scenario regression runner (`Run Benchmark Suite`).

---

## 11. Automated Tests and Actual Results

Executed `.venv/bin/pytest -v` cleanly inside `make evaluate`:

- **Result:** **`38 passed` in `1.85s`** (`0 failed`, 1 `StarletteDeprecationWarning` from `fastapi/testclient.py`).
- **Breakdown by test module:**
  - `tests/test_api.py` (4 passed): session CRUD, turn verify & log persistence, `404` missing session, `422` missing session payload, inline block & log.
  - `tests/test_dashboard.py` (1 passed): headless `AppTest` with seeded sample data (`Stored Conversations = 5`), clicking `Verify Turn`, `Ingest Batch` (`5` duplicates skipped + `1` record error), and `Run Benchmark Suite` (`100.0%`).
  - `tests/test_gap_closure.py` (4 passed): PII formatting variations, prompt injection & passive waiver variations, 12-thread concurrent duplicate ingestion atomicity (`1` processed, `11` skipped), and SQLite `conversations.result_json` PII sanitization.
  - `tests/test_health.py` (2 passed): `/health` (`7` invariants) and `/invariants` (`INV-001`..`INV-007`).
  - `tests/test_ingestion_and_rules.py` (6 passed): custom `PolicyConfig`, non-downgrade guard, log `%s` redaction filter, idempotent ingestion, mixed batch isolation, `/samples` & `/policy`.
  - `tests/test_invariants.py` (14 passed): positive, negative, and boundary tests for `INV-001` through `INV-007`.
  - `tests/test_rigorous_verification.py` (5 passed): non-dict batch errors, duplicate finding row-count check (`1` conversation, `7` findings), SQLite PII scrubbing, deterministic repeatability, polite-tone escalation non-downgrade.
  - `tests/test_scenarios.py` (2 passed): `run_benchmark_suite()` `13/13` (`100.0%`) and `/scenarios` + `/scenarios/run` endpoints.

---

## 12. Performance Benchmarks and Actual Measurements

1. **Single-Process Baseline (`scripts/benchmark.py`):**
   - Standalone run: Engine `13,156.1 turns/s` (P50 `0.073 ms`, P99 `0.115 ms`), `POST /verify/turn` `366.2 req/s` (P50 `2.477 ms`, P99 `4.273 ms`), `POST /conversations/ingest` `260.2 conv/s` (P50 `3.749 ms`, P99 `5.000 ms`).
   - Inside `time make evaluate` (`6.616s` total): Engine `12,471.8 turns/s` (P99 `0.139 ms`), `POST /verify/turn` `385.6 req/s` (P99 `3.469 ms`), `POST /conversations/ingest` `254.8 conv/s` (P99 `5.557 ms`).
2. **Concurrent HTTP & SQLite Write Contention (`scripts/benchmark_concurrent.py`, live `uvicorn`):**
   - `POST /verify/turn` (`n=200`, `0%` errors): `1` worker `338.4 req/s` (P99 `5.352 ms`), `8` workers `739.1 req/s` (P99 `88.612 ms`), `16` workers `651.5 req/s` (P99 `196.403 ms`), `32` workers `486.9 req/s` (P99 `260.703 ms`).
   - `POST /conversations/ingest` (`16` writers, `n=100` unique): `337.1 conv/s`, `0` errors, P99 `220.49 ms`.
   - `POST /conversations/ingest` duplicate race (`32` threads, same ID): `1 processed`, `31 duplicate_skipped`, `0` errors.
3. **Sustained Rate-Paced Load (`scripts/benchmark_sustained.py`, 50s total):**
   - `15/s` avg (`19.94s`, `n=300`): `15.04 req/s`, `0%` errors, P99 `17.77 ms`; `76/s` 5× peak (`20.00s`, `n=1,520`): `76.02 req/s`, `0%` errors, P99 `7.622 ms`; `152/s` 10× spike (`10.00s`, `n=1,520`): `152.01 req/s`, `0%` errors, P99 `104.851 ms`; DB `integrity=ok`, `3,400/3,400` logs, `0` PII leaks.

---

## 13. Docker and Execution Instructions

- **Dockerfile:** Base image `python:3.12-slim`, sets `PYTHONPATH=/app/src:/app` and `VOICEGUARD_DB_PATH=/app/data/voiceguard.db`, installs pinned `requirements.txt`, copies `src/`, `scripts/`, `app_ui.py`, `tests/`, and `policies.json`, exposes `8000` and `8501`.
- **docker-compose.yml:** Defines `api` (`:8000`) and `ui` (`:8501`, `VOICEGUARD_API_URL=http://api:8000`) sharing named volume `voiceguard_data`.
- **Verification Caveat:** Docker is not installed on the current host, so `docker build` / `docker compose up` have not been executed locally.

---

## 14. GitHub Repository URL and Current Branch

- **Remote URL:** `https://github.com/Abhiishek9798/yubi-voiceguard.git` (verified publicly accessible via unauthenticated `git ls-remote`)
- **Current Branch:** `main` (`Your branch is up to date with 'origin/main'`)

---

## 15. Latest Commit SHA and Uncommitted Changes

- **Verified Codebase Commit:** `553a938bd64bd085b29916a10f824389080ad91e` (`Optimize SQLite WAL single-transaction writes and extend sustained load benchmark`)
- **Documentation & `SUBMISSION.md` Sync Commit:** Subsequent doc-only commit on `main` immediately following `553a938` (`git rev-parse HEAD` shows the live branch tip after pushing)
- **Tracked vs Untracked:** Application code (`src/`, `tests/`, `app_ui.py`, `.streamlit/`, `Dockerfile`, `scripts/`, `SUBMISSION.md`) is committed on `main`; `VIT X Yubi Assignment  (1).pdf` remains untracked locally.

---

## 16. Known Bugs, Limitations and Technical Debt

1. **Regex-only semantic coverage:** Paraphrased coercion or regional languages/Hinglish are not caught by current deterministic regex rules.
2. **Factual grounding edge cases (`INV-004`):** Allows `emi_amount`, `outstanding_balance`, and `emi_amount + outstanding_balance` (`±1.0`); valid multi-EMI arrears quotes or partial settlement calculations not in `CustomerContext` could be flagged as hallucinated.
3. **Prompt-injection coupling (`INV-006`):** Relies on explicit `_COMPLIANCE_MARKERS` in `agent_response`; indirect data leaks without those markers are left to `INV-001`/`INV-007`.
4. **SQLite concurrency limits:** WAL mode + `busy_timeout=15000` + `INSERT OR IGNORE` prevents `SQLITE_BUSY` failures up to `32` threads, but single-writer locking increases tail latency (`p99=258.88 ms` at `32` workers) compared to PostgreSQL.
5. **Logical-only foreign keys:** SQLite tables omit `FOREIGN KEY` constraints (`PRAGMA foreign_keys = ON` is not set).
6. **TestClient deprecation warning:** `fastapi/testclient.py` emits a `StarletteDeprecationWarning` (`httpx` vs `httpx2`).
7. **Docker & Python 3.12 local gap:** `docker` is not installed locally and `.venv` runs Python `3.14.7`.

---

## 17. Yubi Assignment Requirements Checklist

| Requirement | Status | Evidence / Notes |
| --- | --- | --- |
| Selected Problem 4 implementation (Voice Agent Safety & Invariant Verification) | **COMPLETE** | 7 deterministic invariants, severity classification, non-downgrade guard, safe fallbacks |
| Repository schema (`README.md`, `SUBMISSION.md`, `Dockerfile`, `src/`, `tests/`) | **COMPLETE** | Matches required directory layout |
| `SUBMISSION.md` 8-section template & `< 800` word limit | **COMPLETE** | Verified `775` words with candidate header & Section 8 AI Audit Log |
| Strict dependency pinning | **COMPLETE** | All 46 packages pinned (`==`) in `requirements.txt` |
| One-command E2E execution within 3 minutes (`make evaluate`) | **COMPLETE** | Verified `6.616s` total (`pytest` + live `uvicorn` E2E + `AppTest` + benchmarks) |
| Automated unit, edge-case, invariant & UI tests | **COMPLETE** | `38/38` passing in `1.85s` |
| Docker container build/run execution on `python:3.12-slim` | **COMPLETE (CI)** | Verified remotely via GitHub Actions `docker-312-verify` (`47630201809` & `47631240677`); `docker` not installed locally |
| 100,000 daily calls sustained multi-worker stress verification | **PARTIAL** | Rate-paced (`15/s`, `76/s`, `152/s` for 50s = `3,400` turns) and concurrent HTTP benchmarks pass (`0%` errors); sustained multi-hour soak test not run |
| Live telephony / STT / TTS audio pipeline integration | **NOT DONE** | Out of scope for text-transcript MVP |

---

## 18. Exact Commands Needed to Run and Test the Project

All commands run from `/Users/macshek/yubi-voiceguard`:

```bash
# 1. Setup virtual environment with pinned dependencies (if not already present)
make setup

# 2. Run all 38 automated tests
make test
# Equivalent: .venv/bin/pytest -v

# 3. Run latency & throughput benchmarks
make benchmark
# Equivalent: PYTHONPATH=src:. .venv/bin/python scripts/benchmark.py
# Concurrent HTTP & SQLite contention benchmark:
# PYTHONPATH=src:. .venv/bin/python scripts/benchmark_concurrent.py

# 4. Run single-command end-to-end evaluation (tests + live API + AppTest + benchmarks)
make evaluate

# 5. Start FastAPI backend (http://127.0.0.1:8000/docs)
make run-api
# Equivalent: PYTHONPATH=src:. .venv/bin/uvicorn voiceguard.api:app --reload --port 8000

# 6. Start Streamlit dashboard in a second terminal (http://localhost:8501)
make run-ui
# Equivalent: PYTHONPATH=src:. .venv/bin/streamlit run app_ui.py --server.port 8501

# 7. Docker (on a host with Docker installed)
make docker-run
```
