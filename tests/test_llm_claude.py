"""Claude 공급자 — 요청 조립과 응답 해석.

실제 API 는 부르지 않는다. 대신 주입한 가짜 클라이언트로
(1) 보내는 파라미터가 opus-5 규약에 맞는지,
(2) 돌아온 블록을 제대로 해석하는지를 고정한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from agent.config import LLMConfig
from agent.errors import LLMError
from agent.llm.claude import FALLBACK_BETA, ClaudeProvider

# ── 가짜 SDK ──


@dataclass
class FakeMessages:
    responses: list = field(default_factory=list)
    calls: list = field(default_factory=list)
    raises: Exception | None = None

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.raises is not None:
            error, self.raises = self.raises, None
            raise error
        if not self.responses:
            raise AssertionError("준비된 응답이 없다")
        return self.responses.pop(0)


class FakeClient:
    def __init__(self, beta_messages: FakeMessages, messages: FakeMessages):
        self.beta = SimpleNamespace(messages=beta_messages)
        self.messages = messages


def response(
    *,
    content,
    stop_reason="end_turn",
    model="claude-opus-5",
    usage=None,
    stop_details=None,
):
    return SimpleNamespace(
        content=content,
        stop_reason=stop_reason,
        model=model,
        usage=usage,
        stop_details=stop_details,
    )


def text_block(text: str):
    return SimpleNamespace(type="text", text=text)


def thinking_block(text: str):
    return SimpleNamespace(type="thinking", thinking=text)


def tool_block(tool_id: str, name: str, payload: dict):
    return SimpleNamespace(type="tool_use", id=tool_id, name=name, input=payload)


def make_provider(beta_responses=None, plain_responses=None, *, config=None, beta_raises=None):
    beta = FakeMessages(list(beta_responses or []), raises=beta_raises)
    plain = FakeMessages(list(plain_responses or []))
    provider = ClaudeProvider(
        config or LLMConfig(provider="claude", api_key="sk-test"),
        client=FakeClient(beta, plain),
    )
    return provider, beta, plain


# ── 요청 조립 ──


def test_request_follows_opus5_rules():
    provider, beta, _ = make_provider([response(content=[text_block("안녕")])])
    provider.complete(system="시스템", messages=[{"role": "user", "content": "안녕"}], tools=[])
    sent = beta.calls[0]

    assert sent["model"] == "claude-opus-5"
    # opus-5 는 적응형 사고만 받는다 (budget_tokens 는 400)
    assert sent["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert sent["output_config"] == {"effort": "high"}
    # 샘플링 파라미터는 opus-5 에서 제거됐다 — 보내면 400
    assert "temperature" not in sent
    assert "top_p" not in sent
    assert "budget_tokens" not in str(sent["thinking"])
    assert sent["max_tokens"] == 16_000


def test_system_prompt_carries_cache_breakpoint():
    """도구+시스템을 한 번에 캐싱하는 지점. 빠지면 매 턴 전체 프리픽스를 다시 읽는다."""
    provider, beta, _ = make_provider([response(content=[text_block("x")])])
    provider.complete(system="긴 시스템 프롬프트", messages=[], tools=[{"name": "t"}])
    system = beta.calls[0]["system"]
    assert isinstance(system, list)
    assert system[0]["cache_control"] == {"type": "ephemeral"}
    assert system[0]["text"] == "긴 시스템 프롬프트"


def test_fallbacks_are_enabled_by_default():
    provider, beta, plain = make_provider([response(content=[text_block("x")])])
    provider.complete(system="s", messages=[], tools=[])
    assert beta.calls[0]["fallbacks"] == "default"
    assert beta.calls[0]["betas"] == [FALLBACK_BETA]
    assert plain.calls == []


def test_fallbacks_can_be_disabled_by_config():
    config = LLMConfig(provider="claude", api_key="k", fallbacks="")
    provider, beta, plain = make_provider(
        plain_responses=[response(content=[text_block("x")])], config=config
    )
    provider.complete(system="s", messages=[], tools=[])
    assert beta.calls == []
    assert len(plain.calls) == 1


def test_unsupported_beta_degrades_once():
    import anthropic
    import httpx

    error = anthropic.BadRequestError(
        "unknown beta",
        response=httpx.Response(400, request=httpx.Request("POST", "https://x")),
        body=None,
    )
    provider, beta, plain = make_provider(
        plain_responses=[response(content=[text_block("a")]), response(content=[text_block("b")])],
        beta_raises=error,
    )
    provider.complete(system="s", messages=[], tools=[])
    provider.complete(system="s", messages=[], tools=[])
    assert len(beta.calls) == 1, "한 번 실패하면 이후엔 베타 경로를 쓰지 않는다"
    assert len(plain.calls) == 2


def test_type_error_from_old_sdk_degrades():
    provider, beta, plain = make_provider(
        plain_responses=[response(content=[text_block("a")])],
        beta_raises=TypeError("unexpected keyword argument 'fallbacks'"),
    )
    provider.complete(system="s", messages=[], tools=[])
    assert len(plain.calls) == 1


def test_api_error_becomes_llm_error():
    import anthropic
    import httpx

    config = LLMConfig(provider="claude", api_key="k", fallbacks="")
    beta = FakeMessages([])
    plain = FakeMessages(
        [],
        raises=anthropic.APIStatusError(
            "overloaded",
            response=httpx.Response(529, request=httpx.Request("POST", "https://x")),
            body=None,
        ),
    )
    provider = ClaudeProvider(config, client=FakeClient(beta, plain))
    with pytest.raises(LLMError, match="529"):
        provider.complete(system="s", messages=[], tools=[])


def test_missing_api_key_raises_early():
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        ClaudeProvider(LLMConfig(provider="claude", api_key=""))


def test_injected_client_needs_no_api_key():
    provider, _, _ = make_provider(
        [response(content=[text_block("x")])],
        config=LLMConfig(provider="claude", api_key=""),
    )
    assert provider.complete(system="s", messages=[], tools=[]).text == "x"


# ── 응답 해석 ──


def test_parses_text_thinking_and_tools():
    usage = SimpleNamespace(
        input_tokens=120,
        output_tokens=45,
        cache_read_input_tokens=1000,
        cache_creation_input_tokens=0,
    )
    provider, _, _ = make_provider(
        [
            response(
                content=[
                    thinking_block("현재가와 지표를 함께 보자"),
                    text_block("조회하겠다"),
                    tool_block("toolu_1", "get_price", {"ticker": "005930"}),
                ],
                stop_reason="tool_use",
                usage=usage,
            )
        ]
    )
    turn = provider.complete(system="s", messages=[], tools=[])

    assert turn.text == "조회하겠다"
    assert turn.thinking == "현재가와 지표를 함께 보자"
    assert turn.stop_reason == "tool_use"
    assert turn.wants_tools is True
    assert turn.tool_calls[0].name == "get_price"
    assert turn.tool_calls[0].input == {"ticker": "005930"}
    assert turn.usage["input_tokens"] == 120
    assert turn.usage["cache_read_input_tokens"] == 1000
    assert turn.model == "claude-opus-5"


def test_raw_content_is_returned_verbatim():
    """thinking 블록을 가공해서 돌려주면 다음 요청이 400 으로 거부된다."""
    blocks = [thinking_block("내부 추론"), text_block("답")]
    provider, _, _ = make_provider([response(content=blocks)])
    turn = provider.complete(system="s", messages=[], tools=[])
    assert turn.raw_content is blocks


def test_empty_thinking_is_ignored():
    provider, _, _ = make_provider([response(content=[thinking_block(""), text_block("답")])])
    turn = provider.complete(system="s", messages=[], tools=[])
    assert turn.thinking == ""


def test_refusal_is_surfaced():
    provider, _, _ = make_provider(
        [
            response(
                content=[],
                stop_reason="refusal",
                stop_details=SimpleNamespace(category="cyber", explanation="정책 위반"),
            )
        ]
    )
    turn = provider.complete(system="s", messages=[], tools=[])
    assert turn.is_refusal is True
    assert turn.tool_calls == []


def test_pause_turn_flag():
    provider, _, _ = make_provider([response(content=[text_block("중간")], stop_reason="pause_turn")])
    assert provider.complete(system="s", messages=[], tools=[]).is_paused is True


def test_fallback_block_is_tolerated():
    fallback = SimpleNamespace(
        type="fallback",
        from_=SimpleNamespace(model="claude-opus-5"),
        to=SimpleNamespace(model="claude-opus-4-8"),
    )
    provider, _, _ = make_provider(
        [response(content=[fallback, text_block("대체 모델이 답했다")])]
    )
    turn = provider.complete(system="s", messages=[], tools=[])
    assert turn.text == "대체 모델이 답했다"


def test_missing_usage_is_safe():
    provider, _, _ = make_provider([response(content=[text_block("x")], usage=None)])
    assert provider.complete(system="s", messages=[], tools=[]).usage == {}


def test_multiple_text_blocks_joined():
    provider, _, _ = make_provider([response(content=[text_block("첫째"), text_block("둘째")])])
    assert provider.complete(system="s", messages=[], tools=[]).text == "첫째\n둘째"
