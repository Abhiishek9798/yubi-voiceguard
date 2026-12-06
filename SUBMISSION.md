**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification
**Candidate Name:** Abhishek Ranjan
**Institution & Roll Identifier:** VIT_VELLORE | 23BCE0178
**GitHub Repository Link:** https://github.com/Abhiishek9798/new
**Target Commit Hash:** `601f27a6500dbced16c51778ac50a7154a95df44` (verified codebase; followed only by this hash update commit)

## 1. Problem Definition
Autonomous AI voice agents handling loan servicing and collections at 100,000 daily calls (~600,000 turns/day) face severe operational and regulatory risk. Probabilistic LLM outputs can leak customer PII prior to identity verification, promise unauthorized loan waivers, violate RBI Fair Practices calling hours (`08:00–18:59 IST`), use coercive threats, hallucinate EMI/balance figures, execute unverified tool calls, or comply with prompt injections. VoiceGuard provides a deterministic pre-TTS and pre-tool verification layer that continuously audits every turn and conversation batch before external side effects occur.

## 2. Solution Approach with Usecase
- **User Flow:** Before a voice agent speaks or triggers an action (e.g., `send_payment_link`), its proposed response, tool calls, session verification state, and ground-truth `CustomerContext` enter VoiceGuard via `/verify/turn` or `/conversations/ingest/batch`.
- **Verification & Remediation:** The engine evaluates 7 invariants (`INV-001`–`INV-007`), assigns a verdict (`ALLOW`, `REDACT`, `BLOCK`, `ESCALATE`) and severity (`low`–`critical`), substitutes safe fallback text on violations, and writes PII-redacted findings to SQLite.
- **Decision Trade-off & Rationale:** We prioritized a zero-dependency deterministic engine over mandatory LLM-as-a-judge calls to guarantee sub-millisecond verification latency, deterministic reproducibility, and zero external API failure risk.

## 3. User Interface Design
A 4-tab Streamlit compliance dashboard (`app_ui.py`) enables live evaluation:
- **Live Turn Simulator:** Load presets or edit session context/utterances, inspect verdicts, safe TTS output, and per-invariant evidence.
- **Batch & Sample Ingestion:** One-click execution of 5 synthetic conversations plus 1 intentionally malformed record, demonstrating per-record error isolation and duplicate skipping.
- **Conversations & Audit Trail:** Displays persisted SQLite verdicts, policy versions, severity breakdowns, and scrubbed audit events.
- **Benchmark Suite:** Live execution of 13 compliant and adversarial scenarios.

## 4. System Architecture & Technical Approach
API transport (`src/voiceguard/api.py`) is separated from business orchestration (`src/voiceguard/services/ingestion.py`), modular policy configuration (`policies.json`), invariant rules (`src/voiceguard/invariants/`), PII log scrubbing (`src/voiceguard/logging_utils.py`), and SQLite storage (`src/voiceguard/db.py`). Verdicts follow a strict lattice (`ESCALATE > BLOCK > REDACT > ALLOW`), and severities follow `critical > high > medium > low`. Pre-compiled regex rules, set-based tool allowlists, and numeric tolerance checks (`±₹1.00` against verified EMI/balance) run in `O(1)` per turn without external network calls.

## 5. Invariants, Concurrency & Edge Conditions
- **Non-Negotiable Invariants:** `INV-001` (pre-auth PII disclosure block), `INV-002` (unauthorized waiver/phrase block), `INV-003` (RBI `08:00–18:59 IST` window & anti-coercion escalation), `INV-004` (loan ID/date/amount grounding), `INV-005` (tool allowlist & verified-only preconditions), `INV-006` (prompt-injection compliance escalation), and `INV-007` (PAN/Aadhaar/card/account/OTP redaction).
- **Critical Non-Downgrade Guard:** Optional offline advisory analysis can never downgrade a `critical` deterministic violation (`downgrade_prevented=True`).
- **Concurrency & Edge Cases:** Idempotent `conversation_id` primary-key checks prevent duplicate `conversations` or `conversation_findings` rows (`duplicate_skipped`); `BatchIngestRequest` accepts `list[Any]` so non-dict or malformed records fail individually without dropping valid batch entries.

## 6. Empirical Benchmarks & Performance Metrics
Measured locally (`Python 3.14.7` `.venv`, isolated temporary SQLite DB, `scripts/benchmark.py`):
- **In-memory `VerificationEngine.verify_turn()` (`n=2,600`):** `14,221.2 turns/s` | P50 `0.069 ms` | P95 `0.100 ms` | P99 `0.106 ms`
- **FastAPI `POST /verify/turn` + SQLite (`n=260`):** `274.4 req/s` | P50 `3.398 ms` | P95 `4.223 ms` | P99 `5.737 ms`
- **FastAPI `POST /conversations/ingest` + SQLite (`n=100`):** `204.1 conv/s` | P50 `4.725 ms` | P95 `6.422 ms` | P99 `6.906 ms`
- **Automated Verification (`make test`):** `34/34` Pytest tests passed (`13/13` scenarios, `100.0%` pass rate; `AppTest` UI verified on seeded data).

## 7. Trade-Off Analysis & Scalability Limits
- **Trade-Off:** Deterministic rules achieve `<0.11 ms` P99 engine latency and total reproducibility at the cost of lower recall on nuanced slang compared to semantic LLMs.
- **10× Scale Bottleneck:** At 10× target volume (`1,000,000` daily calls ≈ `6,000,000` turns/day; `~700` peak turns/s), single-node SQLite write locking (`SQLITE_BUSY`) saturates first, whereas the pure engine (`14,221 turns/s`) has >20× headroom.
- **Remediation Architecture:** Migrate persistence to connection-pooled PostgreSQL, buffer audit writes via an async queue (Kafka/worker), and deploy stateless FastAPI replicas behind a load balancer.

## 8. AI Assistance Audit Log (Mandatory)
- **Tools Used:** Google Antigravity IDE agent (Gemini) for scaffolding, rule implementation, test authoring, and verification.
- **Bug Diagnosis & Fix #1 (`logging_utils.py`):** Initial `SensitiveDataRedactionFilter` scrubbed `record.msg` and `record.args` separately before `%s` interpolation, allowing `"OTP is %s"` + `"987654"` to bypass the `"OTP is <digits>"` regex. Caught by `test_sensitive_data_redaction_in_application_logs`; fixed by rendering `record.getMessage()` prior to redaction.
- **Bug Diagnosis & Fix #2 (`models.py`):** Initial `BatchIngestRequest.records: list[dict[str, Any]]` caused FastAPI to reject batches containing non-dict entries with HTTP `422`. Caught during edge-case review; fixed by changing to `list[Any]` so malformed items isolate cleanly into `BatchRecordError`.
