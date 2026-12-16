"""로컬 모델 공급자 — 메시지 번역과 응답 해석.

여기가 이 공급자의 전부다. Claude 형태 대화를 Ollama 형태로 잘못 옮기면
모델이 도구 결과를 '못 본' 채로 답하는데, 오류 없이 그럴듯한 답이 나와서
발견이 늦다. 그래서 번역 결과를 한 줄씩 고정한다.
"""
from __future__ import annotations

import json

import pytest
import requests

from agent.config import LLMConfig
from agent.errors import ConfigError, LLMError
from agent.llm.ollama import OllamaProvider, to_ollama_messages, to_ollama_tools

CONFIG = LLMConfig(
    provider="ollama",
    model="qwen4:35b-a3b-q4_K_M",
    base_url="http://localhost:11434",
    auth_token="token-123",
    num_ctx=32_768,
    max_tokens=4096,
)


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def json(self):
        if isinstance(self._payload, str):
            raise ValueError("not json")
        return self._payload


class FakeSession:
    def __init__(self, responses=None, raises=None):
        self.responses = list(responses or [])
        self.raises = raises
        self.calls: list[dict] = []

    def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if self.raises is not None:
            raise self.raises
        if not self.responses:
            raise AssertionError("준비된 응답이 없다")
        return self.responses.pop(0)

    def close(self):
        pass


def reply(content="", *, thinking="", tool_calls=None, done_reason="stop", **extra):
    message = {"role": "assistant", "content": content}
    if thinking:
        message["thinking"] = thinking
    if tool_calls:
        message["tool_calls"] = tool_calls
    return FakeResponse(
        {
            "model": "qwen4:35b-a3b-q4_K_M",
            "message": message,
            "done": True,
            "done_reason": done_reason,
            "prompt_eval_count": 210,
            "eval_count": 57,
            "total_duration": 25_900_000_000,
            **extra,
        }
    )


def make(responses=None, raises=None, config=CONFIG):
    session = FakeSession(responses, raises)
    return OllamaProvider(config, session=session), session


def sent_body(session, index=0) -> dict:
    return json.loads(session.calls[index]["data"].decode("utf-8"))


# ── 도구 스키마 번역 ──


def test_tool_schema_translation():
    anthropic_tools = [
        {
            "name": "get_price",
            "description": "현재가 조회",
            "input_schema": {
                "type": "object",
                "properties": {"ticker": {"type": "string"}},
                "required": ["ticker"],
            },
        }
    ]
    converted = to_ollama_tools(anthropic_tools)
    assert converted == [
        {
            "type": "function",
            "function": {
                "name": "get_price",
                "description": "현재가 조회",
                "parameters": {
                    "type": "object",
                    "properties": {"ticker": {"type": "string"}},
                    "required": ["ticker"],
                },
            },
        }
    ]


def test_tool_without_schema_gets_empty_object():
    converted = to_ollama_tools([{"name": "get_balance", "description": "잔고"}])
    assert converted[0]["function"]["parameters"] == {"type": "object", "properties": {}}


# ── 메시지 번역 ──


def test_system_goes_first():
    out = to_ollama_messages("시스템 프롬프트", [{"role": "user", "content": "안녕"}])
    assert out[0] == {"role": "system", "content": "시스템 프롬프트"}
    assert out[1] == {"role": "user", "content": "안녕"}


def test_tool_result_becomes_tool_role_with_name():
    """Ollama 는 도구 결과에 이름을 요구한다. id→이름은 앞선 assistant 턴에서 가져온다."""
    assistant = {
        "role": "assistant",
        "content": "",
        "thinking": "가격을 봐야겠다",
        "tool_calls": [
            {"id": "call_abc", "function": {"name": "get_price", "arguments": {"ticker": "005930"}}}
        ],
    }
    messages = [
        {"role": "user", "content": "삼성전자 얼마야?"},
        {"role": "assistant", "content": assistant},
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "call_abc", "content": '{"price": 186200}'}
            ],
        },
    ]
    out = to_ollama_messages("", messages)
    assert out[1]["role"] == "assistant"
    assert out[1]["tool_calls"][0]["id"] == "call_abc"
    assert out[2] == {
        "role": "tool",
        "tool_call_id": "call_abc",
        "tool_name": "get_price",
        "content": '{"price": 186200}',
    }


def test_thinking_is_not_replayed():
    """자기 추론을 입력으로 되돌려주면 같은 말을 반복한다. 저널에만 남긴다."""
    assistant = {"role": "assistant", "content": "답", "thinking": "긴 추론"}
    out = to_ollama_messages("", [{"role": "assistant", "content": assistant}])
    assert "thinking" not in out[0]
    assert out[0]["content"] == "답"


def test_tool_error_is_marked_in_content():
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_x",
                    "content": "DB 가 응답하지 않는다",
                    "is_error": True,
                }
            ],
        }
    ]
    out = to_ollama_messages("", messages)
    assert out[0]["content"].startswith("[도구 실패]")


def test_parallel_tool_results_become_separate_tool_messages():
    assistant = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"id": "c1", "function": {"name": "get_price", "arguments": {}}},
            {"id": "c2", "function": {"name": "get_balance", "arguments": {}}},
        ],
    }
    messages = [
        {"role": "assistant", "content": assistant},
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "c1", "content": "A"},
                {"type": "tool_result", "tool_use_id": "c2", "content": "B"},
            ],
        },
    ]
    out = to_ollama_messages("", messages)
    tool_messages = [m for m in out if m["role"] == "tool"]
    assert [m["tool_name"] for m in tool_messages] == ["get_price", "get_balance"]
    assert [m["content"] for m in tool_messages] == ["A", "B"]


def test_unknown_tool_id_still_produces_message():
    """이름을 못 찾아도 결과 블록을 버리지 않는다 — 버리면 모델이 영원히 기다린다."""
    messages = [
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "???", "content": "X"}]}
    ]
    out = to_ollama_messages("", messages)
    assert out[0]["role"] == "tool"
    assert out[0]["tool_name"] == ""


def test_plain_assistant_text_is_flattened():
    messages = [{"role": "assistant", "content": [{"type": "text", "text": "안녕"}]}]
    out = to_ollama_messages("", messages)
    assert out[0] == {"role": "assistant", "content": "안녕"}


def test_mid_conversation_system_message_kept():
    out = to_ollama_messages("", [{"role": "system", "content": "모드 변경"}])
    assert out[0] == {"role": "system", "content": "모드 변경"}


# ── 요청 ──


def test_request_body_shape():
    provider, session = make([reply("안녕하세요")])
    provider.complete(
        system="시스템",
        messages=[{"role": "user", "content": "안녕"}],
        tools=[{"name": "t", "description": "d", "input_schema": {"type": "object"}}],
    )
    body = sent_body(session)
    assert body["model"] == "qwen4:35b-a3b-q4_K_M"
    assert body["stream"] is False, "스트리밍을 켜면 NDJSON 이 와서 파싱이 깨진다"
    assert body["options"]["num_ctx"] == 32_768
    assert body["options"]["num_predict"] == 4096
    assert body["tools"][0]["type"] == "function"
    assert session.calls[0]["url"].endswith("/api/chat")
    assert session.calls[0]["headers"]["Authorization"] == "Bearer token-123"


def test_korean_is_sent_as_utf8_not_escaped():
    """ensure_ascii 로 보내면 한글 한 자가 \\uXXXX 6바이트가 되고 토큰을 2~3배 쓴다."""
    provider, session = make([reply("ok")])
    provider.complete(system="", messages=[{"role": "user", "content": "삼성전자"}], tools=[])
    raw = session.calls[0]["data"]
    assert "삼성전자".encode() in raw
    assert b"\\u" not in raw


def test_no_tools_key_when_empty():
    provider, session = make([reply("ok")])
    provider.complete(system="", messages=[], tools=[])
    assert "tools" not in sent_body(session)


def test_missing_base_url_rejected():
    with pytest.raises(ConfigError, match="OLLAMA_URL"):
        LLMConfig(provider="ollama", model="m", base_url="")


def test_small_num_ctx_rejected():
    with pytest.raises(ConfigError, match="OLLAMA_NUM_CTX"):
        LLMConfig(provider="ollama", model="m", base_url="http://x", num_ctx=4096)


# ── 응답 해석 ──


def test_parses_text_and_thinking():
    provider, _ = make([reply("186,200원이다", thinking="현재가를 확인했다")])
    turn = provider.complete(system="", messages=[], tools=[])
    assert turn.text == "186,200원이다"
    assert turn.thinking == "현재가를 확인했다"
    assert turn.stop_reason == "end_turn"
    assert turn.usage == {
        "input_tokens": 210,
        "output_tokens": 57,
        "cache_read_input_tokens": 0,
    }


def test_parses_tool_calls():
    provider, _ = make(
        [
            reply(
                tool_calls=[
                    {
                        "id": "call_b24cfy5v",
                        "function": {"name": "get_price", "arguments": {"ticker": "005930"}},
                    }
                ]
            )
        ]
    )
    turn = provider.complete(system="", messages=[], tools=[])
    assert turn.stop_reason == "tool_use"
    assert turn.wants_tools is True
    assert turn.tool_calls[0].id == "call_b24cfy5v"
    assert turn.tool_calls[0].name == "get_price"
    assert turn.tool_calls[0].input == {"ticker": "005930"}


def test_string_arguments_are_parsed():
    """모델/서버에 따라 arguments 가 JSON 문자열로 온다."""
    provider, _ = make(
        [reply(tool_calls=[{"id": "c1", "function": {"name": "get_price",
                                                     "arguments": '{"ticker": "000660"}'}}])]
    )
    turn = provider.complete(system="", messages=[], tools=[])
    assert turn.tool_calls[0].input == {"ticker": "000660"}


def test_unparseable_arguments_are_surfaced():
    provider, _ = make(
        [reply(tool_calls=[{"id": "c1", "function": {"name": "t", "arguments": "{깨짐"}}])]
    )
    turn = provider.complete(system="", messages=[], tools=[])
    assert turn.tool_calls[0].input == {"_raw": "{깨짐"}


def test_missing_tool_call_id_is_generated():
    """id 가 없으면 도구 결과를 짝지을 수 없다. 만들어 주고 원형에도 넣어 둔다."""
    provider, _ = make([reply(tool_calls=[{"function": {"name": "get_balance", "arguments": {}}}])])
    turn = provider.complete(system="", messages=[], tools=[])
    call_id = turn.tool_calls[0].id
    assert call_id
    assert turn.raw_content["tool_calls"][0]["id"] == call_id


def test_raw_content_is_the_ollama_message():
    """루프가 이걸 그대로 다음 요청에 되돌려 준다."""
    provider, _ = make([reply("답", thinking="추론")])
    turn = provider.complete(system="", messages=[], tools=[])
    assert turn.raw_content["role"] == "assistant"
    assert turn.raw_content["content"] == "답"


def test_length_stop_becomes_max_tokens():
    provider, _ = make([reply("끊김", done_reason="length")])
    assert provider.complete(system="", messages=[], tools=[]).stop_reason == "max_tokens"


def test_cached_prompt_tokens_reported():
    provider, _ = make([reply("ok", prompt_eval_cached_count=1024)])
    turn = provider.complete(system="", messages=[], tools=[])
    assert turn.usage["cache_read_input_tokens"] == 1024


# ── 실패 처리 ──


def test_http_error_becomes_llm_error():
    provider, _ = make([FakeResponse("model not found", 404)])
    with pytest.raises(LLMError, match="404"):
        provider.complete(system="", messages=[], tools=[])


def test_error_field_becomes_llm_error():
    provider, _ = make([FakeResponse({"error": "model requires more system memory"})])
    with pytest.raises(LLMError, match="system memory"):
        provider.complete(system="", messages=[], tools=[])


def test_non_json_becomes_llm_error():
    provider, _ = make([FakeResponse("<html>502</html>")])
    with pytest.raises(LLMError, match="JSON"):
        provider.complete(system="", messages=[], tools=[])


def test_timeout_message_mentions_the_knob():
    provider, _ = make(raises=requests.Timeout("too slow"))
    with pytest.raises(LLMError, match="OLLAMA_TIMEOUT"):
        provider.complete(system="", messages=[], tools=[])


def test_connect_timeout_is_not_reported_as_slow_model():
    """서버가 꺼져 있으면(Windows 는 21초 뒤 ConnectTimeout) "300초를 넘었다" 가 아니라 연결 실패라고 말한다."""
    provider, session = make(raises=requests.ConnectTimeout("no route"))
    with pytest.raises(LLMError, match="연결하지 못했다") as err:
        provider.complete(system="", messages=[], tools=[])
    assert "OLLAMA_TIMEOUT" not in str(err.value)
    connect, read = session.calls[0]["timeout"]
    assert connect == 10 and read == provider.config.timeout


def test_connection_error_includes_url():
    provider, _ = make(raises=requests.ConnectionError("refused"))
    with pytest.raises(LLMError, match="localhost:11434"):
        provider.complete(system="", messages=[], tools=[])


class _TagsSession:
    def __init__(self, response=None, raises=None):
        self.response, self.raises, self.gets = response, raises, []

    def get(self, url, **kwargs):
        self.gets.append((url, kwargs))
        if self.raises:
            raise self.raises
        return self.response


def test_ping_checks_server_and_model_without_running_it():
    ok_res = FakeResponse({"models": [{"name": CONFIG.model}, {"name": "other"}]})
    session = _TagsSession(ok_res)
    provider = OllamaProvider(CONFIG, session=session)
    assert CONFIG.model in provider.ping()
    assert session.gets[0][0].endswith("/api/tags") and session.gets[0][1]["timeout"][0] == 10
    missing = OllamaProvider(CONFIG, session=_TagsSession(FakeResponse({"models": [{"name": "other"}]})))
    with pytest.raises(LLMError, match="모델"):
        missing.ping()
    down = OllamaProvider(CONFIG, session=_TagsSession(raises=requests.ConnectTimeout("x")))
    with pytest.raises(LLMError, match="연결하지 못했다"):
        down.ping()
