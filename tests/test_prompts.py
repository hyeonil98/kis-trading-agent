"""strategies/rules.md 를 시스템 프롬프트에 붙이는 부분."""
from __future__ import annotations

from pathlib import Path

from agent.core.prompts import (
    STRATEGY_HEADER,
    SYSTEM_PROMPT,
    build_system_prompt,
    load_strategy_rules,
)

EXAMPLE_DIR = Path(__file__).resolve().parent.parent / "strategies.example"


def test_no_strategy_dir_gives_base_prompt():
    assert build_system_prompt(None) == SYSTEM_PROMPT


def test_missing_rules_file_gives_base_prompt(tmp_path):
    assert load_strategy_rules(tmp_path) == ""
    assert build_system_prompt(tmp_path) == SYSTEM_PROMPT


def test_blank_rules_file_gives_base_prompt(tmp_path):
    (tmp_path / "rules.md").write_text("  \n\n", encoding="utf-8")
    assert build_system_prompt(tmp_path) == SYSTEM_PROMPT


def test_rules_are_appended_after_base_prompt(tmp_path):
    (tmp_path / "rules.md").write_text("## 매수\n\n- RSI 30 이하만 본다.\n", encoding="utf-8")
    prompt = build_system_prompt(tmp_path)
    # 기본 프롬프트가 앞에 그대로 있어야 프롬프트 캐시 프리픽스와 안전 규칙이 유지된다.
    assert prompt.startswith(SYSTEM_PROMPT + STRATEGY_HEADER)
    assert prompt.endswith("- RSI 30 이하만 본다.\n")


def test_example_rules_load():
    rules = load_strategy_rules(EXAMPLE_DIR)
    assert "매수를 검토하는 조건" in rules
