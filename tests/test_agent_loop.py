"""에이전트 루프 — 네트워크 없이 MockProvider 로 전체 왕복을 검증한다."""
from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from agent.core.agent import MAX_TOOL_RESULT_CHARS, TradingAgent
from agent.errors import LLMError, ToolError
from agent.llm.mock import MockProvider
from agent.tools.registry import ToolRegistry


@dataclass
class StubRepo:
    last_date: str = "2026-12-08"

    def last_trading_date(self) -> str:
        return self.last_date


@dataclass
class StubContext:
    """TradingAgent 가 실제로 건드리는 속성만 갖춘 대역."""

    db_available: bool = True
    repo: StubRepo = field(default_factory=StubRepo)


@pytest.fixture
def registry() -> ToolRegistry:
    reg = ToolRegistry()
    calls: list[str] = []

    @reg.add("get_price", "현재가", properties={"ticker": {"type": "string"}}, required=("ticker",))
    def get_price(ticker: str):
        calls.append(f"get_price:{ticker}")
        return {"ticker": ticker, "price": 70000}

    @reg.add("get_balance", "잔고", properties={})
    def get_balance():
        calls.append("get_balance")
        return {"cash": 1_000_000}

    @reg.add("broken", "항상 실패", properties={})
    def broken():
        raise ToolError("DB 가 응답하지 않는다")

    @reg.add("huge", "큰 결과", properties={})
    def huge():
        return {"blob": "x" * (MAX_TOOL_RESULT_CHARS + 500)}

    @reg.add("place_order", "주문", properties={"ticker": {"type": "string"}}, mutating=True)
    def place_order(ticker: str = "005930"):
        calls.append(f"place_order:{ticker}")
        return {"status": "DRY_RUN", "ticker": ticker}

    reg.calls = calls  # type: ignore[attr-defined]
    return reg


def make_agent(settings, registry, journal, script, **kwargs) -> TradingAgent:
    return TradingAgent(
        settings,
        MockProvider(script),
        registry,
        journal,
        StubContext(),
        **kwargs,
    )


# ── 기본 흐름 ──


def test_single_turn_answer(settings, registry, journal):
    agent = make_agent(settings, registry, journal, [{"text": "삼성전자는 70,000원이다."}])
    result = agent.run("삼성전자 얼마야?")
    assert result.answer == "삼성전자는 70,000원이다."
    assert result.steps == 1
    assert result.tool_calls == 0
    assert result.stop_reason == "end_turn"


def test_session_brief_is_in_first_message(settings, registry, journal):
    provider = MockProvider([{"text": "ok"}])
    agent = TradingAgent(settings, provider, registry, journal, StubContext())
    agent.run("질문")
    first = provider.requests[0]["messages"][0]["content"]
    assert "<session>" in first
    assert "주문 차단" in first  # allow_orders=False 인 설정
    assert "2026-12-08" in first  # DB 최신 영업일
    assert "질문" in first


def test_system_prompt_has_no_volatile_values(settings, registry, journal):
    """시스템 프롬프트에 시각·잔고가 들어가면 프롬프트 캐시가 매 요청 깨진다."""
    provider = MockProvider([{"text": "ok"}, {"text": "ok"}])
    agent = TradingAgent(settings, provider, registry, journal, StubContext())
    agent.run("첫 질문")
    agent.run("둘째 질문")
    assert provider.requests[0]["system"] == provider.requests[1]["system"]


def test_tool_call_then_answer(settings, registry, journal):
    script = [
        {"tools": [{"name": "get_price", "input": {"ticker": "005930"}}]},
        {"text": "70,000원이다."},
    ]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("삼성전자 얼마야?")

    assert result.answer == "70,000원이다."
    assert result.steps == 2
    assert result.tool_calls == 1
    assert result.invocations[0].name == "get_price"
    assert result.invocations[0].ok is True
    assert registry.calls == ["get_price:005930"]

    # 메시지 구조: user(brief+task) → assistant(tool_use) → user(tool_result) → assistant(text)
    roles = [m["role"] for m in result.messages]
    assert roles == ["user", "assistant", "user", "assistant"]
    tool_result_msg = result.messages[2]
    assert len(tool_result_msg["content"]) == 1
    assert tool_result_msg["content"][0]["type"] == "tool_result"
    assert "70000" in tool_result_msg["content"][0]["content"]


def test_parallel_tool_calls_return_one_user_message(settings, registry, journal):
    script = [
        {
            "tools": [
                {"name": "get_price", "input": {"ticker": "005930"}},
                {"name": "get_balance", "input": {}},
            ]
        },
        {"text": "둘 다 확인했다."},
    ]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("확인해줘")
    tool_messages = [m for m in result.messages if m["role"] == "user"][1:]
    assert len(tool_messages) == 1, "병렬 결과를 쪼개면 모델이 병렬 호출을 그만둔다"
    assert len(tool_messages[0]["content"]) == 2
    assert result.tool_calls == 2


def test_every_tool_use_gets_a_result_block(settings, registry, journal):
    """tool_use 하나라도 결과가 빠지면 다음 요청이 400 으로 거부된다."""
    script = [
        {
            "tools": [
                {"name": "get_price", "input": {"ticker": "005930"}},
                {"name": "broken", "input": {}},
                {"name": "nonexistent_tool", "input": {}},
            ]
        },
        {"text": "정리했다."},
    ]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("셋 다 해봐")
    blocks = result.messages[2]["content"]
    assert len(blocks) == 3
    assert {b["type"] for b in blocks} == {"tool_result"}
    assert sum(1 for b in blocks if b.get("is_error")) == 2


# ── 실패 처리 ──


def test_tool_error_is_returned_not_raised(settings, registry, journal):
    script = [{"tools": [{"name": "broken", "input": {}}]}, {"text": "DB 가 안 된다고 한다."}]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("조회해줘")
    assert result.failed_tool_calls == 1
    block = result.messages[2]["content"][0]
    assert block["is_error"] is True
    assert "DB 가 응답하지 않는다" in block["content"]
    assert result.answer == "DB 가 안 된다고 한다."


def test_unknown_tool_is_reported_to_model(settings, registry, journal):
    script = [{"tools": [{"name": "make_money", "input": {}}]}, {"text": "그런 도구는 없다."}]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("돈 벌어줘")
    assert "존재하지 않는 도구" in result.messages[2]["content"][0]["content"]
    assert result.invocations[0].ok is False


def test_long_result_is_truncated(settings, registry, journal):
    script = [{"tools": [{"name": "huge", "input": {}}]}, {"text": "길어서 잘렸다."}]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("큰 거 줘")
    payload = result.messages[2]["content"][0]["content"]
    assert len(payload) < MAX_TOOL_RESULT_CHARS + 200
    assert "잘렸다" in payload


def test_llm_error_propagates(settings, registry, journal):
    class Exploding:
        name = "boom"

        def complete(self, **_kwargs):
            raise LLMError("API 키가 틀렸다")

    agent = TradingAgent(settings, Exploding(), registry, journal, StubContext())
    with pytest.raises(LLMError, match="API 키"):
        agent.run("질문")
    assert journal.events("llm_error")


# ── 안전장치 ──


def test_approval_hook_denies_mutating_tool(settings, registry, journal):
    script = [
        {"tools": [{"name": "place_order", "input": {"ticker": "005930"}}]},
        {"text": "승인받지 못했다."},
    ]
    asked: list[tuple[str, dict]] = []

    def deny(tool: str, args: dict) -> bool:
        asked.append((tool, args))
        return False

    agent = make_agent(settings, registry, journal, script, approval_hook=deny)
    result = agent.run("매수해줘")

    assert asked == [("place_order", {"ticker": "005930"})]
    assert "place_order:005930" not in registry.calls, "거부된 주문은 실행되지 않아야 한다"
    assert result.messages[2]["content"][0]["is_error"] is True
    assert journal.events("tool_denied")


def test_approval_hook_allows(settings, registry, journal):
    script = [
        {"tools": [{"name": "place_order", "input": {"ticker": "005930"}}]},
        {"text": "주문 기록했다."},
    ]
    agent = make_agent(settings, registry, journal, script, approval_hook=lambda *_: True)
    agent.run("매수해줘")
    assert "place_order:005930" in registry.calls


def test_approval_hook_not_asked_for_read_tools(settings, registry, journal):
    asked: list[str] = []
    script = [{"tools": [{"name": "get_price", "input": {"ticker": "005930"}}]}, {"text": "끝"}]
    agent = make_agent(
        settings,
        registry,
        journal,
        script,
        approval_hook=lambda name, _args: asked.append(name) or True,
    )
    agent.run("조회")
    assert asked == [], "읽기 도구는 승인을 묻지 않는다"


def test_refusal_ends_loop(settings, registry, journal):
    script = [{"text": "", "stop_reason": "refusal"}]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("불가능한 요청")
    assert result.stop_reason == "refusal"
    assert "안전 정책" in result.answer
    assert result.steps == 1


def test_pause_turn_continues(settings, registry, journal):
    script = [
        {"text": "중간까지", "stop_reason": "pause_turn"},
        {"text": "이어서 마무리"},
    ]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("오래 걸리는 작업")
    assert result.answer == "이어서 마무리"
    assert result.steps == 2


def test_max_steps_forces_summary(settings, registry, journal):
    # 매 턴 도구를 부르는 스크립트 — 한도에 걸리게 한다
    script = [{"tools": [{"name": "get_balance", "input": {}}]} for _ in range(10)]
    script.append({"text": "한도 안에서 정리하면 이렇다."})
    provider = MockProvider(script)
    agent = TradingAgent(settings, provider, registry, journal, StubContext())
    result = agent.run("계속 조회해", max_steps=3)

    assert result.stop_reason == "max_steps"
    assert result.truncated is True
    assert result.steps == 3
    # 마지막 마무리 요청은 도구 없이 보낸다
    assert provider.requests[-1]["tool_names"] == []
    assert "턴 한도" in provider.requests[-1]["messages"][-1]["content"]


def test_max_tokens_marks_truncated(settings, registry, journal):
    script = [{"text": "길게 쓰다 끊김", "stop_reason": "max_tokens"}]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("아주 긴 답")
    assert result.truncated is True
    assert result.answer == "길게 쓰다 끊김"


# ── 기록 ──


def test_journal_records_session_and_tools(settings, registry, journal):
    script = [{"tools": [{"name": "get_price", "input": {"ticker": "005930"}}]}, {"text": "끝"}]
    agent = make_agent(settings, registry, journal, script)
    agent.run("조회해줘")

    assert journal.events("session_start")[0]["task"] == "조회해줘"
    assert journal.events("session_end")[0]["tool_calls"] == 1
    tool_entry = journal.events("tool_call")[0]
    assert tool_entry["tool"] == "get_price"
    assert tool_entry["ok"] is True
    assert tool_entry["mutating"] is False
    assert all(entry["run_id"] == "test-run" for entry in journal.entries)


def test_thinking_is_captured(settings, registry, journal):
    script = [{"text": "결론", "thinking": "먼저 현재가를 보고, 그 다음 지표를 봤다"}]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("분석해줘")
    assert result.thinking == ["먼저 현재가를 보고, 그 다음 지표를 봤다"]
    assert "지표" in journal.events("llm_turn")[0]["thinking"]


def test_usage_accumulates(settings, registry, journal):
    script = [{"tools": [{"name": "get_balance", "input": {}}]}, {"text": "끝"}]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("조회")
    assert result.usage["input_tokens"] == 0  # MockProvider 는 0 을 돌려준다
    assert "output_tokens" in result.usage


def test_history_continues_without_new_brief(settings, registry, journal):
    provider = MockProvider([{"text": "첫 답"}, {"text": "둘째 답"}])
    agent = TradingAgent(settings, provider, registry, journal, StubContext())
    first = agent.run("첫 질문")
    second = agent.run("둘째 질문", history=first.messages)

    assert second.messages[:2] == first.messages[:2]
    assert provider.requests[1]["messages"][-1]["content"] == "둘째 질문"
    assert "<session>" not in provider.requests[1]["messages"][-1]["content"]


def test_result_summary_text(settings, registry, journal):
    script = [{"tools": [{"name": "broken", "input": {}}]}, {"text": "끝"}]
    agent = make_agent(settings, registry, journal, script)
    result = agent.run("조회")
    summary = result.summary()
    assert "2턴" in summary
    assert "도구 1회" in summary
    assert "실패 1회" in summary
