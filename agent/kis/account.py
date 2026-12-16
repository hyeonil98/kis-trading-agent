"""계좌 조회 — 잔고, 매수가능금액, 주문·체결 내역. 전부 GET(읽기 전용)."""
from __future__ import annotations

from datetime import timedelta

from agent.kis.client import KISClient
from agent.kis.quotes import to_float, to_int
from agent.timeutil import now_kst

BALANCE_PATH = "/uapi/domestic-stock/v1/trading/inquire-balance"
PSBL_ORDER_PATH = "/uapi/domestic-stock/v1/trading/inquire-psbl-order"
DAILY_CCLD_PATH = "/uapi/domestic-stock/v1/trading/inquire-daily-ccld"


class AccountAPI:
    def __init__(self, client: KISClient):
        self.client = client

    @property
    def _account_params(self) -> dict:
        return {"CANO": self.client.cano, "ACNT_PRDT_CD": self.client.acnt_prdt_cd}

    # ── 잔고 ──

    def balance(self, *, include_prev_trade: bool = True) -> dict:
        """주식잔고조회 (TTTC8434R).

        output1 = 종목별 보유, output2 = 계좌 요약. 연속조회로 전 종목을 모은다.
        """
        params = {
            **self._account_params,
            "AFHR_FLPR_YN": "N",
            "OFL_YN": "",
            "INQR_DVSN": "02",  # 02=종목별
            "UNPR_DVSN": "01",
            "FUND_STTL_ICLD_YN": "N",
            "FNCG_AMT_AUTO_RDPT_YN": "N",
            "PRCS_DVSN": "00" if include_prev_trade else "01",
            "CTX_AREA_FK100": "",
            "CTX_AREA_NK100": "",
        }
        # 요약(output2)은 첫 페이지 값을 쓴다. 연속 페이지의 output2 는 비어 있을 수 있다.
        page, next_cont = self.client.get(BALANCE_PATH, "TTTC8434R", params, api="잔고")
        holdings_raw = list(page.get("output1") or [])
        summary_rows = page.get("output2") or []

        # 연속조회는 응답 헤더 tr_cont 가 F/M 일 때만 돈다. ctx 키가 남아 있다는
        # 이유로 한 번 더 부르면 같은 페이지를 받아 보유 종목이 중복된다.
        page_params = dict(params)
        for _ in range(4):
            if next_cont not in ("F", "M"):
                break
            ctx_nk = (page.get("ctx_area_nk100") or "").strip()
            if not ctx_nk:
                break
            page_params["CTX_AREA_FK100"] = (page.get("ctx_area_fk100") or "").strip()
            page_params["CTX_AREA_NK100"] = ctx_nk
            page, next_cont = self.client.get(
                BALANCE_PATH, "TTTC8434R", page_params, api="잔고", tr_cont="N"
            )
            holdings_raw.extend(page.get("output1") or [])

        holdings = [
            {
                "ticker": row.get("pdno", ""),
                "name": row.get("prdt_name", ""),
                "qty": to_int(row.get("hldg_qty")),
                "orderable_qty": to_int(row.get("ord_psbl_qty")),
                "avg_price": to_float(row.get("pchs_avg_pric")),
                "current_price": to_int(row.get("prpr")),
                "buy_amount": to_int(row.get("pchs_amt")),
                "eval_amount": to_int(row.get("evlu_amt")),
                "pnl": to_int(row.get("evlu_pfls_amt")),
                "pnl_pct": to_float(row.get("evlu_pfls_rt")),
                "change_pct": to_float(row.get("fltt_rt")),
            }
            for row in holdings_raw
            if to_int(row.get("hldg_qty")) > 0
        ]

        summary = summary_rows[0] if isinstance(summary_rows, list) and summary_rows else {}
        return {
            "account": self.client.settings.masked_account,
            "holdings": holdings,
            "cash": to_int(summary.get("dnca_tot_amt")),
            "orderable_cash": to_int(summary.get("prvs_rcdl_excc_amt")),
            "total_buy_amount": to_int(summary.get("pchs_amt_smtl_amt")),
            "total_eval_amount": to_int(summary.get("evlu_amt_smtl_amt")),
            "total_pnl": to_int(summary.get("evlu_pfls_smtl_amt")),
            "total_assets": to_int(summary.get("tot_evlu_amt")),
            "net_assets": to_int(summary.get("nass_amt")),
            "today_pnl": to_int(summary.get("asst_icdc_amt")),
            "today_pnl_pct": to_float(summary.get("asst_icdc_erng_rt")),
        }

    # ── 매수가능 ──

    def buyable(self, ticker: str, price: int = 0, order_type: str = "00") -> dict:
        """매수가능조회 (TTTC8908R). price=0 + order_type='01' 이면 시장가 기준."""
        data, _ = self.client.get(
            PSBL_ORDER_PATH,
            "TTTC8908R",
            {
                **self._account_params,
                "PDNO": ticker,
                "ORD_UNPR": str(price),
                "ORD_DVSN": order_type,
                "CMA_EVLU_AMT_ICLD_YN": "N",
                "OVRS_ICLD_YN": "N",
            },
            api="매수가능",
        )
        out = data.get("output") or {}
        return {
            "ticker": ticker,
            "orderable_cash": to_int(out.get("ord_psbl_cash")),
            "max_buy_amount": to_int(out.get("max_buy_amt")),
            "max_buy_qty": to_int(out.get("max_buy_qty")),
            "unit_price": to_int(out.get("psbl_qty_calc_unpr")),
        }

    # ── 주문·체결 ──

    def executions(
        self,
        *,
        start: str | None = None,
        end: str | None = None,
        ticker: str = "",
        side: str = "00",
        filled: str = "00",
        max_pages: int = 3,
    ) -> list[dict]:
        """주식일별주문체결조회 (3개월 이내: TTTC0081R).

        side: 00=전체 01=매도 02=매수 / filled: 00=전체 01=체결 02=미체결
        """
        today = now_kst().strftime("%Y%m%d")
        rows = self.client.paged_get(
            DAILY_CCLD_PATH,
            "TTTC0081R",
            {
                **self._account_params,
                "INQR_STRT_DT": start or today,
                "INQR_END_DT": end or today,
                "SLL_BUY_DVSN_CD": side,
                "INQR_DVSN": "00",
                "PDNO": ticker,
                "CCLD_DVSN": filled,
                "ORD_GNO_BRNO": "",
                "ODNO": "",
                "INQR_DVSN_3": "00",
                "INQR_DVSN_1": "",
                "EXCG_ID_DVSN_CD": "KRX",
                "CTX_AREA_FK100": "",
                "CTX_AREA_NK100": "",
            },
            api="주문체결",
            output_key="output1",
            max_pages=max_pages,
        )
        return [
            {
                "date": row.get("ord_dt", ""),
                "order_no": row.get("odno", ""),
                "orig_order_no": row.get("orgn_odno", ""),
                "branch_no": row.get("ord_gno_brno", ""),
                "ticker": row.get("pdno", ""),
                "name": row.get("prdt_name", ""),
                "side": "BUY" if row.get("sll_buy_dvsn_cd") == "02" else "SELL",
                "side_label": row.get("sll_buy_dvsn_cd_name", ""),
                "order_qty": to_int(row.get("ord_qty")),
                "filled_qty": to_int(row.get("tot_ccld_qty")),
                "remain_qty": to_int(row.get("rmn_qty")),
                "order_price": to_int(row.get("ord_unpr")),
                "avg_fill_price": to_float(row.get("avg_prvs")),
                "filled_amount": to_int(row.get("tot_ccld_amt")),
                "order_type": row.get("ord_dvsn_name", ""),
                "cancelled": row.get("cncl_yn", "") == "Y",
                "time": row.get("ord_tmd", ""),
            }
            for row in rows
            if row.get("odno")
        ]

    def open_orders(self) -> list[dict]:
        """당일 미체결 주문."""
        return [o for o in self.executions(filled="02") if o["remain_qty"] > 0]

    def today_buy_amount(self) -> int:
        """당일 누적 **매수** 주문금액(원). 일일 한도 검사의 입력값이다.

        매도를 더하지 않는 이유: 일일 한도는 신규 노출을 제한하는 장치다. 매도를
        합산하면 오전에 팔았다는 이유로 오후 매수가 막히고, 반대로 매수를 많이 한 날
        손절 매도가 막힌다 (매도는 애초에 이 한도의 대상이 아니다).
        """
        total = 0
        for order in self.executions(side="02"):  # 02 = 매수
            if order["cancelled"]:
                continue
            price = order["order_price"] or int(order["avg_fill_price"] or 0)
            total += price * order["order_qty"]
        return total

    def recent_executions(self, days: int = 7) -> list[dict]:
        start = (now_kst() - timedelta(days=days)).strftime("%Y%m%d")
        return self.executions(start=start, filled="01")
