from __future__ import annotations

import json
import time
from dataclasses import replace

import pytest

from agent.errors import KISApiError, KISAuthError, KISHttpError, OrderBlockedError
from agent.kis.client import KISClient, RateLimiter, TokenStore
from tests.conftest import FakeResponse, FakeSession, ok

PRICE_PATH = "/uapi/domestic-stock/v1/quotations/inquire-price"


# ── 유량 제한 ──


def test_rate_limiter_allows_burst_then_throttles():
    limiter = RateLimiter(per_second=50)
    started = time.monotonic()
    for _ in range(50):
        limiter.acquire()
    burst = time.monotonic() - started
    assert burst < 0.3, "버킷이 찬 상태에서는 기다리지 않아야 한다"

    started = time.monotonic()
    for _ in range(10):
        limiter.acquire()
    assert time.monotonic() - started > 0.1, "버킷이 비면 기다려야 한다"


def test_rate_limiter_rejects_zero():
    with pytest.raises(ValueError):
        RateLimiter(0)


# ── 토큰 캐시 ──


def test_token_store_roundtrip(tmp_path):
    store = TokenStore("real", base_dir=tmp_path)
    store.save("tok-1", "2099-01-01 00:00:00")
    assert store.load() == "tok-1"
    assert store.path.name == "token_real.yaml"


def test_token_store_expired_returns_none(tmp_path):
    store = TokenStore("real", base_dir=tmp_path)
    store.save("tok-old", "2020-01-01 00:00:00")
    assert store.load() is None


def test_token_store_near_expiry_returns_none(tmp_path):
    """만료 직전 토큰을 쓰면 호출 중에 죽는다. 60초 안쪽이면 새로 받는다."""
    from datetime import datetime, timedelta

    store = TokenStore("real", base_dir=tmp_path)
    soon = (datetime.now() + timedelta(seconds=30)).strftime("%Y-%m-%d %H:%M:%S")
    store.save("tok-soon", soon)
    assert store.load() is None


def test_token_store_malformed_file(tmp_path):
    store = TokenStore("real", base_dir=tmp_path)
    store.dir.mkdir(parents=True, exist_ok=True)
    store.path.write_text("쓰레기 내용", encoding="utf-8")
    assert store.load() is None


def test_token_store_missing_file(tmp_path):
    assert TokenStore("real", base_dir=tmp_path).load() is None


def test_token_store_format_matches_batch(tmp_path):
    """배치(trading-api)가 같은 파일을 읽는다. 키 이름이 바뀌면 둘 다 깨진다."""
    store = TokenStore("real", base_dir=tmp_path)
    store.save("tok", "2099-01-01 00:00:00")
    text = store.path.read_text(encoding="utf-8")
    assert text.startswith("token: tok")
    assert "valid-date: 2099-01-01 00:00:00" in text


# ── 인증 ──


def test_cached_token_is_reused_without_http(client):
    assert client.access_token() == "test-token"
    assert client._session.calls == [], "캐시가 있으면 토큰 발급을 호출하지 않는다"


def test_token_issue_on_empty_cache(settings, tmp_path, fake_session_factory):
    store = TokenStore("real", base_dir=tmp_path / "kis")
    session = fake_session_factory(
        [
            FakeResponse(
                {"access_token": "fresh", "access_token_token_expired": "2099-01-01 00:00:00"}
            )
        ]
    )
    client = KISClient(settings, session=session, token_store=store)
    assert client.access_token() == "fresh"
    assert store.load() == "fresh"
    body = json.loads(session.calls[0]["data"])
    assert body["grant_type"] == "client_credentials"


def test_token_throttle_falls_back_to_cache(settings, tmp_path, fake_session_factory):
    """EGW00133(1분 1회) 가 와도 캐시에 유효 토큰이 있으면 그걸 쓴다."""
    store = TokenStore("real", base_dir=tmp_path / "kis")
    store.save("cached", "2099-01-01 00:00:00")
    session = fake_session_factory(
        [FakeResponse({"error_code": "EGW00133", "error_description": "1분당 1회"}, 403)]
    )
    client = KISClient(settings, session=session, token_store=store)
    assert client.access_token(force=True) == "cached"


def test_token_failure_raises(settings, tmp_path, fake_session_factory):
    store = TokenStore("real", base_dir=tmp_path / "kis")
    session = fake_session_factory(
        [FakeResponse({"error_code": "EGW00103", "error_description": "앱키 오류"}, 403)]
    )
    client = KISClient(settings, session=session, token_store=store)
    with pytest.raises(KISAuthError, match="토큰 발급 실패"):
        client.access_token()


# ── TR 변환 ──


def test_paper_env_converts_tr_prefix(settings, token_store, fake_session_factory):
    paper = replace(settings, kis_env="paper")
    client = KISClient(paper, session=fake_session_factory([]), token_store=token_store)
    assert client.effective_tr("TTTC0012U") == "VTTC0012U"
    assert client.effective_tr("FHKST01010100") == "FHKST01010100"


def test_real_env_keeps_tr(client):
    assert client.effective_tr("TTTC0012U") == "TTTC0012U"


# ── HTTP ──


def test_get_success_passes_headers_and_params(client):
    client._session.responses.append(ok({"output": {"stck_prpr": "70000"}}))
    data, cont = client.get(
        PRICE_PATH, "FHKST01010100", {"FID_INPUT_ISCD": "005930"}, api="현재가"
    )
    assert data["output"]["stck_prpr"] == "70000"
    assert cont == ""
    call = client._session.calls[0]
    assert call["headers"]["tr_id"] == "FHKST01010100"
    assert call["headers"]["authorization"] == "Bearer test-token"
    assert call["params"] == {"FID_INPUT_ISCD": "005930"}


def test_none_params_are_dropped(client):
    client._session.responses.append(ok({}))
    client.get(PRICE_PATH, "FHKST01010100", {"A": "1", "B": None}, api="t")
    assert client._session.calls[0]["params"] == {"A": "1"}


def test_rt_cd_error_raises(client):
    client._session.responses.append(
        FakeResponse({"rt_cd": "1", "msg_cd": "EGW00123", "msg1": "모의투자 미지원"})
    )
    with pytest.raises(KISApiError) as exc:
        client.get(PRICE_PATH, "FHKST01010100", {}, api="현재가")
    assert exc.value.rt_cd == "1"
    assert "모의투자 미지원" in str(exc.value)


def test_rt_cd_error_can_be_suppressed(client):
    client._session.responses.append(FakeResponse({"rt_cd": "1", "msg1": "없는 종목"}))
    data, _ = client.get(PRICE_PATH, "FHKST01010100", {}, raise_on_error=False)
    assert data["rt_cd"] == "1"


def test_http_error_raises(client):
    client._session.responses.append(FakeResponse("Gateway Timeout", 504))
    with pytest.raises(KISHttpError, match="HTTP 504"):
        client.get(PRICE_PATH, "FHKST01010100", {})


def test_non_json_response_raises(client):
    client._session.responses.append(FakeResponse("<html>error</html>", 200))
    with pytest.raises(KISHttpError, match="JSON"):
        client.get(PRICE_PATH, "FHKST01010100", {})


def test_401_reissues_token_once(settings, tmp_path, fake_session_factory):
    store = TokenStore("real", base_dir=tmp_path / "kis")
    store.save("stale", "2099-01-01 00:00:00")
    session = fake_session_factory(
        [
            FakeResponse({"msg1": "유효하지 않은 토큰"}, 401),
            FakeResponse(
                {"access_token": "new", "access_token_token_expired": "2099-01-01 00:00:00"}
            ),
            ok({"output": {"stck_prpr": "100"}}),
        ]
    )
    client = KISClient(settings, session=session, token_store=store)
    data, _ = client.get(PRICE_PATH, "FHKST01010100", {})
    assert data["output"]["stck_prpr"] == "100"
    assert [c["method"] for c in session.calls] == ["GET", "POST", "GET"]
    assert session.calls[2]["headers"]["authorization"] == "Bearer new"


THROTTLED = {"rt_cd": "1", "msg_cd": "EGW00201", "msg1": "초당 거래건수를 초과하였습니다."}


def test_get_retries_on_throttle_then_succeeds(client, monkeypatch):
    """EGW00201(초당 건수 초과)는 조회면 잠깐 쉬고 다시 보낸다. 배치와 앱키를 나눠 쓰면 생긴다."""
    slept = []
    monkeypatch.setattr("agent.kis.client.time.sleep", slept.append)
    client._session.responses += [FakeResponse(THROTTLED, 500), FakeResponse(THROTTLED), ok({"output": {"x": "1"}})]
    data, _ = client.get(PRICE_PATH, "FHKST01010100", {}, api="현재가")
    assert data["output"]["x"] == "1"
    assert len(client._session.calls) == 3
    assert slept == [0.3, 0.6]


def test_get_throttle_gives_up_after_backoff(client, monkeypatch):
    monkeypatch.setattr("agent.kis.client.time.sleep", lambda s: None)
    client._session.responses += [FakeResponse(THROTTLED, 500) for _ in range(4)]
    with pytest.raises(KISHttpError, match="EGW00201"):
        client.get(PRICE_PATH, "FHKST01010100", {}, api="현재가")
    assert len(client._session.calls) == 4, "처음 1번 + 재시도 3번"


def test_post_is_never_retried_on_throttle(client, monkeypatch):
    """주문은 유량 초과 응답이라도 재전송하지 않는다 — 접수됐을 수 있어 중복 주문이 된다."""
    monkeypatch.setattr("agent.kis.client.time.sleep", lambda s: None)
    client._session.responses.append(FakeResponse(THROTTLED, 500))
    with pytest.raises(KISHttpError):
        client._request("POST", "/uapi/x", "TTTC0000U", {}, api="t", raise_on_error=True)
    assert len(client._session.calls) == 1


def test_order_path_blocked_without_permission(client):
    with pytest.raises(OrderBlockedError, match="ALLOW_ORDERS"):
        client.post("/uapi/domestic-stock/v1/trading/order-cash", "TTTC0012U", {})
    assert client._session.calls == [], "차단됐으면 네트워크 호출조차 없어야 한다"


def test_order_path_detection():
    assert KISClient.is_order_path("/uapi/domestic-stock/v1/trading/order-cash")
    assert KISClient.is_order_path("/uapi/domestic-stock/v1/trading/order-rvsecncl")
    assert not KISClient.is_order_path("/uapi/domestic-stock/v1/trading/inquire-balance")


def test_non_order_post_allowed(client):
    client._session.responses.append(ok({}))
    client.post("/uapi/domestic-stock/v1/quotations/something", "FHK", {"a": 1})
    assert client._session.calls[0]["method"] == "POST"


def test_paged_get_follows_continuation(client):
    client._session.responses.extend(
        [
            ok({"output1": [{"a": 1}], "ctx_area_fk100": "F1", "ctx_area_nk100": "N1"},
               headers={"tr_cont": "F"}),
            ok({"output1": [{"a": 2}]}, headers={"tr_cont": "D"}),
        ]
    )
    rows = client.paged_get(PRICE_PATH, "TR", {"X": "1"}, output_key="output1")
    assert rows == [{"a": 1}, {"a": 2}]
    assert client._session.calls[1]["params"]["CTX_AREA_NK100"] == "N1"
    assert client._session.calls[1]["headers"]["tr_cont"] == "N"


def test_paged_get_stops_at_max_pages(client):
    page = ok(
        {"output1": [{"a": 1}], "ctx_area_fk100": "F", "ctx_area_nk100": "N"},
        headers={"tr_cont": "F"},
    )
    client._session.responses.extend([page] * 3)
    rows = client.paged_get(PRICE_PATH, "TR", {}, output_key="output1", max_pages=2)
    assert len(rows) == 2
    assert len(client._session.calls) == 2


def test_context_manager_closes(settings, token_store):
    session = FakeSession([])
    closed = {"value": False}
    session.close = lambda: closed.update(value=True)  # type: ignore[method-assign]
    with KISClient(settings, session=session, token_store=token_store):
        pass
    assert closed["value"] is True
