"""도구가 공유하는 런타임 — KIS 클라이언트, DB, 리스크, 저널을 한 덩어리로 묶는다."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from agent.config import Settings
from agent.core.journal import Journal
from agent.core.risk import AccountSnapshot, RiskEngine
from agent.data.db import Database, DatabaseError
from agent.data.repository import MarketRepository
from agent.errors import AgentError
from agent.kis.account import AccountAPI
from agent.kis.client import KISClient
from agent.kis.orders import OrderAPI
from agent.kis.quotes import QuoteAPI
from agent.timeutil import now_kst

logger = logging.getLogger("agent.tools.context")

#: 계좌 스냅샷 캐시 수명(초). 리스크 검사마다 잔고를 다시 긁으면 유량이 금방 마른다.
#: 너무 길면 한도 검사가 낡은 값을 보므로, 짧게 잡고 경고로 알린다.
SNAPSHOT_TTL_SEC = 15.0


@dataclass
class ToolContext:
    settings: Settings
    quotes: QuoteAPI
    account: AccountAPI
    orders: OrderAPI
    repo: MarketRepository
    risk: RiskEngine
    journal: Journal
    _snapshot: AccountSnapshot | None = None
    _snapshot_at: float = 0.0

    # ── 계좌 스냅샷 ──

    def snapshot(self, *, force: bool = False) -> AccountSnapshot | None:
        """리스크 검사용 계좌 상태. 조회 실패 시 None (한도 검사 불가로 처리된다)."""
        now = time.monotonic()
        if not force and self._snapshot is not None and now - self._snapshot_at < SNAPSHOT_TTL_SEC:
            return self._snapshot
        try:
            balance = self.account.balance()
            today_buy = self.account.today_buy_amount()
        except AgentError as exc:
            logger.error("계좌 스냅샷 조회 실패: %s", exc)
            self.journal.write("snapshot_failed", {"error": str(exc)})
            return None
        self._snapshot = AccountSnapshot(
            orderable_cash=balance["orderable_cash"] or balance["cash"],
            holdings=balance["holdings"],
            today_buy_amount=today_buy,
            today_pnl_pct=balance["today_pnl_pct"],
            fetched_at=now_kst(),
        )
        self._snapshot_at = now
        return self._snapshot

    def invalidate_snapshot(self) -> None:
        self._snapshot = None
        self._snapshot_at = 0.0

    @property
    def db_available(self) -> bool:
        return self.repo.available


def build_context(
    settings: Settings,
    journal: Journal,
    *,
    client: KISClient | None = None,
    database: Database | None = None,
) -> ToolContext:
    """설정 하나로 전체 런타임을 조립한다. 테스트는 client/database 를 갈아 끼운다."""
    kis = client or KISClient(settings)
    db = database if database is not None else Database(settings.db)
    risk = RiskEngine(settings.risk)
    repo = MarketRepository(db)

    if db.configured:
        if not db.ping():
            logger.warning(
                "finance_db(%s:%s) 에 붙지 못했다 — DB 도구는 오류를 돌려준다",
                settings.db.host,
                settings.db.port,
            )
    else:
        logger.info("DB 설정이 없다 — 과거 데이터 도구는 비활성")

    return ToolContext(
        settings=settings,
        quotes=QuoteAPI(kis),
        account=AccountAPI(kis),
        orders=OrderAPI(kis, risk, journal=journal),
        repo=repo,
        risk=risk,
        journal=journal,
    )


def require_db(ctx: ToolContext) -> None:
    if not ctx.db_available:
        raise DatabaseError(
            "finance_db 설정이 없어 과거 데이터를 조회할 수 없다 (.env 의 DB_* 확인)"
        )
