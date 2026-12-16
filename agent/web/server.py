"""웹 API 서버 (Flask) — 브라우저 UI(frontend/, React)가 이 API 를 부른다.

프런트와 백은 **별개 서비스**다. 이 서버는 HTML 을 주지 않고 JSON 과 SSE 만 준다.
개발 중에는 Vite 개발 서버(:5173)가 `/api` 를 이 서버(:8787)로 프록시하므로 같은
출처처럼 동작하고, 다른 출처에서 직접 부르려면 `WEB_CORS_ORIGINS` 에 그 출처를
명시해야 한다 (기본은 아무 출처도 허용하지 않는다).

왜 SSE 인가: 로컬 모델은 한 턴에 10~40초다. 평범한 POST 로 받으면 몇 분 동안
빈 화면을 보게 되고, 그 사이 무슨 도구를 부르는지도 알 수 없다. 그래서 저널
구독(`Journal.subscribe`)을 그대로 브라우저로 중계한다 — 에이전트 루프는 손대지
않았고, 화면에 보이는 것은 저널에 남는 것과 **같은 흐름**이다.

주문 안전장치 — 터미널의 `yes` 입력 대신:
  · 기본은 **주문 도구 전면 거부**다 (`--allow-orders` 없이는 승인 훅이 전부 막는다).
  · `--allow-orders` 로 띄워도 `.env` 의 3관문(ALLOW_ORDERS / 리스크 / DRY_RUN)은 그대로다.
  · 서버는 로컬 바인딩(127.0.0.1)이 기본이다. 외부에 열면 주문 권한이 네트워크로 나간다.
  · 에이전트를 실행하는 `/api/ask` 는 **JSON POST** 만 받는다. GET 이면 다른 사이트의
    링크·이미지 태그 하나로 실행될 수 있고, JSON POST 는 CORS preflight 를 거쳐야 해서
    허용되지 않은 출처는 브라우저가 보내기 전에 막는다.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import threading
from dataclasses import replace
from typing import Any

from flask import Flask, Response, jsonify, request
from werkzeug.exceptions import HTTPException

from agent.config import Settings, load_settings
from agent.core.agent import TradingAgent
from agent.core.journal import Journal
from agent.data.scan import ScanError, Scanner
from agent.data.scan import catalog as scan_catalog
from agent.errors import AgentError
from agent.llm import build_provider
from agent.logging_setup import new_run_id, setup_logging
from agent.timeutil import now_kst
from agent.tools.catalog import build_registry
from agent.tools.context import build_context
from agent.web.charts import charts_for, is_series_chart, ticker_of
from agent.web.market import MarketError, MarketService

logger = logging.getLogger("agent.web")

PROVIDERS = ("claude", "ollama", "mock")

#: 브라우저로 중계할 저널 이벤트. 나머지(session_start 등)는 소음이라 보내지 않는다.
STREAMED_EVENTS = {
    "llm_turn",
    "tool_call",
    "tool_denied",
    "order_blocked",
    "order_rejected",
    "order_dry_run",
    "order_submitted",
    "order_cancelled",
    "note",
    "snapshot_failed",
    "llm_error",
}


class ChartCollector:
    """한 요청 동안 도구 결과로 차트를 만들어 대기열로 흘린다.

    같은 차트(같은 type + title)가 다시 오면 화면에서 교체된다 — 모델이 같은 종목
    일봉을 범위만 바꿔 다시 부르는 일이 흔해서, 쌓으면 같은 차트가 둘 보인다.
    """

    def __init__(self, emit):
        self._emit = emit
        self.charts: dict[tuple, dict] = {}
        self.tickers: list[str] = []
        self.names: dict[str, str] = {}

    def on_tool_result(self, tool: str, args: dict, result: Any) -> None:
        self._harvest_names(result)
        code = ticker_of(tool, args, result)
        if code and code not in self.tickers:
            self.tickers.append(code)
        for chart in charts_for(tool, args, result, self.names):
            self.add(chart)

    def add(self, chart: dict) -> None:
        key = (chart.get("type"), chart.get("title"))
        chart["id"] = f"c{abs(hash(key)) % 10**8}"
        self.charts[key] = chart
        self._emit(chart)

    def has_series_for(self, code: str) -> bool:
        return any(is_series_chart(c) and code in str(c.get("title", "")) for c in self.charts.values())

    def _harvest_names(self, result: Any) -> None:
        rows = result if isinstance(result, list) else [result]
        if isinstance(result, dict):
            for key in ("results", "rows", "holdings"):
                if isinstance(result.get(key), list):
                    rows = rows + result[key]
        for row in rows:
            if isinstance(row, dict) and row.get("ticker") and row.get("name"):
                self.names.setdefault(str(row["ticker"]), str(row["name"]))


class AgentService:
    """설정 하나로 에이전트를 조립해 들고 있는다. 한 번에 한 요청만 돌린다."""

    def __init__(self, settings: Settings, *, allow_orders: bool = False):
        self.settings = settings
        self.allow_order_tools = allow_orders
        self.run_id = new_run_id()
        setup_logging(settings.log_level, settings.logs_dir, run_id=self.run_id)
        self.journal = Journal(settings.logs_dir, run_id=self.run_id)
        self.context = build_context(settings, self.journal)
        self.registry = build_registry(self.context)
        #: 대화 문맥. 브라우저가 reset 을 누르면 비운다.
        self.history: list[dict] = []
        self._busy = threading.Lock()

    # ── 공급자 ──

    def _agent(
        self, provider_name: str | None, on_delta=None, on_tool_result=None
    ) -> TradingAgent:
        llm = self.settings.llm
        if provider_name and provider_name != llm.provider:
            llm = replace(llm, provider=provider_name)
            if provider_name == "ollama" and not llm.base_url:
                raise AgentError("OLLAMA_URL 이 설정되지 않았다")
        provider = build_provider(llm)
        return TradingAgent(
            self.settings,
            provider,
            self.registry,
            self.journal,
            self.context,
            approval_hook=self._approve,
            on_delta=on_delta,
            on_tool_result=on_tool_result,
        )

    def _approve(self, tool: str, args: dict) -> bool:
        """승인 훅이 막는 것은 **실제 전송**뿐이다.

        터미널에서는 주문 전에 `yes` 를 받지만 브라우저에는 그 입력이 없다. 그래서
        전송이 일어날 수 있는 상태(`orders_live`)에서는 `--allow-orders` 없이 거부한다.

        반대로 전송이 **불가능한** 상태(ALLOW_ORDERS=false 또는 DRY_RUN=true)에서는
        통과시킨다. 여기서 막으면 두 가지를 잃는다:
          · DRY-RUN 검증 — 리스크 한도 판단을 화면에서 볼 수 없다
          · 정확한 사유 — 훅은 "승인되지 않았다"고만 하지만, 게이트는
            "ALLOW_ORDERS=false 다" / "DRY_RUN 이라 전송하지 않았다"고 알려 준다
        어느 쪽이든 돈은 나가지 않는다. 설정은 서버 기동 시점에 고정되므로 도중에
        .env 를 실주문으로 바꿔도 이 판단이 느슨해지지 않는다.
        """
        if self.allow_order_tools:
            return True
        if not self.settings.orders_live:
            return True
        logger.warning("웹 UI 에서 실주문 차단: %s %s (--allow-orders 없음)", tool, args)
        return False

    # ── 상태 ──

    def status(self) -> dict:
        status, _ = self.registry.call("get_market_status", {})
        llm = self.settings.llm
        status["llm"] = {
            "provider": llm.provider,
            "model": llm.model,
            "effort": llm.effort,
            "base_url": llm.base_url,
            "anthropic_key": bool(llm.api_key),
            "ollama_ready": bool(llm.base_url),
        }
        status["web"] = {
            "order_tools_allowed": self.allow_order_tools,
            "run_id": self.run_id,
            "history_messages": len(self.history),
        }
        status["tools"] = [
            {
                "name": name,
                "mutating": self.registry.get(name).mutating,
                "description": self.registry.get(name).description.splitlines()[0],
            }
            for name in self.registry.names
        ]
        return status

    def balance(self) -> dict:
        balance, _ = self.registry.call("get_balance", {})
        return balance

    def journal_day(self, day: str | None) -> list[dict]:
        reader = Journal(self.settings.logs_dir, enabled=False)
        return reader.read_day(day)

    def reset(self) -> int | None:
        """대화 기록을 비운다. 답변 중이면 None (기록을 쓰는 중이라 건드리지 않는다)."""
        if not self._busy.acquire(blocking=False):
            return None
        try:
            dropped = len(self.history)
            self.history = []
            return dropped
        finally:
            self._busy.release()

    # ── 차트 ──

    #: 일봉을 보강할 최대 종목 수. 여러 종목을 비교한 답에 차트가 줄줄이 붙지 않게.
    MAX_BACKFILL = 2

    def backfill_charts(self, charts: ChartCollector) -> None:
        """답이 종목을 다뤘는데 그 종목의 흐름 차트가 없으면 일봉을 직접 조회해 붙인다.

        "삼성전자 지금 어때?"에 모델이 get_price 만 불렀어도 화면에는 가격 흐름이
        보여야 한다. 조회 전용 도구만 쓰고(주문과 무관), 실패하면 조용히 넘어간다.
        """
        for code in charts.tickers[: self.MAX_BACKFILL]:
            if charts.has_series_for(code):
                continue
            result = None
            try:
                result, _ = self.registry.call("get_daily_chart", {"ticker": code, "days": 60})
            except AgentError:
                try:  # DB 가 없으면 KIS 기간별시세로
                    result = self.context.quotes.daily_chart(code)
                except Exception:  # noqa: BLE001 - 보강 실패는 답변에 영향 없음
                    logger.info("차트 보강 실패: %s", code, exc_info=True)
            except Exception:  # noqa: BLE001
                logger.info("차트 보강 실패: %s", code, exc_info=True)
            if result:
                for chart in charts_for("get_daily_chart", {"ticker": code}, result, charts.names):
                    chart["backfilled"] = True
                    charts.add(chart)

    # ── 실행 (SSE) ──

    def stream_ask(self, task: str, provider: str | None, max_steps: int | None):
        """에이전트를 별도 스레드에서 돌리고, 저널 이벤트를 SSE 로 흘린다."""
        # 락은 **작업 스레드**가 끝날 때 푼다. 생성기(브라우저 연결)에 묶어 두면 탭을 닫는
        # 순간 락이 풀리는데 에이전트는 계속 돌고 있어서, 다음 요청과 둘이 동시에
        # 주문 도구를 쓰고 대화 기록을 덮어쓸 수 있다.
        if not self._busy.acquire(blocking=False):
            yield _sse("error", {"message": "이미 다른 요청을 처리하고 있다. 끝날 때까지 기다릴 것."})
            return

        released = False
        try:
            events: queue.Queue = queue.Queue()
            unsubscribe = self.journal.subscribe(
                lambda entry: events.put(("journal", entry))
                if entry.get("event") in STREAMED_EVENTS
                else None
            )
            result_box: dict[str, Any] = {}
            charts = ChartCollector(lambda spec: events.put(("chart", spec)))

            def worker() -> None:
                try:
                    # 모델 출력 조각도 같은 대기열로 흘린다 — 저널 이벤트와 순서가 섞이지 않는다.
                    agent = self._agent(
                        provider,
                        on_delta=lambda kind, text: events.put(
                            ("delta", {"kind": kind, "text": text})
                        ),
                        on_tool_result=charts.on_tool_result,
                    )
                    result = agent.run(task, max_steps=max_steps, history=self.history)
                    self.history = result.messages
                    result_box["result"] = result
                    self.backfill_charts(charts)
                except AgentError as exc:
                    result_box["error"] = str(exc)
                except Exception as exc:  # noqa: BLE001 - 브라우저에 사유를 보여준다
                    logger.exception("에이전트 실행 실패")
                    result_box["error"] = f"{type(exc).__name__}: {exc}"
                finally:
                    events.put(("done", None))
                    self._busy.release()

            thread = threading.Thread(target=worker, name="agent-run", daemon=True)
            thread.start()
            released = True  # 이제부터 락은 worker 가 푼다
        finally:
            if not released:
                self._busy.release()

        yield _sse("start", {"task": task, "provider": provider or self.settings.llm.provider})

        try:
            while True:
                try:
                    kind, payload = events.get(timeout=15)
                except queue.Empty:
                    # 하트비트 — 역방향 프록시가 조용한 연결을 끊지 않게.
                    yield ": keep-alive\n\n"
                    continue
                if kind == "done":
                    break
                yield _sse(kind, payload)
        finally:
            unsubscribe()

        thread.join(timeout=5)
        if "error" in result_box:
            yield _sse("error", {"message": result_box["error"]})
            return

        result = result_box.get("result")
        if result is None:
            yield _sse("error", {"message": "결과를 받지 못했다"})
            return
        yield _sse(
            "answer",
            {
                "answer": result.answer,
                "steps": result.steps,
                "stop_reason": result.stop_reason,
                "summary": result.summary(),
                "truncated": result.truncated,
                "usage": result.usage,
                "thinking": result.thinking,
                "charts": len(charts.charts),
                "invocations": [
                    {
                        "name": inv.name,
                        "args": inv.args,
                        "ok": inv.ok,
                        "elapsed_ms": round(inv.elapsed_ms, 1),
                        "error": inv.error,
                    }
                    for inv in result.invocations
                ],
            },
        )


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _cors_origins(explicit: list[str] | None) -> set[str]:
    """허용할 프런트 출처. 인자 > WEB_CORS_ORIGINS(쉼표 구분) > 없음."""
    raw = explicit if explicit is not None else os.getenv("WEB_CORS_ORIGINS", "").split(",")
    return {o.strip().rstrip("/") for o in raw if o and o.strip() and o.strip() != "*"}


LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _host_name(host: str) -> str:
    """Host 헤더에서 포트를 뗀 이름 ('[::1]:8788' → '::1')."""
    host = (host or "").strip().lower()
    if host.startswith("["):
        return host[1 : host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _bad_request(message: str, status: int = 422):
    return jsonify({"detail": message}), status


def create_app(
    settings: Settings | None = None,
    *,
    allow_orders: bool = False,
    cors_origins: list[str] | None = None,
    local_only: bool = True,
) -> Flask:
    service = AgentService(settings or load_settings(), allow_orders=allow_orders)
    app = Flask(__name__, static_folder=None)  # 화면은 frontend/ 가 준다
    app.json.ensure_ascii = False  # 한글을 \uXXXX 로 내보내지 않는다
    app.extensions["agent_service"] = service
    origins = _cors_origins(cors_origins)

    # ── CORS: 명시한 출처만. 와일드카드는 받지 않는다 (주문 권한이 걸린 API 다). ──

    @app.after_request
    def add_cors(response: Response) -> Response:
        origin = request.headers.get("Origin", "").rstrip("/")
        if origin and origin in origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return response

    @app.before_request
    def preflight():
        # 루프백에 바인딩했으면 Host 도 루프백이어야 한다 — DNS 리바인딩으로 외부 페이지가
        # 같은 출처인 척 /api/ask 를 부르는 것을 막는다.
        if local_only and _host_name(request.host) not in LOCAL_HOSTS:
            return _bad_request(f"허용하지 않는 Host: {request.host}", 403)
        # CORS 사전 요청은 라우트로 받지 않는다 — 받으면 없는 경로가 404 대신 405 가 된다
        if request.method == "OPTIONS" and request.path.startswith("/api/"):
            return ("", 204)
        return None

    @app.errorhandler(MarketError)
    def market_error(exc: MarketError):
        return jsonify({"detail": str(exc)}), 422

    @app.errorhandler(ScanError)
    def scan_error(exc: ScanError):
        return jsonify({"detail": str(exc)}), 422

    @app.errorhandler(AgentError)
    def agent_error(exc: AgentError):
        return jsonify({"detail": str(exc)}), 503

    # 화면은 오류도 JSON({"detail"}) 으로 읽는다 — Flask 기본 HTML 오류 페이지를 돌려주지 않는다
    @app.errorhandler(HTTPException)
    def http_error(exc: HTTPException):
        if not request.path.startswith("/api/"):
            return exc
        detail = {404: "없는 API 경로", 405: "이 경로는 그 메서드를 받지 않는다"}.get(exc.code or 0, exc.description or exc.name)
        return jsonify({"detail": detail}), exc.code

    @app.errorhandler(Exception)
    def unexpected(exc: Exception):
        if isinstance(exc, HTTPException):
            return http_error(exc)
        logger.exception("API 처리 중 예외: %s %s", request.method, request.path)
        return jsonify({"detail": f"서버 오류 ({type(exc).__name__}) — 로그를 확인하세요"}), 500

    # ── 조회 ──

    @app.get("/api/health")
    def api_health():
        return {"ok": True, "run_id": service.run_id}

    @app.get("/api/status")
    def api_status():
        return service.status()

    @app.get("/api/balance")
    def api_balance():
        return service.balance()

    @app.get("/api/journal")
    def api_journal():
        date = request.args.get("date")
        if date is not None and not re.fullmatch(r"\d{8}", date):
            return _bad_request("date 는 YYYYMMDD 형식이어야 한다")
        rows = service.journal_day(date)
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.get("event", "?")] = counts.get(row.get("event", "?"), 0) + 1
        return {
            "date": date or f"{now_kst():%Y%m%d}",
            "count": len(rows),
            "counts": counts,
            # 최근 것이 위로 오게. 한 화면에 들어올 만큼만 보낸다.
            "rows": rows[-400:][::-1],
        }

    # ── 차트 화면 (조회 전용 · LLM 없음) ──

    market = MarketService(service.context)

    @app.get("/api/market/search")
    def api_market_search():
        return {"results": market.search(request.args.get("q", ""))}

    @app.get("/api/market/candles")
    def api_market_candles():
        days = request.args.get("days", "250")
        if not (days.isascii() and days.isdigit()) or len(days) > 5:
            raise MarketError("days 는 정수")
        return market.candles(
            request.args.get("ticker", ""), request.args.get("period", "D"), int(days)
        )

    @app.get("/api/market/snapshot")
    def api_market_snapshot():
        return market.snapshot(request.args.get("ticker", ""))

    # ── 조건검색 · 신호검색 (조회 전용 · LLM 없음) ──

    scanner = Scanner(service.context.repo)

    def _json_object():
        if not request.is_json:
            raise ScanError("Content-Type: application/json 으로 보낼 것")
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ScanError("JSON 객체가 아니다")
        return body

    def _int(body: dict, key: str, default: int) -> int:
        value = body.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ScanError(f"{key} 는 정수")
        return value

    def _flag(body: dict, key: str, default: bool) -> bool:
        value = body.get(key, default)
        if not isinstance(value, bool):
            raise ScanError(f"{key} 는 true/false")
        return value

    @app.get("/api/scan/catalog")
    def api_scan_catalog():
        out = scan_catalog()
        out["db"] = service.context.repo.available
        out["hts"] = {"configured": bool(service.settings.hts_id), "paper": service.settings.is_paper}
        return out

    @app.post("/api/scan/conditions")
    def api_scan_conditions():
        body = _json_object()
        return scanner.conditions(body)

    @app.post("/api/scan/signals")
    def api_scan_signals():
        body = _json_object()
        return scanner.signals(body)

    @app.post("/api/scan/signal-marks")
    def api_scan_signal_marks():
        return scanner.signal_marks(_json_object())

    def _hts_user() -> str:
        if not service.settings.hts_id:
            raise ScanError("HTS ID(.env 의 LOGIN_ID)가 없다 — KIS 조건검색은 HTS ID 로 조회한다")
        if service.settings.is_paper:
            raise ScanError("KIS 조건검색은 모의투자에서 지원되지 않는다")
        return service.settings.hts_id

    @app.get("/api/scan/hts")
    def api_scan_hts_list():
        return service.context.quotes.condition_list(_hts_user())

    @app.get("/api/scan/hts/<seq>")
    def api_scan_hts_run(seq: str):
        if not seq.isdigit() or len(seq) > 4:
            raise ScanError("seq 는 숫자")
        return service.context.quotes.condition_result(_hts_user(), seq)

    @app.post("/api/reset")
    def api_reset():
        # JSON 만 받는다 — 다른 사이트의 폼 POST(simple request)로 대화를 지우지 못하게.
        # application/json 은 CORS preflight 를 거치므로 허용하지 않은 출처는 브라우저가 막는다.
        if not request.is_json:
            return _bad_request("Content-Type: application/json 으로 보낼 것", 415)
        dropped = service.reset()
        if dropped is None:
            return _bad_request("답변이 끝난 뒤에 초기화할 수 있다", 409)
        return {"dropped_messages": dropped}

    # ── 실행 (SSE) ──

    @app.post("/api/ask")
    def api_ask():
        if not request.is_json:
            return _bad_request("Content-Type: application/json 으로 보낼 것", 415)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return _bad_request("JSON 객체가 아니다")
        q = body.get("q")
        if not isinstance(q, str) or not q.strip() or len(q) > 4000:
            return _bad_request("q 는 1~4000자 문자열이어야 한다")
        provider = body.get("provider") or None
        if provider is not None and provider not in PROVIDERS:
            return _bad_request(f"provider 는 {', '.join(PROVIDERS)} 중 하나")
        max_steps = body.get("max_steps")
        if max_steps is not None:
            if isinstance(max_steps, str) and max_steps.isdigit():
                max_steps = int(max_steps)
            if not isinstance(max_steps, int) or isinstance(max_steps, bool) or not 1 <= max_steps <= 40:
                return _bad_request("max_steps 는 1~40 정수")
        return Response(
            service.stream_ask(q, provider, max_steps),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app
