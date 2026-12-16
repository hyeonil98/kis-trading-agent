# Handoff: K-Stock Agent — 한국주식 트레이딩 AI 에이전트 대시보드

## v2.0 (2026-12-16) — 현재 `ds-system.css`

v1 의 "촘촘한 대시보드" 에서 **모바일 증권 앱 같은 조용한 화면** 으로 방향을 바꿨다.
아래 HTML 레퍼런스(`K-Stock Agent DS.html`, `한국주식 에이전트.html`)와 이 문서의 측정값 표는 **v1 기준** 이다.
토큰 값·측정값은 `ds-system.css` 가 기준이다.

| 항목 | v1 | v2 |
|---|---|---|
| 경계 | 1px 선 + 3~4px 반경 | 선 없음, 회색 바탕 위 흰 면 + 16~20px 반경 |
| 조작색 | 청록 `--accent` | 검정 잉크 (다크: 밝은 잉크 + 어두운 글자) — 빨강·파랑은 상승·하락 전용 |
| 본문 | 13px | 14px (답변 15px), 큰 숫자 28~30px 굵게 |
| 컨트롤 | 26px, 테두리 | 34px, 회색 면 · 분절 버튼은 회색 트랙 위 흰 알약 |
| 상승/하락 | `#ba2a31` / `#2460b7` | `#d6203a` / `#1d64e0` (다크 `#f9636f` / `#5b9cf8`) — validate_palette 전 항목 PASS (v1 다크는 명도 대역 FAIL) |

그대로인 계약: 상승=빨강·하락=파랑, 주문 권한 3단계의 면 처리, 도구 행 이름 열 140px,
주문 레일 inset shadow, 클래스 이름 전부.

글꼴: Pretendard v1.3.9 가변 글꼴(`PretendardVariable.woff2`, 2.06MB, SIL OFL 1.1)을
`frontend/src/assets/fonts/` 에 라이선스 파일과 함께 동봉하고 `app.css` 의 `@font-face` 로 싣는다
(CDN 금지 원칙 유지). 출처: github.com/orioncactus/pretendard 태그 v1.3.9.

## Overview

LLM 에이전트가 한국투자증권 Open API(실시간 시세)와 사내 DB(일봉 714만 행, 기술지표 710만 행)를
도구로 조회해 국내주식을 분석하고, 리스크 한도를 통과한 주문만 내는 도구의 **웹 대시보드**다.
브라우저 화면은 그 에이전트와 대화하고 결과를 확인하는 창이다.

**사용자**: 본인 1명 (개발자 겸 투자자). 공개 서비스 아님.
**사용 상황**: 장중(09:00–15:30)에 모니터 한쪽에 띄워 두고 숫자를 흘긋 보고 판단. 장 마감 후 당일 기록(저널) 복기.

**이 화면이 풀어야 하는 세 가지 문제**

1. **데이터 밀도** — 가격·등락률·수량·손익·지표가 한 화면에 수십 개. 여백을 늘려 정보를 밀어내지 않고, 정렬·대비·고정폭으로 스캔되게 한다.
2. **느린 응답** — LLM 한 턴에 10~40초. 그 사이 어떤 도구를 호출하는지 실시간으로 쌓여야 사용자가 멈춘 줄 알지 않는다.
3. **돈이 걸려 있다** — 주문 권한 상태를 잘못 읽으면 실제 손실. 주문 권한 3단계와 실패 상태는 놓칠 수 없어야 한다.

---

## About the Design Files

이 번들의 HTML 파일들은 **디자인 레퍼런스**다 — 의도된 외형과 동작을 보여주는 프로토타입이며,
프로덕션 코드가 아니다. 그대로 복사해 배포하는 것이 목적이 아니다.

할 일은 **이 HTML 디자인을 대상 코드베이스의 기존 환경**(React / Vue / Svelte / SwiftUI 등)에서
**그 환경의 패턴과 라이브러리로 재구현**하는 것이다. 아직 환경이 없다면 프로젝트에 가장 적합한
프레임워크를 골라 그 위에 구현한다.

원본 HTML은 **빌드 없는 단일 파일** 제약(전역 `<style>` 1블록, 외부 리소스 0, 프레임워크 없음)에서
만들어졌다. 이 제약은 **디자인 요구사항이 아니다** — 대상 코드베이스에서는 정상적으로 CSS 모듈/
styled-components/Tailwind theme 등 기존 방식을 쓴다. 다만 **토큰 값과 컴포넌트의 측정값은 그대로
옮겨야 한다.**

### 이 디자인이 지켜야 하는 제약 (재구현 시에도 유효)

- **상승=빨강, 하락=파랑** (한국 관례, 미국과 반대). 절대 뒤집지 않는다.
- **색만으로 방향을 표시하지 않는다** — 부호(`+2.35%`/`-2.57%`)와 삼각기호(`▲▼`)를 항상 함께.
- 금액은 원 단위 정수 + 천단위 구분(`186,200원`). 소수점 없음.
- 비율은 소수 둘째 자리(`-2.57%`), 지표도 둘째 자리(`RSI 44.62`).
- 종목코드(`005930`)·주문번호·TR ID는 **고정폭 글꼴**, 종목명은 가변폭.
- 계좌번호는 마스킹된 형태(`1234****-01`), 강조하지 않음.
- 한국어가 본문. 한글 가독성 우선(행간 1.55).

---

## Fidelity

**High-fidelity (hifi).** 최종 색상·타이포그래피·간격·상태·인터랙션이 확정된 목업이다.
대상 코드베이스의 기존 라이브러리와 패턴을 쓰되 **시각 결과는 픽셀 단위로 재현**한다.

모든 색상값은 OKLCH에서 계산해 sRGB로 변환했고, WCAG 2.1 대비를 검증했다. 아래 토큰 표의
대비 수치는 실제 측정값이므로, 색을 바꾸면 반드시 재검증해야 한다.

---

## Screens / Views

단일 화면 애플리케이션이다. 1400px 이상에서 2단(본문 + 우측 패널), 1000px 미만에서 1단.

### 전체 레이아웃

```
┌──────────────────────────────────────────────────────────────┐
│ header.hdr  52px  sticky                                      │
│  (하단 2px 띠 = 주문 권한 상태)                                 │
├──────────────────────────────────────────────────────────────┤
│ .banner  (전폭, 조건부)                                        │
├────────────────────────────────┬─────────────────────────────┤
│ .main                          │ .side                       │
│  ┌──────────────────────────┐  │  ┌───────────────────────┐  │
│  │ .body  (스크롤)           │  │  │ .card 계좌             │  │
│  │  .turn.user              │  │  ├───────────────────────┤  │
│  │  .turn (agent)           │  │  │ .card 리스크 한도       │  │
│  │    details.think         │  │  ├───────────────────────┤  │
│  │    .ev × 10~20           │  │  │ .card 기록 (탭 2)      │  │
│  │    .md (마크다운)         │  │  │   .jlist / .toollist  │  │
│  │    .foot                 │  │  └───────────────────────┘  │
│  ├──────────────────────────┤  │                             │
│  │ .composer (고정)          │  │  340px @≥1400               │
│  └──────────────────────────┘  │  300px @1000–1399           │
└────────────────────────────────┴─────────────────────────────┘
```

- `.app` — `display:flex; flex-direction:column; height:100dvh; overflow:hidden`
- `.layout` — `display:grid; grid-template-columns: minmax(0,1fr) var(--w-panel); gap:12px; padding:10px 12px 12px; max-width:2000px; margin:0 auto`
- `.layout > .main` — flex column, `border:1px solid var(--line)`, `border-radius:4px`, `overflow:hidden`
- `.layout > .side` — flex column, `gap:8px`, `overflow-y:auto`
- `.body` — `flex:1 1 auto; min-height:0; overflow-y:auto; padding:10px 12px; display:flex; flex-direction:column; gap:12px`
- **중요**: `.body > *` 와 `.layout > .side > *` 에 `flex: 0 0 auto` — 없으면 카드가 눌려 표가 잘린다.

---

### 1. 상단 바 (`header.hdr`)

| 항목 | 값 |
|---|---|
| 높이 | 52px (`--hdr-h`), `position:sticky; top:0; z-index:100` |
| 배경 | `--panel`, 하단 `1px solid --line`, `box-shadow: 0 1px 1px rgba(16,20,24,.04)` |
| 레이아웃 | `display:flex; align-items:center; gap:8px; padding:0 12px` |

**좌측 → 우측 순서**

1. `.mark` — 17×17px, `border-radius:2px`, `background:var(--ink)`, `color:var(--bg)`, 안에 `K` (9px, 700, mono)
2. 제품명 `한국주식 에이전트` — 14px / 600 / `letter-spacing:-.012em`
3. `.env` — `real` / `paper`. 11px mono, 500, `letter-spacing:.06em`, uppercase, `--ink-faint`
4. `.acct` — `1234****-01`. 11px mono, `--ink-faint`
5. `.sep` — 1×18px `--line`
6. 칩 3개 — 장 상태 / DB 연결 / **주문 권한**
7. `.spacer` — `flex:1 1 auto`
8. `<select>` 공급자 (claude / ollama / mock) — 높이 26px
9. 모델명 칩 — `claude-sonnet-4.5`, 11px mono, `--ink-dim`
10. `문맥 초기화` 버튼
11. 테마 토글 `◐` (프로토타입 편의용, 실서비스에서는 OS 설정 따르거나 별도)

**주문 권한 이중 표시** — 칩 외에 상단 바 하단 가장자리에 2px 띠:

```css
[data-orders="dry"]  .hdr { box-shadow: var(--shadow-1), inset 0 -2px 0 var(--warn); }
[data-orders="live"] .hdr { box-shadow: var(--shadow-1), inset 0 -2px 0 var(--danger); }
```

`box-shadow`를 덮어쓰지 말고 **쉼표로 추가**해야 한다(그림자가 사라진다).

---

### 2. 주문 권한 — 안전상 가장 중요한 요소

3가지 상태가 **한눈에 혼동 없이** 구분돼야 한다. 셋을 같은 톤으로 칠하면 안 된다.
위계는 색이 아니라 **칠한 면적**으로 만든다: 무채색 테두리 ⊂ 옅은 면+색 테두리 ⊂ 솔리드 채움.

| 상태 | 클래스 | 배경 | 테두리 | 글자 | 굵기 |
|---|---|---|---|---|---|
| `주문 차단` (기본값) | `.order-chip.blocked` | `transparent` | `1px --line` | `--ink-faint` | 400 |
| `DRY-RUN` | `.order-chip.dry` | `--warn-bg` | `1px --warn-line` | `--warn` | 600 |
| `실주문 가능` | `.order-chip.live` | `--danger` | `1px --danger` | `--on-danger` (흰색) | 700 |

칩 공통: `height:22px; padding:0 9px 0 7px; border-radius:3px; font-size:12px; line-height:1; display:inline-flex; align-items:center; gap:6px`
`live` 상태만 5px 점(`background:currentColor`)을 앞에 둔다.

**배너 3종** — 톤이 달라야 한다. `.banner` 는 전폭, `border-radius:0; border-width:0 0 1px`, 높이 ≥34px.

| 용도 | 클래스 | 배경 | 글자 | role |
|---|---|---|---|---|
| 주勒索 차단 (기본값) | `.banner.info` | `--panel-2` | `--ink-dim`, 테두리 `--line` | `status` |
| DRY-RUN / 설정 불일치 | `.banner.warn` | `--warn-bg` | `--ink`, 테두리 `--warn-line` | `status` |
| **실주문 가능** | `.banner.danger` | `--danger` (솔리드) | `--on-danger`, 600 | `alert` |

> **주의**: '주문 차단'에 warn 톤을 쓰면 안 된다. 기본값은 경고가 아니고, 쓰면 DRY-RUN의 위계가 무너진다.
> 두 위험(실주문 / 도구 실패)이 같은 무게로 보이면 둘 다 무시된다. `--danger` 솔리드 채움은 **실주문에만**.

---

### 3. 대화 영역 (`.body`)

**일반 턴** `.turn` — `border:1px solid --line; border-radius:4px; background:--panel; overflow:hidden`
**사용자 턴** `.turn.user` — `background:--panel-2; border-color:--line-soft; max-width:min(760px,88%)`, 본문 `white-space:pre-wrap` (입력 줄바꿈 유지)

`.who` — 턴 헤더. `padding:6px 12px 0; font-family:mono; font-size:11px; letter-spacing:.06em; color:--ink-faint`
시각(`09:38`)은 `margin-left:auto`, `letter-spacing:0`.

`.content` — `padding:2px 12px 10px` (user는 `2px 10px 8px`)

#### 3-1. 진행 표시 `.progress`

`display:flex; align-items:center; gap:7px; padding:2px 0 6px; font-size:12px; color:--ink-dim`
구성: `.spin` + "도구 실행 중" + 경과초(`.el`, mono, `--ink-faint`) + spacer + `7 / 7`

`.spin` — 10×10px, `border:1.5px solid --accent-line; border-top-color:--accent; border-radius:50%; animation:spin 900ms linear infinite`

#### 3-2. 추론 요약 `details.think`

기본 **닫힘**. `margin:6px 0 8px; border:1px solid --line-soft; border-radius:3px; background:--panel-3`

- `summary` — `padding:4px 8px; font-size:12px; color:--ink-dim; cursor:pointer; list-style:none`
- 화살표 `::before { content:"▸"; font-size:8px; transition:transform 90ms }`, 열리면 `rotate(90deg)`
- `.think-body` — `padding:6px 8px 8px; font-size:12px; line-height:1.68; color:--ink-dim`

#### 3-3. 도구 호출 행 `.ev` — 한 세션에 10~20줄

```css
.ev {
  display: grid;
  grid-template-columns: 12px 140px minmax(0,1fr) auto;  /* 이름 열 고정폭 */
  gap: 0 8px; align-items: baseline;
  padding: 4px 8px 4px 0;
  font-size: 12px; line-height: 1.5;
}
.ev + .ev { border-top: 1px solid var(--line-soft); }
```

| 셀 | 스타일 |
|---|---|
| `.sym` | 10px, `text-align:center`, `--ink-faint`. 성공 `✓` / 실패 `✗` / 재시도 `↻` |
| `.nm` | mono 12px, `--ink`, `nowrap`, ellipsis. 도구명 |
| `.args` | 12px, `--ink-dim`, `nowrap`, ellipsis. 인자 요약 |
| `.ms` | mono 11px, `--ink-faint`, 우측 정렬. `420ms` / `1.2s` |
| `.err` | `grid-column:2/-1`, `--bad`, 줄바꿈 허용, `overflow-wrap:anywhere` |

**3가지 상태 — 두 개의 독립 축**

| 축 | 표시 |
|---|---|
| 성공 | 조용함. 아무 배경 없음 |
| **실패** `.fail` | `background:--bad-bg` + `✗` + `.ms`도 `--bad` + 오류 메시지 줄바꿈 |
| **주문 계열** `.money` | `box-shadow: inset 3px 0 0 --warn` (왼쪽 레일) + `background:--warn-bg` + `.nm` 600 |

두 축은 **겹칠 수 있다**: `.ev.money.fail` = 실패 배경 + 빨간 레일(`inset 3px 0 0 --bad`).

> 레일은 `border-left`가 아니라 **inset box-shadow**를 쓴다. border는 텍스트 x축을 3px 밀어
> 행마다 도구명이 어긋나게 한다.

좁은 화면(≤720px)에서는 3열로 재배치(도구명 1행, 인자 2행).

#### 3-4. 최종 답변 `.md` — 마크다운

폰트 13px / `line-height:1.68` / `--ink`. 모델이 실제로 내는 요소만 지원:
`h3`(14px/600), `p`, `strong`(600), `em`(italic, `--ink-dim`), 인라인 `code`, `pre`, `ul`/`ol`, `hr`, **표**.

간격: `h3` 상단 16px, `p` 하단 8px, `ul/ol` `padding-left:17px`, `li` `margin:2px 0`.

**표가 이 화면의 핵심이다.**

```css
.tbl {                                  /* 스크롤 컨테이너 — body는 절대 가로로 늘지 않는다 */
  overflow-x: auto; overscroll-behavior-x: contain;
  border: 1px solid var(--line); border-radius: 3px;
}
.md table { width:100%; border-collapse:collapse; font-size:12px; line-height:1.42; }
.md thead th {
  padding: 6px 9px; background: var(--panel-2); color: var(--ink-dim);
  font-size: 11px; font-weight: 600; letter-spacing:.02em;
  text-align: left; white-space: nowrap;
  border-bottom: 1px solid var(--line-strong);
}
.md tbody td { padding: 5px 9px; border-bottom:1px solid var(--line-soft); vertical-align: baseline; }
.md tbody tr:nth-child(even) { background: var(--row-alt); }   /* 긴 표에서 행 추적 */
.md tbody tr:hover { background: var(--panel-2); }

/* 숫자 열: 우측 정렬 + tabular + 최소 폭. 문자 열이 남는 폭을 갖는다 */
.md th.num, .md td.num { text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; width:1%; }
```

- `width:1%`는 "축소 요청"이다(표 전체 폭은 100% 유지). 없으면 숫자 열이 화면을 나눠 먹어
  `현재가` 열이 189px까지 벌어진다.
- 마지막 문자 열은 `padding-left:20px`로 숫자와 분리.
- 행이 20개를 넘으면 `.tbl.tall { max-height:340px; overflow-y:auto }` + `thead th { position:sticky; top:0; z-index:10 }`. **높이 제한이 있을 때만** sticky 헤더가 동작한다.
- 숫자 셀 판정: 셀의 60% 이상이 `/^[-+]?[\d,]+(\.\d+)?\s*(원|%|배)?$/` 이면 숫자 열.
- 부호 있는 비율은 자동으로 `.up`/`.down` 색을 입힌다. **부호는 지우지 않는다.**

#### 3-5. 턴 푸터 `.foot`

`padding:5px 12px; border-top:1px solid --line-soft; background:--panel-2; font-family:mono; font-size:11px; color:--ink-faint`
내용 예: `4턴 · 도구 7회 · 토큰 in=22,255 out=1,206`. 오른쪽에 잘림 경고 칩(`.chip.warn`, 높이 18px).

---

### 4. 입력부 `.composer`

`flex:none; padding:8px 12px 10px; border-top:1px solid --line; background:--panel`

**행 1** — `display:flex; align-items:flex-end; gap:6px; flex-wrap:nowrap`
- `<textarea id="input">` — `flex:1 1 0%; min-width:0; width:auto`, `min-height:44px; max-height:180px`, `padding:7px 10px`, `border:1px solid --line`, `border-radius:3px`, `background:--panel-3`, `font-size:13px`, **`resize:none`** (자동 높이를 쓰므로 핸들이 버튼과 겹친다)
- focus: `border-color:--accent; box-shadow:0 0 0 3px --accent-ring`
- 버튼 그룹 `.btns` — 오른쪽, 한 줄, `flex:0 0 auto`. `중단`(`.stop`) + `전송`(`.primary`, `⏎` 힌트)

**행 2** — 최대 턴 `<select>`(4/8/12), 경과 시간 `5.6s 경과`(mono, 11px), spacer, `Ctrl+Enter` 힌트

**행 3** — 예시 질문 칩 `.hint` 5개. 보조적이고 조용해야 한다.
`height:22px; padding:0 8px; border:1px solid --line-soft; border-radius:3px; background:transparent; color:--ink-faint; font-size:12px`
hover: `color:--ink-dim; border-color:--line; background:--panel-2`

클릭하면 입력창을 **채우기만** 하고 전송하지 않는다. (사용자가 수정할 여지를 준다.)

---

### 5. 우측 패널 `.side` — 카드 4개

`.card` — `background:--panel; border:1px solid --line; border-radius:4px; overflow:hidden; display:flex; flex-direction:column`

`.card > h2` — `height:34px; padding:0 8px 0 10px; font-size:12px; font-weight:600; letter-spacing:.015em; border-bottom:1px solid --line-soft; display:flex; align-items:center; gap:8px`
- `.meta` — 우측에 붙는 부가 정보(시각, `config.yaml`). mono 11px, `--ink-faint`
- `.spacer` 후 `.icon` 새로고침 버튼 (22×22px, 테두리 없음, `--ink-faint`, hover 시 배경+border)

`.card > .cbody` — `padding:8px 10px var(--pad-card)`

#### 5-1. 계좌 카드

`table.kv` (키-값) — `font-size:12px`, `th`는 좌측 라벨(400, `--ink-dim`, `padding-right:8px`), `td`는 우측 정렬(mono 숫자), 행 `padding:4px 0`, 행 구분 `1px --line-soft`
- `td.strong` — 600 (총평가금액)
- 손익은 `.up`/`.down` + `▲▼` + 부호

`table.hold` (보유종목) — 4열: 보유종목(2줄) / 수량 / 평가금액 / 손익률
- 종목명 `.sn` — 500, `max-width:11ch`, ellipsis
- 종목코드 `.sc` — mono 11px, `--ink-faint`, 별도 줄
- 숫자 열 `td.n` — 우측 정렬, `padding-left:8px`, tabular
- 헤더 `th.n` 우측 정렬

#### 5-2. 리스크 한도 카드

`table.kv` 8행. 값은 `1,000,000원` / `-300,000원`(down) / `불가`(chip.bad, 18px) / `09:05~15:20`.
하단에 `마지막 변경 12-08 22:14 · 읽기 전용` (11px, `--ink-faint`).

#### 5-3. 기록 카드 (탭 2개)

`.tabs` — `display:flex; padding:0 8px; border-bottom:1px solid --line-soft`
`.tabs button` — `height:24px; padding:0 8px; border:0; border-bottom:2px solid transparent; border-radius:0; background:transparent; color:--ink-faint; margin-bottom:-1px`
선택 시: `color:--ink; border-bottom-color:--accent; font-weight:600`
`.count` — 개수. mono 11px, `--ink-faint`.

**저널 탭** `.jlist` — `padding:4px 8px 6px; max-height:268px; overflow-y:auto`
`.jrow` — 3열 그리드 `38px 92px minmax(0,1fr)`, `gap:6px`, `min-height:18px`, `padding:3px 0`, `font-size:12px`, 하단 hairline
- `.t` 시각 — mono 11px, `--ink-faint`
- `.e` 이벤트명 — mono 11px, `--ink-dim`, ellipsis
- `.d` 요약 — `--ink`, ellipsis
- 위험 이벤트 `.jrow.risk .e` → `--bad` / 주문 계열 `.jrow.money .e` → `--warn`, 500

100줄 넘게 쌓인다. 한 줄이 18px이므로 268px에 약 14행이 보인다.

**도구 탭** `.toolwrap` — 22개 도구를 그룹핑
`.tlgroup` — `display:flex; align-items:center; gap:6px; margin:8px 0 6px; font-size:11px; color:--ink-faint`, 뒤에 `::after`로 1px 선이 늘어남
`.toollist` — `display:flex; flex-wrap:wrap; gap:2px 4px`
`.tag` — mono 11px, `height:18px; padding:0 5px; border:1px solid --line; border-radius:2px; background:--panel; color:--ink-dim`
`.tag.money` — `background:--warn-bg; border-color:--warn-line; color:--warn; font-weight:500` (주문 계열 2개만)

---

### 6. 공통 컴포넌트

**칩 `.chip`** — `height:20px; padding:0 7px; border:1px solid --line; border-radius:3px; background:--panel-2; color:--ink-dim; font-size:12px; display:inline-flex; align-items:center; gap:5px`
변형: `.ok` / `.warn` / `.bad` — 각각 `*-bg` 배경 + `*-line` 테두리 + `*` 글자색

**점 `.dot`** — 6×6px, `border-radius:50%`
`.on` = `--ok` / `.off` = `--ink-faint` / `.hot` = `--bad` + `box-shadow:0 0 0 3px --bad-bg` + 2.8s 점멸

**태그 `.tag`** — 위 참조

**버튼**
- 기본 — `height:26px; padding:0 8px; border:1px solid --line; border-radius:3px; background:--panel; color:--ink; font-size:12px`
  hover `background:--panel-2; border-color:--line-strong` / active `--panel-3`
- `.primary` — `background:--accent; border-color:--accent; color:--on-accent; font-weight:600`, hover `--accent-hover`
- `.stop` — `background:--bad-bg; border-color:--bad-line; color:--bad`
- `:disabled` — `opacity:.45; cursor:not-allowed`
- `.icon` — 22×22px, 테두리 transparent, `--ink-faint`

**셀렉트** — `height:26px; padding:0 22px 0 8px; border:1px solid --line; border-radius:3px; background-color:--panel-3; font-size:12px`
CSS 그라디언트 2개로 화살표를 그린다(`background-image: linear-gradient(45deg,...), linear-gradient(135deg,...)`, 위치 `calc(100% - 12px) 47%` / `calc(100% - 8px) 47%`, 크기 `4px 4px`). 아이콘 폰트를 쓰지 않는다.

**의미색 유틸** — `.up` `--up` / `.down` `--down` / `.muted` `--ink-dim` / `.faint` `--ink-faint` / `.arw` `font-size:.82em`

**스피너 `.spin`** — 위 참조. `prefers-reduced-motion`에서는 회전만 2.4s로 늦추고 **없애지 않는다**(멈춘 건지 진행 중인지 알 수 없게 되므로).

---

## Interactions & Behavior

### 주문 권한 전환

칩 클릭 → `blocked → dry → live → blocked` 순환. 실서비스에서는 **설정 화면의 명시적 확인**을 거쳐야 하고,
칩 클릭은 상태 확인/해제만 허용하는 편이 안전하다(켜는 것은 확인 다이얼로그 필요).
전환 시 배너와 상단 띠가 함께 갱신되고 저널에 `ORDER_LIVE` / `ORDER_BLOCKED` 기록.

### 메시지 전송

- `Ctrl+Enter` (또는 `Cmd+Enter`)로 전송. `Enter`는 줄바꿈.
- 전송 중에는 `전송` 비활성 + `중단` 활성 + textarea 비활성.
- 최대 턴 도달 시 전송 차단 + 토스트.
- `주문 차단` 상태에서 주문성 키워드가 들어오면 토스트 경고(주문 도구가 호출되지 않음을 알림).

### 에이전트 턴 시뮬레이션 (프로토타입 기준)

1. 사용자 턴 즉시 추가
2. 에이전트 턴 카드 생성, `.progress`에 스피너 + 100ms마다 경과초 갱신
3. 도구마다: **먼저 "시작 중" 행(작은 스피너 + `—` 소요시간)** 추가 → 대기 → 완료 행으로 교체
   이게 핵심이다. 응답이 느린 시스템에서 "지금 무엇을 하는지"를 보여주는 유일한 장치.
4. 각 도구 완료 시 저널에 1행 추가
5. 모든 도구 후 "답변 작성 중"으로 progress 문구 교체
6. 답변을 문장 단위 청크로 6개마다 재렌더(마크다운이 깨지지 않게) + 끝에 깜빡이는 `.caret`
7. `.foot` 채우고 pending 해제

**중단** — 진행 중인 async 루프를 토큰(`runToken++`)으로 무효화. 이미 쌓인 도구 행은 남기고
답변 끝에 `*(중단됨)*` 추가.

### 애니메이션 (상태 변화만)

| 대상 | 값 |
|---|---|
| 버튼·입력 전환 | `90ms cubic-bezier(.2,.7,.3,1)` |
| 토스트 | `160ms` opacity + `translateY(6px)` |
| 스피너 | `900ms linear infinite` |
| 주문 권한 점멸 | `2.8s ease infinite`, opacity 1↔.45 |
| 캐럿 | `1.1s steps(2) infinite` |

장식적 애니메이션 없음. `prefers-reduced-motion`에서 전환 1ms, 점멸 정지.

### 포커스

`:focus-visible { outline:2px solid var(--accent); outline-offset:2px; border-radius:2px }`
입력 필드는 `:focus`에서 테두리 색 + `box-shadow:0 0 0 3px --accent-ring` 동시 적용(어두운 배경에서도 링이 보이게).
마우스 클릭에는 링을 띄우지 않는다.

### 반응형

| 구간 | 동작 |
|---|---|
| ≥1400px | 2단, 우측 340px |
| 1000–1399px | 2단, 우측 300px |
| <1000px | 1단 스택, `.app` 높이 자동, 페이지 스크롤 |
| ≤720px | `.ev` 3열 재배치 (도구명/소요시간 1행, 인자 2행) |
| ≤640px | `.layout` padding 6px, `header.hdr` `overflow-x:auto` |
| ≤560px | composer 버튼이 다음 줄로 |

**body는 절대 가로로 스크롤되면 안 된다.** 표는 `.tbl` 자체 컨테이너에서만 가로 스크롤.

---

## State Management

```ts
type OrderMode = 'blocked' | 'dry' | 'live';

interface AppState {
  theme: 'light' | 'dark';        // 또는 OS 설정 따름
  orders: OrderMode;              // 기본 'blocked'
  provider: 'claude' | 'ollama' | 'mock';
  model: string;
  maxTurns: number;               // 4 | 8 | 12

  turns: Turn[];                  // 대화 이력
  journal: JournalRow[];          // 최대 220행, 최신이 앞
  running: boolean;
}

interface Turn {
  role: 'user' | 'agent';
  time: string;                   // '09:38'
  text?: string;                  // user
  think?: string;                 // agent — 모델 추론 요약
  thinkLen?: number;              // 토큰 수
  steps?: ToolStep[];             // agent
  answer?: string;                // agent — 마크다운 원문
  foot?: string;                  // '4턴 · 도구 7회 · 토큰 in=… out=…'
}

interface ToolStep {
  tool: string;
  args: string;
  ms: number;
  state: 'ok' | 'fail';
  money?: boolean;                // 주문 계열
  retry?: boolean;
  err?: string;
}

interface JournalRow {
  t: string;                      // '09:42'
  e: string;                      // 'ORDER_SUBMIT'
  d: string;                      // 요약
  k?: '' | 'money' | 'risk';      // 색 분류
}
```

### 영속화

프로토타입은 `localStorage['kagent.v1']`에 `theme / orders / provider / turns / journal / maxTurns`를 저장한다.
**실서비스에서는 대화 이력과 저널을 서버에 두어야 한다** — 장 마감 후 복기가 핵심 용도이므로
브라우저 저장소는 부적절하다. 다크 모드 선택과 주문 권한만 로컬에 두고, **주문 권한은 서버 상태가 우선**해야 한다
(브라우저에 캐시된 'live'가 실제 서버 상태와 어긋나면 사고가 난다).

### 데이터 요구사항

- 실시간 시세: 한국투자증권 WebSocket, 09:00–15:30. 재연결/지연 감지 필요
- 계좌·보유종목: 초기 1회 + 수동 새로고침 (`↻`)
- 리스크 한도: `config.yaml` 읽기 전용, 변경 시 재적재
- 저널: append-only, 100행 이상 스크롤. 500행 초과 시 가상화 필요
- 에이전트 턴: SSE/WebSocket 스트리밍 권장. 도구 호출 이벤트를 개별 전송해야 "시작 중" 표현이 가능

---

## Design Tokens

`ds-system.css`의 `:root` 블록이 단일 진실 공급원이다. 라이트/다크 **모두** 아래 값을 갖는다.

### 색 — 표면

| 토큰 | 라이트 | 다크 | 용도 |
|---|---|---|---|
| `--bg` | `#f3f5f7` | `#101214` | 앱 바탕 |
| `--panel` | `#ffffff` | `#191b1e` | 카드·대화 표면 |
| `--panel-2` | `#edeff1` | `#222629` | 카드 헤더·hover·사용자 턴 |
| `--panel-3` | `#f7f8fa` | `#15181b` | 입력 필드·눌린 면 |
| `--line` | `#d3d7dc` | `#32363a` | 기본 구분선 |
| `--line-soft` | `#e6e9ec` | `#272a2e` | 표 행 hairline |
| `--line-strong` | `#c7cdd3` | `#43484e` | 표 헤더 하단·스크롤바 |
| `--row-alt` | `#f8f9fa` | `#1d2024` | 긴 표 짝수행 |
| `--code-bg` | `#f1f3f5` | `#14171a` | 코드 블록 |

### 색 — 글자 / 조작

| 토큰 | 라이트 | 다크 | 대비 (라이트/다크, panel 기준) |
|---|---|---|---|
| `--ink` | `#181c21` | `#e7eaed` | 17.12 / 14.29 |
| `--ink-dim` | `#565b62` | `#9fa4a9` | 6.84 / 6.87 |
| `--ink-faint` | `#686c72` | `#898e94` | 5.28 / 5.23 |
| `--accent` | `#076b6f` | `#72c6ca` | 6.28 / 8.75 |
| `--accent-hover` | `#005f63` | `#93dbdf` | 7.45 / 11.04 |
| `--accent-bg` | `#e1f6f7` | `#182b2c` | — |
| `--accent-line` | `#a7dddf` | `#1e4c4e` | — |
| `--accent-ring` | `#d0edee` | `#163f41` | — |
| `--on-accent` | `#ffffff` | `#0d1c1d` | 6.28 / 8.86 |

> 다크에서 accent는 밝은 청록이므로 **어두운 글자**(`#0d1c1d`)를 얹는다. 흰색은 1.97:1로 실패한다.

### 색 — 의미

| 토큰 | 라이트 | 다크 | 대비 | 의미 |
|---|---|---|---|---|
| `--ok` | `#2f7442` | `#7ac38a` | 5.68 / 8.22 | 연결·성공·개장 |
| `--warn` | `#8f5d04` | `#e1b466` | 5.62 / 8.98 | 주의·DRY-RUN |
| `--bad` | `#6e4454` | `#be96a6` | 8.04 / 6.65 | 실패·오류 (wine, hue 355) |
| `--danger` | `#842a23` | `#b64340` | 흰글자 8.99 / 5.43 | 실주문 배너 (솔리드) |
| `--danger-hover` | `#6c0910` | `#bd4845` | 흰글자 12.47 / 5.03 | 배너 hover |
| `--on-danger` | `#ffffff` | `#ffffff` | — | 배너 글자 |

옅은 면: `--ok-bg` `#e7f6e9`/`#1b2b1f`, `--warn-bg` `#fcefdf`/`#2f2516`, `--bad-bg` `#fcf3f6`/`#251e20`
옅은 면 위 글자는 모두 6.0:1 이상.

### 색 — 시장 방향 (**절대 반전 금지**)

| 토큰 | 라이트 | 다크 | 대비 | 의미 |
|---|---|---|---|---|
| `--up` | `#ba2a31` | `#f67c7b` | 6.06 / 6.65 | **상승 = 빨강** |
| `--down` | `#2460b7` | `#77aff7` | 6.12 / 7.61 | **하락 = 파랑** |

### 색상환 배치 (의도된 분리)

```
 up 24° · warn 72° · ok 150° · accent 200° · down 258° · bad 355°
```

- `accent`(200°)가 `down`(258°)과 다른 이유: 조작 버튼이 하락 신호로 읽히면 안 된다.
- `bad`(355°)가 `up`(24°)과 329° 떨어진 이유: 실패 행이 상승색이면 안 된다. 채도도 낮춰(`C .062` vs `up .18`) 화면에서 '분홍'으로 튀지 않게 했다.

### 간격

`--sp-1:2px` `--sp-2:4px` `--sp-3:6px` `--sp-4:8px` `--sp-5:10px` `--sp-6:12px`
`--sp-7:16px` `--sp-8:20px` `--sp-9:24px` `--sp-10:32px` `--sp-11:40px` `--sp-12:56px`

**4의 배수만 쓰지 않는다.** 조밀한 표에서 6px·10px이 필요하다.

파생: `--pad-card:12px` `--pad-cell-y:5px` `--pad-cell-x:9px` `--gap-turn:12px`

### 타이포

폰트 스택 (외부 웹폰트 미사용 — 사내망/오프라인 요구):

```css
--font-ui: "Pretendard", Pretendard, "Pretendard Variable", -apple-system,
           BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic",
           "맑은 고딕", "Noto Sans KR", "Segoe UI", sans-serif;
--font-mono: "SFMono-Regular", "D2Coding", Menlo, Consolas, "Liberation Mono", "Courier New", monospace;
--font-num: var(--font-ui);
```

> **개발 시 결정 필요**: Pretendard를 `@font-face`로 self-host 할 수 있다면 그렇게 하는 편이 낫다
> (한글 폰트 렌더 품질 차이가 크다). 파일을 넣고 스택 맨 앞에 이름을 맞추면 나머지는 그대로 동작한다.

| 토큰 | 값 | 용도 |
|---|---|---|
| `--fs-11` | .6875rem (11px) | 태그·표 헤더·턴 라벨 |
| `--fs-12` | .75rem (12px) | 표 셀·도구 행·칩·보조 본문 |
| `--fs-13` | .8125rem (13px) | 기본 본문·마크다운 |
| `--fs-14` | .875rem (14px) | 강조 본문·md h3 |
| `--fs-16` | 1rem | 카드 제목 |
| `--fs-19` | 1.1875rem | 섹션 |
| `--fs-24` | 1.5rem | 지표 큰 숫자 |
| `--fs-30` | 1.875rem | 총평가금액 |
| `--lh-tight` | 1.28 | 제목 |
| `--lh-num` | 1.22 | 큰 숫자 |
| `--lh-body` | 1.55 | 한글 본문 |
| `--lh-md` | 1.68 | 마크다운 문단 |
| `--fw-reg/med/semi/bold` | 400/500/600/700 | |
| `--ls-tight` | -.012em | 큰 숫자·제목 |
| `--ls-wide` | .06em | 대문자 라벨 |

**전역 `font-variant-numeric: tabular-nums`** (body에). 코드·TR ID만 `normal`.

### 반경 — 데이터 표면은 날카롭게

`--r-1:2px` (태그·인라인 코드) / `--r-2:3px` (버튼·입력·칩·카드) / `--r-3:4px` (큰 카드·배너) / `--r-4:6px` (오버레이) / `--r-full:999px` (점 전용)

### 높이 — 밀도 기준선

`--hdr-h:52px` `--h-ctl:26px` (버튼·셀렉트) `--h-chip:20px` `--h-row:27px` (표·도구 행 리듬) `--w-panel:340px`

높이를 토큰으로 고정해야 어느 화면에서든 한 화면에 들어가는 행 수가 예측된다.

### 그림자 — 경계는 선이 담당

```
--shadow-1: 0 1px 1px rgba(16,20,24,.04)      /* 상단 바 */
--shadow-2: 0 3px 10px -4px rgba(16,20,24,.16) /* 토스트·띄운 면 */
--shadow-3: 0 14px 34px -14px rgba(16,20,24,.28) /* 오버레이 */
```
다크: `rgba(0,0,0,.35)` / `.55` / `.7`, y-offset 각각 1px 더 크게.

### z-index

`--z-sticky:10` `--z-hdr:100` `--z-panel:200` `--z-overlay:300` `--z-toast:400`

### 전환

`--t-1:90ms` `--t-2:160ms` `--t-3:280ms` `--ease:cubic-bezier(.2,.7,.3,1)` `--spin-dur:900ms`

---

## Assets

**외부 이미지·아이콘·폰트 파일 없음.** 전부 다음으로 해결했다:

- 로고 마크 — `.mark` 안의 문자 `K` (17×17px, 배경 `--ink`, 글자 `--bg`, mono 9px, 700)
- 상태 기호 — `✓` `✗` `↻` `▸` `▲` `▼` `·` (유니코드, 10~12px)
- 새로고침 — `↻` (유니코드)
- 셀렉트 화살표 — CSS `linear-gradient` 2개 (아이콘 폰트 금지)
- 스피너 — `border` + `border-radius:50%` + `rotate` 애니메이션

**아이콘 라이브러리를 도입한다면**: 14~16px 선 아이콘, `stroke-width:1.5`, `--ink-faint` 기본.
단, **상태 기호(✓✗)는 유니코드를 유지**할 것 — 아이콘 세트로 바꾸면 도구 행의 1자 절제가 깨진다.

---

## Files

| 파일 | 내용 |
|---|---|
| `한국주식 에이전트.html` | **동작 프로토타입.** 단일 파일, 시스템 CSS + 앱 JS 포함. 모든 인터랙션·시뮬레이션 로직 포함 |
| `K-Stock Agent DS.html` | **디자인 시스템 문서.** 토큰 33종 대비표(라이트/다크 병기), 컴포넌트별 실측 스펙, 접근성 메모, CSS 941줄 통째 복사 블록 |
| `ds-system.css` | **CSS 원본.** 이 파일이 시스템의 단일 진실 공급원. `:root`(라이트) → `@media (prefers-color-scheme: dark) :root:not([data-theme="light"])` → `:root[data-theme="dark"]` |

`한국주식 에이전트.html`을 브라우저에서 열면 바로 동작 확인 가능(빌드·서버 불필요).

---

## 구현 시 반드시 알아야 할 것

### 1. 다크 토큰이 두 블록에 중복 정의돼 있다

CSS만으로는 `@media` 안과 `[data-theme="dark"]`를 한 곳에 모을 수 없다. 지금 두 블록의 값은 완전히 일치한다.

**대상 코드베이스에서는 이 중복을 없애야 한다.** 선택지:
- CSS-in-JS라면 토큰 객체 하나 → 두 셀렉터에 동시 적용
- CSS 변수를 쓴다면 빌드 스텝에서 생성
- Tailwind라면 theme에서 한 번만 정의

중복을 남겨두면 한쪽만 고쳐 조용히 어긋난다 (실제로 이 프로젝트에서 발생한 위험).

### 2. `--bad`는 빨강이 아니다 — 이걸 되돌리면 안 된다

초기 설계에서 `--bad`를 hue 32로 잡았더니 `--up`(hue 24)과 8° 차이였고, 다크에서는 명도까지 같아
색각이상에서 구분 불가능했다. **도구 실패 행이 상승 빨강으로 보이는 상태**였다.

`--bad`는 **저채도 wine(hue 355)** 이다. "빨간색이 더 직관적"이라는 이유로 되돌리면 안 된다.
빨강 계열은 `--danger`(실주문, 솔리드 채움)에만 쓴다. 계층이 명확하다:
- `--danger` = 지금 돈이 나간다 (솔리드)
- `--bad` = 기록상 실패했다 (옅은 면 + 기호)

### 3. 표의 `width:1%`를 빼면 숫자 열이 퍼진다

`td.num { width:1% }`는 축소 요청이다. 없으면 브라우저가 숫자 열에 화면 폭을 균등 분배해
`현재가` 열이 189px까지 벌어지고 표가 성겨진다. 남는 폭은 문자 열(판정·비고)이 가져가야 한다.

### 4. `.ev`의 이름 열은 고정폭이다

`grid-template-columns: 12px 140px minmax(0,1fr) auto`. `max-content`로 두면 행마다 열 폭이 달라져
20줄이 쌓였을 때 세로 스캔이 깨진다. 도구명 길이가 달라도(`ind_macd` vs `analyze_fundamental`)
열은 고정.

### 5. 주문 계열 레일은 `border-left`가 아니다

`inset 3px 0 0` box-shadow. `border`는 텍스트 x축을 3px 밀어 행마다 도구명이 어긋나게 한다.

### 6. `box-shadow`를 덮어쓰지 말 것

상단 바의 그림자(`--shadow-1`)와 주문 권한 띠(`inset 0 -2px 0`)는 **쉼표로 함께** 지정한다.
`[data-orders="live"] .hdr { box-shadow: inset 0 -2px 0 var(--danger) }` 라고만 쓰면 그림자가 사라진다.

### 7. 도구 호출은 "시작"을 먼저 보여줘야 한다

응답이 10~40초 걸리는 시스템에서 사용자가 멈춘 줄 알지 않게 하는 핵심 장치다.
도구를 호출할 때 **즉시** 스피너가 달린 행을 추가하고, 완료되면 결과로 교체한다.
한 번에 결과만 렌더하면 40초 동안 화면이 정지해 보인다.

### 8. 한국 시장 규칙은 테스트 대상이다

- `+2.35%` (상승 빨강) / `-2.57%` (하락 파랑) — 부호와 색이 **반대**인 데이터를 넣어 검증
- `0.00%` — 색 없음(`.muted`), 부호 없음
- 금액 `186,200원` — 소수점 없음, 반올림
- 종목코드 `005930` — mono, 6자리 유지(앞자리 0 유실 금지)

### 9. 접근성 검증값

| 항목 | 라이트 | 다크 |
|---|---|---|
| 본문 `--ink` | 17.12:1 | 14.29:1 |
| 보조 `--ink-dim` | 6.84:1 | 6.87:1 |
| 3차 `--ink-faint` | 5.28:1 | 5.23:1 |
| 상승 `--up` | 6.06:1 | 6.65:1 |
| 하락 `--down` | 6.12:1 | 7.61:1 |

전부 WCAG AA(4.5:1) 이상. 색을 바꾸면 재측정할 것.

**색 없이 방향 읽기**: 부호(`+`/`-`) + 삼각기호(`▲▼`)가 1차 신호, 색은 보조.
표의 판정 열에는 "상승"/"하락" 텍스트를 한 번 더 둔다.

### 10. 미구현 / 의사결정 필요

| 항목 | 현재 상태 | 필요 |
|---|---|---|
| 문맥 초기화 | 즉시 실행 | 확인 다이얼로그(대화 폐기 경고) |
| 주문 권한 켜기 | 칩 클릭 1회 | 2단계 확인 (실주문은 사고 반경이 큼) |
| 저널 500행 초과 | 단순 `overflow:auto` | 가상화 |
| 다크 토큰 중복 | 2블록 | 빌드 스텝 또는 단일 소스 |
| Pretendard | 스택 fallback | self-host 권장 |
| 대화 영속화 | localStorage | 서버 (장 마감 후 복기가 핵심 용도) |
| 테마 토글 | 헤더 버튼 | OS 설정 따르거나 별도 설정으로 이동 |
