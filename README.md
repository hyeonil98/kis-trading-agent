# kis-trading-agent

한국투자증권 Open API로 국내주식을 보는 AI 에이전트입니다.

"삼성전자 지금 어때?" 같은 질문을 던지면 LLM이 알아서 현재가, 호가, 일봉, 기술지표 같은 걸 조회해 보고 판단을 내려줍니다. 원하면 주문까지 넣을 수 있는데, 이 부분은 개발 예정 입니다. 모델은 Claude API를 쓰거나 집에 있는 GPU로 Ollama 로컬 모델을 돌려서 쓸 수 있습니다.

처음엔 매일 장 시작 전에 종목 몇 개 확인하는 게 귀찮아서 만들기 시작했는데, 하다 보니 스크리닝이나 리스크 관리까지 붙었습니다.

## 할 수 있는 것

- 실시간 시세, 호가, 분봉, 투자자별 매매동향, 거래량 순위 조회 (KIS API)
- 과거 일봉, RSI/MACD 같은 지표, 캔들패턴, 조건 검색 (MySQL에 쌓아둔 데이터)
- 잔고, 매수가능금액 확인과 주문/취소
- 터미널에서 묻거나, 웹 화면에서 대화하듯 쓰기. 웹에서는 모델이 어떤 도구를 부르는지 실시간으로 보입니다

## 주문 관련해서

LLM한테 돈을 맡기는 거라 안전장치를 여러 겹으로 뒀습니다. 기본 설정 그대로면 주문은 절대 나가지 않아요.

1. `.env`에서 `ALLOW_ORDERS=true`로 바꾸지 않으면 주문 API 자체를 호출하지 않습니다.
2. 켜더라도 1회 주문 금액, 하루 누적 금액, 보유 종목 수, 장중 여부 같은 한도를 코드에서 검사합니다. 프롬프트로 "조심해"라고 부탁하는 게 아니라 코드가 막습니다.
3. `DRY_RUN=true`(기본값)면 검증까지만 하고 실제로 보내지는 않습니다.
4. 셋 다 통과해도 터미널에서는 주문마다 `yes`를 쳐야 나갑니다.

차단되든 거부되든 실제로 나가든 전부 `logs/journal/`에 기록이 남습니다. 써보실 분은 꼭 모의투자 계좌(`KIS_ENV=paper`)로 먼저 돌려보세요.

## 설치

Python 3.11 이상이 필요합니다.

```bash
git clone https://github.com/<you>/kis-trading-agent.git
cd kis-trading-agent
pip install -r requirements.txt
cp .env.example .env
```

`.env`에 KIS 앱키, 시크릿, 계좌번호를 채우고, LLM은 `ANTHROPIC_API_KEY`를 넣거나 `LLM_PROVIDER=ollama`로 바꿔서 Ollama 주소를 적어주면 됩니다.

과거 데이터 쪽 도구는 제가 따로 쌓고 있는 MySQL DB(`finance_db`)를 읽습니다. 이 DB가 없으면 KIS 실시간 조회 도구만 쓸 수 있어요.

## 사용법

```bash
python -m agent.cli selftest                       # 연결 확인 (조회만 함)
python -m agent.cli ask "삼성전자 현재가랑 RSI 알려줘"
python -m agent.cli chat                           # 대화 모드
python -m agent.cli web                            # http://127.0.0.1:8787
python -m agent.cli status                         # 현재 설정, 주문 권한, 한도 확인
```

테스트는 네트워크나 DB 없이 돌아갑니다.

```bash
python -m pytest tests/ -q
```

## 더 보기

도구 목록, 리스크 규칙 세부사항, 코드 구조, 로그 형식, 알려진 한계 같은 건 [docs/GUIDE.md](docs/GUIDE.md)에 정리해 뒀습니다. 서버 배포는 [docs/deploy.md](docs/deploy.md)를 보세요.

## 주의
개인 공부용으로 만든 프로젝트입니다. 투자 조언이 아니고, 이걸로 낸 주문의 결과는 전부 본인 책임입니다.
