"""한국 시각(KST, UTC+9) — 장 시간·거래일·'오늘' 판단은 서버가 어느 시간대에 있든 KST 로 한다.

한국은 서머타임이 없어 고정 오프셋이면 된다 (Windows 에는 tzdata 가 없을 수 있어 zoneinfo 를 쓰지 않는다).
반환값은 시간대 없는(naive) datetime 이다 — 기존 코드·KIS 응답의 시각 문자열과 그대로 비교된다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9), "KST")


def now_kst() -> datetime:
    return datetime.now(KST).replace(tzinfo=None)
