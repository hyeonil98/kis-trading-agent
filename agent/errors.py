"""에이전트 전역 예외.

실패를 빈 값으로 돌려주지 않는다 — 실패를 '데이터 없음'으로 오해하면
그 위에 쌓인 판단이 전부 틀어진다.
"""
from __future__ import annotations


class AgentError(RuntimeError):
    """이 패키지가 던지는 모든 예외의 기반."""


class ConfigError(AgentError):
    """필수 설정이 없거나 값이 잘못됐다."""


class KISAuthError(AgentError):
    """토큰 발급·갱신 실패."""


class KISApiError(AgentError):
    """KIS 가 rt_cd != '0' 으로 답했다."""

    def __init__(self, api: str, tr_id: str, rt_cd: str, msg_cd: str, msg: str):
        super().__init__(f"[{api}] TR={tr_id} rt_cd={rt_cd} {msg_cd} {msg}")
        self.api, self.tr_id, self.rt_cd, self.msg_cd, self.msg = api, tr_id, rt_cd, msg_cd, msg


class KISHttpError(AgentError):
    """HTTP 단계에서 실패했다 (200 이 아니거나 JSON 이 아니다)."""


class OrderBlockedError(AgentError):
    """주문 게이트가 막았다. ALLOW_ORDERS / DRY_RUN 설정 문제."""


class RiskRejectedError(AgentError):
    """리스크 한도를 넘어 주문을 거부했다."""

    def __init__(self, rule: str, detail: str):
        super().__init__(f"[리스크 거부:{rule}] {detail}")
        self.rule, self.detail = rule, detail


class ToolError(AgentError):
    """도구 실행 실패. 에이전트 루프에서 is_error 결과로 모델에 돌려준다."""


class LLMError(AgentError):
    """LLM 호출 실패."""
