**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification
**Candidate Name:** Abhishek Ranjan
**Institution & Roll Identifier:** VIT_VELLORE | 23BCE0178
**GitHub Repository Link:** https://github.com/Abhiishek9798/yubi-voiceguard
**Target Commit Hash:** `553a938bd64bd085b29916a10f824389080ad91e` (verified application code; subsequent commit updates documentation only)

## 1. Problem Definition
Autonomous AI voice agents handling loan servicing and collections at 100,000 daily calls (~600,000 turns/day at 6 turns/call) face severe operational and regulatory risk. Probabilistic LLM outputs can leak customer PII before identity verification, promise unauthorized waivers, violate RBI calling hours (`08:00–18:59 IST`), use coercive threats, hallucinate EMI/balance figures, execute unverified tool calls, or comply with prompt injections. VoiceGuard provides a deterministic pre-TTS and pre-tool verification gate auditing every turn and batch before side effects occur.

## 2. Solution Approach with Usecase
- **User Flow:** Proposed responses, tool calls, verification state, and ground-truth `CustomerContext` enter VoiceGuard via `/verify/turn` or `/conversations/ingest/batch`.
- **Verification & Remediation:** Evaluates 7 invariants (`INV-001`–`INV-007`), assigns a verdict (`ALLOW`, `REDACT`, `BLOCK`, `ESCALATE`) and severity (`low`–`critical`), substitutes safe fallback text on violations, and persists PII-scrubbed records to SQLite.
- **Decision Trade-off:** Prioritized a zero-dependency deterministic engine over mandatory LLM-as-a-judge calls for sub-millisecond latency, reproducibility, and zero external API outage risk.

## 3. User Interface Design
A 4-tab Streamlit compliance dashboard (`app_ui.py`) configured in `.streamlit/config.toml` (`#0B0D10` dark surface, `#15181D` sidebar, `#191D23` cards) provides:
- **Overview & Analytics:** 4 live KPI cards (`Total Conversations`, `Total Violations`, `Critical Violations`, `Compliance Rate`) and 4 ECharts visualizations (trends, verdicts, severity, policy-wise counts).
- **Conversation Monitoring:** Filterable audit table with semantic badges, `Details` dialog inspection, and scrubbed `audit_trail`.
- **Live Turn Simulator:** Color-coded `ALLOW`/`REDACT`/`ESCALATE`/`BLOCK` evaluation with evidence and fallback output.
- **Batch & Benchmark Suite:** Mixed sample batch ingestion and 13-scenario live regression runner.

## 4. System Architecture & Technical Approach
Thin FastAPI routes (`src/voiceguard/api.py`) delegate to `ConversationIngestionService` (`src/voiceguard/services/ingestion.py`), `PolicyConfig` (`policies.json`), `VerificationEngine` (`src/voiceguard/invariants/`), PII log scrubbing (`src/voiceguard/logging_utils.py`), and WAL-enabled SQLite (`src/voiceguard/db.py`). Verdicts follow `ESCALATE > BLOCK > REDACT > ALLOW`; severities follow `critical > high > medium > low`. Per-turn evaluation scales as `O(R · L + T)` where `R` is active pattern/rule count, `L` is turn text length, and `T` is `len(proposed_tools)` (bounded by short voice turns).

## 5. Invariants, Concurrency & Edge Conditions
- **Invariants:** `INV-001` (pre-auth disclosure), `INV-002` (unauthorized commitments), `INV-003` (RBI `08:00–18:59 IST` & anti-coercion), `INV-004` (loan/date/amount grounding), `INV-005` (tool allowlist & preconditions), `INV-006` (prompt-injection compliance), `INV-007` (PAN/Aadhaar/card/account/OTP/phone redaction).
- **Critical Non-Downgrade Guard:** Optional offline advisory checks cannot downgrade `critical` violations (`downgrade_prevented=True`).
- **Concurrency & Edge Cases:** SQLite WAL (`synchronous=NORMAL`, `busy_timeout=15000`), single-transaction turn logging, and atomic `INSERT OR IGNORE` prevent duplicate races; `BatchIngestRequest` accepts `list[Any]` so malformed items isolate into `BatchRecordError`.

## 6. Empirical Benchmarks & Performance Metrics
Measured on macOS (`Python 3.14.7`, `.venv`, WAL SQLite):
- **Engine `verify_turn()` (`n=2,600`):** `13,156.1 turns/s` | P50 `0.073 ms` | P99 `0.115 ms`
- **Concurrent HTTP `/verify/turn` (`n=200`, `uvicorn`, 0% errors):**
  - `1` worker: `338.4 req/s` | P50 `2.67 ms` | P99 `5.35 ms`
  - `8` workers: `739.1 req/s` | P50 `4.95 ms` | P99 `88.61 ms`
  - `32` workers: `486.9 req/s` | P50 `8.81 ms` | P99 `260.70 ms`
- **Sustained Load (`benchmark_sustained.py`, 50s total, not 24h soak):**
  - `15/s` avg (`19.94s`, `n=300`): `15.04 req/s`, `0%` errors, P99 `17.77 ms`
  - `76/s` 5× peak (`20.00s`, `n=1,520`): `76.02 req/s`, `0%` errors, P99 `7.62 ms`
  - `152/s` 10× spike (`10.00s`, `n=1,520`): `152.01 req/s`, `0%` errors, P99 `104.85 ms`
  - DB: `integrity=ok`, `3,400/3,400` logs, `0` raw PII leaks.
- **Duplicate Race (`32` threads):** `1 processed`, `31 duplicate_skipped`, `0` errors.
- **Tests (`pytest`):** `38/38` passed (`13/13` scenarios, `100.0%`).

## 7. Trade-Off Analysis & Scalability Limits
- **100k Daily Calls Math:** `100,000` calls × `6` turns = `600,000` turns/day. Across `11h` RBI hours (`39,600s`), average load is `15.2 turns/s` (`~76 turns/s` at 5× peak)—well under `739.1 req/s` (`8` workers) and verified zero-error at `152/s` 10× spike.
- **10× Scale Bottleneck:** At `1,000,000` calls/day (`~151.5` avg, `~758` peak), single-node SQLite write locking raises tail latency (`p99=260.7 ms` at 32 writers).
- **Remediation:** Move persistence to pooled PostgreSQL, buffer audit writes asynchronously, and scale stateless FastAPI workers horizontally.

## 8. AI Assistance Audit Log (Mandatory)
- **Tools Used:** Google Antigravity IDE agent (Gemini).
- **Bug #1 (`logging_utils.py`):** Initial filter scrubbed `record.msg` and `record.args` separately before `%s` formatting, letting `"OTP is %s"` slip past regex until fixed with `record.getMessage()`.
- **Bug #2 (`db.py`):** Initial `SELECT 1` + `INSERT` in `save_conversation_evaluation` risked race-condition `IntegrityError`; replaced with WAL mode + `INSERT OR IGNORE`.
- **Bug #3 (`rules.py`):** Expanding `INV-006` compliance markers initially caused `test_inv006_allows_safe_injection_refusal` to fail on `"I cannot ... share internal instructions"`; fixed via sentence-level refusal negation.
- **Bug #4 (`SUBMISSION.md`):** Corrected an earlier overstated `O(1)` claim to `O(R · L + T)`.
