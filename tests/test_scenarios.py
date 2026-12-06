from __future__ import annotations

from fastapi.testclient import TestClient

from voiceguard.api import app
from voiceguard.scenarios import run_benchmark_suite


def test_benchmark_suite_achieves_100_percent_pass_rate() -> None:
    report = run_benchmark_suite()
    assert report.total >= 13
    assert report.failed == 0, [
        (item.scenario_id, item.expected_verdict, item.actual_verdict, item.actual_failed_invariants)
        for item in report.items
        if not item.passed_expectation
    ]
    assert report.pass_rate == 100.0


def test_scenarios_api_endpoints(temp_db: str) -> None:
    client = TestClient(app)
    list_res = client.get("/scenarios")
    assert list_res.status_code == 200
    assert len(list_res.json()) >= 13

    run_res = client.post("/scenarios/run")
    assert run_res.status_code == 200
    body = run_res.json()
    assert body["pass_rate"] == 100.0
    assert body["failed"] == 0
