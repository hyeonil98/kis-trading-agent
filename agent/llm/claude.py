"""Claude 공급자 — 공식 anthropic SDK 를 쓴다.

선택한 설정과 이유
  · `claude-opus-5` 기본. 장중 판단은 한 번 틀리면 돈이 나가므로 능력 우선이다.
  · **적응형 사고(adaptive thinking)** + `effort`. opus-5 는 thinking 이 기본으로
    켜져 있고, `budget_tokens` 는 400 을 돌려준다. 깊이는 effort 로 조절한다.
  · `display="summarized"` 로 추론 요약을 받아 저널에 남긴다. 기본값(omitted)이면
    thinking 블록의 본문이 빈 문자열이라 복기할 재료가 없다.
  · **프롬프트 캐시** — 시스템 프롬프트 끝에 breakpoint 를 둔다. 도구 스키마가
    tools → system → messages 순으로 렌더되므로 이 한 지점이 둘을 함께 캐싱한다.
    그래서 시스템 프롬프트에 '현재 시각' 같은 변하는 값을 넣지 않는다 (프리픽스가
    매 요청 달라지면 캐시가 전부 무효가 된다).
  · **거절 폴백** — opus-5 의 안전 분류기가 요청을 거절하면 `stop_reason="refusal"`
    로 HTTP 200 이 온다. 서버측 폴백(`fallbacks="default"`)을 기본으로 켜 두고,
    계정·SDK 가 이 베타를 받지 않으면 한 번 감지해 비활성화한 뒤 계속 진행한다.
"""
from __future__ import annotations

import logging
from typing import Any

from agent.config import LLMConfig
from agent.errors import LLMError
from agent.llm.base import DeltaHook, LLMTurn, ToolCall

logger = logging.getLogger("agent.llm")

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class _NeverRaised(Exception):
    """anthropic 패키지가 없을 때 except 절을 비활성화하는 자리표."""


def _error_types() -> tuple[type[BaseException], type[BaseException], type[BaseException]]:
    """SDK 예외 클래스. 패키지가 없으면(주입된 클라이언트로 테스트하는 경우)
    아무것도 잡지 않는 자리표를 돌려준다."""
    try:
        import anthropic  # noqa: PLC0415
    except ImportError:  # pragma: no cover - 패키지 없는 환경
        return _NeverRaised, _NeverRaised, _NeverRaised
    return anthropic.BadRequestError, anthropic.APIStatusError, anthropic.APIConnectionError


def _send(api: Any, on_delta: DeltaHook | None, **kwargs):
    """요청 1건. on_delta 가 없으면 기존처럼 create, 있으면 stream 으로 조각을 흘린다.

    스트리밍이어도 돌려주는 것은 완성된 Message 다 (`get_final_message`) — 루프와
    `_to_turn` 은 두 경로를 구분하지 않는다. 연결 오류·HTTP 오류는 stream 진입
    시점에 같은 예외 타입으로 올라오므로 호출자의 except 가 그대로 잡는다.
    """
    if on_delta is None:
        return api.create(**kwargs)
    with api.stream(**kwargs) as stream:
        for event in stream:
            kind = getattr(event, "type", "")
            if kind == "content_block_delta":
                delta = event.delta
                if delta.type == "text_delta":
                    on_delta("text", delta.text)
                elif delta.type == "thinking_delta":
                    on_delta("thinking", delta.thinking)
            elif (
                kind == "content_block_start"
                and getattr(event.content_block, "type", "") == "fallback"
            ):
                # 앞서 흘린 조각은 거절된 모델의 것이다. 화면이 알 수 있게 알린다.
                on_delta("fallback", "")
        return stream.get_final_message()


class ClaudeProvider:
    name = "claude"

    def __init__(self, config: LLMConfig, *, client: Any = None):
        self.config = config
        self._client = client
        self._use_fallbacks = bool(config.fallbacks)
        if client is None and not config.api_key:
            raise LLMError(
                "ANTHROPIC_API_KEY 가 없다. .env 에 키를 넣거나 LLM_PROVIDER=mock 으로 둘 것"
            )

    @property
    def client(self):
        if self._client is None:
            try:
                import anthropic  # noqa: PLC0415 - 선택적 의존성
            except ImportError as exc:  # pragma: no cover
                raise LLMError("anthropic 패키지가 없다 (pip install anthropic)") from exc
            self._client = anthropic.Anthropic(api_key=self.config.api_key or None)
        return self._client

    # ── 요청 조립 ──

    def _request_kwargs(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        return {
            "model": self.config.model,
            "max_tokens": self.config.max_tokens,
            # 캐시 breakpoint: 안정적인 프리픽스(도구 + 시스템)의 끝.
            "system": [
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": messages,
            "tools": tools,
            "thinking": {"type": "adaptive", "display": self.config.thinking_display},
            "output_config": {"effort": self.config.effort},
        }

    def complete(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[dict],
        on_delta: DeltaHook | None = None,
    ) -> LLMTurn:
        kwargs = self._request_kwargs(system, messages, tools)
        response = self._call(kwargs, on_delta)
        return self._to_turn(response)

    def _call(self, kwargs: dict, on_delta: DeltaHook | None = None):
        bad_request, status_error, connection_error = _error_types()

        if self._use_fallbacks:
            try:
                return _send(
                    self.client.beta.messages,
                    on_delta,
                    **kwargs,
                    betas=[FALLBACK_BETA],
                    fallbacks=self.config.fallbacks,
                )
            except bad_request as exc:
                # 베타를 못 쓰는 계정/구버전 SDK. 한 번만 감지하고 이후엔 붙이지 않는다.
                logger.warning("서버측 폴백 비활성화 (%s) — 이후 요청은 폴백 없이 보낸다", exc)
                self._use_fallbacks = False
            except TypeError as exc:
                logger.warning("SDK 가 fallbacks 인자를 모른다 (%s) — 폴백 비활성화", exc)
                self._use_fallbacks = False
            except status_error as exc:
                status = getattr(exc, "status_code", "?")
                raise LLMError(f"Claude 호출 실패 (HTTP {status}): {exc}") from exc
            except connection_error as exc:
                raise LLMError(f"Claude 연결 실패: {exc}") from exc

        try:
            return _send(self.client.messages, on_delta, **kwargs)
        except status_error as exc:
            status = getattr(exc, "status_code", "?")
            raise LLMError(f"Claude 호출 실패 (HTTP {status}): {exc}") from exc
        except connection_error as exc:
            raise LLMError(f"Claude 연결 실패: {exc}") from exc

    # ── 응답 해석 ──

    @staticmethod
    def _to_turn(response) -> LLMTurn:
        texts: list[str] = []
        thinking: list[str] = []
        calls: list[ToolCall] = []

        for block in response.content or []:
            kind = getattr(block, "type", "")
            if kind == "text":
                texts.append(block.text)
            elif kind == "thinking":
                summary = getattr(block, "thinking", "") or ""
                if summary:
                    thinking.append(summary)
            elif kind == "tool_use":
                calls.append(
                    ToolCall(id=block.id, name=block.name, input=dict(block.input or {}))
                )
            elif kind == "fallback":
                # 폴백이 일어난 지점. 어떤 모델이 거절했고 누가 이어받았는지 남긴다.
                logger.warning(
                    "모델 폴백: %s → %s",
                    getattr(getattr(block, "from_", None), "model", "?"),
                    getattr(getattr(block, "to", None), "model", "?"),
                )

        usage = getattr(response, "usage", None)
        usage_dict = {}
        if usage is not None:
            for field_name in (
                "input_tokens",
                "output_tokens",
                "cache_creation_input_tokens",
                "cache_read_input_tokens",
            ):
                value = getattr(usage, field_name, None)
                if value is not None:
                    usage_dict[field_name] = value

        turn = LLMTurn(
            text="\n".join(t for t in texts if t).strip(),
            tool_calls=calls,
            stop_reason=getattr(response, "stop_reason", "") or "end_turn",
            raw_content=response.content,
            thinking="\n".join(thinking).strip(),
            usage=usage_dict,
            model=getattr(response, "model", "") or "",
        )

        if turn.is_refusal:
            details = getattr(response, "stop_details", None)
            logger.error(
                "모델이 요청을 거절했다 (category=%s): %s",
                getattr(details, "category", None),
                getattr(details, "explanation", ""),
            )
        return turn
