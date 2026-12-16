"""LLM 공급자."""

from agent.config import LLMConfig
from agent.errors import LLMError
from agent.llm.base import LLMProvider, LLMTurn, ToolCall, tool_result_block, tool_result_message
from agent.llm.claude import ClaudeProvider
from agent.llm.mock import MockProvider
from agent.llm.ollama import OllamaProvider

__all__ = [
    "LLMProvider",
    "LLMTurn",
    "ToolCall",
    "ClaudeProvider",
    "OllamaProvider",
    "MockProvider",
    "tool_result_block",
    "tool_result_message",
    "build_provider",
]


def build_provider(config: LLMConfig, **kwargs) -> LLMProvider:
    if config.provider == "claude":
        return ClaudeProvider(config, **kwargs)
    if config.provider == "ollama":
        return OllamaProvider(config, **kwargs)
    if config.provider == "mock":
        return MockProvider(kwargs.get("script"))
    raise LLMError(f"알 수 없는 LLM_PROVIDER: {config.provider}")
