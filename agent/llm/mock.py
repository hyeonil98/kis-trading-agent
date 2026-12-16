"""가짜 공급자 — 네트워크 없이 에이전트 루프를 검증한다.

스크립트는 턴 목록이다. 각 턴은
  · {"text": "..."}                                       → 답하고 종료
  · {"tools": [{"name": "get_price", "input": {...}}]}     → 도구 호출
  · {"text": "...", "stop_reason": "refusal"}              → 거절 상황 재현
로 쓴다. 스크립트가 소진되면 마지막 턴을 반복하지 않고 end_turn 텍스트를 돌려준다
(무한 루프를 테스트에서 재현하지 않기 위해).
"""
from __future__ import annotations

from agent.llm.base import DeltaHook, LLMTurn, ToolCall


class MockProvider:
    name = "mock"

    def __init__(self, script: list[dict] | None = None, *, model: str = "mock-1"):
        self.script = list(script or [])
        self.model = model
        #: 받은 요청 기록 — 프롬프트·도구 스키마·메시지 흐름을 검증할 때 쓴다.
        self.requests: list[dict] = []
        self._index = 0

    def complete(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[dict],
        on_delta: DeltaHook | None = None,
    ) -> LLMTurn:
        turn = self._next_turn(system, messages, tools)
        if on_delta is not None:
            # 실제 공급자처럼 추론 → 본문 순서로, 몇 글자씩 나눠 흘린다.
            for kind, body in (("thinking", turn.thinking), ("text", turn.text)):
                for start in range(0, len(body), 8):
                    on_delta(kind, body[start : start + 8])
        return turn

    def _next_turn(self, system: str, messages: list[dict], tools: list[dict]) -> LLMTurn:
        self.requests.append(
            {
                "system": system,
                "messages": list(messages),
                "tool_names": [t["name"] for t in tools],
            }
        )
        if self._index >= len(self.script):
            return LLMTurn(
                text="(mock: 스크립트가 끝났다)",
                stop_reason="end_turn",
                raw_content=[{"type": "text", "text": "(mock: 스크립트가 끝났다)"}],
                model=self.model,
            )

        step = self.script[self._index]
        self._index += 1
        text = step.get("text", "")
        calls = [
            ToolCall(
                id=call.get("id") or f"toolu_mock_{self._index}_{position}",
                name=call["name"],
                input=dict(call.get("input") or {}),
            )
            for position, call in enumerate(step.get("tools", []))
        ]
        raw: list[dict] = []
        if text:
            raw.append({"type": "text", "text": text})
        raw.extend(
            {"type": "tool_use", "id": call.id, "name": call.name, "input": call.input}
            for call in calls
        )
        stop_reason = step.get("stop_reason") or ("tool_use" if calls else "end_turn")
        return LLMTurn(
            text=text,
            tool_calls=calls,
            stop_reason=stop_reason,
            raw_content=raw or [{"type": "text", "text": ""}],
            thinking=step.get("thinking", ""),
            usage={"input_tokens": 0, "output_tokens": 0},
            model=self.model,
        )

    @property
    def turns_used(self) -> int:
        return self._index
