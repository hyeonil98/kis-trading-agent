"""스트리밍 — 조각을 흘리되, 루프가 받는 완성된 턴은 비스트리밍과 같아야 한다.

공급자별로 (1) 조각이 순서대로 콜백에 도착하는지, (2) 최종 LLMTurn 이 같은지,
루프에서는 (3) 콜백이 없으면 공급자에 on_delta 를 넘기지 않는지, (4) 콜백이 터져도
턴이 끝까지 진행되는지를 고정한다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace

from agent.cli import _StreamPrinter
from agent.config import LLMConfig
from agent.core.agent import TradingAgent
from agent.llm.claude import FALLBACK_BETA, ClaudeProvider
from agent.llm.mock import MockProvider
from agent.llm.ollama import OllamaProvider
from agent.tools.registry import ToolRegistry

# ── Claude ──


def _delta(kind: str, **payload):
    return SimpleNamespace(
        type="content_block_delta", delta=SimpleNamespace(type=kind, **payload)
    )


class FakeStream:
    def __init__(self, events, final):
        self.events = events
        self.final = final

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def __iter__(self):
        return iter(self.events)

    def get_final_message(self):
        return self.final


@dataclass
class FakeStreamingMessages:
    events: list
    final: object
    stream_calls: list = field(default_factory=list)
    create_calls: list = field(default_factory=list)

    def stream(self, **kwargs):
        self.stream_calls.append(kwargs)
        return FakeStream(self.events, self.final)

    def create(self, **kwargs):
        self.create_calls.append(kwargs)
        return self.final


def _final_message():
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking="시세부터"),
            SimpleNamespace(type="text", text="삼성전자를 보겠다"),
            SimpleNamespace(type="tool_use", id="t1", name="get_price", input={"ticker": "005930"}),
        ],
        stop_reason="tool_use",
        model="claude-opus-5",
        usage=None,
        stop_details=None,
    )


def _claude(events):
    beta = FakeStreamingMessages(events, _final_message())
    plain = FakeStreamingMessages(events, _final_message())
    client = SimpleNamespace(beta=SimpleNamespace(messages=beta), messages=plain)
    return ClaudeProvider(LLMConfig(provider="claude", api_key="k"), client=client), beta, plain


CLAUDE_EVENTS = [
    SimpleNamespace(type="message_start"),
    _delta("thinking_delta", thinking="시세"),
    _delta("thinking_delta", thinking="부터"),
    _delta("text_delta", text="삼성전자를 "),
    _delta("text_delta", text="보겠다"),
    _delta("input_json_delta", partial_json='{"ticker"'),
    SimpleNamespace(type="message_stop"),
]


def test_claude_streams_deltas_and_returns_same_turn():
    provider, beta, plain = _claude(CLAUDE_EVENTS)
    seen: list[tuple[str, str]] = []
    turn = provider.complete(system="s", messages=[], tools=[], on_delta=lambda k, c: seen.append((k, c)))

    assert seen == [
        ("thinking", "시세"),
        ("thinking", "부터"),
        ("text", "삼성전자를 "),
        ("text", "보겠다"),
    ]
    # 도구 입력 조각(input_json_delta)은 흘리지 않는다 — 완성된 tool_use 만 루프가 쓴다.
    assert turn.text == "삼성전자를 보겠다"
    assert turn.tool_calls[0].input == {"ticker": "005930"}
    # 폴백 베타·캐시 설정은 스트리밍에서도 그대로 붙는다.
    sent = beta.stream_calls[0]
    assert sent["betas"] == [FALLBACK_BETA]
    assert sent["fallbacks"] == "default"
    assert sent["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert beta.create_calls == [] and plain.stream_calls == []


def test_claude_without_callback_does_not_stream():
    provider, beta, _ = _claude(CLAUDE_EVENTS)
    provider.complete(system="s", messages=[], tools=[])
    assert beta.stream_calls == []
    assert len(beta.create_calls) == 1


def test_claude_reports_fallback_switch():
    events = [
        _delta("text_delta", text="거절될 "),
        SimpleNamespace(type="content_block_start", content_block=SimpleNamespace(type="fallback")),
        _delta("text_delta", text="대체 응답"),
    ]
    provider, _, _ = _claude(events)
    seen: list[str] = []
    provider.complete(system="s", messages=[], tools=[], on_delta=lambda k, _c: seen.append(k))
    assert seen == ["text", "fallback", "text"]


# ── Ollama ──


class FakeStreamResponse:
    status_code = 200
    text = ""

    def __init__(self, lines):
        self.lines = [json.dumps(line, ensure_ascii=False).encode("utf-8") for line in lines]
        self.closed = False

    def iter_lines(self):
        return iter(self.lines + [b""])

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.closed = True
        return False


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls: list[dict] = []

    def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return self.response

    def close(self):
        pass


def test_ollama_streams_ndjson_and_merges_message():
    response = FakeStreamResponse(
        [
            {"message": {"role": "assistant", "content": "", "thinking": "가격 "}, "done": False},
            {"message": {"role": "assistant", "content": "", "thinking": "확인"}, "done": False},
            {"message": {"role": "assistant", "content": "조회"}, "done": False},
            {"message": {"role": "assistant", "content": "한다"}, "done": False},
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {"name": "get_price", "arguments": {"ticker": "005930"}}}],
                },
                "done": False,
            },
            {
                "model": "qwen",
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 100,
                "eval_count": 20,
            },
        ]
    )
    session = FakeSession(response)
    config = LLMConfig(provider="ollama", model="qwen", base_url="http://x")
    provider = OllamaProvider(config, session=session)
    seen: list[tuple[str, str]] = []
    turn = provider.complete(system="s", messages=[], tools=[], on_delta=lambda k, c: seen.append((k, c)))

    body = json.loads(session.calls[0]["data"])
    assert body["stream"] is True
    assert session.calls[0]["stream"] is True
    assert seen == [("thinking", "가격 "), ("thinking", "확인"), ("text", "조회"), ("text", "한다")]
    assert turn.text == "조회한다"
    assert turn.thinking == "가격 확인"
    assert turn.stop_reason == "tool_use"
    assert turn.tool_calls[0].name == "get_price"
    assert turn.usage["input_tokens"] == 100
    assert response.closed


# ── 루프 ──


class StrictProvider:
    """on_delta 를 모르는 외부 공급자. 루프가 인자를 넘기면 TypeError 가 난다."""

    name = "strict"

    def __init__(self):
        self.inner = MockProvider([{"text": "끝"}])

    def complete(self, *, system, messages, tools):
        return self.inner.complete(system=system, messages=messages, tools=tools)


@dataclass
class StubContext:
    db_available: bool = False


def _registry() -> ToolRegistry:
    reg = ToolRegistry()

    @reg.add("get_price", "현재가", properties={"ticker": {"type": "string"}})
    def get_price(ticker: str = "005930"):
        return {"price": 70000}

    return reg


def test_loop_without_callback_keeps_old_provider_signature(settings, journal):
    agent = TradingAgent(settings, StrictProvider(), _registry(), journal, StubContext())
    assert agent.run("질문").answer == "끝"


def test_loop_streams_text_and_announces_tools(settings, journal):
    script = [
        {"text": "확인", "thinking": "먼저 시세", "tools": [{"name": "get_price", "input": {}}]},
        {"text": "70,000원"},
    ]
    seen: list[tuple[str, str]] = []
    agent = TradingAgent(
        settings, MockProvider(script), _registry(), journal, StubContext(),
        on_delta=lambda k, c: seen.append((k, c)),
    )
    result = agent.run("삼성전자")
    assert result.answer == "70,000원"
    kinds = [k for k, _ in seen]
    assert kinds.index("thinking") < kinds.index("tool") < len(kinds) - 1
    assert ("tool", "get_price") in seen
    assert "".join(c for k, c in seen if k == "text") == "확인70,000원"


def test_broken_callback_does_not_kill_the_turn(settings, journal):
    calls: list[str] = []

    def explode(kind, chunk):
        calls.append(kind)
        raise BrokenPipeError("터미널이 닫혔다")

    script = [{"tools": [{"name": "get_price", "input": {}}]}, {"text": "끝까지 받았다"}]
    agent = TradingAgent(
        settings, MockProvider(script), _registry(), journal, StubContext(), on_delta=explode
    )
    result = agent.run("질문")
    assert result.answer == "끝까지 받았다"
    assert result.tool_calls == 1
    assert len(calls) == 1  # 첫 실패 뒤로는 부르지 않는다


# ── CLI ──


def test_printer_streams_and_skips_duplicate_answer(capsys):
    printer = _StreamPrinter()
    printer.color = False
    for kind, chunk in [("thinking", "생각"), ("text", "답은 "), ("text", "70,000원"), ("tool", "get_price")]:
        printer(kind, chunk)
    out = capsys.readouterr().out
    assert "[추론] 생각" in out
    assert "답은 70,000원" in out
    assert "→ get_price" in out
    assert printer.already_shown("답은 70,000원")
    assert not printer.already_shown("다른 답")
    printer.reset()
    assert not printer.already_shown("답은 70,000원")


def test_printer_can_hide_thinking(capsys):
    printer = _StreamPrinter(show_thinking=False)
    printer.color = False
    printer("thinking", "비밀")
    printer("text", "보임")
    out = capsys.readouterr().out
    assert "비밀" not in out and "보임" in out
