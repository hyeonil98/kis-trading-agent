"""통합 스모크 — 실제 KIS·finance_db 에 붙은 상태로 에이전트 루프를 한 바퀴 돌린다.

LLM 키 없이 돌아간다. MockProvider 가 "모델이 이렇게 호출했다"를 대신 연기하고,
그 아래 도구·KIS·DB·리스크·저널은 전부 **실제**다. 그래서 이 스크립트가 통과하면
남은 변수는 모델의 판단 품질뿐이다.

읽기 전용이다. 주문 도구는 ALLOW_ORDERS=false 상태에서 차단되는지만 확인한다.

    python scripts/e2e_smoke.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.config import load_settings
from agent.core.agent import TradingAgent
from agent.core.journal import Journal
from agent.errors import AgentError
from agent.llm.mock import MockProvider
from agent.logging_setup import new_run_id, setup_logging
from agent.tools.catalog import build_registry
from agent.tools.context import build_context

TICKER = "005930"

#: 모델이 낼 만한 호출 순서를 그대로 흉내 낸다.
SCRIPT = [
    {
        "text": "먼저 장 상태와 권한을 확인한다.",
        "tools": [{"name": "get_market_status", "input": {}}],
    },
    {
        "text": "종목코드를 확정하고 현재가·호가를 동시에 본다.",
        "tools": [
            {"name": "search_stock", "input": {"keyword": "삼성전자", "limit": 3}},
            {"name": "get_price", "input": {"ticker": TICKER}},
            {"name": "get_orderbook", "input": {"ticker": TICKER}},
        ],
    },
    {
        "text": "과거 흐름과 지표를 확인한다.",
        "tools": [
            {"name": "get_daily_chart", "input": {"ticker": TICKER, "days": 20}},
            {"name": "get_indicators", "input": {"ticker": TICKER, "history_days": 5}},
            {"name": "get_patterns", "input": {"ticker": TICKER, "days": 5}},
        ],
    },
    {
        "text": "후보를 스크리닝하고 시장 상위를 본다.",
        "tools": [
            {
                "name": "screen_stocks",
                "input": {
                    "conditions": {"rsi_max": 40, "volume_ratio_min_pct": 200, "close_min": 3000},
                    "market": "KOSPI",
                    "limit": 5,
                },
            },
            {"name": "rank_volume", "input": {"market": "KOSPI", "limit": 5}},
        ],
    },
    {
        "text": "계좌와 리스크를 확인한다.",
        "tools": [
            {"name": "get_balance", "input": {}},
            {
                "name": "check_order_risk",
                "input": {"side": "BUY", "ticker": TICKER, "qty": 1, "price": 180000},
            },
        ],
    },
    {
        "text": "주문이 실제로 차단되는지 확인한다.",
        "tools": [
            {
                "name": "place_order",
                "input": {
                    "side": "BUY",
                    "ticker": TICKER,
                    "qty": 1,
                    "price": 180000,
                    "reason": "스모크 테스트 — 차단 여부 확인용",
                },
            }
        ],
    },
    {
        "text": "확인 결과를 저널에 남긴다.",
        "tools": [
            {
                "name": "record_note",
                "input": {
                    "topic": "스모크 테스트",
                    "content": "KIS·DB·리스크·주문 게이트 경로를 모두 지나갔다",
                    "tickers": TICKER,
                },
            }
        ],
    },
    {"text": "점검을 마쳤다. 주문은 차단 상태라 전송되지 않았다."},
]


def main() -> int:
    settings = load_settings()
    run_id = new_run_id()
    setup_logging("WARNING", settings.logs_dir, run_id=run_id)
    journal = Journal(settings.logs_dir, run_id=run_id)
    context = build_context(settings, journal)
    registry = build_registry(context)

    agent = TradingAgent(settings, MockProvider(SCRIPT), registry, journal, context)

    print(f"설정: {settings!r}")
    print(f"도구 {len(registry)}개 · run_id={run_id}\n")

    try:
        result = agent.run("삼성전자를 점검하고 매수 가능한지 확인해줘", max_steps=12)
    except AgentError as exc:
        print(f"루프가 예외로 끝났다: {exc}")
        return 1

    failures = []
    for inv in result.invocations:
        mark = "OK  " if inv.ok else "FAIL"
        detail = inv.result_preview[:110] if inv.ok else inv.error[:110]
        print(f"[{mark}] {inv.name:<22} {inv.elapsed_ms:7.0f}ms  {detail}")
        if not inv.ok:
            failures.append(inv)

    print(f"\n답변: {result.answer}")
    print(f"요약: {result.summary()}")

    # 주문 도구는 '차단'이 정상이다. 차단 실패는 심각한 결함이므로 따로 확인한다.
    order_calls = [i for i in result.invocations if i.name == "place_order"]
    blocked = [i for i in order_calls if not i.ok and "ALLOW_ORDERS" in i.error]
    if settings.allow_orders:
        print("\n! ALLOW_ORDERS=true 상태다 — 이 스크립트는 주문 차단을 검증하지 못한다")
    elif not blocked:
        print("\n!! 주문이 차단되지 않았다 — 즉시 확인할 것")
        return 1
    else:
        print("\n주문 차단 확인: OK (ALLOW_ORDERS=false)")
        failures = [f for f in failures if f.name != "place_order"]

    events = {entry["event"] for entry in journal.entries}
    expected_events = {"session_start", "llm_turn", "tool_call", "order_blocked", "note", "session_end"}
    missing = expected_events - events
    if missing:
        print(f"!! 저널에 빠진 이벤트: {sorted(missing)}")
        return 1
    print(f"저널 기록: {len(journal.entries)}건 ({journal.path.name})")

    if failures:
        print(f"\n실패한 도구 {len(failures)}개:")
        for inv in failures:
            print(f"  - {inv.name}: {inv.error}")
            print(f"    인자: {json.dumps(inv.args, ensure_ascii=False)}")
        return 1

    print("\n통합 스모크 통과")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
