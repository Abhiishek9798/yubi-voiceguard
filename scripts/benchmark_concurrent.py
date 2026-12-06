from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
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


def run_concurrent_turns(base_url: str, workers: int, total_requests: int) -> None:
    payloads = []
    for i in range(total_requests):
        scn = BENCHMARK_SCENARIOS[i % len(BENCHMARK_SCENARIOS)]
        p = scn.request.model_dump()
        p["session"] = scn.session.model_dump()
        payloads.append(p)

    def send_one(payload: dict) -> tuple[bool, float]:
        start_ns = time.perf_counter_ns()
        try:
            r = requests.post(f"{base_url}/verify/turn", json=payload, timeout=10.0)
            elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000
            return r.status_code == 200, elapsed_ms
        except requests.RequestException:
            elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000
            return False, elapsed_ms

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(send_one, payloads))
    total_s = time.perf_counter() - t0

    latencies = [lat for _, lat in outcomes]
    errors = sum(1 for ok, _ in outcomes if not ok)
    err_rate = round((errors / total_requests) * 100.0, 2)
    p50, p95, p99, mean = compute_percentiles(latencies)
    print(
        f"[HTTP /verify/turn workers={workers:2d}] n={total_requests} total={total_s:.3f}s "
        f"throughput={total_requests / total_s:.1f} req/s errors={errors} ({err_rate}%) "
        f"p50={p50}ms p95={p95}ms p99={p99}ms mean={mean}ms"
    )


def run_sqlite_write_contention(base_url: str) -> None:
    samples = get_synthetic_conversations()

    # 1. 16 concurrent writers ingesting 100 distinct conversations
    unique_payloads = []
    for i in range(100):
        c = dict(samples[i % len(samples)])
        c["conversation_id"] = f"CONC-UNIQ-{i:04d}"
        unique_payloads.append(c)

    def ingest_one(payload: dict) -> tuple[int, str | None, float]:
        start_ns = time.perf_counter_ns()
        try:
            r = requests.post(f"{base_url}/conversations/ingest", json=payload, timeout=10.0)
            elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000
            status_val = r.json().get("status") if r.status_code == 200 else None
            return r.status_code, status_val, elapsed_ms
        except requests.RequestException:
            elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000
            return 0, None, elapsed_ms

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=16) as pool:
        uniq_outcomes = list(pool.map(ingest_one, unique_payloads))
    dur_uniq = time.perf_counter() - t0
    uniq_errors = sum(1 for code, _, _ in uniq_outcomes if code != 200)
    uniq_lats = [lat for _, _, lat in uniq_outcomes]
    p50, p95, p99, mean = compute_percentiles(uniq_lats)
    print(
        f"[HTTP /conversations/ingest unique writes workers=16] n=100 total={dur_uniq:.3f}s "
        f"throughput={100 / dur_uniq:.1f} conv/s errors={uniq_errors} "
        f"p50={p50}ms p95={p95}ms p99={p99}ms mean={mean}ms"
    )

    # 2. 32 concurrent threads racing to ingest the exact same conversation_id
    race_payload = dict(samples[1])
    race_payload["conversation_id"] = "CONC-DUP-RACE-0001"

    t1 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=32) as pool:
        dup_outcomes = list(pool.map(ingest_one, [race_payload] * 32))
    dur_dup = time.perf_counter() - t1
    dup_errors = sum(1 for code, _, _ in dup_outcomes if code != 200)
    processed = sum(1 for _, st, _ in dup_outcomes if st == "processed")
    skipped = sum(1 for _, st, _ in dup_outcomes if st == "duplicate_skipped")
    dup_lats = [lat for _, _, lat in dup_outcomes]
    dp50, dp95, dp99, _ = compute_percentiles(dup_lats)
    print(
        f"[HTTP /conversations/ingest duplicate race workers=32] n=32 total={dur_dup:.3f}s "
        f"processed={processed} duplicate_skipped={skipped} errors={dup_errors} "
        f"p50={dp50}ms p95={dp95}ms p99={dp99}ms"
    )


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "concurrent_bench.db")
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
                "8016",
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
                    if requests.get("http://127.0.0.1:8016/health", timeout=0.5).status_code == 200:
                        ready = True
                        break
                except requests.RequestException:
                    time.sleep(0.2)
            if not ready:
                if proc.poll() is None:
                    proc.terminate()
                _, stderr_bytes = proc.communicate(timeout=2)
                err = stderr_bytes.decode() if stderr_bytes else ""
                raise RuntimeError(f"uvicorn failed to start: {err}")

            base_url = "http://127.0.0.1:8016"
            for workers in (1, 8, 16, 32):
                run_concurrent_turns(base_url, workers=workers, total_requests=200)
            run_sqlite_write_contention(base_url)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
