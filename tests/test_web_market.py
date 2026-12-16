"""차트 화면용 조회 API (agent/web/market.py + /api/market/*)."""
# test_web 의 `service` 픽스처를 가져와 쓴다 — 테스트 인자 이름이 같은 것은 pytest 주입 방식이다.
# ruff: noqa: F811
from __future__ import annotations

import pytest

from agent.web.market import (
    MarketError,
    MarketService,
    aggregate,
    normalize,
    rank_matches,
    valid_ticker,
)
from tests.conftest import ok

pytest.importorskip("flask")
from tests.test_web import ApiClient, _app_with_service, service  # noqa: E402,F401


def _day(d, o, h, low, c, v=10):
    return {"date": d, "open": o, "high": h, "low": low, "close": c, "volume": v}


def test_normalize_sorts_drops_bad_and_dedups():
    rows = normalize([
        _day("2026-12-02", 10, 12, 9, 11),
        _day("20261201", 0, 0, 0, 10),          # 시가·고저 없음 → 종가로 채움
        {"date": "", "close": 5},               # 날짜 없음 → 버림
        _day("20261203", 1, 1, 1, 0),           # 종가 0 → 버림
        {**_day("20261204", 1, 2, 1, 2), "time": "90100"},
        {**_day("20261204", 1, 2, 1, 3), "time": "090100"},  # 겹치는 분봉 → 뒤의 것
    ])
    assert [r["date"] for r in rows] == ["20261201", "20261202", "20261204"]
    assert rows[0]["open"] == rows[0]["high"] == 10
    assert rows[-1]["time"] == "090100" and rows[-1]["close"] == 3


def test_aggregate_weekly_and_monthly():
    days = normalize([
        _day("20261130", 10, 15, 9, 12, 1),   # 월
        _day("20261201", 12, 20, 11, 18, 2),  # 화 (같은 주, 다른 달)
        _day("20261207", 18, 19, 5, 6, 4),    # 다음 주
    ])
    weeks = aggregate(days, "W")
    assert len(weeks) == 2
    assert weeks[0] == {"date": "20261201", "open": 10, "high": 20, "low": 9, "close": 18, "volume": 3}
    months = aggregate(days, "M")
    assert [m["date"] for m in months] == ["20261130", "20261207"]
    assert months[1]["open"] == 12 and months[1]["low"] == 5 and months[1]["volume"] == 6


def test_valid_ticker():
    assert valid_ticker(" 005930 ") == "005930"
    for bad in ("", "5930", "0059300", "삼성전자", None):
        with pytest.raises(MarketError):
            valid_ticker(bad)


def test_candles_route_daily_falls_back_to_kis_without_db(service):
    kis = ok({"output1": {"hts_kor_isnm": "삼성전자"}, "output2": [
        {"stck_bsop_date": f"202612{d:02d}", "stck_oprc": "100", "stck_hgpr": "110",
         "stck_lwpr": "90", "stck_clpr": str(100 + d), "acml_vol": "5"} for d in range(1, 6)
    ]})
    svc, session = service(responses=[kis])
    with ApiClient(_app_with_service(svc)) as client:
        res = client.get("/api/market/candles", params={"ticker": "005930", "period": "D"})
    body = res.get_json()
    assert res.status_code == 200
    assert body["name"] == "삼성전자" and body["source"] == "KIS 기간별시세"
    assert [c["close"] for c in body["candles"]] == [101, 102, 103, 104, 105]
    assert all("order" not in c["url"] for c in session.calls), "조회 전용이어야 한다"


def test_candles_route_validates(service):
    svc, _ = service()
    with ApiClient(_app_with_service(svc)) as client:
        assert client.get("/api/market/candles", params={"ticker": "삼성"}).status_code == 422
        assert client.get("/api/market/candles", params={"ticker": "005930", "period": "Y"}).status_code == 422
        assert client.get("/api/market/candles", params={"ticker": "005930", "days": "x"}).status_code == 422


def test_snapshot_partial_failure_keeps_other_sections(service):
    from tests.conftest import FakeResponse

    svc, _ = service(responses=[
        ok({"output": {"stck_prpr": "72300", "prdy_ctrt": "1.25"}}),
        FakeResponse("boom", 500),                       # 호가 실패
        ok({"output": [{"stck_bsop_date": "20261216", "frgn_ntby_qty": "10"}]}),
    ])
    with ApiClient(_app_with_service(svc)) as client:
        body = client.get("/api/market/snapshot", params={"ticker": "005930"}).get_json()
    assert body["quote"]["price"] == 72300
    assert body["orderbook"] is None and "orderbook" in body["errors"]
    assert body["investor"]["rows"][0]["foreign_qty"] == 10


def test_search_without_db_accepts_code_only(service):
    svc, _ = service()
    m = MarketService(svc.context)
    assert m.search("005930") == [{"ticker": "005930", "name": "", "market": ""}]
    assert m.search("삼성") == []


def test_rank_matches_prefers_exact_then_prefix_then_short():
    rows = [
        {"ticker": "448330", "name": "KODEX 삼성전자채권혼합"},
        {"ticker": "009150", "name": "삼성전기"},
        {"ticker": "005935", "name": "삼성전자우"},
        {"ticker": "005930", "name": "삼성전자"},
    ]
    assert [r["name"] for r in rank_matches(rows, "삼성전")] == ["삼성전기", "삼성전자", "삼성전자우", "KODEX 삼성전자채권혼합"]
    assert rank_matches(rows, "삼성전자")[0]["ticker"] == "005930"
    assert rank_matches(rows, "005935")[0]["name"] == "삼성전자우"


class _Quotes:
    """분봉 페이지를 시각 기준으로 돌려주는 대역."""

    def __init__(self, pages):
        self.pages, self.hours = pages, []

    def minute_chart(self, code, hour=None):
        self.hours.append(hour)
        return {"candles": self.pages.pop(0) if self.pages else []}


def _bars(times, vol=10):
    return [{"date": "20261216", "time": t, "open": 1, "high": 1, "low": 1, "close": 1, "volume": vol} for t in times]


def test_minutes_after_close_start_from_session_close_and_drop_empty_bars(service):
    svc, _ = service()
    m = MarketService(svc.context)
    q = _Quotes([_bars(["152900", "153000"]) + _bars(["200800"], vol=0), _bars(["090000", "090100"])])
    m.ctx = type("C", (), {"quotes": q, "db_available": False})()
    rows = m._minutes("005930", now="220700")
    assert q.hours[0] == "153000", "장 마감 뒤에는 15:30 부터 거슬러 받는다"
    assert q.hours[1] == "152800", "다음 페이지는 가장 이른 봉(15:29)의 1분 전부터"
    assert [r["time"] for r in rows] == ["090000", "090100", "152900", "153000"], "빈 봉은 버린다"


def test_minutes_during_session_start_from_now(service):
    svc, _ = service()
    m = MarketService(svc.context)
    q = _Quotes([_bars(["090000"])])
    m.ctx = type("C", (), {"quotes": q, "db_available": False})()
    m._minutes("005930", now="101500")
    assert q.hours[0] is None, "장중에는 현재 시각 기준 (hour=None)"
