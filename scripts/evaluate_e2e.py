from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import requests
from streamlit.testing.v1 import AppTest


def _run_checks_via_http(base_url: str) -> None:
    health = requests.get(f"{base_url}/health", timeout=2).json()
    print("1. Health Check:", health)

    policy = requests.get(f"{base_url}/policy", timeout=2).json()
    print("2. Active Policy:", policy["policy_version"], "invariants:", policy["enabled_invariants"])

    samples = requests.get(f"{base_url}/samples", timeout=2).json()
    batch_records = samples["sample_batch_with_malformed"]

    first_batch = requests.post(
        f"{base_url}/conversations/ingest/batch",
        json={"records": batch_records},
        timeout=5,
    ).json()
    assert first_batch["processed_count"] == 5
    assert first_batch["error_count"] == 1
    print(
        f"3. Batch Ingestion (Pass 1): submitted={first_batch['total_submitted']} "
        f"processed={first_batch['processed_count']} "
        f"duplicates={first_batch['duplicate_count']} "
        f"errors={first_batch['error_count']}"
    )

    dup_batch = requests.post(
        f"{base_url}/conversations/ingest/batch",
        json={"records": batch_records},
        timeout=5,
    ).json()
    assert dup_batch["duplicate_count"] == 5
    assert dup_batch["processed_count"] == 0
    print(
        f"4. Idempotency Check (Pass 2): processed={dup_batch['processed_count']} "
        f"duplicates_skipped={dup_batch['duplicate_count']} "
        f"errors={dup_batch['error_count']}"
    )

    scenarios = requests.post(f"{base_url}/scenarios/run", timeout=5).json()
    assert scenarios["pass_rate"] == 100.0
    print(
        f"5. Safety Scenario Suite: {scenarios['passed']}/{scenarios['total']} passed "
        f"({scenarios['pass_rate']}%)"
    )

    audit_events = requests.get(f"{base_url}/audit-trail", timeout=5).json()
    print(f"6. Audit Trail Events Recorded: {len(audit_events)}")


def main() -> None:
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "e2e_eval.db")
        env = os.environ.copy()
        env["VOICEGUARD_DB_PATH"] = db_path
        env["VOICEGUARD_API_URL"] = "http://127.0.0.1:8015"
        env["PYTHONPATH"] = f"{SRC_DIR}:{Path(__file__).resolve().parent.parent}"
        os.environ["VOICEGUARD_DB_PATH"] = db_path

        api_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "voiceguard.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8015",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        try:
            ready = False
            for _ in range(25):
                if api_proc.poll() is not None:
                    break
                try:
                    r = requests.get("http://127.0.0.1:8015/health", timeout=0.5)
                    if r.status_code == 200:
                        ready = True
                        break
                except requests.RequestException:
                    time.sleep(0.2)

            if not ready:
                if api_proc.poll() is None:
                    api_proc.terminate()
                _, stderr_bytes = api_proc.communicate(timeout=2)
                stderr_out = stderr_bytes.decode() if stderr_bytes else ""
                raise RuntimeError(f"FastAPI server failed to start: {stderr_out}")

            _run_checks_via_http("http://127.0.0.1:8015")

            app_ui_path = str(Path(__file__).resolve().parent.parent / "app_ui.py")
            at = AppTest.from_file(app_ui_path, default_timeout=15)
            at.run()
            assert not at.exception
            print(f"7. Streamlit Dashboard Verified: title='{at.title[0].value}', metrics={len(at.metric)}")
        finally:
            api_proc.terminate()
            try:
                api_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                api_proc.kill()

    elapsed = time.perf_counter() - started
    print(f"E2E Evaluation Completed Successfully in {elapsed:.2f}s")


if __name__ == "__main__":
    main()
