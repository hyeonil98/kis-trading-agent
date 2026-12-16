from __future__ import annotations

import pytest

from agent.errors import ToolError
from agent.tools.registry import ToolRegistry, ToolSpec


@pytest.fixture
def registry() -> ToolRegistry:
    reg = ToolRegistry()

    @reg.add(
        "echo",
        "값을 그대로 돌려준다",
        properties={
            "text": {"type": "string"},
            "count": {"type": "integer"},
            "ratio": {"type": "number"},
            "flag": {"type": "boolean"},
            "mode": {"type": "string", "enum": ["a", "b"]},
        },
        required=("text",),
    )
    def echo(text: str, count: int = 1, ratio: float = 1.0, flag: bool = False, mode: str = "a"):
        return {"text": text, "count": count, "ratio": ratio, "flag": flag, "mode": mode}

    @reg.add("boom", "항상 실패한다", properties={})
    def boom():
        raise RuntimeError("터졌다")

    @reg.add("danger", "주문 흉내", properties={}, mutating=True)
    def danger():
        return "ok"

    return reg


def test_schema_shape(registry):
    schemas = {s["name"]: s for s in registry.schemas()}
    assert set(schemas) == {"boom", "danger", "echo"}
    schema = schemas["echo"]["input_schema"]
    assert schema["type"] == "object"
    assert schema["required"] == ["text"]
    assert schema["properties"]["count"]["type"] == "integer"


def test_schema_order_is_stable(registry):
    """도구 순서가 흔들리면 프롬프트 캐시가 매번 깨진다."""
    first = [s["name"] for s in registry.schemas()]
    second = [s["name"] for s in registry.schemas()]
    assert first == second == sorted(first)


def test_call_success(registry):
    result, elapsed = registry.call("echo", {"text": "hi", "count": 3})
    assert result["text"] == "hi"
    assert result["count"] == 3
    assert elapsed >= 0


def test_missing_required(registry):
    with pytest.raises(ToolError, match="필수 인자 누락"):
        registry.call("echo", {"count": 1})


def test_unknown_argument_is_reported(registry):
    with pytest.raises(ToolError, match="모르는 인자"):
        registry.call("echo", {"text": "x", "nope": 1})


def test_unknown_tool(registry):
    with pytest.raises(ToolError, match="존재하지 않는 도구"):
        registry.call("nope", {})


def test_numeric_strings_are_coerced(registry):
    result, _ = registry.call("echo", {"text": "x", "count": "1,200", "ratio": "2.5"})
    assert result["count"] == 1200
    assert result["ratio"] == 2.5


def test_boolean_strings_are_coerced(registry):
    result, _ = registry.call("echo", {"text": "x", "flag": "true"})
    assert result["flag"] is True


def test_float_integer_is_narrowed(registry):
    result, _ = registry.call("echo", {"text": "x", "count": 3.0})
    assert result["count"] == 3


def test_bool_rejected_where_integer_expected(registry):
    with pytest.raises(ToolError, match="boolean"):
        registry.call("echo", {"text": "x", "count": True})


def test_bad_number_reports_clearly(registry):
    with pytest.raises(ToolError, match="정수가 아니다"):
        registry.call("echo", {"text": "x", "count": "열"})


def test_enum_enforced(registry):
    with pytest.raises(ToolError, match="허용되지 않는다"):
        registry.call("echo", {"text": "x", "mode": "z"})


def test_handler_exception_wrapped(registry):
    with pytest.raises(ToolError, match="RuntimeError"):
        registry.call("boom", {})


def test_mutating_flag(registry):
    assert registry.get("danger").mutating is True
    assert registry.get("echo").mutating is False


def test_duplicate_name_rejected(registry):
    with pytest.raises(ValueError, match="중복"):
        registry.register(ToolSpec("echo", "또", lambda: None))


def test_none_values_are_dropped(registry):
    """모델이 선택 인자를 null 로 보내도 기본값이 살아야 한다."""
    result, _ = registry.call("echo", {"text": "x", "count": None})
    assert result["count"] == 1
