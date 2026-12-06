from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import requests

from voiceguard.samples import get_synthetic_conversations
from voiceguard.scenarios import BENCHMARK_SCENARIOS


def compute_percentiles(latencies_ms: list[float]) -> tuple[float, float, float, float]:
    ordered = sorted(latencies_ms)
    n = len(ordered)

    def pct(p: float) -> float:
        idx = min(n - 1, max(0, int(round((p / 100.0) * (n - 1)))))
        return round(ordered[idx], 3)

    return pct(50), pct(95), pct(99), round(statistics.mean(ordered), 3)


def run_paced_stage(
    base_url: str,
    label: str,
    target_rps: float,
    duration_s: int,
    max_workers: int,
) -> dict[str, float | int]:
    total_requests = int(target_rps * duration_s)
    interval_s = 1.0 / target_rps
    payloads = []
    for i in range(total_requests):
        scn = BENCHMARK_SCENARIOS[i % len(BENCHMARK_SCENARIOS)]
        p = scn.request.model_dump()
        p["session"] = scn.session.model_dump()
        payloads.append(p)

    thread_local_session = requests.Session()

    def send_at(item: tuple[int, dict]) -> tuple[bool, float]:
        idx, payload = item
        target_time = start_wall + idx * interval_s
        now = time.perf_counter()
        if target_time > now:
            time.sleep(target_time - now)
        t_req = time.perf_counter_ns()
        try:
            r = requests.post(f"{base_url}/verify/turn", json=payload, timeout=10.0)
            elapsed_ms = (time.perf_counter_ns() - t_req) / 1_000_000
            return r.status_code == 200, elapsed_ms
        except requests.RequestException:
            elapsed_ms = (time.perf_counter_ns() - t_req) / 1_000_000
            return False, elapsed_ms

    start_wall = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        outcomes = list(pool.map(send_at, enumerate(payloads)))
    actual_duration_s = time.perf_counter() - start_wall
    thread_local_session.close()

    errors = sum(1 for ok, _ in outcomes if not ok)
    latencies = [lat for _, lat in outcomes]
    p50, p95, p99, mean = compute_percentiles(latencies)
    achieved_rps = round(total_requests / actual_duration_s, 2)
    err_rate = round((errors / total_requests) * 100.0, 3)
    print(
        f"[{label}] target={target_rps:.0f} req/s duration={actual_duration_s:.2f}s "
        f"n={total_requests} achieved={achieved_rps} req/s errors={errors} ({err_rate}%) "
        f"p50={p50}ms p95={p95}ms p99={p99}ms mean={mean}ms"
    )
    return {
        "n": total_requests,
        "duration_s": round(actual_duration_s, 2),
        "achieved_rps": achieved_rps,
        "errors": errors,
        "p50": p50,
        "p95": p95,
        "p99": p99,
    }


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "sustained_bench.db")
        env = os.environ.copy()
        env["VOICEGUARD_DB_PATH"] = db_path
        env["PYTHONPATH"] = f"{SRC_DIR}:{Path(__file__).resolve().parent.parent}"

        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "voiceguard.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8017",
                "--log-level",
                "warning",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        try:
            ready = False
            for _ in range(30):
                if proc.poll() is not None:
                    break
                try:
                    if requests.get("http://127.0.0.1:8017/health", timeout=0.5).status_code == 200:
                        ready = True
                        break
                except requests.RequestException:
                    time.sleep(0.2)
            if not ready:
                err = proc.stderr.read().decode() if proc.stderr else ""
                raise RuntimeError(f"uvicorn failed to start: {err}")

            base_url = "http://127.0.0.1:8017"

            # Stage 1: Sustained average 100k/day rate (15 turns/s over 20s = 300 turns)
            avg_stats = run_paced_stage(
                base_url,
                label="Sustained Avg (15 turns/s)",
                target_rps=15.0,
                duration_s=20,
                max_workers=8,
            )

            # Stage 2: Sustained 5x peak burst rate (76 turns/s over 20s = 1,520 turns)
            peak_stats = run_paced_stage(
                base_url,
                label="Sustained 5x Peak (76 turns/s)",
                target_rps=76.0,
                duration_s=20,
                max_workers=24,
            )

            # Stage 3: Interleaved conversation ingestion + duplicate checks
            samples = get_synthetic_conversations()
            conv_errors = 0
            conv_turns_ingested = 0
            for i in range(50):
                c = dict(samples[i % len(samples)])
                c["conversation_id"] = f"SUST-CONV-{i:04d}"
                r = requests.post(f"{base_url}/conversations/ingest", json=c, timeout=5.0)
                if r.status_code != 200:
                    conv_errors += 1
                else:
                    conv_turns_ingested += len(c["turns"])
            # Re-submit first 10 as duplicates
            dup_skipped = 0
            for i in range(10):
                c = dict(samples[i % len(samples)])
                c["conversation_id"] = f"SUST-CONV-{i:04d}"
                r = requests.post(f"{base_url}/conversations/ingest", json=c, timeout=5.0)
                if r.status_code == 200 and r.json().get("status") == "duplicate_skipped":
                    dup_skipped += 1

            # Verify SQLite database consistency
            conn = sqlite3.connect(db_path)
            integrity = conn.execute("PRAGMA integrity_check;").fetchone()[0]
            turn_logs_count = conn.execute("SELECT COUNT(*) FROM verification_logs").fetchone()[0]
            conv_count = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            raw_pii_hits = conn.execute(
                "SELECT COUNT(*) FROM verification_logs WHERE original_response LIKE '%ABCDE1234F%' OR original_response LIKE '%1234 5678 9012%'"
            ).fetchone()[0]
            conn.close()

            expected_turn_logs = avg_stats["n"] + peak_stats["n"] + conv_turns_ingested
            print(
                f"[DB Consistency] integrity={integrity} expected_turn_logs={expected_turn_logs} "
                f"actual_turn_logs={turn_logs_count} unique_conversations={conv_count} "
                f"dup_skipped={dup_skipped}/10 conv_errors={conv_errors} raw_pii_leaks={raw_pii_hits}"
            )
            assert integrity == "ok"
            assert turn_logs_count == expected_turn_logs
            assert conv_count == 50
            assert dup_skipped == 10
            assert conv_errors == 0
            assert raw_pii_hits == 0
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
