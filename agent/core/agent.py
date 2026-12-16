"""에이전트 루프 — 모델 ↔ 도구 왕복을 직접 돌린다.

**SDK 의 tool_runner(베타)를 쓰지 않는 이유.** 이 루프는 실제 주문을 낼 수 있다.
그래서 (1) 모든 턴과 도구 호출을 같은 run_id 로 저널에 남겨야 하고, (2) 돈을
움직이는 도구는 실행 **전에** 승인 훅을 통과해야 하며, (3) 금융 경로에 베타 API
표면을 끼워 넣지 않는 편이 낫다. 세 번째는 공식 가이드가 수동 루프를 허용하는
사유(베타 의존을 피함)에 해당한다.

루프가 지키는 것
  · assistant 턴의 content 는 **원형 그대로** 되돌린다 (thinking 블록을 건드리면 400).
  · 병렬 도구 호출의 결과는 **하나의** user 메시지로 묶는다 (쪼개면 모델이 병렬
    호출을 그만둔다).
  · 실패한 도구도 결과 블록을 돌려준다 (`is_error: true`). 빠뜨리면 다음 요청이
    '짝 없는 tool_use' 로 거부된다.
  · `pause_turn` 은 같은 대화를 다시 보내 이어 받는다.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from agent.config import Settings
from agent.core.journal import Journal
from agent.core.prompts import build_system_prompt, session_brief
from agent.core.risk import is_market_open
from agent.errors import AgentError, LLMError
from agent.llm.base import (
    DeltaHook,
    LLMProvider,
    LLMTurn,
    tool_result_block,
    tool_result_message,
)
from agent.timeutil import now_kst
from agent.tools.context import ToolContext
from agent.tools.registry import ToolRegistry

logger = logging.getLogger("agent.loop")

#: 도구 결과가 이보다 길면 잘라서 넣는다. 컨텍스트를 한 번에 태워 버리지 않기 위해.
MAX_TOOL_RESULT_CHARS = 20_000

#: 승인 훅. (도구명, 인자) → True 면 실행한다.
ApprovalHook = Callable[[str, dict], bool]

#: 도구 결과 훅. (도구명, 인자, 결과 원본) — 잘리기 전의 결과다. 웹 화면이 차트를 그린다.
ToolResultHook = Callable[[str, dict, object], None]


@dataclass
class ToolInvocation:
    name: str
    args: dict
    ok: bool
    elapsed_ms: float
    result_preview: str = ""
    error: str = ""


@dataclass
class AgentResult:
    answer: str
    steps: int
    stop_reason: str
    invocations: list[ToolInvocation] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    messages: list[dict] = field(default_factory=list)
    thinking: list[str] = field(default_factory=list)
    truncated: bool = False

    @property
    def tool_calls(self) -> int:
        return len(self.invocations)

    @property
    def failed_tool_calls(self) -> int:
        return sum(1 for i in self.invocations if not i.ok)

    def summary(self) -> str:
        parts = [
            f"{self.steps}턴",
            f"도구 {self.tool_calls}회",
        ]
        if self.failed_tool_calls:
            parts.append(f"실패 {self.failed_tool_calls}회")
        if self.usage:
            parts.append(
                f"토큰 in={self.usage.get('input_tokens', 0):,} "
                f"out={self.usage.get('output_tokens', 0):,}"
            )
        if self.usage.get("cache_read_input_tokens"):
            parts.append(f"캐시읽기 {self.usage['cache_read_input_tokens']:,}")
        return " · ".join(parts)


class TradingAgent:
    def __init__(
        self,
        settings: Settings,
        provider: LLMProvider,
        registry: ToolRegistry,
        journal: Journal,
        context: ToolContext,
        *,
        approval_hook: ApprovalHook | None = None,
        system_prompt: str | None = None,
        on_delta: DeltaHook | None = None,
        on_tool_result: ToolResultHook | None = None,
    ):
        self.settings = settings
        self.provider = provider
        self.registry = registry
        self.journal = journal
        self.context = context
        self.approval_hook = approval_hook
        #: 스트리밍 콜백. 없으면 공급자는 턴을 한 번에 받는다.
        self.on_delta = _guarded(on_delta) if on_delta is not None else None
        #: 성공한 도구의 결과 원본을 받는 콜백 (보여주기 전용 — 실패해도 루프는 계속).
        self.on_tool_result = on_tool_result
        # 지정하지 않으면 기본 프롬프트에 strategies/rules.md(있을 때만)를 붙인다.
        self.system_prompt = (
            system_prompt
            if system_prompt is not None
            else build_system_prompt(settings.project_root / "strategies")
        )

    # ── 공개 API ──

    def run(
        self,
        task: str,
        *,
        max_steps: int | None = None,
        history: list[dict] | None = None,
    ) -> AgentResult:
        """한 요청을 끝까지 처리한다. history 를 주면 이어서 대화한다."""
        limit = max_steps or self.settings.max_steps
        messages: list[dict] = list(history or [])
        messages.append({"role": "user", "content": self._first_message(task, fresh=not history)})

        tools = self.registry.schemas()
        invocations: list[ToolInvocation] = []
        thinking_log: list[str] = []
        usage_total: dict = {}
        answer = ""
        stop_reason = "end_turn"
        truncated = False
        step = 0

        self.journal.write(
            "session_start",
            {
                "task": task,
                "env": self.settings.kis_env,
                "model": getattr(self.provider, "name", "?"),
                "orders_enabled": self.settings.allow_orders,
                "dry_run": self.settings.dry_run,
                "max_steps": limit,
                "tools": self.registry.names,
            },
        )

        while step < limit:
            step += 1
            try:
                turn = self._complete(messages, tools)
            except LLMError as exc:
                self.journal.write("llm_error", {"step": step, "error": str(exc)})
                raise

            self._accumulate_usage(usage_total, turn.usage)
            if turn.thinking:
                thinking_log.append(turn.thinking)
            self.journal.write(
                "llm_turn",
                {
                    "step": step,
                    "stop_reason": turn.stop_reason,
                    "text": turn.text[:2000],
                    "thinking": turn.thinking[:4000],
                    "tool_calls": [
                        {"name": c.name, "input": c.args_preview()} for c in turn.tool_calls
                    ],
                    "usage": turn.usage,
                    "model": turn.model,
                },
            )

            messages.append({"role": "assistant", "content": turn.raw_content})
            stop_reason = turn.stop_reason

            if turn.is_refusal:
                answer = turn.text or (
                    "모델이 이 요청에 응답하지 않았다 (안전 정책). 요청을 다시 표현해 볼 것."
                )
                break

            if turn.is_paused:
                # 서버측 도구가 반복 한도에 걸린 경우. 같은 대화를 그대로 다시 보낸다.
                logger.info("pause_turn — 대화를 이어서 재요청한다 (step %d)", step)
                continue

            if turn.stop_reason == "max_tokens":
                logger.warning("응답이 max_tokens 에서 끊겼다 (step %d)", step)
                truncated = True

            if not turn.wants_tools:
                answer = turn.text
                break

            blocks, step_invocations = self._run_tools(turn, step)
            invocations.extend(step_invocations)
            messages.append(tool_result_message(blocks))
        else:
            truncated = True
            stop_reason = "max_steps"
            logger.warning("최대 턴 수(%d)에 도달했다", limit)
            answer = self._force_summary(messages, usage_total, thinking_log) or (
                f"최대 턴 수({limit})에 도달해 중단했다. 지금까지 도구 {len(invocations)}회 호출."
            )

        result = AgentResult(
            answer=answer,
            steps=step,
            stop_reason=stop_reason,
            invocations=invocations,
            usage=usage_total,
            messages=messages,
            thinking=thinking_log,
            truncated=truncated,
        )
        self.journal.write(
            "session_end",
            {
                "steps": result.steps,
                "stop_reason": result.stop_reason,
                "tool_calls": result.tool_calls,
                "failed_tool_calls": result.failed_tool_calls,
                "usage": result.usage,
                "answer": result.answer[:4000],
            },
        )
        return result

    # ── 내부 ──

    def _complete(self, messages: list[dict], tools: list[dict]) -> LLMTurn:
        # 콜백이 없으면 on_delta 를 아예 넘기지 않는다 — 스트리밍을 모르는 공급자
        # (테스트 대역, 외부 구현)도 그대로 꽂히게.
        extra = {"on_delta": self.on_delta} if self.on_delta is not None else {}
        return self.provider.complete(
            system=self.system_prompt, messages=messages, tools=tools, **extra
        )

    def _first_message(self, task: str, *, fresh: bool) -> str:
        if not fresh:
            return task
        last_trade_date = ""
        if self.context.db_available:
            try:
                last_trade_date = self.context.repo.last_trading_date()
            except AgentError:
                last_trade_date = ""
        now = now_kst()
        brief = session_brief(
            now=now.strftime("%Y-%m-%d %H:%M:%S (%a)"),
            env=self.settings.kis_env,
            account=self.settings.masked_account,
            orders_enabled=self.settings.allow_orders,
            dry_run=self.settings.dry_run,
            market_open=is_market_open(now),
            db_available=self.context.db_available,
            last_trade_date=last_trade_date,
        )
        return f"{brief}\n\n{task}"

    def _run_tools(self, turn: LLMTurn, step: int) -> tuple[list[dict], list[ToolInvocation]]:
        blocks: list[dict] = []
        invocations: list[ToolInvocation] = []

        for call in turn.tool_calls:
            spec_mutating = call.name in self.registry and self.registry.get(call.name).mutating

            # 중첩 if 를 유지한다 — 안전 게이트라서 "훅이 있는가"와 "훅이 뭐라고 했는가"를
            # 한 줄에 섞으면 읽는 사람이 호출 시점을 헷갈린다.
            if spec_mutating and self.approval_hook is not None:  # noqa: SIM102
                if not self.approval_hook(call.name, call.input):
                    message = "사용자가 이 주문을 승인하지 않았다. 다른 방법을 제안하거나 중단할 것."
                    self.journal.write(
                        "tool_denied", {"step": step, "tool": call.name, "args": call.input}
                    )
                    blocks.append(tool_result_block(call.id, message, is_error=True))
                    invocations.append(
                        ToolInvocation(call.name, call.input, False, 0.0, error="사용자 거부")
                    )
                    continue

            if self.on_delta is not None:
                self.on_delta("tool", call.name)
            try:
                result, elapsed = self.registry.call(call.name, call.input)
                payload = _stringify(result)
                if len(payload) > MAX_TOOL_RESULT_CHARS:
                    payload = (
                        payload[:MAX_TOOL_RESULT_CHARS]
                        + f"\n...(결과가 길어 {MAX_TOOL_RESULT_CHARS:,}자에서 잘렸다. "
                        "범위를 좁혀 다시 호출할 것)"
                    )
                blocks.append(tool_result_block(call.id, payload))
                invocations.append(
                    ToolInvocation(
                        call.name, call.input, True, elapsed, result_preview=payload[:500]
                    )
                )
                self.journal.write(
                    "tool_call",
                    {
                        "step": step,
                        "tool": call.name,
                        "args": call.input,
                        "ok": True,
                        "elapsed_ms": round(elapsed, 1),
                        "mutating": spec_mutating,
                        "result_preview": payload[:1000],
                    },
                )
                self._emit_result(call.name, call.input, result)
            except AgentError as exc:
                # 도구 실패는 루프를 죽이지 않는다. 모델이 사유를 보고 고칠 수 있게 돌려준다.
                message = f"오류: {exc}"
                blocks.append(tool_result_block(call.id, message, is_error=True))
                invocations.append(
                    ToolInvocation(call.name, call.input, False, 0.0, error=str(exc))
                )
                logger.warning("도구 실패 %s: %s", call.name, exc)
                self.journal.write(
                    "tool_call",
                    {
                        "step": step,
                        "tool": call.name,
                        "args": call.input,
                        "ok": False,
                        "mutating": spec_mutating,
                        "error": str(exc),
                    },
                )
        return blocks, invocations

    def _emit_result(self, name: str, args: dict, result: object) -> None:
        if self.on_tool_result is None:
            return
        try:
            self.on_tool_result(name, args, result)
        except Exception:  # noqa: BLE001 - 표시 실패가 도구 루프를 죽이면 안 된다
            logger.warning("도구 결과 콜백 실패: %s", name, exc_info=True)

    def _force_summary(
        self, messages: list[dict], usage_total: dict, thinking_log: list[str]
    ) -> str:
        """턴 한도에 걸렸을 때, 도구 없이 한 번 더 물어 결론만 받는다."""
        messages.append(
            {
                "role": "user",
                "content": "턴 한도에 도달했다. 더 도구를 쓰지 말고, 지금까지 확인한 것만으로 "
                "결론과 남은 불확실성을 정리해 답하라.",
            }
        )
        try:
            turn = self._complete(messages, [])
        except LLMError as exc:
            logger.warning("마무리 요약 실패: %s", exc)
            return ""
        self._accumulate_usage(usage_total, turn.usage)
        if turn.thinking:
            thinking_log.append(turn.thinking)
        messages.append({"role": "assistant", "content": turn.raw_content})
        return turn.text

    @staticmethod
    def _accumulate_usage(total: dict, usage: dict) -> None:
        for key, value in (usage or {}).items():
            if isinstance(value, (int, float)):
                total[key] = total.get(key, 0) + value


def _guarded(hook: DeltaHook) -> DeltaHook:
    """화면 콜백의 실패가 턴을 죽이지 않게 한다.

    스트리밍은 보여주기일 뿐이다. 터미널이 닫혔거나 브라우저가 끊겨 콜백이 터져도
    모델 응답(과 그 뒤의 주문 판단)은 끝까지 받아야 한다. 첫 실패 후에는 끈다.
    """
    state = {"alive": True}

    def call(kind: str, chunk: str) -> None:
        if not state["alive"]:
            return
        try:
            hook(kind, chunk)
        except Exception:  # noqa: BLE001 - 표시 실패는 기록만 하고 넘어간다
            state["alive"] = False
            logger.warning("스트리밍 콜백 실패 — 이 실행에서는 끈다", exc_info=True)

    return call


def _stringify(result) -> str:
    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False, default=str)
