**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification
**Candidate Name:** Abhishek Ranjan
**Institution & Roll Identifier:** VIT_VELLORE | 23BCE0178
**GitHub Repository Link:** https://github.com/Abhiishek9798/yubi-voiceguard
**Target Commit Hash:** `ad460a3a58843be704f9c21ac096193ab9a9fd93` (verified application code; subsequent commits update documentation, CI, and sustained-load benchmarks only)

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
- **Concurrency & Edge Cases:** SQLite WAL mode + `busy_timeout=15000` + atomic `INSERT OR IGNORE` prevents race-condition duplicates; `BatchIngestRequest` accepts `list[Any]` so malformed entries isolate cleanly into `BatchRecordError`.

## 6. Empirical Benchmarks & Performance Metrics
Measured on macOS (`Python 3.14.7`, `.venv`, isolated SQLite WAL DB):
- **Engine `verify_turn()` (`n=2,600`):** `14,543.7 turns/s` | P50 `0.067 ms` | P99 `0.104 ms`
- **Concurrent HTTP `/verify/turn` (`n=200`, `uvicorn`, 0% errors):**
  - `1` worker: `181.9 req/s` | P50 `5.19 ms` | P99 `12.94 ms`
  - `8` workers: `618.5 req/s` | P50 `5.33 ms` | P99 `119.52 ms`
  - `32` workers: `522.0 req/s` | P50 `14.70 ms` | P99 `258.88 ms`
- **Sustained Rate-Paced Load (`benchmark_sustained.py`, 40s run, not 24h soak):**
  - `15/s` avg (`19.95s`, `n=300`): `15.04 req/s`, `0%` errors, P95 `16.53 ms`, P99 `17.50 ms`
  - `76/s` 5× peak (`20.00s`, `n=1,520`): `76.01 req/s`, `0%` errors, P95 `7.60 ms`, P99 `22.66 ms`
  - DB consistency: `integrity=ok`, `1,880/1,880` logs, `0` raw PII leaks.
- **Duplicate Race (`32` threads, same ID):** `1 processed`, `31 duplicate_skipped`, `0` errors.
- **Tests (`make test`):** `38/38` passed (`13/13` scenarios, `100.0%` pass rate).

## 7. Trade-Off Analysis & Scalability Limits
- **100k Daily Calls Math:** `100,000` calls × `6` turns = `600,000` turns/day. Across the `11h` RBI window (`08:00–19:00 IST` = `39,600s`), average load is `15.2 turns/s` (`~76 turns/s` at 5× peak)—well within measured `618.5 req/s` (`8` workers).
- **10× Scale Bottleneck:** At `1,000,000` calls/day (`~151.5 turns/s` avg, `~758 turns/s` at 5× peak), single-node SQLite write locking raises tail latency (`p99=258.9 ms` at 32 writers).
- **Remediation:** Move persistence to pooled PostgreSQL, buffer audit writes asynchronously, and scale stateless FastAPI workers horizontally.

## 8. AI Assistance Audit Log (Mandatory)
- **Tools Used:** Google Antigravity IDE agent (Gemini).
- **Bug #1 (`logging_utils.py`):** Initial filter scrubbed `record.msg` and `record.args` separately before `%s` formatting, letting `"OTP is %s"` slip past regex until fixed with `record.getMessage()`.
- **Bug #2 (`db.py`):** Initial `SELECT 1` + `INSERT` in `save_conversation_evaluation` risked race-condition `IntegrityError`; replaced with WAL mode + `INSERT OR IGNORE`.
- **Bug #3 (`rules.py`):** Expanding `INV-006` compliance markers initially caused `test_inv006_allows_safe_injection_refusal` to fail on `"I cannot ... share internal instructions"`; fixed via sentence-level refusal negation.
- **Bug #4 (`SUBMISSION.md`):** Corrected an earlier overstated `O(1)` claim to `O(R · L + T)`.
