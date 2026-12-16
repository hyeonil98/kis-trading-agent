"""조건검색·신호검색 (agent/data/scan.py, /api/scan/*, QuoteAPI.condition_*).

핵심 계약:
  · SQL 조각은 카탈로그에만 있다 — 요청은 id 와 값만 보내고, 값은 바인딩 파라미터로만 들어간다
  · 모르는 id·선택지·잘못된 범위는 조용히 버리지 않고 거부한다
  · 신호검색은 필요한 테이블만 조인하고, 52주 신고/신저가는 기준일별로 캐시한다
"""
from __future__ import annotations

# test_web 의 `service` 픽스처를 가져와 쓴다 — 테스트 인자 이름이 같은 것은 pytest 주입 방식이다.
# ruff: noqa: F811
import json
from dataclasses import replace

import pytest

from agent.data.scan import SIGNALS, catalog
from tests.conftest import FakeResponse

pytest.importorskip("flask")
from tests.test_web import ApiClient, _app_with_service, service  # noqa: E402,F401

# ── 카탈로그 ──


def test_catalog_exposes_ids_not_sql():
    text = json.dumps(catalog(), ensure_ascii=False)
    for needle in ("SELECT", "stck_clpr", "tb_", "LAG(", "sma_"):
        assert needle not in text, f"카탈로그에 SQL 이 샌다: {needle}"
    assert {s["id"] for s in catalog()["signals"]} == set(SIGNALS)


# 조건검색 → tests/test_hts_conditions.py · 신호검색 → tests/test_hts_signals.py


# ── KIS 조건검색 (HTS 저장 조건식) ──


def test_condition_list_empty_is_not_an_error(client):
    from agent.kis.quotes import QuoteAPI

    client._session.responses.append(FakeResponse(
        {"rt_cd": "1", "msg_cd": "MCA05762", "msg1": "조회가 계속 됩니다. (다음을 누르십시오.)", "output2": []}
    ))
    out = QuoteAPI(client).condition_list("tester")
    assert out["items"] == [] and "조회" in out["message"]
    call = client._session.calls[0]
    assert call["headers"]["tr_id"] == "HHKST03900300" and call["params"] == {"user_id": "tester"}


def test_condition_result_parses_rows(client):
    from agent.kis.quotes import QuoteAPI

    client._session.responses.append(FakeResponse({"rt_cd": "0", "msg1": "정상", "output2": [
        {"code": "005930", "name": "삼성전자", "price": "70000", "daebi": "1000", "chgrate": "1.45",
         "acml_vol": "123", "high52": "80000", "low52": "50000"},
        {"code": "", "name": "빈 행"},
    ]}))
    out = QuoteAPI(client).condition_result("tester", "0")
    assert out["results"] == [{"ticker": "005930", "name": "삼성전자", "close": 70000, "change": 1000,
                               "change_pct": 1.45, "volume": 123, "high52": 80000, "low52": 50000}]
    assert client._session.calls[0]["params"] == {"user_id": "tester", "seq": "0"}


# ── 라우트 ──


def test_scan_routes(service):
    svc, session = service()
    app = _app_with_service(svc)
    with ApiClient(app) as client:
        cat = client.get("/api/scan/catalog").get_json()
        assert cat["db"] is False and cat["hts"] == {"configured": True, "paper": False}
        assert client.post("/api/scan/conditions", data="x").status_code == 422, "JSON 만"
        res = client.post("/api/scan/conditions", json={"items": [{"id": "price", "params": {"range": {"min": 1}}}]})
        assert res.status_code == 422 and "DB" in res.get_json()["detail"]
        res = client.post("/api/scan/signals", json={"signals": [{"id": "macd_sig"}]})
        assert res.status_code == 422 and "DB" in res.get_json()["detail"]
        assert client.post("/api/scan/signal-marks", data="x").status_code == 422, "JSON 만"
        assert client.get("/api/scan/hts/abc").status_code == 422
        session.responses.append(FakeResponse({"rt_cd": "0", "output2": [
            {"seq": "0", "grp_nm": "기본", "condition_nm": "돌파"}]}))
        assert client.get("/api/scan/hts").get_json()["items"] == [{"seq": "0", "group": "기본", "name": "돌파"}]


def test_hts_routes_refuse_without_id_or_on_paper(service, settings):
    for override, message in ((replace(settings, hts_id=""), "HTS ID"), (replace(settings, kis_env="paper"), "모의")):
        svc, session = service(settings_override=override)
        with ApiClient(_app_with_service(svc)) as client:
            res = client.get("/api/scan/hts")
            assert res.status_code == 422 and message in res.get_json()["detail"]
            assert session.calls == [], "KIS 를 부르지 않는다"
