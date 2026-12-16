"""저널 — 에이전트가 무엇을 보고 무엇을 했는지 한 줄씩 남긴다.

로그와 분리하는 이유: 로그는 운영자가 읽고, 저널은 **복기와 감사**가 읽는다.
"왜 이 주문이 났나"를 나중에 추적할 수 있어야 하므로 모델의 추론 요약, 도구 호출
인자, 리스크 거부 사유까지 같은 run_id 로 묶어 남긴다.
"""
from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agent.timeutil import now_kst

logger = logging.getLogger("agent.journal")


class Journal:
    """logs/journal/{YYYYMMDD}.jsonl 에 append. 프로세스 안에서 스레드 안전."""

    def __init__(self, base_dir: Path, run_id: str = "", *, enabled: bool = True):
        self.base_dir = Path(base_dir) / "journal"
        self.run_id = run_id
        self.enabled = enabled
        self._lock = threading.Lock()
        self._entries: list[dict] = []
        self._observers: list[Callable[[dict], None]] = []
        if enabled:
            self.base_dir.mkdir(parents=True, exist_ok=True)

    @property
    def path(self) -> Path:
        return self.base_dir / f"{now_kst():%Y%m%d}.jsonl"

    def subscribe(self, callback: Callable[[dict], None]) -> Callable[[], None]:
        """기록이 생길 때마다 호출받는다. 해지 함수를 돌려준다.

        웹 UI 가 진행 상황을 실시간으로 보여주는 데 쓴다. 에이전트 루프는 이미
        모든 턴·도구 호출을 저널에 쓰므로, 루프를 건드리지 않고 같은 흐름을 중계한다.
        """
        with self._lock:
            self._observers.append(callback)

        def unsubscribe() -> None:
            with self._lock:
                if callback in self._observers:
                    self._observers.remove(callback)

        return unsubscribe

    def write(self, event: str, payload: dict[str, Any] | None = None) -> dict:
        entry = {
            "ts": now_kst().isoformat(timespec="milliseconds"),
            "run_id": self.run_id,
            "event": event,
            **(payload or {}),
        }
        with self._lock:
            self._entries.append(entry)
            if self.enabled:
                line = json.dumps(entry, ensure_ascii=False, default=str)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            observers = list(self._observers)

        # 구독자 예외가 기록을 막지 않게 락 밖에서 호출한다 (웹 클라이언트가 끊겼을 때).
        for callback in observers:
            try:
                callback(entry)
            except Exception:  # noqa: BLE001 - 중계 실패는 저널의 문제가 아니다
                logger.debug("저널 구독자 호출 실패", exc_info=True)
        return entry

    @property
    def entries(self) -> list[dict]:
        """이 프로세스에서 쓴 기록 (테스트·요약용)."""
        with self._lock:
            return list(self._entries)

    def events(self, event: str) -> list[dict]:
        return [e for e in self.entries if e.get("event") == event]

    def read_day(self, day: str | None = None) -> list[dict]:
        """지난 저널을 다시 읽는다. day 는 YYYYMMDD."""
        stamp = day or f"{now_kst():%Y%m%d}"
        target = self.base_dir / f"{stamp}.jsonl"
        if not target.exists():
            return []
        rows = []
        for line in target.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows
