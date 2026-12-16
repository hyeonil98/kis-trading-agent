# 서버에 올려 쓰기

Linux 서버 한 대에 API(Flask)와 화면(React)을 띄우고, 개발 머신에서는 SSH 터널로 보는 구성이다.
아래 `<server>`, `<user>` 는 각자 환경에 맞게 바꾼다.

서버에 올리는 것은 **코드뿐이다.** `.env` 는 올리지 않고 서버에서 따로 만든다.
로컬과 서버가 각자 자기 `.env` 를 들고 있다.

## 코드 올리기

배포 도구는 무엇이든 좋다. 지켜야 할 것은 두 가지다: **`.env`·`logs/`·`strategies/` 를 덮지 않을 것**,
그리고 **테스트가 깨진 코드를 올리지 않을 것.**

```bash
python -m pytest -q                       # 통과해야 올린다

rsync -av --delete \
  --exclude .env --exclude '.env.*' --exclude logs/ --exclude strategies/ \
  --exclude .venv/ --exclude .git/ --exclude '__pycache__/' \
  --exclude frontend/node_modules/ --exclude frontend/dist/ \
  ./ <user>@<server>:~/kis-trading-agent/
```

`frontend/node_modules` 와 `frontend/dist` 는 올리지 않는다 — 화면은 서버에서 빌드한다(아래).

## 서버 최초 1회

```bash
ssh <user>@<server>
cd ~/kis-trading-agent
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

cp .env.example .env && chmod 600 .env    # 값을 채운다
```

`.env` 를 채울 때 **서버에서 달리 둘 것**:

| 변수 | 서버 값 | 이유 |
|---|---|---|
| `ALLOW_ORDERS` | `false` | 안전 기본값. 켜는 것은 명시적 행위다 (GUIDE.md §1) |
| `DRY_RUN` | `true` | 같은 이유 |
| `LLM_PROVIDER` | `ollama` 또는 `claude` | 서버에 API 키를 두고 싶지 않으면 로컬 모델을 쓴다 |
| `LLM_MODEL` | 비우거나 그대로 | `claude-*` 이름은 ollama 공급자에서 무시된다 (config.py) |
| `STOCK_FILE_PATH` | 비움 | 개발 머신 경로를 그대로 두면 서버에서 못 찾는다 |
| `DB_HOST` | DB 가 있는 호스트 | DB 는 외부에 열지 말고 같은 호스트나 사설망에서만 붙게 둔다 |

DB 계정은 에이전트가 읽는 테이블만 `SELECT` 할 수 있는 **읽기 전용 계정**을 따로 만들어 쓰는 것을 권한다.
코드의 SELECT 전용 검사(`agent/data/db.py`)는 경계 표시일 뿐이고, 진짜 방어는 DB 권한이다.

## 확인

```bash
.venv/bin/python -m agent.cli selftest     # KIS 토큰·현재가·잔고 + DB 연결
.venv/bin/python -m pytest -q
.venv/bin/python -m agent.cli ask "삼성전자 현재가"
```

`selftest` 의 `설정 로드` 줄에 `allow_orders=False dry_run=True` 와 고른 LLM 공급자가 보이는지 본다.
앱 로그에 "DB 서버 쪽 실행 시간 상한을 걸지 못했다" 경고가 없으면 쿼리 시간 제한도 걸린 것이다.

## 웹 UI

API(Flask)와 화면(React)은 별개 프로세스다. 화면은 서버에서 빌드하고 `vite preview` 로 띄운다
(preview 가 `/api` 를 127.0.0.1:8787 로 프록시하므로 CORS 설정이 필요 없다). Node 20 이상이 필요하다.

```bash
cd ~/kis-trading-agent
nohup .venv/bin/python -m agent.cli web --host 127.0.0.1 --port 8787 > logs/web.log 2>&1 &

cd frontend && npm ci && npm run build
nohup npm run preview > ../logs/front.log 2>&1 &          # 127.0.0.1:4173
```

둘 다 **127.0.0.1 에만 바인딩한다.** 개발 머신에서 보려면 화면 포트만 터널로 연다:

```bash
ssh -L 4173:127.0.0.1:4173 <user>@<server>
# → http://127.0.0.1:4173
```

`--host 0.0.0.0` 으로 열면 인증 없는 화면이 네트워크에 노출된다. `ALLOW_ORDERS=false` 면
읽기 전용이지만, 그 설정을 나중에 켰을 때 노출이 함께 따라온다는 것을 기억할 것.

재부팅 후 자동 기동은 들어 있지 않다. 필요하면 systemd 유닛이나 프로세스 관리자를 따로 붙인다.

## 토큰을 다른 프로그램과 나눠 쓸 때

KIS 접근 토큰은 `~/KIS/config/KIS{YYYYMMDD}/token_{env}.yaml` 에 캐시한다. 같은 앱키로
도는 다른 프로그램(배치 등)이 같은 경로·형식을 쓰면 토큰을 **공유한다.** 앱키당 유효한 토큰은
하나라서, 한쪽이 새로 발급하면 다른 쪽 토큰이 무효가 된다. 그래서 캐시가 유효하면
재발급하지 않는다 (`agent/kis/client.py` 의 `TokenStore`) — 서버에서 `selftest` 로그에 `캐시 토큰 사용` 이 찍히는지 본다.
