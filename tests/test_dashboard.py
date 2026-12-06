from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from voiceguard import db
from voiceguard.samples import get_sample_batch_with_malformed
from voiceguard.services import ConversationIngestionService


def test_dashboard_renders_and_processes_stored_sample_data(temp_db: str) -> None:
    # Seed SQLite with the sample batch (5 valid + 1 malformed) before loading UI
    service = ConversationIngestionService()
    batch_report = service.ingest_batch(get_sample_batch_with_malformed())
    assert batch_report.processed_count == 5
    assert batch_report.error_count == 1
    assert len(db.list_conversations()) == 5

    app_ui_path = str(Path(__file__).resolve().parent.parent / "app_ui.py")
    at = AppTest.from_file(app_ui_path, default_timeout=15)
    at.run()
    assert not at.exception

    # Verify title and stored conversation metrics appear in dashboard
    assert at.title[0].value == "🛡️ Yubi VoiceGuard"
    metric_pairs = {(m.label, m.value) for m in at.metric}
    assert ("Stored Conversations", "5") in metric_pairs

    # Click "Verify Turn" button in Live Turn Simulator tab
    verify_btn = next(b for b in at.button if b.label == "Verify Turn")
    verify_btn.click().run()
    assert not at.exception
    metric_pairs_after_verify = {(m.label, m.value) for m in at.metric}
    assert ("Verdict", "ALLOW") in metric_pairs_after_verify

    # Click "Ingest Batch" button in Batch & Sample Ingestion tab (re-running skips duplicates cleanly)
    ingest_btn = next(b for b in at.button if b.label == "Ingest Batch")
    ingest_btn.click().run()
    assert not at.exception
    metric_pairs_after_batch = {(m.label, m.value) for m in at.metric}
    assert ("Submitted", "6") in metric_pairs_after_batch
    assert ("Duplicates Skipped", "5") in metric_pairs_after_batch
    assert ("Record Errors", "1") in metric_pairs_after_batch

    # Click "Run Benchmark Suite" button in Benchmark Suite tab
    bench_btn = next(b for b in at.button if b.label == "Run Benchmark Suite")
    bench_btn.click().run()
    assert not at.exception
    metric_pairs_after_bench = {(m.label, m.value) for m in at.metric}
    assert ("Pass Rate", "100.0%") in metric_pairs_after_bench
