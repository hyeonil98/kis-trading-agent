from __future__ import annotations

import json
import logging

from agent.core.journal import Journal
from agent.logging_setup import JsonFormatter, log_path, reset_logging_for_tests, setup_logging

# ── 저널 ──


def test_journal_appends_jsonl(tmp_path):
    journal = Journal(tmp_path, run_id="r1")
    journal.write("order_submitted", {"ticker": "005930", "qty": 3})
    journal.write("note", {"topic": "메모"})

    lines = journal.path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["event"] == "order_submitted"
    assert first["run_id"] == "r1"
    assert first["ticker"] == "005930"
    assert "ts" in first


def test_journal_events_filter(tmp_path):
    journal = Journal(tmp_path)
    journal.write("a", {})
    journal.write("b", {})
    journal.write("a", {})
    assert len(journal.events("a")) == 2
    assert len(journal.entries) == 3


def test_journal_disabled_keeps_memory_only(tmp_path):
    journal = Journal(tmp_path, enabled=False)
    journal.write("note", {"x": 1})
    assert journal.entries[0]["event"] == "note"
    assert not journal.path.exists()


def test_journal_read_day_roundtrip(tmp_path):
    journal = Journal(tmp_path, run_id="r2")
    journal.write("note", {"topic": "하나"})
    stamp = journal.path.stem
    assert [r["topic"] for r in journal.read_day(stamp)] == ["하나"]


def test_journal_read_day_missing_file(tmp_path):
    assert Journal(tmp_path).read_day("19990101") == []


def test_journal_read_day_skips_broken_lines(tmp_path):
    journal = Journal(tmp_path)
    journal.write("note", {"topic": "정상"})
    with journal.path.open("a", encoding="utf-8") as handle:
        handle.write("{깨진 줄}\n")
    assert len(journal.read_day(journal.path.stem)) == 1


def test_journal_handles_non_serializable(tmp_path):
    from datetime import datetime

    journal = Journal(tmp_path)
    journal.write("note", {"when": datetime(2026, 12, 9, 10, 0)})
    assert "2026-12-09" in journal.path.read_text(encoding="utf-8")


# ── 로깅 ──


def test_log_path_layout(tmp_path):
    from datetime import datetime

    path = log_path(tmp_path, datetime(2026, 12, 9))
    assert path == tmp_path / "2026" / "12" / "20261209_app.log"


def test_json_formatter_shape():
    formatter = JsonFormatter(run_id="r9")
    record = logging.LogRecord(
        name="agent.kis",
        level=logging.INFO,
        pathname="/x/client.py",
        lineno=42,
        msg="주문 전송 %s",
        args=("005930",),
        exc_info=None,
        func="place",
    )
    record.tr_id = "TTTC0012U"
    payload = json.loads(formatter.format(record))
    assert payload["message"] == "주문 전송 005930"
    assert payload["level"] == "INFO"
    assert payload["log_type"] == "agent.kis"
    assert payload["source"] == "client.py:42"
    assert payload["run_id"] == "r9"
    assert payload["tr_id"] == "TTTC0012U"


def test_setup_logging_writes_file(tmp_path):
    reset_logging_for_tests()
    try:
        logger = setup_logging("INFO", tmp_path, run_id="r3", console=False)
        logger.info("한글 메시지", extra={"ticker": "005930"})
        for handler in logging.getLogger().handlers:
            handler.flush()
        target = log_path(tmp_path)
        payload = json.loads(target.read_text(encoding="utf-8").strip().splitlines()[-1])
        assert payload["message"] == "한글 메시지"
        assert payload["ticker"] == "005930"
    finally:
        reset_logging_for_tests()


def test_setup_logging_is_idempotent(tmp_path):
    reset_logging_for_tests()
    try:
        setup_logging("INFO", tmp_path, console=False)
        before = len(logging.getLogger().handlers)
        setup_logging("INFO", tmp_path, console=False)
        assert len(logging.getLogger().handlers) == before
    finally:
        reset_logging_for_tests()
