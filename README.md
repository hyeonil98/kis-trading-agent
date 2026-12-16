# kis-trading-agent

한국투자증권 Open API로 국내주식을 분석하는 AI 에이전트입니다.

"삼성전자 지금 어때?"라고 물으면 LLM이 현재가, 기술지표, 수급을 직접 조회한 뒤 판단을 내립니다. 주문 기능도 있지만 기본으로 꺼져 있고, 켜더라도 한도는 코드가 검사합니다. 모델은 Claude API와 Ollama 로컬 모델 중에서 고를 수 있습니다.

![웹 화면](docs/assets/web-ui.png)

## 동작 방식

도구 호출 루프는 SDK의 `tool_runner`를 쓰지 않고 직접 구현했습니다. 실제 돈이 오갈 수 있는 프로그램이라, 모든 호출을 기록하고 주문은 실행 전에 가로챌 수 있어야 했기 때문입니다.

```mermaid
flowchart TD
    Q[질문] --> LLM["LLM<br/>Claude / Ollama"]
    LLM -->|end_turn| A[답변]
    LLM -->|tool_use| V[인자 검증]
    V -->|조회| H["KIS API / DB"]
    V -->|주문| G["1. ALLOW_ORDERS<br/>2. 리스크 한도<br/>3. DRY_RUN"]
    H & G --> R[tool_result] --> LLM
    R -.-> J[("저널")]
```

- **루프**: 모델이 도구를 요청하면 실행해서 결과를 돌려주고, 답이 나올 때까지 반복합니다. 턴 한도에 닿으면 도구 없이 결론만 내게 합니다. ([agent.py](agent/core/agent.py))
- **도구**: 시세, 지표, 수급, 잔고, 주문 등 22개입니다. 인자가 틀리면 에러로 끝내지 않고 이유를 돌려줘서, 모델이 고쳐서 다시 부르게 합니다. ([registry.py](agent/tools/registry.py))
- **기록**: 모든 턴과 도구 호출, 주문 시도가 같은 `run_id`로 저널에 남습니다. 웹 화면은 이 저널을 그대로 받아 보여 줍니다.

구현하면서 알게 된 점도 몇 가지 있습니다.

- 병렬로 부른 도구의 결과는 메시지 하나로 묶어야 합니다. 나눠 보내면 모델이 병렬 호출을 멈춥니다.
- 실패한 도구도 결과를 꼭 돌려줘야 합니다. 하나라도 빠지면 다음 요청이 거부됩니다.
- 차트는 모델이 옮겨 적은 숫자가 아니라 원본 데이터로 그립니다. 틀린 숫자도 그럴듯한 그림이 되기 때문입니다.

## 주문 안전장치

프롬프트에 "조심해"라고 적는 것만으로는 안전장치가 될 수 없습니다. 그래서 한도는 모두 코드에서 막습니다.

1. `ALLOW_ORDERS=true`가 아니면 주문 API를 아예 호출하지 않습니다.
2. [`RiskEngine`](agent/core/risk.py)이 주문 직전 계좌 상태로 금액, 보유 종목 수, 당일 손실, 장 시간을 검사합니다. 잔고를 읽지 못하면 주문을 거부합니다.
3. `DRY_RUN=true`(기본값)이면 검증만 하고 실제로 보내지 않습니다.
4. 터미널에서는 주문마다 `yes`를 입력해야 하고, 웹은 `--allow-orders` 없이 띄우면 주문을 모두 거부합니다.

주문이 막히든 나가든 모든 기록은 `logs/journal/`에 남습니다. 처음 써 본다면 모의투자 계좌(`KIS_ENV=paper`)로 먼저 돌려 보세요.

## 설치와 사용

Python 3.11 이상이 필요합니다. 웹 화면을 쓰려면 Node.js 20 이상도 설치해 주세요.

```bash
pip install -r requirements.txt
cp .env.example .env        # KIS 앱키, 시크릿, 계좌번호와 LLM 설정을 채웁니다

python -m agent.cli selftest                 # 연결 확인 (조회만 합니다)
python -m agent.cli ask "삼성전자 현재가랑 RSI 알려줘"
python -m agent.cli chat                     # 대화 모드
```

웹 화면은 API와 화면을 각각 띄웁니다.

```bash
python -m agent.cli web                      # API  http://127.0.0.1:8787
cd frontend && npm install && npm run dev    # 화면 http://127.0.0.1:5173
```

웹에는 대화 화면 외에도 HTS처럼 쓰는 차트 화면과 조건검색, 신호검색 화면이 있습니다.

과거 데이터를 쓰는 도구는 별도로 구축한 MySQL DB(`finance_db`)를 읽습니다. DB가 없으면 KIS 실시간 조회 도구만 쓸 수 있습니다.

## 테스트

Python 테스트 451개, 프런트 테스트 49개가 있습니다. KIS와 DB는 가짜 객체로, LLM은 정해진 순서로 도구를 부르는 가짜 모델로 대신하기 때문에 네트워크 없이 실행됩니다.

```bash
python -m pytest tests/ -q
cd frontend && npm test
```

## 더 보기

- [docs/GUIDE.md](docs/GUIDE.md): 도구 목록, 리스크 규칙, 화면 설명, 로그 형식
- [docs/deploy.md](docs/deploy.md): 서버 배포 방법

## 주의

개인 학습용 프로젝트입니다. 투자 조언이 아니며, 이 프로그램으로 낸 주문의 결과는 모두 사용자 본인의 책임입니다.
