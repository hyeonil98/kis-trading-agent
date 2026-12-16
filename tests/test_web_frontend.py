"""프런트엔드(frontend/, React) 계약 검사.

화면은 Flask API 와 분리된 별도 서비스다. 여기서는 그 서비스가 지켜야 할 것을 고정한다:
  · 외부 리소스 0 (CDN·웹폰트 없이 사내망·오프라인에서도 동작)
  · 디자인 시스템 CSS 는 design/ 핸드오프의 복사본 (손으로 고치지 않는다)
  · 다크/라이트 토큰, 상승=빨강·하락=파랑, 주문 3단계의 시각 구분
  · 컴포넌트가 쓰는 클래스는 CSS 에 정의돼 있다
  · 화면의 주문 상태는 .env 기준이다
그리고 순수 모듈(숫자 표기·마크다운·SSE 파서·턴 상태)은 `node --test` 로 실제 실행한다.

Node 가 없는 환경에서는 JS 실행 검사만 건너뛴다.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRONT = ROOT / "frontend"
SRC = FRONT / "src"
HTML = FRONT / "index.html"
DS_CSS = SRC / "styles" / "ds-system.css"
APP_CSS = SRC / "styles" / "app.css"


def _sources() -> list[Path]:
    return sorted([*SRC.rglob("*.js"), *SRC.rglob("*.jsx"), HTML])


# ── 외부 의존성 ──


def test_no_external_resources():
    """CDN·웹폰트를 쓰면 사내망/오프라인에서 화면이 깨진다. 번들에 든 것만 쓴다."""
    for path in (*_sources(), DS_CSS, APP_CSS):
        text = path.read_text(encoding="utf-8")
        external = re.findall(r"""(?:src|href)\s*=\s*["'](//|https?://)""", text)
        assert not external, f"{path.name}: 외부 리소스 참조 {external}"
        assert "@import" not in text, f"{path.name}: @import 금지"
        assert "fonts.googleapis" not in text and "cdn." not in text, f"{path.name}: CDN 참조"
        assert not re.search(r"""from\s+["']https?://""", text), f"{path.name}: 원격 모듈 import"
        remote_url = re.findall(r"""url\(\s*["']?(//|https?://)""", text)
        assert not remote_url, f"{path.name}: CSS url() 이 외부를 가리킨다 {remote_url}"


def test_ui_font_is_bundled_with_license():
    """DS 글꼴 스택의 첫째(Pretendard)는 프로젝트에 동봉한다 — 웹폰트 CDN 없이, 라이선스 파일과 함께."""
    css = APP_CSS.read_text(encoding="utf-8")
    face = re.search(r"@font-face\s*\{([^}]*)\}", css)
    assert face and '"Pretendard"' in face.group(1), "Pretendard @font-face 가 없다"
    urls = re.findall(r"""url\(\s*["']([^"')]+)["']\s*\)""", face.group(1))
    assert urls, "@font-face 에 src url 이 없다"
    for u in urls:
        font = (APP_CSS.parent / u).resolve()
        assert font.is_file(), f"글꼴 파일이 없다: {u}"
        assert font.read_bytes()[:4] == b"wOF2", f"woff2 가 아니다: {u}"
    lic = (APP_CSS.parent / urls[0]).resolve().parent / "Pretendard-LICENSE.txt"
    assert lic.is_file() and "SIL OPEN FONT LICENSE" in lic.read_text(encoding="utf-8"), (
        "OFL 은 글꼴과 함께 라이선스를 배포해야 한다"
    )
    ds = DS_CSS.read_text(encoding="utf-8")
    assert re.search(r'--font-ui:\s*"Pretendard"', ds), "DS 글꼴 스택의 첫째가 Pretendard 가 아니다"


def test_stylesheet_order_ds_then_app():
    main = (SRC / "main.jsx").read_text(encoding="utf-8")
    imports = re.findall(r'import\s+"(\./styles/[^"]+\.css)"', main)
    assert imports == ["./styles/ds-system.css", "./styles/app.css"], (
        f"스타일시트 순서가 바뀌었다: {imports} "
        "(앱 글루가 DS 보다 먼저 오면 덮어쓰기가 뒤집힌다)"
    )


def test_api_is_called_with_json_post_not_eventsource():
    """/api/ask 는 JSON POST 만 받는다. EventSource(GET)로 돌아가면 서버가 405 를 낸다."""
    api = (SRC / "api.js").read_text(encoding="utf-8")
    assert "new EventSource" not in "".join(p.read_text(encoding="utf-8") for p in _sources())
    assert 'method: "POST"' in api and "application/json" in api


def test_every_class_used_is_defined():
    """컴포넌트가 쓰는 클래스는 DS 나 app.css 에 정의돼 있어야 한다.

    포팅에서 가장 흔한 실패다 — 클래스 이름을 하나 흘리면 그 요소만 스타일 없이
    렌더되는데, 오류가 나지 않아 눈으로 봐야 발견된다.
    """
    css = DS_CSS.read_text(encoding="utf-8") + "\n" + APP_CSS.read_text(encoding="utf-8")
    defined = set(re.findall(r"\.([a-zA-Z][\w-]*)", re.sub(r"/\*.*?\*/", "", css, flags=re.S)))

    used: set[str] = set()
    patterns = [
        r'className="([^"{}$]+)"',                 # JSX 고정 클래스
        r'className=\{"([^"{}$]+)"',               # className={"ev" + ...}
        r'className=\{`([a-zA-Z][\w\- ]*)\$?',     # 템플릿의 고정 앞부분
        # className={... cond ? "a" : "b" ...} — className 안의 삼항만 (캔버스 textAlign 같은 값은 제외)
        r'className=\{[^}]*?\?\s*"([a-z][\w\- ]*)"\s*:\s*"([a-z][\w\- ]*)"',
        r'\+\s*\(?[^)\n]*\?\s*" ([a-z][\w-]*)"',   # + (cond ? " fail" : "")
        r'cls:\s*"([^"]+)"',                       # ORDER_STATES / format 의 cls
        r'class="([^"${}]+)"',                     # 마크다운·차트가 만드는 HTML 문자열
        r"class: \"([^\"]+)\"",                    # 차트 SVG 속성
        r'el\(\s*"[a-z]+"\s*,\s*"([^"]+)"',         # 차트 DOM 헬퍼
    ]
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        for pattern in patterns:
            for match in re.finditer(pattern, text):
                for group in match.groups():
                    if group:
                        used |= {c for c in group.split() if re.fullmatch(r"[a-zA-Z][\w-]*", c)}

    # JS 값(클래스가 아닌 문자열)이 패턴에 걸리는 것들
    not_classes = {"auto", "light", "dark", "info", "warn", "danger", "status", "alert", "chart"}
    missing = sorted(used - defined - not_classes)
    assert not missing, f"CSS 에 정의되지 않은 클래스: {missing}"


def test_design_css_is_in_sync_with_handoff():
    """frontend 의 ds-system.css 는 design/ 핸드오프의 복사본이다. 어긋나면 알려 준다."""
    handoff = Path(__file__).resolve().parent.parent / "design" / "ds-system.css"
    if not handoff.exists():
        pytest.skip("design/ds-system.css 가 없다 (핸드오프 미포함 배포)")
    assert DS_CSS.read_bytes() == handoff.read_bytes(), (
        "frontend/src/styles/ds-system.css 가 design/ds-system.css 와 다르다. "
        "직접 고치지 말고 design/ 쪽을 갱신한 뒤 복사할 것"
    )


# ── 디자인 토큰 계약 ──


def test_dark_and_light_tokens_defined():
    css = DS_CSS.read_text(encoding="utf-8")
    compact = css.replace(" ", "").replace("\n", "")
    assert ":root{" in compact, "라이트 토큰이 :root 에 없다"
    assert "prefers-color-scheme:dark" in compact, "다크 미디어쿼리 없음"
    assert '[data-theme="dark"]' in css, "수동 다크 토글 셀렉터 없음"
    assert '[data-theme="light"]' in css, "라이트 강제 셀렉터 없음"


def test_market_direction_tokens_are_not_flipped():
    """상승=빨강, 하락=파랑. 핸드오프가 '절대 반전 금지'로 명시한 지점이다."""
    css = DS_CSS.read_text(encoding="utf-8")

    def token(name: str) -> list[str]:
        return re.findall(rf"--{name}\s*:\s*(#[0-9a-fA-F]{{3,8}})", css)

    ups, downs = token("up"), token("down")
    assert ups and downs, "--up / --down 토큰이 없다"

    def red_ish(hexv: str) -> bool:
        r, g, b = (int(hexv[i : i + 2], 16) for i in (1, 3, 5))
        return r > b
    assert all(red_ish(v) for v in ups), f"--up 이 빨강 계열이 아니다: {ups}"
    assert all(not red_ish(v) for v in downs), f"--down 이 파랑 계열이 아니다: {downs}"


def test_order_permission_states_are_visually_distinct():
    """주문 차단 / DRY-RUN / 실주문 3단계가 각각 다른 규칙을 가져야 한다."""
    css = DS_CSS.read_text(encoding="utf-8")
    for state in ("blocked", "dry", "live"):
        assert f".order-chip.{state}" in css, f".order-chip.{state} 규칙 없음"
    assert '[data-orders="live"] .hdr' in css, "실주문 상태의 상단 띠 규칙 없음"
    # 실주문만 솔리드 채움(--danger), DRY-RUN 은 옅은 면(--warn-bg)
    live = re.search(r"\.order-chip\.live\s*\{([^}]*)\}", css).group(1)
    dry = re.search(r"\.order-chip\.dry\s*\{([^}]*)\}", css).group(1)
    assert "--danger" in live and "--warn-bg" in dry, "실주문/DRY-RUN 의 면 처리가 같다"


def test_tool_row_grid_is_fixed_width():
    """`.ev` 이름 열이 고정폭이어야 20줄이 쌓여도 세로 스캔이 유지된다 (핸드오프 주의사항 4)."""
    css = DS_CSS.read_text(encoding="utf-8")
    ev = re.search(r"\.ev\s*\{([^}]*)\}", css).group(1)
    assert "grid-template-columns" in ev
    assert "140px" in ev, f"이름 열 고정폭(140px)이 사라졌다: {ev.strip()[:120]}"
    assert "max-content" not in ev, "max-content 를 쓰면 행마다 열 폭이 달라진다"


def test_money_rail_is_inset_shadow_not_border():
    """주문 계열 레일은 border-left 가 아니라 inset box-shadow (핸드오프 주의사항 5).

    border 는 텍스트를 3px 밀어 행마다 도구명이 어긋난다.
    """
    css = DS_CSS.read_text(encoding="utf-8")
    money = re.search(r"\.ev\.money\s*\{([^}]*)\}", css).group(1)
    assert "inset 3px 0 0" in money, f"inset 레일이 아니다: {money.strip()[:120]}"
    assert "border-left" not in money


def test_ui_never_shows_a_calmer_state_than_env():
    """화면 상태는 .env 기준이어야 한다.

    웹 서버가 --allow-orders 없이 떠서 이 화면에서는 주문이 거부된다 해도,
    .env 가 실주문이면 "실주문 가능" 으로 보여야 한다 — 같은 계좌를 CLI 로 열면
    실제로 돈이 나간다. 화면이 .env 보다 안전해 보이는 쪽으로 틀리면 사고가 된다.
    """
    src = (SRC / "lib" / "orderState.js").read_text(encoding="utf-8")
    fn = re.search(r"export function orderState\(s\)\s*\{(.*?)\n\}", src, re.S)
    assert fn, "orderState() 를 찾지 못했다"
    body = fn.group(1)
    assert "order_tools_allowed" not in body, (
        "orderState() 가 웹 서버 플래그를 보고 있다 — .env 가 실주문인데 DRY-RUN 으로 "
        "낮춰 표시된다"
    )
    assert 'return "live"' in body, "실주문 상태를 반환하는 분기가 없다"


# ── JS 실행 ──


def test_frontend_unit_tests():
    """frontend/tests 의 node --test (숫자 표기·XSS·마크다운·SSE 파서·턴 상태)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node 가 없다 — JS 실행 검사를 건너뛴다")
    result = subprocess.run(
        [node, "--test", "tests/"],
        cwd=FRONT, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert result.returncode == 0, f"프런트엔드 검사 실패:\n{result.stdout}\n{result.stderr}"
