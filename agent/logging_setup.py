"""구조화 로깅 — 파일은 JSON 한 줄씩, 콘솔은 사람이 읽을 형태.

파일 경로는 사내 표준을 따른다: logs/{YYYY}/{MM}/{YYYYMMDD}_app.log
본문 키는 `message` 로 통일한다. 외부 의존성 없이 표준 logging 만 쓴다.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import sys
from datetime import datetime
from pathlib import Path

_CONFIGURED = False
_RESERVED = {
    "args", "asctime", "created", "exc_info", "exc_text", "filename", "funcName",
    "levelname", "levelno", "lineno", "module", "msecs", "message", "msg", "name",
    "pathname", "process", "processName", "relativeCreated", "stack_info",
    "taskName", "thread", "threadName",
}


class JsonFormatter(logging.Formatter):
    """한 줄 = 한 JSON. extra= 로 넘긴 키는 그대로 실린다."""

    def __init__(self, run_id: str = ""):
        super().__init__()
        self.run_id = run_id
        self.host = socket.gethostname()

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "logged_at": datetime.fromtimestamp(record.created).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "log_type": record.name,
            "source": f"{Path(record.pathname).name}:{record.lineno}",
            "func": record.funcName,
            "message": record.getMessage(),
            "host": self.host,
            "pid": record.process,
        }
        if self.run_id:
            payload["run_id"] = self.run_id
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = value
        return json.dumps(payload, ensure_ascii=False, default=str)


class ConsoleFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)-18s %(message)s", "%H:%M:%S")


def log_path(base: Path, when: datetime | None = None) -> Path:
    now = when or datetime.now()
    return base / f"{now:%Y}" / f"{now:%m}" / f"{now:%Y%m%d}_app.log"


def setup_logging(
    level: str = "INFO",
    logs_dir: Path | None = None,
    *,
    run_id: str = "",
    console: bool = True,
) -> logging.Logger:
    """루트 로거를 한 번만 설정하고 패키지 로거를 돌려준다."""
    global _CONFIGURED
    root = logging.getLogger()
    if _CONFIGURED:
        return logging.getLogger("agent")

    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for handler in list(root.handlers):
        root.removeHandler(handler)

    if console:
        # Windows 콘솔이 cp949 여도 한글이 깨지지 않도록 UTF-8 로 강제한다.
        stream = sys.stderr
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):  # pragma: no cover - 플랫폼 의존
                pass
        console_handler = logging.StreamHandler(stream)
        console_handler.setFormatter(ConsoleFormatter())
        root.addHandler(console_handler)

    if logs_dir is not None:
        target = log_path(Path(logs_dir))
        target.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(target, encoding="utf-8")
        file_handler.setFormatter(JsonFormatter(run_id=run_id))
        root.addHandler(file_handler)

    # 외부 라이브러리 소음 차단
    for noisy in ("urllib3", "httpx", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _CONFIGURED = True
    return logging.getLogger("agent")


def new_run_id() -> str:
    """배치/세션 단위 식별자. 로그와 저널을 같은 키로 묶는다."""
    return f"{datetime.now():%Y%m%d%H%M%S}-{os.getpid()}"


def reset_logging_for_tests() -> None:
    """테스트에서 setup_logging 을 다시 부를 수 있게."""
    global _CONFIGURED
    _CONFIGURED = False
    root = logging.getLogger()
    for handler in list(root.handlers):
        handler.close()
        root.removeHandler(handler)
