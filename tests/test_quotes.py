"""시세 정규화 — KIS 는 모든 값을 문자열로 준다. 숫자로 바뀌는지, 정렬이 맞는지 본다."""
from __future__ import annotations

import pytest

from agent.kis.account import AccountAPI
from agent.kis.quotes import QuoteAPI, to_float, to_int
from tests.conftest import ok


@pytest.fixture
def quotes(client) -> QuoteAPI:
    return QuoteAPI(client)


@pytest.fixture
def account(client) -> AccountAPI:
    return AccountAPI(client)


# ── 캐스팅 ──


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("70000", 70000),
        ("1,234,567", 1234567),
        (" -500 ", -500),
        ("+300", 300),
        ("", 0),
        ("-", 0),
        ("+", 0),
        (None, 0),
        ("12.9", 12),
        ("abc", 0),
    ],
)
def test_to_int(raw, expected):
    assert to_int(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1.25", 1.25), ("-0.5", -0.5), ("", 0.0), ("-", 0.0), (None, 0.0), ("3", 3.0)],
)
def test_to_float(raw, expected):
    assert to_float(raw) == expected


def test_to_int_custom_default():
    assert to_int("", default=-1) == -1


# ── 현재가 ──


def test_current_price_mapping(quotes, client):
    client._session.responses.append(
        ok(
            {
                "output": {
                    "hts_kor_isnm": "삼성전자",
                    "stck_prpr": "70,000",
                    "stck_oprc": "69500",
                    "stck_hgpr": "70500",
                    "stck_lwpr": "69000",
                    "stck_sdpr": "69800",
                    "prdy_vrss": "200",
                    "prdy_ctrt": "0.29",
                    "acml_vol": "12345678",
                    "acml_tr_pbmn": "900000000000",
                    "stck_mxpr": "90700",
                    "stck_llam": "48900",
                    "hts_avls": "4180000",
                    "per": "12.5",
                    "pbr": "1.1",
                    "eps": "5600",
                    "w52_hgpr": "88800",
                    "w52_lwpr": "49900",
                    "vol_tnrt": "0.21",
                    "temp_stop_yn": "N",
                    "bstp_kor_isnm": "전기전자",
                }
            }
        )
    )
    price = quotes.current_price("005930")
    assert price["ticker"] == "005930"
    assert price["name"] == "삼성전자"
    assert price["price"] == 70000
    assert price["change_pct"] == 0.29
    assert price["halt"] is False
    assert price["market_cap_bil"] == 4180000
    assert price["sector"] == "전기전자"
    assert client._session.calls[0]["params"]["FID_COND_MRKT_DIV_CODE"] == "J"


def test_issue_status_is_translated(quotes, client):
    """iscd_stat_cls_code 58 = 거래정지. 코드만 넘기면 모델이 의미를 모른다."""
    client._session.responses.append(
        ok({"output": {"iscd_stat_cls_code": "58", "stck_prpr": "100"}})
    )
    assert quotes.current_price("005930")["issue_status"] == "거래정지"


def test_unknown_issue_status_passes_through(quotes, client):
    client._session.responses.append(
        ok({"output": {"iscd_stat_cls_code": "99", "stck_prpr": "100"}})
    )
    assert quotes.current_price("005930")["issue_status"] == "99"


def test_current_price_has_no_name_from_kis(quotes, client):
    """inquire-price 응답에는 종목명이 없다. 도구 계층이 DB 로 채우는 전제를 고정한다."""
    client._session.responses.append(
        ok({"output": {"stck_prpr": "100", "rprs_mrkt_kor_name": "KOSPI200"}})
    )
    price = quotes.current_price("005930")
    assert price["name"] == ""
    assert price["market_name"] == "KOSPI200"


def test_halt_flag(quotes, client):
    client._session.responses.append(ok({"output": {"temp_stop_yn": "Y", "stck_prpr": "100"}}))
    assert quotes.current_price("005930")["halt"] is True


# ── 호가 ──


def test_asking_price_drops_empty_levels(quotes, client):
    book = {f"askp{i}": "0" for i in range(1, 11)}
    book.update({f"bidp{i}": "0" for i in range(1, 11)})
    book.update(
        {
            "askp1": "70100",
            "askp_rsqn1": "1200",
            "bidp1": "70000",
            "bidp_rsqn1": "800",
            "total_askp_rsqn": "50000",
            "total_bidp_rsqn": "48000",
        }
    )
    client._session.responses.append(
        ok({"output1": book, "output2": {"antc_cnpr": "70050", "antc_cntg_vrss": "10"}})
    )
    quote = quotes.asking_price("005930")
    assert len(quote["asks"]) == 1
    assert quote["asks"][0] == {"price": 70100, "qty": 1200}
    assert quote["bids"][0]["price"] == 70000
    assert quote["expected_price"] == 70050


# ── 일봉 ──


def test_daily_chart_sorted_ascending(quotes, client):
    client._session.responses.append(
        ok(
            {
                "output1": {"hts_kor_isnm": "삼성전자"},
                "output2": [
                    {"stck_bsop_date": "20261208", "stck_clpr": "187300", "acml_vol": "100"},
                    {"stck_bsop_date": "20261207", "stck_clpr": "186100", "acml_vol": "200"},
                    {"stck_bsop_date": ""},
                ],
            }
        )
    )
    chart = quotes.daily_chart("005930", start="20261201", end="20261208")
    assert [c["date"] for c in chart["candles"]] == ["20261207", "20261208"]
    assert chart["candles"][0]["close"] == 186100


def test_daily_chart_adjusted_flag(quotes, client):
    """KIS 의 FID_ORG_ADJ_PRC 는 0=수정주가 다. 직관과 반대라 테스트로 고정한다."""
    client._session.responses.append(ok({"output1": {}, "output2": []}))
    quotes.daily_chart("005930", adjusted=True)
    assert client._session.calls[0]["params"]["FID_ORG_ADJ_PRC"] == "0"

    client._session.responses.append(ok({"output1": {}, "output2": []}))
    quotes.daily_chart("005930", adjusted=False)
    assert client._session.calls[1]["params"]["FID_ORG_ADJ_PRC"] == "1"


def test_daily_chart_rejects_bad_period(quotes):
    with pytest.raises(ValueError, match="period"):
        quotes.daily_chart("005930", period="X")


# ── 분봉 ──


def test_minute_chart_sorted(quotes, client):
    client._session.responses.append(
        ok(
            {
                "output2": [
                    {"stck_bsop_date": "20261209", "stck_cntg_hour": "100100", "stck_prpr": "101"},
                    {"stck_bsop_date": "20261209", "stck_cntg_hour": "100000", "stck_prpr": "100"},
                    {"stck_cntg_hour": ""},
                ]
            }
        )
    )
    chart = quotes.minute_chart("005930", hour="100200")
    assert [c["time"] for c in chart["candles"]] == ["100000", "100100"]
    assert client._session.calls[0]["params"]["FID_INPUT_HOUR_1"] == "100200"


# ── 순위 ──


def test_volume_rank_limits_results(quotes, client):
    rows = [
        {
            "data_rank": str(i),
            "mksc_shrn_iscd": f"00{i:04d}",
            "hts_kor_isnm": f"종목{i}",
            "stck_prpr": "1000",
            "prdy_ctrt": "1.5",
            "acml_vol": "100",
            "acml_tr_pbmn": "1000",
            "vol_inrt": "50",
            "vol_tnrt": "1.1",
        }
        for i in range(1, 11)
    ]
    client._session.responses.append(ok({"output": rows}))
    result = quotes.volume_rank(limit=3)
    assert len(result) == 3
    assert result[0]["ticker"] == "000001"
    params = client._session.calls[0]["params"]
    assert params["FID_COND_SCR_DIV_CODE"] == "20171"


def test_fluctuation_rank_direction(quotes, client):
    client._session.responses.append(ok({"output": []}))
    quotes.fluctuation_rank(rising=False)
    assert client._session.calls[0]["params"]["FID_RANK_SORT_CLS_CODE"] == "1"


def test_investor_trend_sorted_desc(quotes, client):
    client._session.responses.append(
        ok(
            {
                "output": [
                    {"stck_bsop_date": "20261207", "frgn_ntby_qty": "100"},
                    {"stck_bsop_date": "20261208", "frgn_ntby_qty": "-50"},
                ]
            }
        )
    )
    trend = quotes.investor_trend("005930")
    assert [r["date"] for r in trend["rows"]] == ["20261208", "20261207"]
    assert trend["rows"][0]["foreign_qty"] == -50


def test_investor_trend_change_pct_from_diff_and_sign(quotes, client):
    """투자자 API 는 등락률을 주지 않는다 — 종가와 전일 대비·부호로 계산 (예전엔 늘 0.0 이었다)."""
    client._session.responses.append(ok({"output": [
        {"stck_bsop_date": "20261216", "stck_clpr": "174800", "prdy_vrss": "3100", "prdy_vrss_sign": "2"},
        {"stck_bsop_date": "20261215", "stck_clpr": "171700", "prdy_vrss": "3800", "prdy_vrss_sign": "5"},
        {"stck_bsop_date": "20261212", "stck_clpr": "175500", "prdy_vrss": "0", "prdy_vrss_sign": "3"},
        {"stck_bsop_date": "20261211", "stck_clpr": "", "prdy_vrss": ""},
    ]}))
    rows = {r["date"]: r["change_pct"] for r in quotes.investor_trend("005930")["rows"]}
    assert rows == {"20261216": 1.81, "20261215": -2.17, "20261212": 0.0, "20261211": None}


# ── 계좌 ──


def test_balance_filters_zero_holdings(account, client):
    client._session.responses.append(
        ok(
            {
                "output1": [
                    {
                        "pdno": "005930",
                        "prdt_name": "삼성전자",
                        "hldg_qty": "10",
                        "ord_psbl_qty": "10",
                        "pchs_avg_pric": "70000.00",
                        "prpr": "71000",
                        "pchs_amt": "700000",
                        "evlu_amt": "710000",
                        "evlu_pfls_amt": "10000",
                        "evlu_pfls_rt": "1.43",
                    },
                    {"pdno": "000660", "hldg_qty": "0"},
                ],
                "output2": [
                    {
                        "dnca_tot_amt": "1000000",
                        "prvs_rcdl_excc_amt": "990000",
                        "tot_evlu_amt": "1710000",
                        "evlu_pfls_smtl_amt": "10000",
                        "asst_icdc_erng_rt": "0.58",
                    }
                ],
            }
        )
    )
    balance = account.balance()
    assert len(balance["holdings"]) == 1
    assert balance["holdings"][0]["qty"] == 10
    assert balance["cash"] == 1_000_000
    assert balance["orderable_cash"] == 990_000
    assert balance["today_pnl_pct"] == 0.58
    assert "1234" in balance["account"]


def test_buyable_mapping(account, client):
    client._session.responses.append(
        ok(
            {
                "output": {
                    "ord_psbl_cash": "990000",
                    "max_buy_amt": "980000",
                    "max_buy_qty": "14",
                    "psbl_qty_calc_unpr": "70000",
                }
            }
        )
    )
    buyable = account.buyable("005930", price=70_000)
    assert buyable["max_buy_qty"] == 14
    assert client._session.calls[0]["params"]["ORD_DVSN"] == "00"


def test_executions_mapping_and_side(account, client):
    client._session.responses.append(
        ok(
            {
                "output1": [
                    {
                        "ord_dt": "20261209",
                        "odno": "0000012345",
                        "ord_gno_brno": "91252",
                        "pdno": "005930",
                        "prdt_name": "삼성전자",
                        "sll_buy_dvsn_cd": "02",
                        "ord_qty": "10",
                        "tot_ccld_qty": "4",
                        "rmn_qty": "6",
                        "ord_unpr": "70000",
                        "avg_prvs": "70000",
                        "tot_ccld_amt": "280000",
                        "cncl_yn": "N",
                        "ord_tmd": "091500",
                    }
                ]
            }
        )
    )
    orders = account.executions()
    assert orders[0]["side"] == "BUY"
    assert orders[0]["remain_qty"] == 6
    assert orders[0]["branch_no"] == "91252"


def test_today_buy_amount_skips_cancelled(account, client):
    client._session.responses.append(
        ok(
            {
                "output1": [
                    {"odno": "1", "ord_qty": "10", "ord_unpr": "1000", "cncl_yn": "N"},
                    {"odno": "2", "ord_qty": "10", "ord_unpr": "1000", "cncl_yn": "Y"},
                ]
            }
        )
    )
    assert account.today_buy_amount() == 10_000
