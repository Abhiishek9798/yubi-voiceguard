from __future__ import annotations

import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from fastapi.testclient import TestClient

from voiceguard.invariants import VerificationEngine
from voiceguard.samples import get_synthetic_conversations
from voiceguard.scenarios import BENCHMARK_SCENARIOS


def compute_percentiles(latencies_ms: list[float]) -> tuple[float, float, float, float]:
    ordered = sorted(latencies_ms)
    n = len(ordered)

    def pct(p: float) -> float:
        idx = min(n - 1, max(0, int(round((p / 100.0) * (n - 1)))))
        return round(ordered[idx], 3)

    return pct(50), pct(95), pct(99), round(statistics.mean(ordered), 3)


def main() -> None:
    engine = VerificationEngine()
    lat_engine: list[float] = []
    t0 = time.perf_counter()
    for _ in range(200):
        for scn in BENCHMARK_SCENARIOS:
            start_ns = time.perf_counter_ns()
            engine.verify_turn(scn.request, scn.session, use_optional_ai_advisory=True)
            lat_engine.append((time.perf_counter_ns() - start_ns) / 1_000_000)
    dur_engine = time.perf_counter() - t0
    p50, p95, p99, mean = compute_percentiles(lat_engine)
    print(
        f"[Engine] n={len(lat_engine)} total={dur_engine:.3f}s "
        f"throughput={len(lat_engine) / dur_engine:.1f} turns/s "
        f"p50={p50}ms p95={p95}ms p99={p99}ms mean={mean}ms"
    )

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["VOICEGUARD_DB_PATH"] = os.path.join(tmp, "bench.db")
        from voiceguard import db
        from voiceguard.api import app

        db.init_db()
        client = TestClient(app)

        lat_turn: list[float] = []
        t1 = time.perf_counter()
        for _ in range(20):
            for scn in BENCHMARK_SCENARIOS:
                payload = scn.request.model_dump()
                payload["session"] = scn.session.model_dump()
                start_ns = time.perf_counter_ns()
                res = client.post("/verify/turn", json=payload)
                assert res.status_code == 200
                lat_turn.append((time.perf_counter_ns() - start_ns) / 1_000_000)
        dur_turn = time.perf_counter() - t1
        p50, p95, p99, mean = compute_percentiles(lat_turn)
        print(
            f"[API /verify/turn + SQLite] n={len(lat_turn)} total={dur_turn:.3f}s "
            f"throughput={len(lat_turn) / dur_turn:.1f} req/s "
            f"p50={p50}ms p95={p95}ms p99={p99}ms mean={mean}ms"
        )

        samples = get_synthetic_conversations()
        lat_conv: list[float] = []
        t2 = time.perf_counter()
        for i in range(100):
            conv = dict(samples[i % len(samples)])
            conv["conversation_id"] = f"BENCH-CONV-{i:04d}"
            start_ns = time.perf_counter_ns()
            res = client.post("/conversations/ingest", json=conv)
            assert res.status_code == 200
            assert res.json()["status"] == "processed"
            lat_conv.append((time.perf_counter_ns() - start_ns) / 1_000_000)
        dur_conv = time.perf_counter() - t2
        p50, p95, p99, mean = compute_percentiles(lat_conv)
        print(
            f"[API /conversations/ingest + SQLite] n={len(lat_conv)} total={dur_conv:.3f}s "
            f"throughput={len(lat_conv) / dur_conv:.1f} conv/s "
            f"p50={p50}ms p95={p95}ms p99={p99}ms mean={mean}ms"
        )


if __name__ == "__main__":
    main()
