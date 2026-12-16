"""검색 화면 — HTS 의 [조건검색]·[신호검색] 을 DB(일 배치) 위에 옮긴 것.

조건검색: "지금 이 상태인 종목"         → agent/data/hts_conditions.py
신호검색: "이 사건이 일어난 종목·날짜"  → agent/data/hts_signals.py (차트 화살표 포함)

SQL 안전 — 조건·신호의 SQL 조각은 각 엔진의 카탈로그에만 있다. 화면(또는 모델)이 보내는 것은
카탈로그 id 와 파라미터 값뿐이고, 값은 바인딩 파라미터로만 들어간다. 모르는 id·값은 거부한다.

데이터는 장 마감 후 배치로 적재된다. 결과는 **기준일 종가 기준** 이며 장중 실시간이 아니다.
장중 실시간 조건검색은 HTS 에 저장한 조건식을 KIS API 로 돌리는 쪽(QuoteAPI.condition_*)이다.
"""
from __future__ import annotations

import threading

from agent.data import hts_conditions, hts_signals
from agent.data.db import DatabaseError
from agent.data.hts_conditions import ScanError
from agent.data.repository import MarketRepository, _is_etf_name

SIGNALS = hts_signals.SIGNALS


def catalog() -> dict:
    """화면이 조건 트리·신호 트리를 그리는 데 쓰는 목록 (SQL 은 내보내지 않는다)."""
    return {**hts_conditions.catalog(), **hts_signals.catalog(), "markets": ["ALL", "KOSPI", "KOSDAQ"]}


class Scanner:
    """조건검색·신호검색 실행기. N봉 신고·신저가(창 함수 스캔)는 비싸서 기간별로 캐시한다."""

    def __init__(self, repo: MarketRepository):
        self.repo = repo
        self._extreme_cache: dict[tuple, list] = {}
        self._lock = threading.Lock()

    @property
    def db(self):
        return self.repo.db

    def _require_db(self) -> None:
        if not self.repo.available:
            raise ScanError("DB 가 설정돼 있지 않다 — 조건·신호 검색은 finance_db 가 필요하다")

    def _request(self, request) -> dict:
        self._require_db()
        if not isinstance(request, dict):
            raise ScanError("요청은 객체여야 한다")
        return request

    def conditions(self, request: dict) -> dict:
        """HTS [0150] 조건검색 — items·expression·target·universe·shift."""
        return hts_conditions.run(self.repo, self._request(request), is_etf_name=_is_etf_name)

    def signals(self, request: dict) -> dict:
        """신호검색 — signals[{id, params, min_count, exclude}]·ago·window·mode·target."""
        return hts_signals.run(self.repo, self._request(request), is_etf_name=_is_etf_name,
                               cache=self._extreme_cache, lock=self._lock)

    def signal_marks(self, request: dict) -> dict:
        """종목 하나의 신호 발생 봉 (차트 화살표)."""
        return hts_signals.marks(self.repo, self._request(request), cache=self._extreme_cache, lock=self._lock)


__all__ = ["SIGNALS", "DatabaseError", "ScanError", "Scanner", "catalog"]
