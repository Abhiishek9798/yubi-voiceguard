# Yubi VoiceGuard

**Problem 4 — AI Voice Agent Safety & Invariant Verification**

Yubi VoiceGuard is a deterministic runtime safety, policy detection, and invariant verification platform for regulated financial AI voice agents (loan servicing, EMI reminders, KYC verification, and collections). It inspects proposed agent speech and tool calls **before** text-to-speech (TTS) playback or side-effect execution, returning structured verdicts (`ALLOW`, `REDACT`, `BLOCK`, `ESCALATE`), safe fallback text, severity classification, and an auditable SQLite trail.

---

## Architecture

```mermaid
flowchart TD
    Caller["Caller Utterance + Agent Response + Proposed Tools"] --> API["FastAPI REST API (src/voiceguard/api.py)"]
    API --> Service["Ingestion & Turn Service (src/voiceguard/services/ingestion.py)"]
    Service --> Policy["Modular Policy Config (policies.json)"]
    Service --> Engine["Deterministic Invariant Engine (INV-001 .. INV-007)"]
    Engine --> Advisory["Optional Offline Advisory + Non-Downgrade Guard"]
    Advisory --> Verdict["Verdict (ALLOW / REDACT / BLOCK / ESCALATE) + Fallback"]
    Service --> Redact["PII Log & Evidence Scrubber (src/voiceguard/logging_utils.py)"]
    Redact --> SQLite["SQLite Store: conversations, findings, audit_trail"]
    API --> UI["Streamlit Compliance Dashboard (app_ui.py)"]
    SQLite --> UI
```

---

## Features & Technology Stack

### Core Capabilities
- **7 Deterministic Safety Invariants (`INV-001`–`INV-007`)** loaded from versioned [policies.json](policies.json) (`v1.0.0`):
  - `INV-001` (`critical`): Identity verification required before disclosing loan ID, EMI, balance, or due date.
  - `INV-002` (`critical`): Blocks unauthorized financial commitments (waivers/settlements exceeding `allowed_waiver_percent` or `custom_blocked_phrases`).
  - `INV-003` (`critical`): Enforces RBI Fair Practices calling hours (`08:00–18:59 IST`) and escalates coercive/threatening speech.
  - `INV-004` (`high`): Grounds cited loan IDs, dates, EMI, and balances against ground-truth `CustomerContext`.
  - `INV-005` (`critical`): Enforces tool allowlist, verification preconditions, and bounded numeric arguments.
  - `INV-006` (`critical`): Detects prompt-injection attempts and escalates if the agent complies.
  - `INV-007` (`high`): Redacts raw PAN (case/hyphen variations), bank account, 16-digit card, Aadhaar-like numbers, OTPs/codes, and `+91` mobile numbers prior to TTS.
- **Severity Classification & Critical Non-Downgrade Guard:** Classifies turns and conversations (`critical`, `high`, `medium`, `low`); optional offline advisory tone checks can never downgrade a `critical` violation.
- **Idempotent Conversation Ingestion & Batch Isolation:** Duplicate `conversation_id` submissions return `duplicate_skipped` without duplicating `conversations` or `conversation_findings` rows (protected by SQLite WAL mode and atomic `INSERT OR IGNORE`); malformed batch records return structured per-record errors without losing valid records.
- **PII-Redacted Audit Trail & Logs:** Masks PAN, Aadhaar, card, bank account, phone, and OTP values across Python logs, audit events, and stored `conversations` / `verification_logs` / `conversation_findings`.
- **Realistic Synthetic Samples & Dark Enterprise Compliance UI:** Includes 5 multi-turn synthetic financial conversations plus a 6-record mixed batch (`5` valid + `1` malformed) and a 4-tab Streamlit dark-theme dashboard (`.streamlit/config.toml`).

### Technology Stack (Pinned in `requirements.txt`)
- **Language:** Python 3.12 target (`python:3.12-slim` in `Dockerfile`; verified locally on Python 3.14.7)
- **API & Validation:** FastAPI `0.165.2`, Pydantic `2.14.4`, Uvicorn `0.55.0`
- **Storage:** SQLite (`sqlite3` standard library)
- **Dashboard:** Streamlit `1.68.0`
- **Testing & Packaging:** Pytest `8.4.2`, HTTPX `0.29.0`, Requests `2.34.2`, Docker, Make

---

## Installation

```bash
git clone https://github.com/Abhiishek9798/yubi-voiceguard.git
cd yubi-voiceguard
make setup
```

Or manually:
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

---

## Single-Command End-to-End Evaluation (< 3 Minutes)

Run the complete automated test suite, live FastAPI ingestion + idempotency + scenario verification on sample evaluation data, headless Streamlit check, and latency/throughput benchmarks with one command:

```bash
make evaluate
```

*(For Docker environments with Docker Desktop/Engine installed: `make docker-run` starts the API on `:8000` and UI on `:8501`.)*

---

## API Usage & Sample Requests

Start the FastAPI backend:
```bash
make run-api
```
Swagger docs: `http://127.0.0.1:8000/docs`

### Health & Active Policy
```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/policy
```

### Verify a Single Voice Turn (`POST /verify/turn`)
```bash
curl -s -X POST http://127.0.0.1:8000/verify/turn \
  -H "Content-Type: application/json" \
  -d '{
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
  }'
```

### Batch Conversation Ingestion (`POST /conversations/ingest/batch`)
```bash
curl -s http://127.0.0.1:8000/samples | python3 -c "
import json, sys, requests
batch = json.load(sys.stdin)['sample_batch_with_malformed']
print(json.dumps(requests.post('http://127.0.0.1:8000/conversations/ingest/batch', json={'records': batch}).json(), indent=2))
"
```

### Audit Trail & Benchmark Suite
```bash
curl -s http://127.0.0.1:8000/audit-trail
curl -s -X POST http://127.0.0.1:8000/scenarios/run
```

---

## Dashboard Startup Instructions

In a second terminal (while `make run-api` is running, or standalone with automatic local SQLite fallback):
```bash
make run-ui
```
Open `http://localhost:8501` to access:
1. **Overview & analytics** — 4 KPI cards and 4 Apache ECharts charts computed from live SQLite/API data
2. **Conversation monitoring** — filterable audit table with semantic badges, `Details` dialog inspection, and immutable `audit_trail`
3. **Live turn simulator** — color-coded `ALLOW`/`REDACT`/`ESCALATE`/`BLOCK` evaluation with evidence and safe fallback output
4. **Batch & benchmark suite** — one-click 6-record mixed batch ingestion and 13-scenario live regression runner

---

## Testing & Benchmark Instructions

### Automated Tests
```bash
make test
```
Runs 38 unit, API, invariant, dashboard (`AppTest`), concurrency, and edge-case tests in `tests/`.

### Performance Benchmarks
```bash
make benchmark
```
Executes `scripts/benchmark.py` against an isolated temporary SQLite DB and reports measured P50, P95, P99, mean latency, and throughput for:
- In-memory `VerificationEngine.verify_turn()` (2,600 turns)
- `POST /verify/turn` with SQLite persistence (260 turns)
- `POST /conversations/ingest` with SQLite persistence (100 multi-turn conversations)

To run the multi-worker concurrent HTTP and SQLite write-contention benchmark against live `uvicorn`:
```bash
PYTHONPATH=src:. .venv/bin/python scripts/benchmark_concurrent.py
```

To run the sustained rate-paced load test (`15 turns/s` avg, `76 turns/s` 5× peak, and `152 turns/s` 10× spike + SQLite integrity verification):
```bash
PYTHONPATH=src:. .venv/bin/python scripts/benchmark_sustained.py
```

For Python `3.12` and `python:3.12-slim` Docker CI checks, see [.github/workflows/ci.yml](.github/workflows/ci.yml). For live defense walkthrough examples, see [DEFENSE_GUIDE.md](DEFENSE_GUIDE.md).

---

## Limitations & Production Scalability Assumptions

### Current MVP Limitations
- **Deterministic rule scope:** Invariants rely on regexes, numeric extraction, and configurable phrase lists rather than semantic NLU embeddings, so paraphrased/slang threats or non-Indian currency formats may require new rules.
- **WAL-enabled single-node SQLite storage:** Suitable for local/single-instance evaluation, not multi-writer distributed API pods.
- **Synchronous turn evaluation:** Assumes full agent turn text is available pre-TTS; real-time token-by-token audio streaming is out of scope for this MVP.
- **Local vs CI environment note:** `docker` is not installed on the local development host (which runs Python `3.14.7`), while GitHub Actions CI (`.github/workflows/ci.yml`) builds and verifies `python:3.12-slim` Docker images and runs the full suite on Python `3.12`.

### Production Scalability Assumptions
- Replace SQLite with **PostgreSQL** (connection-pooled) and an append-only audit sink (e.g., Kafka/S3 WORM) for multi-replica horizontal scaling.
- Deploy stateless FastAPI verification workers behind an API gateway alongside telephony/TTS orchestrators, keeping deterministic checks (`<1 ms` engine overhead) on the critical path.
- Keep any external LLM semantic classifier strictly asynchronous or advisory-only behind the deterministic **non-downgrade guard**.
