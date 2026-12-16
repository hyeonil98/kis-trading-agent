"""finance_db 커넥션 — **읽기 전용**.

이 에이전트는 시세·지표 DB 를 소비만 한다. 쓰기는 배치(trading-api)의 몫이다.
그래서 여기서는 SELECT/WITH 이외의 문장을 거부한다. 방어라기보다 경계선 표시다:
나중에 누가 UPDATE 를 끼워 넣으려 하면 이 지점에서 막힌다.
"""
from __future__ import annotations

import logging
import re
import threading
from collections.abc import Sequence
from typing import Any

from agent.config import DBConfig
from agent.errors import AgentError

logger = logging.getLogger("agent.db")

_READ_ONLY = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|replace|drop|truncate|alter|create|grant|call)\b", re.IGNORECASE
)


#: 클라이언트 read_timeout(초). 이보다 오래 기다리지 않는다.
READ_TIMEOUT_SEC = 30
#: 서버 쪽 SELECT 실행 시간 상한(ms). 클라이언트가 끊겨도 MySQL 은 쿼리를 계속 돌리므로
#: 서버에서도 끊어야 공유 DB 에 고아 쿼리가 쌓이지 않는다. read_timeout 보다 조금 짧게.
MAX_EXECUTION_MS = 25_000


def _is_timeout(exc: Exception) -> bool:
    """서버 실행 시간 상한(MySQL 3024 / MariaDB 1969) 또는 클라이언트 read_timeout."""
    code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
    return code in (3024, 1969) or "timed out" in str(exc).lower()


class DatabaseError(AgentError):
    """DB 접속·질의 실패."""


class Database:
    """커넥션 1개를 재사용한다. 끊긴 커넥션은 질의를 보내기 **전에** 다시 붙는다."""

    def __init__(self, config: DBConfig, *, connect_timeout: int = 8):
        self.config = config
        self.connect_timeout = connect_timeout
        self._conn = None
        self._lock = threading.Lock()

    def _limit_execution(self, conn) -> None:
        """세션에 SELECT 실행 시간 상한을 건다. MySQL 5.7.8+ 는 max_execution_time,
        MariaDB 는 max_statement_time(초). 둘 다 안 되면 경고만 남긴다."""
        for stmt in (
            f"SET SESSION max_execution_time = {MAX_EXECUTION_MS}",
            f"SET SESSION max_statement_time = {MAX_EXECUTION_MS / 1000:g}",
        ):
            try:
                with conn.cursor() as cur:
                    cur.execute(stmt)
                return
            except Exception:  # noqa: BLE001 - 서버 종류에 따라 없는 변수다
                continue
        logger.warning("DB 서버 쪽 실행 시간 상한을 걸지 못했다 — read_timeout 만 적용된다")

    @property
    def configured(self) -> bool:
        return self.config.configured

    def _connect(self):
        try:
            import pymysql  # noqa: PLC0415 - 선택적 의존성
        except ImportError as exc:  # pragma: no cover
            raise DatabaseError("PyMySQL 이 설치되지 않았다 (pip install PyMySQL)") from exc

        if not self.configured:
            raise DatabaseError("DB 설정이 비어 있다 (.env 의 DB_HOST/DB_USER/DB_NAME 확인)")
        try:
            conn = pymysql.connect(
                host=self.config.host,
                port=self.config.port,
                user=self.config.user,
                password=self.config.password,
                database=self.config.database,
                charset="utf8mb4",
                cursorclass=pymysql.cursors.DictCursor,
                connect_timeout=self.connect_timeout,
                read_timeout=READ_TIMEOUT_SEC,
                autocommit=True,
            )
        except Exception as exc:  # pymysql 예외 종류가 많다
            # 상세(호스트·드라이버 메시지)는 로그에만. 화면·모델에는 원인 범주만 준다.
            logger.warning(
                "DB 접속 실패 %s:%s/%s: %s",
                self.config.host, self.config.port, self.config.database, exc,
            )
            raise DatabaseError(
                f"{self.config.database} 접속 실패 — DB 서버가 켜져 있는지, .env 의 DB_* 설정을 확인할 것"
            ) from exc
        self._limit_execution(conn)
        return conn

    def _ensure_conn(self):
        """살아 있는 커넥션. 오래 놀아 끊긴 커넥션은 여기서(질의 전에) 다시 붙는다."""
        if self._conn is not None:
            try:
                self._conn.ping(reconnect=False)
            except Exception:  # noqa: BLE001 - 끊겼으면 새로 붙는다
                self.close()
        if self._conn is None:
            self._conn = self._connect()
        return self._conn

    def query(self, sql: str, params: Sequence[Any] | None = None, *, limit: int = 500) -> list[dict]:
        """SELECT 전용. 결과는 limit 건까지만 돌려준다.

        질의는 **재시도하지 않는다.** 시간 초과로 실패한 무거운 쿼리를 다시 보내면 서버에
        같은 쿼리가 두 개 돈다. 끊긴 커넥션 복구는 보내기 전에 `_ensure_conn` 이 한다.
        """
        if not _READ_ONLY.match(sql) or _FORBIDDEN.search(sql):
            raise DatabaseError("읽기 전용 커넥션이다 — SELECT/WITH 만 허용한다")

        with self._lock:
            conn = self._ensure_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(sql, tuple(params or ()))
                    rows = cur.fetchmany(limit)
                return [dict(row) for row in rows]
            except Exception as exc:
                self.close()
                logger.warning("DB 질의 실패: %s", exc)
                if _is_timeout(exc):
                    raise DatabaseError(
                        "DB 질의가 시간 제한을 넘었다 — 조건을 줄이거나 기간을 좁힐 것"
                    ) from exc
                raise DatabaseError("DB 질의 실패 — 자세한 내용은 앱 로그를 볼 것") from exc

    def query_one(self, sql: str, params: Sequence[Any] | None = None) -> dict | None:
        rows = self.query(sql, params, limit=1)
        return rows[0] if rows else None

    def ping(self) -> bool:
        try:
            return bool(self.query_one("SELECT 1 AS ok"))
        except DatabaseError:
            return False

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001 - 닫는 중 오류는 무시한다
                pass
            self._conn = None

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()
