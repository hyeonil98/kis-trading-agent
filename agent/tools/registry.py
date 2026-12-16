"""도구 레지스트리 — 모델에게 노출할 함수 목록과 그 스키마.

왜 스키마를 직접 쓰는가: 시그니처에서 자동 생성하면 설명이 빈약해지고, 설명이
빈약하면 모델이 도구를 잘못 고른다. 도구 설명은 이 에이전트의 프롬프트 중 가장
중요한 부분이라 손으로 쓴다.

왜 strict 스키마를 쓰지 않는가: 조건 객체(screen_stocks.conditions)처럼 키 집합이
넓은 입력이 있고, strict 는 모든 객체에 additionalProperties:false 를 요구한다.
대신 이 레지스트리가 호출 직전에 타입·필수값·enum 을 검사하고, 실패하면 모델이
고칠 수 있는 문장으로 돌려준다 (tool_result.is_error).
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from agent.errors import AgentError, ToolError

logger = logging.getLogger("agent.tools")

_TYPE_MAP = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
}


@dataclass
class ToolSpec:
    name: str
    description: str
    handler: Callable[..., Any]
    properties: dict[str, dict] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    #: 돈을 움직이는 도구. 저널·로그에서 따로 표시하고, 승인 훅이 먼저 본다.
    mutating: bool = False

    def schema(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": {
                "type": "object",
                "properties": self.properties,
                "required": list(self.required),
            },
        }

    def validate(self, args: dict) -> dict:
        """타입·필수값·enum 검사 후 정규화된 인자를 돌려준다."""
        if not isinstance(args, dict):
            raise ToolError(f"{self.name}: 입력이 객체가 아니다 ({type(args).__name__})")

        unknown = set(args) - set(self.properties)
        if unknown:
            raise ToolError(
                f"{self.name}: 모르는 인자 {sorted(unknown)} "
                f"(사용 가능: {sorted(self.properties)})"
            )
        missing = [key for key in self.required if key not in args or args[key] in (None, "")]
        if missing:
            raise ToolError(f"{self.name}: 필수 인자 누락 {missing}")

        clean: dict = {}
        for key, value in args.items():
            if value is None:
                continue
            spec = self.properties[key]
            expected = spec.get("type", "string")
            python_type = _TYPE_MAP.get(expected, str)

            # 모델이 숫자를 문자열로 보내는 일이 흔하다. 조용히 틀리게 쓰는 것보다
            # 변환해 주는 게 낫다 — 변환이 안 되면 그때 오류를 돌려준다.
            if expected == "integer" and isinstance(value, str):
                try:
                    value = int(value.replace(",", "").strip())
                except ValueError as exc:
                    raise ToolError(f"{self.name}.{key}: 정수가 아니다 ({value!r})") from exc
            elif expected == "number" and isinstance(value, str):
                try:
                    value = float(value.replace(",", "").strip())
                except ValueError as exc:
                    raise ToolError(f"{self.name}.{key}: 숫자가 아니다 ({value!r})") from exc
            elif expected == "boolean" and isinstance(value, str):
                low = value.strip().lower()
                if low in ("true", "1", "yes"):
                    value = True
                elif low in ("false", "0", "no"):
                    value = False
            elif expected == "integer" and isinstance(value, float) and value.is_integer():
                value = int(value)

            if expected == "integer" and isinstance(value, bool):
                raise ToolError(f"{self.name}.{key}: 정수 자리에 boolean 이 왔다")
            if not isinstance(value, python_type):
                raise ToolError(
                    f"{self.name}.{key}: {expected} 가 와야 한다 (받은 값: {value!r})"
                )

            choices = spec.get("enum")
            if choices and value not in choices:
                raise ToolError(
                    f"{self.name}.{key}: {value!r} 는 허용되지 않는다 (가능: {choices})"
                )
            clean[key] = value
        return clean


class ToolRegistry:
    """이름 → ToolSpec. 호출은 전부 이 클래스를 통과한다."""

    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"도구 이름이 중복됐다: {spec.name}")
        self._specs[spec.name] = spec

    def add(
        self,
        name: str,
        description: str,
        *,
        properties: dict[str, dict] | None = None,
        required: tuple[str, ...] = (),
        mutating: bool = False,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """데코레이터 형태의 등록."""

        def wrap(func: Callable[..., Any]) -> Callable[..., Any]:
            self.register(
                ToolSpec(
                    name=name,
                    description=description,
                    handler=func,
                    properties=properties or {},
                    required=required,
                    mutating=mutating,
                )
            )
            return func

        return wrap

    def __contains__(self, name: str) -> bool:
        return name in self._specs

    def __len__(self) -> int:
        return len(self._specs)

    @property
    def names(self) -> list[str]:
        return sorted(self._specs)

    def get(self, name: str) -> ToolSpec:
        spec = self._specs.get(name)
        if spec is None:
            raise ToolError(f"존재하지 않는 도구: {name} (사용 가능: {', '.join(self.names)})")
        return spec

    def schemas(self) -> list[dict]:
        # 순서를 고정해야 프롬프트 캐시가 유지된다 (tools 는 프리픽스의 맨 앞이다).
        return [self._specs[name].schema() for name in self.names]

    def call(self, name: str, args: dict) -> tuple[Any, float]:
        """도구 1건 실행. (결과, 소요시간ms). 실패는 예외로 올린다."""
        spec = self.get(name)
        clean = spec.validate(args or {})
        started = time.perf_counter()
        try:
            result = spec.handler(**clean)
        except AgentError:
            raise
        except TypeError as exc:
            raise ToolError(f"{name}: 인자 조합이 맞지 않다 ({exc})") from exc
        except Exception as exc:  # noqa: BLE001 - 도구 오류는 모델에게 돌려줘야 한다
            raise ToolError(f"{name}: 실행 중 오류 — {type(exc).__name__}: {exc}") from exc
        return result, (time.perf_counter() - started) * 1000
