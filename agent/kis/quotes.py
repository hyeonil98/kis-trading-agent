"""시세·순위 조회. KIS 의 대문자 FID 키를 사람이 읽을 이름으로 바꿔 돌려준다.

KIS 응답은 모든 값이 문자열이다. 여기서 숫자로 바꿔 두지 않으면 비교·계산하는
모든 호출자가 각자 캐스팅하게 되고, 한 곳만 빼먹어도 '2000' > '19000' 같은
문자열 비교 버그가 난다.
"""
from __future__ import annotations

from datetime import timedelta

from agent.kis.client import KISClient
from agent.timeutil import now_kst

# 조건 시장 분류 코드: J=KRX, NX=NXT, UN=통합
MARKET_KRX = "J"

#: iscd_stat_cls_code — 종목 상태. 모델이 꼭 봐야 하는 값들만 사람 말로 옮긴다.
ISSUE_STATUS = {
    "00": "",
    "51": "관리종목",
    "52": "투자의견",
    "53": "투자경고",
    "54": "투자주의",
    "55": "신용가능",
    "57": "증거금 100%",
    "58": "거래정지",
    "59": "단기과열",
}


def to_int(value, default: int = 0) -> int:
    """KIS 문자열 → int. 빈 값·공백·부호(+/-)·콤마를 모두 처리한다."""
    if value is None:
        return default
    text = str(value).strip().replace(",", "")
    if text in ("", "-", "+"):
        return default
    try:
        return int(float(text))
    except ValueError:
        return default


def to_float(value, default: float = 0.0) -> float:
    if value is None:
        return default
    text = str(value).strip().replace(",", "")
    if text in ("", "-", "+"):
        return default
    try:
        return float(text)
    except ValueError:
        return default


def _change_pct(row: dict) -> float | None:
    """종가와 전일 대비(prdy_vrss, 부호 prdy_vrss_sign 1·2 상승 3 보합 4·5 하락)로 등락률(%)."""
    if row.get("prdy_ctrt") not in (None, ""):
        return to_float(row.get("prdy_ctrt"))
    close, diff = to_int(row.get("stck_clpr")), abs(to_int(row.get("prdy_vrss")) or 0)
    sign = str(row.get("prdy_vrss_sign") or "")
    signed = -diff if sign in ("4", "5") else 0 if sign == "3" else diff
    prev = (close or 0) - signed
    return round(signed / prev * 100, 2) if close and prev > 0 else None


class QuoteAPI:
    """국내주식 시세. 전부 GET 이라 주문 게이트와 무관하다."""

    def __init__(self, client: KISClient):
        self.client = client

    @property
    def env_dv(self) -> str:
        return self.client.settings.env_dv

    # ── 현재가 ──

    def current_price(self, ticker: str, market: str = MARKET_KRX) -> dict:
        """주식현재가 시세 (FHKST01010100)."""
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/quotations/inquire-price",
            "FHKST01010100",
            {"FID_COND_MRKT_DIV_CODE": market, "FID_INPUT_ISCD": ticker},
            api="현재가",
        )
        out = data.get("output") or {}
        # 주의 — inquire-price 응답에는 **종목명이 없다** (hts_kor_isnm 는 순위 API 에만
        # 있다). 여기서 빈 문자열로 두고, 도구 계층이 DB 에서 이름을 채운다.
        status = str(out.get("iscd_stat_cls_code") or "").strip()
        return {
            "ticker": ticker,
            "name": out.get("hts_kor_isnm", ""),
            "price": to_int(out.get("stck_prpr")),
            "open": to_int(out.get("stck_oprc")),
            "high": to_int(out.get("stck_hgpr")),
            "low": to_int(out.get("stck_lwpr")),
            "prev_close": to_int(out.get("stck_sdpr")),
            "change": to_int(out.get("prdy_vrss")),
            "change_pct": to_float(out.get("prdy_ctrt")),
            "volume": to_int(out.get("acml_vol")),
            "value": to_int(out.get("acml_tr_pbmn")),
            "upper_limit": to_int(out.get("stck_mxpr")),
            "lower_limit": to_int(out.get("stck_llam")),
            "market_cap_bil": to_int(out.get("hts_avls")),
            "per": to_float(out.get("per")),
            "pbr": to_float(out.get("pbr")),
            "eps": to_float(out.get("eps")),
            "week52_high": to_int(out.get("w52_hgpr")),
            "week52_low": to_int(out.get("w52_lwpr")),
            "vol_turnover_pct": to_float(out.get("vol_tnrt")),
            "market_warn_code": out.get("mrkt_warn_cls_code", ""),
            "halt": out.get("temp_stop_yn", "N") == "Y",
            "sector": out.get("bstp_kor_isnm", ""),
            "market_name": out.get("rprs_mrkt_kor_name", ""),
            "issue_status": ISSUE_STATUS.get(status, status),
        }

    def asking_price(self, ticker: str, market: str = MARKET_KRX) -> dict:
        """호가 10단 + 예상체결 (FHKST01010200)."""
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn",
            "FHKST01010200",
            {"FID_COND_MRKT_DIV_CODE": market, "FID_INPUT_ISCD": ticker},
            api="호가",
        )
        book = data.get("output1") or {}
        extra = data.get("output2") or {}
        asks = [
            {"price": to_int(book.get(f"askp{i}")), "qty": to_int(book.get(f"askp_rsqn{i}"))}
            for i in range(1, 11)
        ]
        bids = [
            {"price": to_int(book.get(f"bidp{i}")), "qty": to_int(book.get(f"bidp_rsqn{i}"))}
            for i in range(1, 11)
        ]
        return {
            "ticker": ticker,
            "asks": [a for a in asks if a["price"]],
            "bids": [b for b in bids if b["price"]],
            "total_ask_qty": to_int(book.get("total_askp_rsqn")),
            "total_bid_qty": to_int(book.get("total_bidp_rsqn")),
            "expected_price": to_int(extra.get("antc_cnpr")),
            "expected_qty": to_int(extra.get("antc_cntg_vrss")),
        }

    # ── 차트 ──

    def daily_chart(
        self,
        ticker: str,
        *,
        start: str | None = None,
        end: str | None = None,
        period: str = "D",
        adjusted: bool = True,
        market: str = MARKET_KRX,
    ) -> dict:
        """국내주식 기간별시세 (FHKST03010100). period: D/W/M/Y.

        한 번에 최대 100건이 온다. 그보다 긴 구간은 finance_db 쪽을 쓰는 게 낫다.
        """
        if period not in ("D", "W", "M", "Y"):
            raise ValueError("period 는 D/W/M/Y 중 하나여야 한다")
        today = now_kst().strftime("%Y%m%d")
        # start 를 today 로 두면 한 건만 온다. 기본값은 KIS 한 번 호출 상한(100건)을
        # 채울 만한 구간으로 잡는다.
        default_start = (now_kst() - timedelta(days=200)).strftime("%Y%m%d")
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
            "FHKST03010100",
            {
                "FID_COND_MRKT_DIV_CODE": market,
                "FID_INPUT_ISCD": ticker,
                "FID_INPUT_DATE_1": start or default_start,
                "FID_INPUT_DATE_2": end or today,
                "FID_PERIOD_DIV_CODE": period,
                # 0=수정주가(액면분할 반영), 1=원주가. KIS 표기가 직관과 반대다.
                "FID_ORG_ADJ_PRC": "0" if adjusted else "1",
            },
            api="일봉",
        )
        head = data.get("output1") or {}
        candles = [
            {
                "date": row.get("stck_bsop_date", ""),
                "open": to_int(row.get("stck_oprc")),
                "high": to_int(row.get("stck_hgpr")),
                "low": to_int(row.get("stck_lwpr")),
                "close": to_int(row.get("stck_clpr")),
                "volume": to_int(row.get("acml_vol")),
                "value": to_int(row.get("acml_tr_pbmn")),
                "change_pct": to_float(row.get("prdy_ctrt")),
            }
            for row in (data.get("output2") or [])
            if row.get("stck_bsop_date")
        ]
        candles.sort(key=lambda c: c["date"])
        return {
            "ticker": ticker,
            "name": head.get("hts_kor_isnm", ""),
            "period": period,
            "candles": candles,
        }

    def minute_chart(
        self,
        ticker: str,
        *,
        hour: str | None = None,
        include_past: bool = True,
        market: str = MARKET_KRX,
    ) -> dict:
        """주식당일분봉 (FHKST03010200). hour=HHMMSS 기준 과거 30건."""
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice",
            "FHKST03010200",
            {
                "FID_COND_MRKT_DIV_CODE": market,
                "FID_INPUT_ISCD": ticker,
                "FID_INPUT_HOUR_1": hour or now_kst().strftime("%H%M%S"),
                "FID_PW_DATA_INCU_YN": "Y" if include_past else "N",
                "FID_ETC_CLS_CODE": "",
            },
            api="분봉",
        )
        candles = [
            {
                "date": row.get("stck_bsop_date", ""),
                "time": row.get("stck_cntg_hour", ""),
                "open": to_int(row.get("stck_oprc")),
                "high": to_int(row.get("stck_hgpr")),
                "low": to_int(row.get("stck_lwpr")),
                "close": to_int(row.get("stck_prpr")),
                "volume": to_int(row.get("cntg_vol")),
            }
            for row in (data.get("output2") or [])
            if row.get("stck_cntg_hour")
        ]
        candles.sort(key=lambda c: (c["date"], c["time"]))
        return {"ticker": ticker, "candles": candles}

    # ── 수급 ──

    def investor_trend(self, ticker: str, market: str = MARKET_KRX) -> dict:
        """주식현재가 투자자 (FHKST01010900) — 개인/외국인/기관 순매수."""
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/quotations/inquire-investor",
            "FHKST01010900",
            {"FID_COND_MRKT_DIV_CODE": market, "FID_INPUT_ISCD": ticker},
            api="투자자",
        )
        rows = [
            {
                "date": row.get("stck_bsop_date", ""),
                "close": to_int(row.get("stck_clpr")),
                # 이 API 는 등락률(prdy_ctrt)을 주지 않는다 — 전일 대비(+부호)로 계산
                "change_pct": _change_pct(row),
                "personal_qty": to_int(row.get("prsn_ntby_qty")),
                "foreign_qty": to_int(row.get("frgn_ntby_qty")),
                "institution_qty": to_int(row.get("orgn_ntby_qty")),
            }
            for row in (data.get("output") or [])
            if row.get("stck_bsop_date")
        ]
        rows.sort(key=lambda r: r["date"], reverse=True)
        return {"ticker": ticker, "rows": rows}

    # ── 순위 ──

    def volume_rank(
        self,
        *,
        market_code: str = "0000",
        min_price: int = 0,
        max_price: int = 0,
        min_volume: int = 0,
        sort: str = "0",
        limit: int = 20,
    ) -> list[dict]:
        """거래량순위 (FHPST01710000).

        market_code: 0000=전체, 0001=코스피, 1001=코스닥
        sort: 0=평균거래량, 1=거래증가율, 2=평균거래회전율, 3=거래금액, 4=평균거래금액회전율
        """
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/quotations/volume-rank",
            "FHPST01710000",
            {
                "FID_COND_MRKT_DIV_CODE": MARKET_KRX,
                "FID_COND_SCR_DIV_CODE": "20171",
                "FID_INPUT_ISCD": market_code,
                "FID_DIV_CLS_CODE": "0",
                "FID_BLNG_CLS_CODE": sort,
                "FID_TRGT_CLS_CODE": "111111111",
                "FID_TRGT_EXLS_CLS_CODE": "0000000000",
                "FID_INPUT_PRICE_1": str(min_price) if min_price else "",
                "FID_INPUT_PRICE_2": str(max_price) if max_price else "",
                "FID_VOL_CNT": str(min_volume) if min_volume else "",
                "FID_INPUT_DATE_1": "",
            },
            api="거래량순위",
        )
        rows = [
            {
                "rank": to_int(row.get("data_rank")),
                "ticker": row.get("mksc_shrn_iscd", ""),
                "name": row.get("hts_kor_isnm", ""),
                "price": to_int(row.get("stck_prpr")),
                "change_pct": to_float(row.get("prdy_ctrt")),
                "volume": to_int(row.get("acml_vol")),
                "value": to_int(row.get("acml_tr_pbmn")),
                "volume_increase_pct": to_float(row.get("vol_inrt")),
                "turnover_pct": to_float(row.get("vol_tnrt")),
            }
            for row in (data.get("output") or [])
            if row.get("mksc_shrn_iscd")
        ]
        return rows[:limit]

    def fluctuation_rank(
        self,
        *,
        market_code: str = "0000",
        rising: bool = True,
        min_price: int = 0,
        min_volume: int = 0,
        limit: int = 20,
    ) -> list[dict]:
        """국내주식 등락률 순위 (FHPST01700000)."""
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/ranking/fluctuation",
            "FHPST01700000",
            {
                "FID_COND_MRKT_DIV_CODE": MARKET_KRX,
                "FID_COND_SCR_DIV_CODE": "20170",
                "FID_INPUT_ISCD": market_code,
                # 0=상승률, 1=하락률
                "FID_RANK_SORT_CLS_CODE": "0" if rising else "1",
                "FID_INPUT_CNT_1": "0",
                "FID_PRC_CLS_CODE": "0",
                "FID_INPUT_PRICE_1": str(min_price) if min_price else "",
                "FID_INPUT_PRICE_2": "",
                "FID_VOL_CNT": str(min_volume) if min_volume else "",
                "FID_TRGT_CLS_CODE": "0",
                "FID_TRGT_EXLS_CLS_CODE": "0",
                "FID_DIV_CLS_CODE": "0",
                "FID_RSFL_RATE1": "",
                "FID_RSFL_RATE2": "",
            },
            api="등락률순위",
        )
        rows = [
            {
                "rank": to_int(row.get("data_rank")),
                "ticker": row.get("stck_shrn_iscd", ""),
                "name": row.get("hts_kor_isnm", ""),
                "price": to_int(row.get("stck_prpr")),
                "change_pct": to_float(row.get("prdy_ctrt")),
                "change": to_int(row.get("prdy_vrss")),
                "volume": to_int(row.get("acml_vol")),
            }
            for row in (data.get("output") or [])
            if row.get("stck_shrn_iscd")
        ]
        return rows[:limit]

    def volume_power_rank(
        self, *, market_code: str = "0000", min_volume: int = 0, limit: int = 20
    ) -> list[dict]:
        """국내주식 체결강도 상위 (FHPST01680000)."""
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/ranking/volume-power",
            "FHPST01680000",
            {
                "FID_TRGT_EXLS_CLS_CODE": "0",
                "FID_COND_MRKT_DIV_CODE": MARKET_KRX,
                "FID_COND_SCR_DIV_CODE": "20168",
                "FID_INPUT_ISCD": market_code,
                "FID_DIV_CLS_CODE": "0",
                "FID_INPUT_PRICE_1": "",
                "FID_INPUT_PRICE_2": "",
                "FID_VOL_CNT": str(min_volume) if min_volume else "",
                "FID_TRGT_CLS_CODE": "0",
            },
            api="체결강도순위",
        )
        rows = [
            {
                "rank": to_int(row.get("data_rank")),
                "ticker": row.get("mksc_shrn_iscd", ""),
                "name": row.get("hts_kor_isnm", ""),
                "price": to_int(row.get("stck_prpr")),
                "change_pct": to_float(row.get("prdy_ctrt")),
                "volume": to_int(row.get("acml_vol")),
                "power": to_float(row.get("tday_rltv")),
            }
            for row in (data.get("output") or [])
            if row.get("mksc_shrn_iscd")
        ]
        return rows[:limit]

    # ── 종목조건검색 (HTS [0110] 에 "서버 저장"한 조건식) ──

    def condition_list(self, user_id: str) -> dict:
        """저장된 조건식 목록 (HHKST03900300). 실전 전용.

        저장된 조건식이 없으면 KIS 는 오류 코드(rt_cd=1)와 함께 빈 목록을 돌려준다 — 예외가 아니라
        빈 목록 + 안내 문구로 돌려준다 (화면이 "HTS 에서 저장하라" 고 안내할 수 있게).
        """
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/quotations/psearch-title",
            "HHKST03900300",
            {"user_id": user_id},
            api="조건검색 목록",
            raise_on_error=False,
        )
        rows = data.get("output2") or data.get("output") or []
        items = [
            {
                "seq": str(row.get("seq", "")).strip(),
                "group": str(row.get("grp_nm", "")).strip(),
                "name": str(row.get("condition_nm", "")).strip(),
            }
            for row in rows
            if str(row.get("seq", "")).strip() != ""
        ]
        message = "" if items else str(data.get("msg1", "")).strip()
        return {"items": items, "message": message, "code": str(data.get("msg_cd", ""))}

    def condition_result(self, user_id: str, seq: str) -> dict:
        """조건식 하나의 현재 결과 (HHKST03900400). 최대 100종목 — KIS 쪽 한도다."""
        data, _ = self.client.get(
            "/uapi/domestic-stock/v1/quotations/psearch-result",
            "HHKST03900400",
            {"user_id": user_id, "seq": str(seq)},
            api="조건검색 결과",
            raise_on_error=False,
        )
        rows = data.get("output2") or data.get("output") or []
        results = []
        for row in rows:
            code = str(row.get("code", "")).strip()
            if not code:
                continue
            results.append(
                {
                    "ticker": code,
                    "name": str(row.get("name", "")).strip(),
                    "close": to_int(row.get("price")),
                    "change": to_int(row.get("daebi")),
                    "change_pct": to_float(row.get("chgrate")),
                    "volume": to_int(row.get("acml_vol")),
                    "high52": to_int(row.get("high52")),
                    "low52": to_int(row.get("low52")),
                }
            )
        ok = str(data.get("rt_cd", "")) == "0"
        return {
            "results": results,
            "message": "" if ok or results else str(data.get("msg1", "")).strip(),
            "code": str(data.get("msg_cd", "")),
        }
