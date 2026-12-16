"""agent.data.db — 시간 제한, 재시도 없음, 오류 메시지에 내부 정보를 싣지 않음."""
from __future__ import annotations

import pytest

from agent.config import DBConfig, LLMConfig
from agent.data.db import MAX_EXECUTION_MS, Database, DatabaseError


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params=()):
        self.conn.executed.append(sql)
        if sql.startswith("SET SESSION"):
            if self.conn.reject_set and "max_execution_time" in sql:
                raise RuntimeError("Unknown system variable")
            return
        if self.conn.fail:
            raise self.conn.fail

    def fetchmany(self, _limit):
        return [{"ok": 1}]


class FakeConn:
    def __init__(self, *, fail=None, reject_set=False, alive=True):
        self.fail = fail
        self.reject_set = reject_set
        self.alive = alive
        self.executed: list[str] = []
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def ping(self, reconnect=False):
        if not self.alive:
            raise RuntimeError("gone away")

    def close(self):
        self.closed = True


def make_db(monkeypatch, *conns):
    db = Database(DBConfig(host="10.0.0.9", user="u", password="pw", database="finance_db"))
    queue = list(conns)
    made = []

    def connect():
        conn = queue.pop(0)
        db._limit_execution(conn)
        made.append(conn)
        return conn

    monkeypatch.setattr(db, "_connect", connect)
    return db, made


def test_session_gets_execution_limit(monkeypatch):
    db, made = make_db(monkeypatch, FakeConn())
    db.query("SELECT 1")
    assert made[0].executed[0] == f"SET SESSION max_execution_time = {MAX_EXECUTION_MS}"


def test_falls_back_to_mariadb_statement_time(monkeypatch):
    db, made = make_db(monkeypatch, FakeConn(reject_set=True))
    db.query("SELECT 1")
    assert made[0].executed[1].startswith("SET SESSION max_statement_time = 25")


def test_timeout_is_not_retried(monkeypatch):
    """시간 초과한 무거운 쿼리를 다시 보내면 서버에 같은 쿼리가 둘 돈다."""
    slow = FakeConn(fail=RuntimeError(3024, "Query execution was interrupted, maximum statement execution time exceeded"))
    db, made = make_db(monkeypatch, slow, FakeConn())
    with pytest.raises(DatabaseError, match="시간 제한"):
        db.query("SELECT heavy")
    assert len(made) == 1
    assert slow.executed.count("SELECT heavy") == 1


def test_error_message_hides_driver_detail(monkeypatch):
    db, _ = make_db(monkeypatch, FakeConn(fail=RuntimeError(1146, "Table 'finance_db.secret_tbl' doesn't exist")))
    with pytest.raises(DatabaseError) as info:
        db.query("SELECT * FROM x")
    assert "secret_tbl" not in str(info.value)


def test_dead_connection_reconnects_before_query(monkeypatch):
    db, made = make_db(monkeypatch, FakeConn(), FakeConn())
    db.query("SELECT 1")
    made[0].alive = False
    assert db.query("SELECT 2") == [{"ok": 1}]
    assert len(made) == 2 and made[0].closed
    assert "SELECT 2" not in made[0].executed


def test_connect_failure_hides_host():
    db = Database(DBConfig(host="10.0.0.9", port=1, user="u", password="pw", database="finance_db"), connect_timeout=1)
    with pytest.raises(DatabaseError) as info:
        db.query("SELECT 1")
    assert "10.0.0.9" not in str(info.value)
    assert "finance_db" in str(info.value)


def test_secrets_not_in_repr():
    assert "pw" not in repr(DBConfig(password="pw"))
    text = repr(LLMConfig(api_key="sk-ant-xyz", auth_token="ollama-secret-77"))
    assert "sk-ant-xyz" not in text and "ollama-secret-77" not in text
