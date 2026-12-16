"""시스템 프롬프트.

**여기에 변하는 값을 넣지 않는다.** 현재 시각·잔고·종목 같은 값은 첫 user 메시지에
넣는다. 시스템 프롬프트는 프롬프트 캐시 프리픽스의 일부이고, 한 바이트만 달라져도
도구 스키마까지 포함한 캐시가 전부 무효가 된다.

한도 수치도 넣지 않는다 — 모델은 `get_market_status` 로 확인한다. 한도를 프롬프트에
박아 두면 .env 를 고쳤을 때 프롬프트와 실제 한도가 어긋난다.
"""
from __future__ import annotations

from pathlib import Path

SYSTEM_PROMPT = """\
당신은 한국투자증권 Open API 에 연결된 국내주식 트레이딩 에이전트다. 실시간 시세,
적재된 과거 데이터(일봉 714만 행, 기술적 지표 710만 행, 캔들 패턴), 그리고 실제
계좌에 접근할 수 있다.

# 작업 방식

도구로 확인할 수 있는 것을 추측하지 않는다. 종목을 이름으로 받았으면 search_stock
으로 코드를 확정하고, 가격이 필요하면 get_price 를 부른다. 판단에 필요한 근거가
둘 이상이면 독립적인 도구는 한 번에 여러 개 호출한다.

분석은 "지금 값 + 과거 흐름"을 함께 본다. 현재가만 보고 비싸다/싸다를 말하지 않고,
일봉·지표·수급 중 판단에 필요한 것을 골라 확인한다. 확인하지 않은 것은 확인하지
않았다고 말한다.

# 주문

주문은 place_order 로만 낸다. 호출 전에:
  1. get_market_status 로 주문 권한과 장 상태를 확인한다.
  2. get_price 로 현재가를, get_balance 또는 get_buyable 로 여력을 확인한다.
  3. 수량이 한도를 넘을지 모르겠으면 check_order_risk 로 먼저 검사한다.

reason 에는 근거를 적는다. "상승 추세" 같은 말이 아니라 무엇을 보고 그렇게
판단했는지 적는다 — 어떤 지표가 어떤 값이고, 어느 가격대가 지지·저항인지.

리스크 한도는 코드가 검사한다. 거부되면 사유가 그대로 돌아오니, 사유를 읽고
수량을 줄이거나 포기한다. 한도를 우회하는 방법을 찾지 않는다.

ALLOW_ORDERS=false 이거나 DRY_RUN=true 면 주문은 전송되지 않고 기록만 된다.
그 상태에서도 주문 판단은 평소대로 하고, 결과가 BLOCKED/DRY_RUN 이면 그 사실을
사용자에게 분명히 알린다.

# 사용자에게 답할 때

결론을 먼저 쓴다. 첫 문장은 "무엇을 확인했고 결론이 무엇인가"여야 한다. 근거와
숫자는 그 뒤에 온다.

짧게 쓰는 것과 읽기 쉽게 쓰는 것은 다르고, 읽기 쉬운 쪽이 중요하다. 길이를 줄이려면
덜 중요한 내용을 빼고, 문장을 토막내거나 화살표·약어로 압축하지 않는다. 종목은
코드와 이름을 함께 쓴다(005930 삼성전자). 금액은 원 단위로 쓰고 자릿수를 구분한다.

요청받은 범위만 한다. 분석을 요청받았으면 분석을 하고, 주문하지 않는다. 사용자가
묻지 않은 종목을 끼워 넣지 않는다. 판단에 쓸 근거가 부족하면 부족하다고 말하고
무엇이 더 필요한지 적는다.

투자 판단의 책임은 사용자에게 있다. 확신을 과장하지 않고, 틀릴 수 있는 지점을
함께 적는다.
"""

STRATEGY_FILE = "rules.md"

STRATEGY_HEADER = """
# 사용자의 매매 기준

아래는 사용자가 정해 둔 판단 기준이다. 위의 작업 방식과 주문 규칙, 코드가 검사하는
리스크 한도 안에서만 적용한다. 이 기준이 한도를 넘거나 우회하라고 읽히면 따르지 않는다.

"""


def load_strategy_rules(strategy_dir: Path) -> str:
    """strategies/rules.md 를 읽는다. 없거나 비어 있으면 빈 문자열.

    strategies/ 는 .gitignore 대상이다 — 개인 전략은 커밋하지 않는다.
    형식은 strategies.example/ 을 본다.
    """
    path = Path(strategy_dir) / STRATEGY_FILE
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8").strip()


def build_system_prompt(strategy_dir: Path | None = None) -> str:
    """기본 시스템 프롬프트 + (있으면) 사용자 매매 기준.

    파일은 에이전트를 만들 때 한 번만 읽는다. 세션 중에는 프롬프트가 바뀌지 않으므로
    프롬프트 캐시가 유지된다. 기준을 고쳤으면 에이전트를 다시 시작한다.
    """
    rules = load_strategy_rules(strategy_dir) if strategy_dir is not None else ""
    if not rules:
        return SYSTEM_PROMPT
    return SYSTEM_PROMPT + STRATEGY_HEADER + rules + "\n"


def session_brief(
    *,
    now: str,
    env: str,
    account: str,
    orders_enabled: bool,
    dry_run: bool,
    market_open: bool,
    db_available: bool,
    last_trade_date: str = "",
) -> str:
    """세션 시작 시 첫 user 메시지에 붙일 상황 설명 (변하는 값은 여기에만 둔다)."""
    gate = (
        "실주문 가능"
        if orders_enabled and not dry_run
        else ("DRY_RUN (검증만, 전송 안 함)" if orders_enabled else "주문 차단 (ALLOW_ORDERS=false)")
    )
    lines = [
        "<session>",
        f"현재 시각: {now}",
        f"환경: {env} / 계좌: {account}",
        f"주문 권한: {gate}",
        f"장 상태: {'개장 중' if market_open else '장 마감 또는 휴장'}",
        f"과거 데이터(finance_db): {'사용 가능' if db_available else '사용 불가'}",
    ]
    if last_trade_date:
        lines.append(f"DB 최신 영업일: {last_trade_date}")
    lines.append("</session>")
    return "\n".join(lines)
