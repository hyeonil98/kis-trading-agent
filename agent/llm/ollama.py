"""로컬 모델 공급자 — Ollama `/api/chat` (qwen 계열 등).

왜 별도 파일인가: Claude 경로(`claude.py`)는 공식 SDK 로만 호출한다. 로컬 모델은
프로토콜이 완전히 달라서(요청 본문, 도구 스키마, 도구 결과 역할) 섞지 않고 나란히 둔다.
에이전트 루프는 `LLMProvider` 프로토콜만 알므로 둘 다 그대로 꽂힌다.

**번역이 이 파일의 본론이다.** 루프는 Claude 형태의 메시지를 들고 있다:

    {"role": "assistant", "content": <공급자 원형>}
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": ..., ...}]}

Ollama 는 다른 모양을 받는다:

    {"role": "assistant", "content": "", "tool_calls": [{"id", "function": {...}}]}
    {"role": "tool", "tool_call_id": ..., "tool_name": ..., "content": "..."}

그래서 매 호출마다 전체 대화를 Ollama 모양으로 옮긴다. assistant 턴의 원형은
**Ollama 가 돌려준 message dict 그대로** 보관하므로(루프는 손대지 않는다) 번역은
한 방향만 신경 쓰면 된다.

실측(로컬 GPU 서버, qwen4:35b-a3b-q4_K_M)
  · 도구 호출·한국어 왕복 모두 정상. `thinking` 필드를 별도로 돌려준다.
  · 한 턴에 20~60초. 도구를 여러 번 부르는 세션은 몇 분이 걸린다 (timeout 기본 300초).
  · 한글은 반드시 UTF-8 로 직접 인코딩해 보낸다 (`ensure_ascii=False` + `.encode`).
    requests 의 json= 를 쓰면 ensure_ascii 가 켜져 토큰을 2~3배 쓴다.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import requests

from agent.config import LLMConfig
from agent.errors import LLMError
from agent.llm.base import DeltaHook, LLMTurn, ToolCall

logger = logging.getLogger("agent.llm.ollama")

CHAT_PATH = "/api/chat"

#: Ollama assistant 메시지에서 다시 보낼 키. `thinking` 은 **보내지 않는다** —
#: 모델이 자기 추론을 입력으로 다시 읽으면 같은 말을 반복하는 경향이 있고,
#: 서버 버전에 따라 거부하기도 한다. 추론은 저널에만 남긴다.
_REPLAY_KEYS = ("content", "tool_calls")


def to_ollama_tools(tools: list[dict]) -> list[dict]:
    """Anthropic 도구 스키마 → OpenAI/Ollama function 스키마."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool.get("description", ""),
                "parameters": tool.get("input_schema")
                or {"type": "object", "properties": {}},
            },
        }
        for tool in tools
    ]


def to_ollama_messages(system: str, messages: list[dict]) -> list[dict]:
    """루프의 메시지 목록을 Ollama 형태로 옮긴다."""
    out: list[dict] = []
    if system:
        out.append({"role": "system", "content": system})

    # tool_result 를 돌려줄 때 Ollama 는 도구 **이름**을 요구한다. 루프는 id 만
    # 들고 있으므로, 앞선 assistant 턴의 tool_calls 에서 id→이름을 모아 둔다.
    id_to_name: dict[str, str] = {}

    for message in messages:
        role = message.get("role")
        content = message.get("content")

        if role == "assistant":
            if isinstance(content, dict):  # 이 공급자가 만든 원형
                for call in content.get("tool_calls") or []:
                    call_id = str(call.get("id") or "")
                    name = (call.get("function") or {}).get("name", "")
                    if call_id:
                        id_to_name[call_id] = name
                replay = {key: content[key] for key in _REPLAY_KEYS if key in content}
                replay.setdefault("content", "")
                out.append({"role": "assistant", **replay})
            else:
                out.append({"role": "assistant", "content": _flatten(content)})

        elif role == "user":
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        out.append({"role": "user", "content": str(block)})
                    elif block.get("type") == "tool_result":
                        call_id = str(block.get("tool_use_id") or "")
                        body = block.get("content", "")
                        if block.get("is_error"):
                            # 실패를 평문으로만 주면 모델이 성공으로 읽는 일이 있다.
                            body = f"[도구 실패] {body}"
                        out.append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "tool_name": id_to_name.get(call_id, ""),
                                "content": _flatten(body),
                            }
                        )
                    else:
                        out.append({"role": "user", "content": _flatten(block)})
            else:
                out.append({"role": "user", "content": _flatten(content)})

        elif role == "system":
            out.append({"role": "system", "content": _flatten(content)})

    return out


def _flatten(content: Any) -> str:
    """content 가 무엇이든 문자열로. 블록 리스트면 텍스트만 이어 붙인다."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return content.get("text") or content.get("content") or json.dumps(
            content, ensure_ascii=False
        )
    if isinstance(content, list):
        return "\n".join(_flatten(item) for item in content)
    return str(content)


def _collect_stream(res: requests.Response, on_delta: DeltaHook) -> dict:
    """NDJSON 스트림을 읽으며 조각을 흘리고, 비스트리밍 응답과 같은 모양의 dict 로 모은다.

    각 줄의 message.content / message.thinking 은 **조각**이고, tool_calls 는 보통
    한 줄에 통째로 온다. 마지막 줄(done=true)에 토큰 수·소요 시간이 실린다.
    """
    content: list[str] = []
    thinking: list[str] = []
    tool_calls: list[dict] = []
    final: dict = {}
    for line in res.iter_lines():
        if not line:
            continue
        try:
            chunk = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LLMError(f"로컬 모델 스트림이 JSON 이 아니다: {line[:300]!r}") from exc
        if "error" in chunk:
            return chunk
        message = chunk.get("message") or {}
        if message.get("thinking"):
            thinking.append(message["thinking"])
            on_delta("thinking", message["thinking"])
        if message.get("content"):
            content.append(message["content"])
            on_delta("text", message["content"])
        tool_calls.extend(message.get("tool_calls") or [])
        if chunk.get("done"):
            final = chunk
            break

    merged: dict[str, Any] = {"role": "assistant", "content": "".join(content)}
    if thinking:
        merged["thinking"] = "".join(thinking)
    if tool_calls:
        merged["tool_calls"] = tool_calls
    return {**final, "message": merged}


# 연결만 기다리는 시간(초). 응답 시간 한도는 OLLAMA_TIMEOUT.
CONNECT_TIMEOUT = 10

class OllamaProvider:
    name = "ollama"

    def __init__(self, config: LLMConfig, *, session: requests.Session | None = None):
        if not config.base_url:
            raise LLMError("OLLAMA_URL 이 비어 있다")
        self.config = config
        self.url = config.base_url.rstrip("/") + CHAT_PATH
        self._session = session or requests.Session()

    def ping(self) -> str:
        """연결 점검 (모델을 돌리지 않는다): /api/tags 로 서버가 살아 있고 설정한 모델이 있는지."""
        url = self.config.base_url.rstrip("/") + "/api/tags"
        try:
            res = self._session.get(url, headers=self._headers, timeout=(CONNECT_TIMEOUT, 15))
        except requests.ConnectTimeout as exc:
            raise LLMError(f"로컬 모델 서버에 연결하지 못했다 ({url}) — 서버가 켜져 있는지 확인할 것") from exc
        except requests.RequestException as exc:
            raise LLMError(f"로컬 모델 연결 실패 ({url}): {exc}") from exc
        if res.status_code != 200:
            raise LLMError(f"로컬 모델 HTTP {res.status_code}: {res.text[:200]}")
        try:
            names = [m.get("name", "") for m in (res.json().get("models") or [])]
        except ValueError as exc:
            raise LLMError("로컬 모델 /api/tags 응답이 JSON 이 아니다") from exc
        if self.config.model and self.config.model not in names:
            raise LLMError(f"서버에 모델 {self.config.model!r} 이 없다 (있는 것: {', '.join(names[:5]) or '없음'})")
        return f"{self.config.model or '(모델 미지정)'} @ {self.config.base_url}"

    @property
    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.config.auth_token:
            headers["Authorization"] = f"Bearer {self.config.auth_token}"
        return headers

    def complete(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[dict],
        on_delta: DeltaHook | None = None,
    ) -> LLMTurn:
        streaming = on_delta is not None
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": to_ollama_messages(system, messages),
            # 스트리밍이면 NDJSON 한 줄씩 온다. 콜백이 없으면 한 번에 받는다.
            "stream": streaming,
            "options": {
                "temperature": self.config.temperature,
                "num_ctx": self.config.num_ctx,
                "num_predict": self.config.max_tokens,
            },
        }
        if tools:
            body["tools"] = to_ollama_tools(tools)

        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            res = self._session.post(
                self.url,
                headers=self._headers,
                data=payload,
                # (연결, 응답) — 서버가 꺼져 있으면 응답 한도(기본 300초)까지 기다리지 않는다
                timeout=(min(CONNECT_TIMEOUT, self.config.timeout), self.config.timeout),
                stream=streaming,
            )
            if streaming and res.status_code == 200:
                with res:
                    data = _collect_stream(res, on_delta)
                if "error" in data:
                    raise LLMError(f"로컬 모델 오류: {data['error']}")
                return self._to_turn(data)
        except requests.ConnectTimeout as exc:
            raise LLMError(
                f"로컬 모델 서버에 연결하지 못했다 ({self.url}) — 서버가 켜져 있는지, OLLAMA_URL 이 맞는지 확인할 것"
            ) from exc
        except requests.Timeout as exc:
            raise LLMError(
                f"로컬 모델 응답이 {self.config.timeout:.0f}초를 넘었다 "
                "(OLLAMA_TIMEOUT 을 늘리거나 --max-steps 를 줄일 것)"
            ) from exc
        except requests.RequestException as exc:
            raise LLMError(f"로컬 모델 연결 실패 ({self.url}): {exc}") from exc

        if res.status_code != 200:
            raise LLMError(f"로컬 모델 HTTP {res.status_code}: {res.text[:300]}")
        try:
            data = res.json()
        except ValueError as exc:
            raise LLMError(f"로컬 모델 응답이 JSON 이 아니다: {res.text[:300]}") from exc
        if "error" in data:
            raise LLMError(f"로컬 모델 오류: {data['error']}")

        return self._to_turn(data)

    def _to_turn(self, data: dict) -> LLMTurn:
        message = data.get("message") or {}
        calls: list[ToolCall] = []
        for index, raw in enumerate(message.get("tool_calls") or []):
            function = raw.get("function") or {}
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                # 서버/모델에 따라 JSON 문자열로 올 수 있다.
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    arguments = {"_raw": arguments}
            # id 가 없으면 도구 결과를 짝지을 수 없으므로 우리가 만들어 준다.
            call_id = str(raw.get("id") or f"call_{index}_{len(calls)}")
            raw["id"] = call_id
            calls.append(
                ToolCall(id=call_id, name=function.get("name", ""), input=dict(arguments or {}))
            )

        done_reason = str(data.get("done_reason") or "")
        if calls:
            stop_reason = "tool_use"
        elif done_reason == "length":
            stop_reason = "max_tokens"
        else:
            stop_reason = "end_turn"

        usage = {
            "input_tokens": int(data.get("prompt_eval_count") or 0),
            "output_tokens": int(data.get("eval_count") or 0),
            "cache_read_input_tokens": int(data.get("prompt_eval_cached_count") or 0),
        }
        elapsed_sec = (data.get("total_duration") or 0) / 1e9
        if elapsed_sec:
            logger.info(
                "로컬 모델 %s: %.1f초 (in=%d out=%d)",
                self.config.model,
                elapsed_sec,
                usage["input_tokens"],
                usage["output_tokens"],
            )

        return LLMTurn(
            text=(message.get("content") or "").strip(),
            tool_calls=calls,
            stop_reason=stop_reason,
            # 루프가 이 dict 를 그대로 다음 요청에 되돌려 준다 (번역은 위에서 한다).
            raw_content=message,
            thinking=(message.get("thinking") or "").strip(),
            usage=usage,
            model=str(data.get("model") or self.config.model),
        )

    def close(self) -> None:
        self._session.close()
