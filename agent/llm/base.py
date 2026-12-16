"""LLM 공급자 인터페이스.

에이전트 루프는 이 타입들만 안다. 그래서 테스트에서 MockProvider 로 갈아 끼우고
네트워크 없이 루프 전체(도구 호출·리스크 거부·재시도)를 검증할 수 있다.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

#: 스트리밍 콜백. (종류, 조각) — 종류는
#:   "text"      응답 텍스트 조각
#:   "thinking"  추론 요약 조각
#:   "fallback"  서버측 폴백으로 모델이 바뀌었다 (이미 흘린 조각은 버려진 턴의 것)
#:   "tool"      루프가 도구를 실행하기 직전 (조각 = 도구명)
DeltaHook = Callable[[str, str], None]


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict

    def args_preview(self, max_len: int = 500) -> dict:
        """저널에 남길 인자. 긴 값은 자른다 (reason 같은 자유 서술이 길어질 수 있다)."""
        out: dict = {}
        for key, value in (self.input or {}).items():
            if isinstance(value, (int, float, bool)) or value is None:
                out[key] = value
                continue
            text = value if isinstance(value, str) else str(value)
            out[key] = text if len(text) <= max_len else text[:max_len] + "…"
        return out


@dataclass
class LLMTurn:
    """모델의 한 턴."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"
    #: 공급자 원형 컨텐츠. 다음 요청의 assistant 턴에 **그대로** 돌려줘야 한다
    #: (thinking 블록을 손대면 API 가 거부한다).
    raw_content: Any = None
    thinking: str = ""
    usage: dict = field(default_factory=dict)
    model: str = ""

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)

    @property
    def is_refusal(self) -> bool:
        return self.stop_reason == "refusal"

    @property
    def is_paused(self) -> bool:
        return self.stop_reason == "pause_turn"


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def complete(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[dict],
        on_delta: DeltaHook | None = None,
    ) -> LLMTurn:
        """메시지 목록과 도구 스키마를 받아 한 턴을 생성한다.

        on_delta 를 주면 생성되는 대로 조각을 흘린다. 돌려주는 LLMTurn 은 스트리밍
        여부와 상관없이 같다 (루프는 완성된 턴만 본다).
        """
        ...


def tool_result_block(tool_use_id: str, content: str, *, is_error: bool = False) -> dict:
    """tool_result 블록 1개. 실패도 반드시 블록으로 돌려줘야 한다 —
    빠뜨리면 API 가 '짝이 맞지 않는 tool_use' 로 거부한다."""
    block = {"type": "tool_result", "tool_use_id": tool_use_id, "content": content}
    if is_error:
        block["is_error"] = True
    return block


def tool_result_message(blocks: list[dict]) -> dict:
    """여러 도구 결과를 **하나의** user 메시지로 묶는다.

    병렬 호출 결과를 여러 메시지로 쪼개면 모델이 병렬 호출을 그만둔다.
    """
    return {"role": "user", "content": blocks}
