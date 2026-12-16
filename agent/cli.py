"""명령줄 진입점.

    python -m agent.cli status
    python -m agent.cli tools
    python -m agent.cli selftest
    python -m agent.cli ask "삼성전자 지금 들어갈 만한가?"
    python -m agent.cli chat
    python -m agent.cli web                 # 웹 API 서버 (Flask, :8787). 화면은 frontend/ (React)
    python -m agent.cli journal --date 20261209

실주문이 가능한 상태(ALLOW_ORDERS=true, DRY_RUN=false)에서 대화형으로 돌리면
주문 도구는 **기본적으로** 사람의 승인을 받는다. --no-approve 로 끌 수 있지만,
그건 사람이 보지 않는 자동화에서만 쓸 선택지다.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from dataclasses import replace

from agent.config import Settings, load_settings
from agent.core.agent import AgentResult, TradingAgent
from agent.core.journal import Journal
from agent.errors import AgentError, ConfigError, LLMError
from agent.llm import build_provider
from agent.llm.ollama import OllamaProvider
from agent.logging_setup import new_run_id, setup_logging
from agent.timeutil import now_kst
from agent.tools.catalog import build_registry
from agent.tools.context import build_context


def _fix_stdio() -> None:
    """Windows 콘솔(cp949)에서 한글이 깨지지 않게."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


class _NoProvider:
    """status/tools/selftest 처럼 모델을 쓰지 않는 명령용 자리표.

    API 키가 없어도 연결 점검과 도구 목록은 돌아야 한다. 대신 실수로 모델을 호출하면
    조용히 넘어가지 않고 분명한 오류를 낸다.
    """

    name = "none"

    def complete(self, **_kwargs):
        raise LLMError("이 명령은 LLM 을 쓰지 않는다 (ask/chat 에서만 모델을 호출한다)")


def _build(
    args, *, need_llm: bool = True, on_delta=None
) -> tuple[Settings, TradingAgent, Journal]:
    settings = load_settings(args.env_file)
    overrides = {}
    if args.provider and args.provider != settings.llm.provider:
        overrides["provider"] = args.provider
        # 공급자를 바꾸면 모델 이름도 함께 바꿔야 한다. 그대로 두면 로컬 서버에
        # "claude-opus-5" 를 요청해 404 가 난다.
        if args.provider == "ollama":
            model = os.getenv("OLLAMA_MODEL", "").strip()
            if not model:
                raise ConfigError("--provider ollama 를 쓰려면 .env 의 OLLAMA_MODEL 이 필요하다")
            overrides["model"] = model
    if args.effort:
        overrides["effort"] = args.effort
    if overrides:
        # frozen dataclass 라 replace 로 새로 만든다 — __post_init__ 검증도 다시 돈다.
        settings = replace(settings, llm=replace(settings.llm, **overrides))

    run_id = new_run_id()
    setup_logging(settings.log_level, settings.logs_dir, run_id=run_id)
    journal = Journal(settings.logs_dir, run_id=run_id)
    context = build_context(settings, journal)
    registry = build_registry(context)
    provider = build_provider(settings.llm) if need_llm else _NoProvider()

    approve = args.approve
    if approve is None and settings.orders_live and not sys.stdin.isatty():
        # 실주문이 켜져 있는데 승인을 물을 터미널이 없다(파이프·스케줄러·IDE).
        # 조용히 승인을 건너뛰지 않는다 — 명시적으로 --no-approve 를 줄 때만 무승인으로 돈다.
        hook = _refuse_without_terminal
        print("[안전] 터미널이 아니라 승인을 받을 수 없어 주문 도구를 거부한다 "
              "(무승인 실행은 --no-approve 를 명시할 것).")
    else:
        if approve is None:
            approve = settings.orders_live  # 실주문이 켜져 있으면 기본으로 승인을 받는다
        hook = _confirm if approve else None
        if approve:
            print("[안전] 주문 도구는 실행 전에 승인을 요청한다.")

    agent = TradingAgent(
        settings, provider, registry, journal, context, approval_hook=hook, on_delta=on_delta
    )
    return settings, agent, journal


def _refuse_without_terminal(tool: str, args: dict) -> bool:
    del args
    print(f"[거부] {tool} — 승인을 받을 터미널이 없다")
    return False


def _confirm(tool: str, args: dict) -> bool:
    print("\n" + "=" * 62)
    print(f"[승인 요청] {tool}")
    for key, value in args.items():
        print(f"  {key}: {value}")
    print("=" * 62)
    try:
        answer = input("실행할까? (yes 를 정확히 입력): ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n거부로 처리한다.")
        return False
    return answer == "yes"


class _StreamPrinter:
    """모델 출력을 생성되는 대로 터미널에 찍는다.

    추론 요약은 흐리게(지원하는 터미널에서만), 본문은 그대로, 도구 실행은 한 줄로.
    찍은 본문을 모아 두었다가 마지막에 답을 두 번 찍지 않는 데 쓴다.
    """

    def __init__(self, *, show_thinking: bool = True):
        self.show_thinking = show_thinking
        self.color = _supports_color()
        self.mode: str | None = None
        self.text: list[str] = []

    def reset(self) -> None:
        self.mode = None
        self.text = []

    def __call__(self, kind: str, chunk: str) -> None:
        if kind == "tool":
            self._switch(None)
            print(f"  → {chunk}", flush=True)
            return
        if kind == "fallback":
            self._switch(None)
            print("[모델 폴백 — 위 출력은 거절된 응답이고, 아래부터 대체 모델의 응답이다]", flush=True)
            return
        if kind == "thinking" and not self.show_thinking:
            return
        if kind not in ("text", "thinking"):
            return
        if kind != self.mode:
            self._switch(kind)
        if kind == "thinking":
            sys.stdout.write(self._dim(chunk))
        else:
            sys.stdout.write(chunk)
            self.text.append(chunk)
        sys.stdout.flush()

    def already_shown(self, answer: str) -> bool:
        return bool(answer.strip()) and answer.strip() in "".join(self.text)

    def _switch(self, kind: str | None) -> None:
        if self.mode is not None:
            sys.stdout.write("\n")
        if kind == "thinking":
            sys.stdout.write(self._dim("[추론] "))
        elif kind == "text":
            sys.stdout.write("\n")
        self.mode = kind

    def _dim(self, text: str) -> str:
        return f"\033[2m{text}\033[0m" if self.color else text


def _supports_color() -> bool:
    if os.getenv("NO_COLOR") or not sys.stdout.isatty():
        return False
    # 구형 Windows 콘솔은 ANSI 를 그대로 찍는다. Windows Terminal·VS Code 는 지원한다.
    return os.name != "nt" or bool(os.getenv("WT_SESSION") or os.getenv("TERM_PROGRAM"))


def _make_printer(args) -> _StreamPrinter | None:
    if args.no_stream:
        return None
    return _StreamPrinter(show_thinking=not args.hide_thinking)


def _print_result(result: AgentResult, printer: _StreamPrinter | None = None) -> None:
    print("\n" + "─" * 62)
    if printer is None or not printer.already_shown(result.answer):
        print(result.answer or "(모델이 답을 내지 않았다)")
        print("─" * 62)
    print(f"[{result.summary()}]")
    if result.failed_tool_calls:
        for inv in result.invocations:
            if not inv.ok:
                print(f"  ! {inv.name}: {inv.error}")
    if result.truncated:
        print("  ! 응답이 턴/토큰 한도에서 잘렸다")


# ── 서브커맨드 ──


def cmd_status(args) -> int:
    settings, agent, _ = _build(args, need_llm=False)
    status, _ = agent.registry.call("get_market_status", {})
    print(json.dumps(status, ensure_ascii=False, indent=2))
    llm = settings.llm
    if llm.provider == "ollama":
        print(f"\nLLM: ollama / {llm.model} @ {llm.base_url}")
        print(
            f"num_ctx={llm.num_ctx:,} · temperature={llm.temperature} · "
            f"timeout={llm.timeout:.0f}s"
        )
    else:
        print(f"\nLLM: {llm.provider} / {llm.model} (effort={llm.effort})")
        print(f"ANTHROPIC_API_KEY: {'설정됨' if llm.api_key else '없음'}")
    return 0


def cmd_tools(args) -> int:
    _, agent, _ = _build(args, need_llm=False)
    for spec in (agent.registry.get(name) for name in agent.registry.names):
        mark = "!" if spec.mutating else " "
        params = ", ".join(
            f"{key}{'*' if key in spec.required else ''}" for key in spec.properties
        )
        print(f"{mark} {spec.name}({params})")
        print(f"    {spec.description.splitlines()[0][:100]}")
    print(f"\n총 {len(agent.registry)}개 (! = 돈을 움직이는 도구, * = 필수 인자)")
    return 0


def _llm_ping(settings) -> str:
    """모델 호출 없이 공급자에 닿는지. Claude 는 비용이 드는 호출을 하지 않고 키만 본다."""
    llm = settings.llm
    if llm.provider == "ollama":
        return OllamaProvider(llm).ping()
    if llm.provider == "claude":
        if not llm.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY 가 비어 있다")
        return f"{llm.model} (키 설정됨 · 호출은 하지 않음)"
    return llm.provider


def cmd_selftest(args) -> int:
    """읽기 전용 점검 — KIS 토큰·시세, DB, 계좌, 도구 스키마."""
    settings, agent, _ = _build(args, need_llm=False)
    ctx = agent.context
    checks: list[tuple[str, bool, str]] = []

    def run(label: str, func) -> None:
        try:
            detail = func()
            checks.append((label, True, str(detail)[:160]))
        except Exception as exc:  # noqa: BLE001 - 점검이므로 전부 잡아 보고한다
            checks.append((label, False, f"{type(exc).__name__}: {exc}"))

    run("설정 로드", lambda: repr(settings))
    run("LLM 연결", lambda: _llm_ping(settings))
    run("도구 스키마", lambda: f"{len(agent.registry)}개")
    run("KIS 토큰", lambda: ctx.quotes.client.access_token()[:12] + "…")
    run("KIS 현재가(005930)", lambda: ctx.quotes.current_price("005930")["price"])
    run("KIS 잔고", lambda: f"총평가 {ctx.account.balance()['total_assets']:,}원")
    if settings.db.configured:
        run("DB 접속", lambda: ctx.repo.last_trading_date())
        run("DB 일봉(005930)", lambda: f"{len(ctx.repo.daily_prices('005930', 5))}건")
        run("DB 지표(005930)", lambda: ctx.repo.indicators("005930")["rsi_14"])
    else:
        checks.append(("DB", False, "설정 없음"))

    width = max(len(label) for label, _, _ in checks)
    failures = 0
    for label, ok, detail in checks:
        mark = "OK  " if ok else "FAIL"
        failures += 0 if ok else 1
        print(f"[{mark}] {label.ljust(width)}  {detail}")
    print(f"\n{len(checks) - failures}/{len(checks)} 통과")
    return 0 if failures == 0 else 1


def cmd_ask(args) -> int:
    printer = _make_printer(args)
    _, agent, _ = _build(args, on_delta=printer)
    result = agent.run(args.task, max_steps=args.max_steps)
    _print_result(result, printer)
    return 0


def cmd_chat(args) -> int:
    printer = _make_printer(args)
    _, agent, _ = _build(args, on_delta=printer)
    print("대화 모드. 빈 줄이나 'exit' 으로 종료한다.")
    history: list[dict] = []
    while True:
        try:
            task = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not task or task.lower() in ("exit", "quit", "종료"):
            break
        if printer is not None:
            printer.reset()
        try:
            result = agent.run(task, max_steps=args.max_steps, history=history)
        except AgentError as exc:
            print(f"\n오류: {exc}")
            continue
        _print_result(result, printer)
        history = result.messages
    return 0


def cmd_web(args) -> int:
    """웹 API 서버 (Flask). 화면은 별도 서비스인 frontend/ (React) 가 띄운다.

    기본은 127.0.0.1 바인딩 — 외부에 열면 주문 권한이 네트워크로 나간다.
    """
    try:
        import flask  # noqa: F401, PLC0415 - 선택적 의존성
    except ImportError:
        print("flask 가 없다: pip install -e '.[web]'", file=sys.stderr)
        return 2

    from agent.web.server import create_app  # noqa: PLC0415 - flask 를 늦게 import

    settings = load_settings(args.env_file)
    overrides = {}
    if args.provider and args.provider != settings.llm.provider:
        overrides["provider"] = args.provider
        if args.provider == "ollama":
            model = os.getenv("OLLAMA_MODEL", "").strip()
            if not model:
                raise ConfigError("--provider ollama 를 쓰려면 .env 의 OLLAMA_MODEL 이 필요하다")
            overrides["model"] = model
    if args.effort:
        overrides["effort"] = args.effort
    if overrides:
        settings = replace(settings, llm=replace(settings.llm, **overrides))

    app = create_app(
        settings,
        allow_orders=bool(args.allow_orders),
        cors_origins=args.cors_origin or None,
        local_only=args.host in ("127.0.0.1", "localhost", "::1"),
    )

    print(f"API  http://{args.host}:{args.port}/api  ({settings!r})")
    print("화면은 frontend/ 에서: npm run dev  →  http://127.0.0.1:5173")
    if args.allow_orders:
        print("[경고] --allow-orders: 웹에서 주문 도구를 호출할 수 있다 "
              f"(.env 게이트: ALLOW_ORDERS={settings.allow_orders}, DRY_RUN={settings.dry_run})")
    else:
        print("주문 도구는 웹에서 거부된다 (--allow-orders 로 열 수 있다)")
    if args.host not in ("127.0.0.1", "localhost"):
        print(f"[경고] {args.host} 로 바인딩했다 — 외부에서 이 에이전트를 호출할 수 있다")

    # threaded: SSE 스트림이 열려 있는 동안에도 상태·잔고 요청을 받아야 한다.
    # 개인용 로컬 서버라 werkzeug 로 충분하다 (SSE 를 버퍼링하지 않고 바로 흘린다).
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    app.run(host=args.host, port=args.port, threaded=True, debug=False, use_reloader=False)
    return 0


def cmd_journal(args) -> int:
    settings = load_settings(args.env_file)
    journal = Journal(settings.logs_dir, enabled=False)
    rows = journal.read_day(args.date)
    if not rows:
        print(f"저널이 비어 있다: {journal.base_dir}")
        return 0
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.get("event", "?")] = counts.get(row.get("event", "?"), 0) + 1
    stamp = args.date or f"{now_kst():%Y%m%d}"
    print(f"{stamp} 저널 {len(rows)}건")
    for event, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {event:<22} {count}")
    orders = [
        r
        for r in rows
        if r.get("event", "").startswith("order_")
    ]
    if orders:
        print("\n주문 관련 기록:")
        for row in orders:
            print(
                f"  [{row['ts'][11:19]}] {row['event']:<16} "
                f"{row.get('side', row.get('action', ''))} {row.get('ticker', '')} "
                f"{row.get('qty', '')} @ {row.get('price', '')} "
                f"— {row.get('detail') or row.get('message') or row.get('reason', '')}"
            )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent",
        description="한국투자증권 API 기반 AI 트레이딩 에이전트",
    )
    parser.add_argument("--env-file", default=None, help=".env 경로 (기본: 프로젝트 루트)")
    parser.add_argument("--provider", choices=["claude", "ollama", "mock"], default=None)
    parser.add_argument(
        "--effort", choices=["low", "medium", "high", "xhigh", "max"], default=None
    )
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument(
        "--no-stream", action="store_true",
        help="모델 출력을 생성되는 대로 찍지 않고, 끝난 뒤 한 번에 보여준다",
    )
    parser.add_argument(
        "--hide-thinking", action="store_true", help="스트리밍할 때 추론 요약은 찍지 않는다",
    )
    approve = parser.add_mutually_exclusive_group()
    approve.add_argument(
        "--approve", dest="approve", action="store_true", default=None,
        help="주문 도구 실행 전 사람의 승인을 받는다",
    )
    approve.add_argument(
        "--no-approve", dest="approve", action="store_false",
        help="승인 없이 주문한다 (자동화 전용)",
    )

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="설정·장 상태·권한 확인").set_defaults(func=cmd_status)
    sub.add_parser("tools", help="도구 목록").set_defaults(func=cmd_tools)
    sub.add_parser("selftest", help="읽기 전용 연결 점검").set_defaults(func=cmd_selftest)

    ask = sub.add_parser("ask", help="한 번 질문하고 끝낸다")
    ask.add_argument("task", help="요청 내용")
    ask.set_defaults(func=cmd_ask)

    sub.add_parser("chat", help="대화 모드").set_defaults(func=cmd_chat)

    web = sub.add_parser("web", help="웹 API 서버 (Flask). 화면은 frontend/")
    web.add_argument("--host", default="127.0.0.1", help="기본 127.0.0.1 (외부 공개 주의)")
    web.add_argument("--port", type=int, default=8787)
    web.add_argument(
        "--allow-orders",
        action="store_true",
        help="웹에서 주문 도구 호출을 허용한다 (.env 의 3관문은 그대로 적용된다)",
    )
    web.add_argument(
        "--cors-origin",
        action="append",
        metavar="URL",
        help="API 를 직접 부를 프런트 출처 (여러 번 가능). 생략하면 WEB_CORS_ORIGINS. "
        "Vite 프록시를 쓰면 필요 없다",
    )
    web.set_defaults(func=cmd_web)

    journal = sub.add_parser("journal", help="저널 요약")
    journal.add_argument("--date", default=None, help="YYYYMMDD (기본: 오늘)")
    journal.set_defaults(func=cmd_journal)
    return parser


def main(argv: list[str] | None = None) -> int:
    _fix_stdio()
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except AgentError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n중단됨", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
