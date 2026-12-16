"""웹 API (Flask) — 라우트와 SSE 스트림.

실제 KIS·LLM 은 부르지 않는다. MockProvider + 가짜 세션으로 서버를 띄우고
(1) 상태/잔고/저널 라우트, (2) SSE 가 저널 흐름을 그대로 중계하는지,
(3) 주문 도구가 웹에서 기본 거부되는지를 고정한다.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

flask = pytest.importorskip("flask")

from agent.core.risk import RiskEngine  # noqa: E402
from agent.data.repository import MarketRepository  # noqa: E402
from agent.kis.account import AccountAPI  # noqa: E402
from agent.kis.client import KISClient, TokenStore  # noqa: E402
from agent.kis.orders import OrderAPI  # noqa: E402
from agent.kis.quotes import QuoteAPI  # noqa: E402
from agent.llm.mock import MockProvider  # noqa: E402
from agent.tools.catalog import build_registry  # noqa: E402
from agent.tools.context import ToolContext  # noqa: E402
from agent.web.server import AgentService  # noqa: E402
from tests.conftest import FakeSession, ok  # noqa: E402
from tests.test_repository import FakeDB  # noqa: E402
from tests.test_tools_catalog import BALANCE_PAYLOAD, ORDERS_PAYLOAD  # noqa: E402


@pytest.fixture
def service(settings, tmp_path, monkeypatch):
    """AgentService 를 가짜 KIS/DB/LLM 으로 조립한다."""

    def build(*, script=None, allow_orders=False, responses=None, db=None,
              settings_override=None):
        cfg = settings_override or settings
        session = FakeSession(list(responses or []))
        store = TokenStore("real", base_dir=tmp_path / "kis")
        store.save("tok", "2099-01-01 00:00:00")
        client = KISClient(cfg, session=session, token_store=store)
        risk = RiskEngine(cfg.risk)

        svc = AgentService.__new__(AgentService)  # __init__ 은 실 KIS/DB 를 붙인다
        svc.settings = cfg
        svc.allow_order_tools = allow_orders
        svc.run_id = "web-test"
        from agent.core.journal import Journal

        svc.journal = Journal(tmp_path / "logs", run_id="web-test")
        svc.context = ToolContext(
            settings=cfg,
            quotes=QuoteAPI(client),
            account=AccountAPI(client),
            orders=OrderAPI(client, risk, journal=svc.journal),
            repo=MarketRepository(db if db is not None else FakeDB([], configured=False)),
            risk=risk,
            journal=svc.journal,
        )
        svc.registry = build_registry(svc.context)
        svc.history = []
        import threading

        svc._busy = threading.Lock()
        # 공급자는 스크립트로 고정한다 (네트워크 없음)
        svc._agent = lambda name, on_delta=None, on_tool_result=None: _agent_with(
            svc, MockProvider(script or []), on_delta, on_tool_result
        )
        return svc, session

    return build


def _agent_with(svc, provider, on_delta=None, on_tool_result=None):
    from agent.core.agent import TradingAgent

    return TradingAgent(
        svc.settings,
        provider,
        svc.registry,
        svc.journal,
        svc.context,
        approval_hook=svc._approve,
        on_delta=on_delta,
        on_tool_result=on_tool_result,
    )


def _app_with_service(svc, **kwargs):
    """create_app 과 같은 라우트를, 주어진 서비스로 묶는다."""
    import agent.web.server as web

    original = web.AgentService
    try:
        web.AgentService = lambda *_a, **_kw: svc  # type: ignore[assignment]
        return web.create_app(svc.settings, **kwargs)
    finally:
        web.AgentService = original


class ApiClient:
    """Flask 테스트 클라이언트를 기존 테스트가 쓰던 모양으로 감싼다.

    `ask()` 는 프런트와 똑같이 JSON POST 로 에이전트를 부른다.
    """

    def __init__(self, app):
        self._client = app.test_client()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, params=None):
        if params is None:
            return self._client.get(url)
        return self._client.get(url, query_string=params)

    def post(self, url, **kwargs):
        return self._client.post(url, **kwargs)

    def ask(self, **body):
        res = self._client.post("/api/ask", json=body)
        res.get_data()  # 스트림을 끝까지 읽는다 (브라우저처럼 — 그래야 에이전트가 끝난다)
        return res


def sse_events(response) -> list[tuple[str, dict]]:
    """SSE 본문을 (event, data) 목록으로."""
    out: list[tuple[str, dict]] = []
    name = None
    for line in response.get_data(as_text=True).splitlines():
        if line.startswith("event: "):
            name = line[7:].strip()
        elif line.startswith("data: ") and name:
            out.append((name, json.loads(line[6:])))
            name = None
    return out


# ── 라우트 ──


def test_api_server_serves_no_html(service):
    """화면은 별도 서비스(frontend/)다. API 서버는 HTML 을 주지 않는다."""
    svc, _ = service()
    with ApiClient(_app_with_service(svc)) as client:
        assert client.get("/").status_code == 404
        assert client.get("/static/ds-system.css").status_code == 404
        health = client.get("/api/health")
    assert health.status_code == 200 and health.get_json()["ok"] is True


def test_api_errors_are_json(service, monkeypatch):
    """화면은 오류도 {"detail"} 로 읽는다 — 없는 경로·메서드·예상 못 한 예외도 HTML 이 아니다."""
    svc, _ = service()
    app = _app_with_service(svc)
    with ApiClient(app) as client:
        missing = client.get("/api/nope")
        wrong = client.get("/api/ask")
        assert client.get("/").status_code == 404
    assert missing.status_code == 404 and missing.get_json() == {"detail": "없는 API 경로"}
    assert wrong.status_code == 405 and "메서드" in wrong.get_json()["detail"]
    monkeypatch.setattr(svc, "status", lambda: 1 / 0)
    with ApiClient(app) as client:
        boom = client.get("/api/status")
    assert boom.status_code == 500 and "ZeroDivisionError" in boom.get_json()["detail"]


def test_ask_requires_json_post(service):
    """GET 이나 폼 전송으로는 에이전트를 실행할 수 없다 (CSRF·링크 실행 방지)."""
    svc, _ = service(script=[{"text": "ok"}])
    with ApiClient(_app_with_service(svc)) as client:
        assert client.get("/api/ask", params={"q": "x"}).status_code == 405
        form = client.post("/api/ask", data={"q": "x"})
        assert form.status_code == 415
    assert svc.history == [], "거부된 요청이 에이전트를 돌리면 안 된다"


def test_cors_only_for_configured_origins(service):
    svc, _ = service()
    app = _app_with_service(svc, cors_origins=["http://127.0.0.1:5173"])
    with ApiClient(app) as client:
        ok_res = client._client.get("/api/health", headers={"Origin": "http://127.0.0.1:5173"})
        bad_res = client._client.get("/api/health", headers={"Origin": "https://evil.example"})
        pre = client._client.options(
            "/api/ask",
            headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "POST"},
        )
    assert ok_res.headers["Access-Control-Allow-Origin"] == "http://127.0.0.1:5173"
    assert "Access-Control-Allow-Origin" not in bad_res.headers
    assert pre.status_code in (200, 204) and "POST" in pre.headers["Access-Control-Allow-Methods"]


def test_cors_wildcard_is_ignored(service):
    svc, _ = service()
    app = _app_with_service(svc, cors_origins=["*"])
    with ApiClient(app) as client:
        res = client._client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in res.headers


def test_status_reports_gates_and_tools(service):
    svc, _ = service()
    with ApiClient(_app_with_service(svc)) as client:
        body = client.get("/api/status").get_json()
    assert body["orders_enabled"] is False
    assert body["dry_run"] is True
    assert body["web"]["order_tools_allowed"] is False
    assert body["llm"]["provider"] == "mock"
    names = [t["name"] for t in body["tools"]]
    assert "place_order" in names
    mutating = {t["name"] for t in body["tools"] if t["mutating"]}
    assert mutating == {"place_order", "cancel_order"}
    assert "12345678" not in json.dumps(body, ensure_ascii=False)


def test_balance_route(service):
    svc, _ = service(responses=[BALANCE_PAYLOAD])
    with ApiClient(_app_with_service(svc)) as client:
        body = client.get("/api/balance").get_json()
    assert body["cash"] == 2_000_000
    assert body["holdings"][0]["ticker"] == "005930"


def test_balance_failure_is_503(service):
    from tests.conftest import FakeResponse

    svc, _ = service(responses=[FakeResponse("boom", 500)])
    with ApiClient(_app_with_service(svc)) as client:
        res = client.get("/api/balance")
    assert res.status_code == 503
    assert "HTTP 500" in res.get_json()["detail"]


def test_journal_route_counts_events(service):
    svc, _ = service()
    svc.journal.write("note", {"topic": "메모"})
    svc.journal.write("tool_call", {"tool": "get_price", "ok": True})
    with ApiClient(_app_with_service(svc)) as client:
        body = client.get("/api/journal").get_json()
    assert body["count"] >= 2
    assert body["counts"]["note"] == 1
    assert body["rows"][0]["event"] == "tool_call", "최근 것이 위로 와야 한다"


def test_journal_rejects_bad_date(service):
    svc, _ = service()
    with ApiClient(_app_with_service(svc)) as client:
        assert client.get("/api/journal?date=2026-12-09").status_code == 422


def test_reset_clears_history(service):
    svc, _ = service()
    svc.history = [{"role": "user", "content": "hi"}]
    with ApiClient(_app_with_service(svc)) as client:
        body = client.post("/api/reset", json={}).get_json()
    assert body["dropped_messages"] == 1
    assert svc.history == []


def test_reset_rejects_form_post(service):
    """폼 POST(simple request)로는 대화를 지울 수 없다 — 다른 사이트의 CSRF 차단."""
    svc, _ = service()
    svc.history = [{"role": "user", "content": "hi"}]
    with ApiClient(_app_with_service(svc)) as client:
        res = client.post("/api/reset", data={"x": "1"})
    assert res.status_code == 415
    assert svc.history != []


def test_candles_rejects_unicode_digits(service):
    svc, _ = service()
    with ApiClient(_app_with_service(svc)) as client:
        assert client.get("/api/market/candles?ticker=005930&days=%C2%B2").status_code == 422


# ── SSE ──


def test_ask_streams_tools_then_answer(service):
    script = [
        {"tools": [{"name": "get_price", "input": {"ticker": "005930"}}]},
        {"text": "186,200원이다."},
    ]
    svc, _ = service(script=script, responses=[ok({"output": {"stck_prpr": "186200"}})])
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "삼성전자 얼마야?", "max_steps": 4})
    assert res.status_code == 200
    events = sse_events(res)
    kinds = [name for name, _ in events]
    assert kinds[0] == "start"
    assert kinds[-1] == "answer"

    tool_rows = [d for n, d in events if n == "journal" and d["event"] == "tool_call"]
    assert tool_rows and tool_rows[0]["tool"] == "get_price"
    assert tool_rows[0]["ok"] is True

    answer = events[-1][1]
    assert answer["answer"] == "186,200원이다."
    assert answer["steps"] == 2
    assert answer["invocations"][0]["name"] == "get_price"
    assert "도구 1회" in answer["summary"]


def test_ask_keeps_history_between_requests(service):
    svc, _ = service(script=[{"text": "첫 답"}])
    with ApiClient(_app_with_service(svc)) as client:
        client.ask(**{"q": "첫 질문"})
    assert len(svc.history) == 2  # user + assistant
    assert svc.history[0]["role"] == "user"


def test_ask_streams_llm_text_and_thinking(service):
    script = [{"text": "확인하겠다", "thinking": "현재가부터 보자",
               "tools": [{"name": "get_market_status", "input": {}}]},
              {"text": "끝"}]
    svc, _ = service(script=script)
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "상태 확인"})
    turns = [d for n, d in sse_events(res) if n == "journal" and d["event"] == "llm_turn"]
    assert turns[0]["thinking"] == "현재가부터 보자"
    assert turns[0]["text"] == "확인하겠다"


def test_ask_streams_model_deltas_before_turn_is_journaled(service):
    script = [{"text": "확인하겠다", "thinking": "현재가부터 보자",
               "tools": [{"name": "get_market_status", "input": {}}]},
              {"text": "끝"}]
    svc, _ = service(script=script)
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "상태 확인"})
    events = sse_events(res)
    deltas = [d for n, d in events if n == "delta"]
    assert "".join(d["text"] for d in deltas if d["kind"] == "thinking") == "현재가부터 보자"
    assert "".join(d["text"] for d in deltas if d["kind"] == "text") == "확인하겠다끝"
    # 첫 조각은 그 턴의 llm_turn 저널보다 먼저 도착한다.
    names = [n for n, _ in events]
    first_turn = next(i for i, (n, d) in enumerate(events) if n == "journal" and d["event"] == "llm_turn")
    assert names.index("delta") < first_turn


def test_ask_reports_tool_failure_without_dying(service):
    script = [
        {"tools": [{"name": "get_indicators", "input": {"ticker": "999999"}}]},
        {"text": "지표가 없다고 한다."},
    ]
    svc, _ = service(script=script, db=FakeDB([[]]))
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "지표 알려줘"})
    events = sse_events(res)
    failed = [d for n, d in events if n == "journal" and d.get("ok") is False]
    assert failed, "실패한 도구도 중계돼야 한다"
    assert events[-1][0] == "answer"


ORDER_SCRIPT = [
    {
        "tools": [
            {
                "name": "place_order",
                "input": {
                    "side": "BUY", "ticker": "005930", "qty": 1,
                    "price": 100000, "reason": "웹 테스트",
                },
            }
        ]
    },
    {"text": "정리했다."},
]


def test_live_order_denied_in_web_without_flag(service, settings):
    """.env 가 실주문이면 --allow-orders 없이는 훅이 막는다 (전송이 가능한 유일한 상태)."""
    live = replace(settings, allow_orders=True, dry_run=False)
    svc, session = service(script=ORDER_SCRIPT, allow_orders=False, settings_override=live)
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "매수해줘"})
    events = sse_events(res)
    denied = [d for n, d in events if n == "journal" and d["event"] == "tool_denied"]
    assert denied and denied[0]["tool"] == "place_order"
    assert all("order-cash" not in call["url"] for call in session.calls)


def test_dry_run_order_passes_hook_and_is_journaled(service, settings):
    """DRY_RUN 은 전송이 불가능하므로 훅을 통과시켜 리스크 판단을 화면에서 보게 한다."""
    dry = replace(settings, allow_orders=True, dry_run=True)
    svc, session = service(
        script=ORDER_SCRIPT, allow_orders=False, settings_override=dry,
        responses=[BALANCE_PAYLOAD, ORDERS_PAYLOAD],
    )
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "매수해줘"})
    events = sse_events(res)
    assert not [d for n, d in events if n == "journal" and d["event"] == "tool_denied"], (
        "DRY-RUN 에서 훅이 막으면 검증 경로를 볼 수 없다"
    )
    # 현금 0원 스냅샷이면 리스크에서, 통과하면 DRY_RUN 에서 기록된다 — 둘 중 하나는 남아야 한다
    recorded = [d for n, d in events if n == "journal"
                and d["event"] in ("order_dry_run", "order_rejected")]
    assert recorded, f"주문 시도가 기록되지 않았다: {[d.get('event') for _, d in events]}"
    assert all("order-cash" not in call["url"] for call in session.calls), "DRY-RUN 인데 전송됐다"


def test_blocked_env_reports_gate_reason_not_hook_reason(service):
    """ALLOW_ORDERS=false 면 훅이 아니라 게이트가 막아야 한다 (사유가 더 정확하다).

    훅을 통과하므로 계좌 스냅샷 조회(읽기 전용)가 먼저 일어난다 — 그래서 잔고 응답이 필요하다.
    """
    svc, session = service(
        script=ORDER_SCRIPT, allow_orders=False,
        responses=[BALANCE_PAYLOAD, ORDERS_PAYLOAD],
    )
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "매수해줘"})
    events = sse_events(res)
    assert [d for n, d in events if n == "journal" and d["event"] == "order_blocked"]
    assert not [d for n, d in events if n == "journal" and d["event"] == "tool_denied"]
    assert all("order-cash" not in call["url"] for call in session.calls)


def test_allow_orders_flag_lets_the_hook_pass(service, settings):
    live = replace(settings, allow_orders=True, dry_run=False)
    svc, _ = service(
        script=ORDER_SCRIPT, allow_orders=True, settings_override=live,
        responses=[BALANCE_PAYLOAD, ORDERS_PAYLOAD],
    )
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "매수해줘"})
    assert not [d for n, d in sse_events(res) if n == "journal" and d["event"] == "tool_denied"]


def test_concurrent_ask_is_rejected(service):
    svc, _ = service(script=[{"text": "ok"}])
    svc._busy.acquire()
    try:
        with ApiClient(_app_with_service(svc)) as client:
            res = client.ask(**{"q": "두 번째 요청"})
        events = sse_events(res)
        assert events[0][0] == "error"
        assert "다른 요청" in events[0][1]["message"]
    finally:
        svc._busy.release()


def test_llm_error_is_streamed_not_raised(service):
    class Exploding:
        name = "boom"

        def complete(self, **_kwargs):
            from agent.errors import LLMError

            raise LLMError("로컬 모델 연결 실패")

    svc, _ = service()
    svc._agent = lambda name, on_delta=None, **_: _agent_with(svc, Exploding(), on_delta)
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "질문"})
    events = sse_events(res)
    assert events[-1][0] == "error"
    assert "연결 실패" in events[-1][1]["message"]


def test_ask_validates_query(service):
    svc, _ = service()
    with ApiClient(_app_with_service(svc)) as client:
        assert client.ask(**{"q": ""}).status_code == 422
        assert client.ask(**{"q": "x", "provider": "gpt"}).status_code == 422
        assert client.ask(**{"q": "x", "max_steps": 99}).status_code == 422


# ── 공급자 교체 ──


def test_service_provider_override_requires_base_url(settings, tmp_path):
    svc = AgentService.__new__(AgentService)
    svc.settings = replace(settings, llm=replace(settings.llm, provider="claude", base_url=""))
    with pytest.raises(Exception, match="OLLAMA_URL"):
        AgentService._agent(svc, "ollama")


# ── 저널 구독 ──


def test_journal_subscribe_and_unsubscribe(tmp_path):
    from agent.core.journal import Journal

    journal = Journal(tmp_path, run_id="r")
    seen: list[str] = []
    stop = journal.subscribe(lambda entry: seen.append(entry["event"]))
    journal.write("a", {})
    stop()
    journal.write("b", {})
    assert seen == ["a"]


def test_journal_observer_exception_does_not_break_write(tmp_path):
    from agent.core.journal import Journal

    journal = Journal(tmp_path, run_id="r")
    journal.subscribe(lambda entry: (_ for _ in ()).throw(RuntimeError("브라우저 끊김")))
    entry = journal.write("note", {"topic": "메모"})
    assert entry["event"] == "note"
    assert journal.entries[-1]["topic"] == "메모"


# ── 차트 ──


def test_ask_streams_chart_from_tool_result(service):
    """도구 결과 원본으로 만든 차트가 answer 전에 chart 이벤트로 온다."""
    from tests.test_repository import FakeDB as _DB  # noqa: F401

    candles = [
        {"stck_bsop_date": f"202612{d:02d}", "stck_oprc": "100", "stck_hgpr": "110",
         "stck_lwpr": "95", "stck_clpr": str(100 + d), "acml_vol": "1000"}
        for d in range(1, 11)
    ]
    script = [
        {"tools": [{"name": "get_minute_chart", "input": {"ticker": "005930"}}]},
        {"text": "흐름은 우상향이다."},
    ]
    payload = ok({"output2": [
        {**c, "stck_cntg_hour": f"09{i:02d}00", "stck_prpr": c["stck_clpr"], "cntg_vol": "10"}
        for i, c in enumerate(candles)
    ]})
    svc, _ = service(script=script, responses=[payload])
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "삼성전자 분봉", "max_steps": 4})
    events = sse_events(res)
    kinds = [name for name, _ in events]
    assert "chart" in kinds
    assert kinds.index("chart") < kinds.index("answer")
    chart = dict(events)["chart"]
    assert chart["type"] == "candle" and chart["source"] == "get_minute_chart"
    assert chart["close"][-1] == 110, "차트 값은 도구 결과 원본이어야 한다"
    assert dict(events)["answer"]["charts"] == 1


def test_ask_backfills_daily_chart_when_only_price_was_checked(service):
    """현재가만 보고 답해도, 그 종목의 일봉 차트가 답변에 붙는다."""
    daily = ok({"output1": {}, "output2": [
        {"stck_bsop_date": f"202612{d:02d}", "stck_oprc": "100", "stck_hgpr": "110",
         "stck_lwpr": "95", "stck_clpr": str(100 + d), "acml_vol": "1000"}
        for d in range(1, 11)
    ]})
    script = [
        {"tools": [{"name": "get_price", "input": {"ticker": "005930"}}]},
        {"text": "186,200원이다."},
    ]
    svc, _ = service(script=script, responses=[ok({"output": {"stck_prpr": "186200"}}), daily])
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "삼성전자 얼마야?", "max_steps": 4})
    charts = [data for name, data in sse_events(res) if name == "chart"]
    assert len(charts) == 1
    assert charts[0]["type"] == "candle" and charts[0]["backfilled"] is True
    assert "005930" in charts[0]["title"]


def test_ask_without_ticker_or_series_emits_no_chart(service):
    svc, _ = service(script=[{"text": "안녕하세요."}])
    with ApiClient(_app_with_service(svc)) as client:
        res = client.ask(**{"q": "안녕", "max_steps": 2})
    assert "chart" not in [name for name, _ in sse_events(res)]


def test_lock_is_held_until_worker_finishes_even_if_browser_leaves(service):
    """탭을 닫아도 에이전트는 계속 돈다 — 그동안 두 번째 요청·초기화가 끼어들면 안 된다."""
    import threading

    gate = threading.Event()
    svc, _ = service(script=[{"text": "ok"}])
    real = svc._agent

    def slow_agent(*a, **k):
        agent = real(*a, **k)
        run = agent.run

        def delayed(*ra, **rk):
            gate.wait(5)
            return run(*ra, **rk)

        agent.run = delayed
        return agent

    svc._agent = slow_agent
    stream = svc.stream_ask("첫 요청", None, None)
    assert next(stream).startswith("event: start")
    stream.close()  # 브라우저가 연결을 끊었다
    assert svc._busy.locked()
    assert svc.reset() is None  # 답변 중에는 기록을 비우지 않는다
    second = list(svc.stream_ask("두 번째", None, None))
    assert "다른 요청" in second[0]
    gate.set()
    for _ in range(100):
        if not svc._busy.locked():
            break
        threading.Event().wait(0.05)
    assert not svc._busy.locked()
    assert svc.reset() is not None


def test_foreign_host_header_is_rejected(service):
    """DNS 리바인딩 — 루프백에 떠 있는데 Host 가 외부 이름이면 거부한다."""
    svc, _ = service()
    app = _app_with_service(svc)
    res = app.test_client().get("/api/health", headers={"Host": "evil.example:8788"})
    assert res.status_code == 403
    assert app.test_client().get("/api/health", headers={"Host": "127.0.0.1:8788"}).status_code == 200
    assert app.test_client().get("/api/health", headers={"Host": "[::1]:8788"}).status_code == 200
