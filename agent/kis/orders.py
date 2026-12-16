"""주문 — 이 파일만 돈을 움직인다. 3단 관문을 통과해야 전송된다.

  1) ALLOW_ORDERS=false  → OrderBlockedError. 전송은 물론 시도조차 하지 않는다.
  2) RiskEngine 거부      → RiskRejectedError. 한도는 코드가 지킨다.
  3) DRY_RUN=true        → 요청을 그대로 기록만 하고 status=DRY_RUN 으로 돌려준다.

모든 주문 시도(차단·거부·모의·실주문)는 저널에 남는다. 남지 않은 주문은 없다.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from agent.config import redact
from agent.core.risk import MARKET_ORDER_TYPES, AccountSnapshot, RiskEngine
from agent.errors import KISHttpError, OrderBlockedError
from agent.kis.client import KISClient
from agent.timeutil import now_kst

logger = logging.getLogger("agent.kis.orders")

ORDER_CASH_PATH = "/uapi/domestic-stock/v1/trading/order-cash"
ORDER_REVISE_PATH = "/uapi/domestic-stock/v1/trading/order-rvsecncl"

#: ORD_DVSN (주문구분)
ORDER_TYPES = {
    "00": "지정가",
    "01": "시장가",
    "03": "최유리지정가",
    "04": "최우선지정가",
    "05": "장전 시간외",
    "06": "장후 시간외",
    "07": "시간외 단일가",
    "11": "IOC지정가",
    "12": "FOK지정가",
    "13": "IOC시장가",
    "14": "FOK시장가",
}

# 실전 TR: 매수 TTTC0012U / 매도 TTTC0011U (모의는 V 로 시작, 클라이언트가 변환한다)
TR_BUY = "TTTC0012U"
TR_SELL = "TTTC0011U"
TR_REVISE = "TTTC0013U"


@dataclass
class OrderRequest:
    """주문 1건. `reason` 은 필수다 — 근거 없는 주문은 추적도 복기도 못 한다."""

    side: str
    ticker: str
    qty: int
    price: int = 0
    order_type: str = "00"
    reason: str = ""
    reference_price: int = 0  # 시장가 주문의 한도 검사용 참고가
    created_at: datetime = field(default_factory=now_kst)

    def __post_init__(self) -> None:
        self.side = self.side.upper()
        self.ticker = self.ticker.strip()
        if self.order_type not in ORDER_TYPES:
            raise ValueError(
                f"알 수 없는 주문구분 {self.order_type!r} (가능: {', '.join(sorted(ORDER_TYPES))})"
            )

    @property
    def is_market(self) -> bool:
        return self.order_type in MARKET_ORDER_TYPES

    @property
    def risk_price(self) -> int:
        """한도 검사에 쓸 가격. 시장가면 참고가를 쓴다."""
        return self.reference_price if self.is_market else self.price

    def summary(self) -> str:
        label = ORDER_TYPES[self.order_type]
        price = "시장가" if self.is_market else f"{self.price:,}원"
        return f"{self.side} {self.ticker} {self.qty:,}주 @ {price} ({label})"


class OrderAPI:
    def __init__(
        self,
        client: KISClient,
        risk: RiskEngine,
        *,
        journal=None,
    ):
        self.client = client
        self.risk = risk
        self.journal = journal

    @property
    def settings(self):
        return self.client.settings

    def _record(self, event: str, payload: dict) -> None:
        if self.journal is not None:
            self.journal.write(event, payload)

    def _own_order(self, order_no: str) -> bool:
        """오늘 이 에이전트(어느 실행이든)가 전송한 주문인가 — 저널 기준."""
        if self.journal is None:
            return False
        want = str(order_no).lstrip("0")
        rows = self.journal.read_day() + self.journal.entries
        for row in rows:
            if row.get("event") == "order_submitted":
                number = row.get("order_no")
            elif row.get("event") == "order_revised":
                number = row.get("new_order_no")
            else:
                continue
            if want and str(number or "").lstrip("0") == want:
                return True
        return False

    # ── 신규 주문 ──

    def place(self, request: OrderRequest, snapshot: AccountSnapshot | None) -> dict:
        """현금 매수/매도 (TTTC0012U / TTTC0011U)."""
        base = {
            "side": request.side,
            "ticker": request.ticker,
            "qty": request.qty,
            "price": request.price,
            "order_type": request.order_type,
            "order_type_label": ORDER_TYPES[request.order_type],
            "reason": request.reason,
            "env": self.settings.kis_env,
        }

        if not request.reason.strip():
            self._record("order_rejected", {**base, "rule": "reason", "detail": "근거 누락"})
            raise ValueError("주문 근거(reason)가 비어 있다 — 근거 없는 주문은 받지 않는다")

        if not self.settings.allow_orders:
            self._record("order_blocked", base)
            raise OrderBlockedError(
                "주문 권한이 꺼져 있다 (ALLOW_ORDERS=false). "
                f"요청 내용만 기록했다: {request.summary()}"
            )

        decision = self.risk.check(
            side=request.side,
            ticker=request.ticker,
            qty=request.qty,
            price=request.risk_price,
            order_type=request.order_type,
            snapshot=snapshot,
            now=request.created_at,
        )
        if not decision.approved:
            self._record("order_rejected", {**base, "rule": decision.rule, "detail": decision.detail})
            decision.raise_if_rejected()
        for warning in decision.warnings:
            logger.warning("[리스크 경고] %s — %s", request.summary(), warning)

        body = {
            "CANO": self.client.cano,
            "ACNT_PRDT_CD": self.client.acnt_prdt_cd,
            "PDNO": request.ticker,
            "ORD_DVSN": request.order_type,
            "ORD_QTY": str(request.qty),
            "ORD_UNPR": "0" if request.is_market else str(request.price),
            "EXCG_ID_DVSN_CD": "KRX",
        }
        if request.side == "SELL":
            body["SLL_TYPE"] = "01"  # 01=일반매도

        if self.settings.dry_run:
            logger.warning("[DRY-RUN] %s — 전송하지 않음", request.summary())
            result = {
                "status": "DRY_RUN",
                "order_no": "",
                "message": "DRY_RUN=true 이므로 전송하지 않았다",
                "warnings": decision.warnings,
                "request": redact(body),
                **base,
            }
            self._record("order_dry_run", result)
            return result

        tr_id = TR_BUY if request.side == "BUY" else TR_SELL
        try:
            data, _ = self.client.post(ORDER_CASH_PATH, tr_id, body, api=f"주문{request.side}")
        except KISHttpError as exc:
            # 타임아웃·5xx 는 KIS 가 이미 접수했을 수 있다. 재전송하면 이중 주문이 된다.
            self._record("order_unknown", {**base, "error": str(exc)})
            raise KISHttpError(
                f"주문 전송 결과를 알 수 없다 ({exc}). 이미 접수됐을 수 있으니 다시 내기 전에 "
                "get_orders 로 오늘 주문을 확인할 것"
            ) from exc
        out = data.get("output") or {}
        result = {
            "status": "SUBMITTED",
            "order_no": out.get("ODNO", ""),
            "branch_no": out.get("KRX_FWDG_ORD_ORGNO", ""),
            "order_time": out.get("ORD_TMD", ""),
            "message": str(data.get("msg1", "")).strip(),
            "warnings": decision.warnings,
            **base,
        }
        logger.info("주문 전송 완료 %s ODNO=%s", request.summary(), result["order_no"])
        self._record("order_submitted", result)
        return result

    # ── 정정·취소 ──

    def cancel(
        self,
        *,
        order_no: str,
        branch_no: str,
        qty: int = 0,
        all_remaining: bool = True,
        order_type: str = "00",
        reason: str = "",
    ) -> dict:
        """주문 취소 (TTTC0013U, RVSE_CNCL_DVSN_CD=02)."""
        return self._revise_cancel(
            kind="02",
            order_no=order_no,
            branch_no=branch_no,
            qty=qty,
            price=0,
            all_remaining=all_remaining,
            order_type=order_type,
            reason=reason,
        )

    def revise(
        self,
        *,
        order_no: str,
        branch_no: str,
        qty: int,
        price: int,
        order_type: str = "00",
        reason: str = "",
    ) -> dict:
        """주문 정정 (TTTC0013U, RVSE_CNCL_DVSN_CD=01)."""
        return self._revise_cancel(
            kind="01",
            order_no=order_no,
            branch_no=branch_no,
            qty=qty,
            price=price,
            all_remaining=False,
            order_type=order_type,
            reason=reason,
        )

    def _revise_cancel(
        self,
        *,
        kind: str,
        order_no: str,
        branch_no: str,
        qty: int,
        price: int,
        all_remaining: bool,
        order_type: str,
        reason: str,
    ) -> dict:
        action = "취소" if kind == "02" else "정정"
        base = {
            "action": action,
            "order_no": order_no,
            "branch_no": branch_no,
            "qty": qty,
            "price": price,
            "reason": reason,
            "env": self.settings.kis_env,
        }
        if not order_no:
            raise ValueError("원주문번호(order_no)가 비어 있다")
        if not branch_no:
            raise ValueError(
                "주문조직번호(branch_no)가 비어 있다 — 주문체결조회의 branch_no 를 넘길 것"
            )
        if kind == "01" and (qty <= 0 or price <= 0):
            raise ValueError("정정 주문은 수량과 가격이 모두 0보다 커야 한다")

        if not self.settings.allow_orders:
            self._record("order_blocked", base)
            raise OrderBlockedError(f"주문 권한이 꺼져 있다 (ALLOW_ORDERS=false) — {action} 요청 기록만 남겼다")

        body = {
            "CANO": self.client.cano,
            "ACNT_PRDT_CD": self.client.acnt_prdt_cd,
            "KRX_FWDG_ORD_ORGNO": branch_no,
            "ORGN_ODNO": order_no,
            "ORD_DVSN": order_type,
            "RVSE_CNCL_DVSN_CD": kind,
            "ORD_QTY": str(qty if qty > 0 else 0),
            "ORD_UNPR": str(price),
            "QTY_ALL_ORD_YN": "Y" if all_remaining else "N",
            "EXCG_ID_DVSN_CD": "KRX",
        }

        if self.settings.dry_run:
            logger.warning("[DRY-RUN] %s 주문 %s — 전송하지 않음", action, order_no)
            result = {
                "status": "DRY_RUN",
                "message": "DRY_RUN=true 이므로 전송하지 않았다",
                "request": redact(body),
                **base,
            }
            self._record("order_dry_run", result)
            return result

        if not self._own_order(order_no):
            detail = "이 에이전트가 오늘 낸 주문만 정정·취소할 수 있다 (같은 계좌의 다른 프로그램·수동 주문 보호)"
            self._record("order_rejected", {**base, "rule": "not_own_order", "detail": detail})
            raise OrderBlockedError(f"{detail} — 원주문번호 {order_no}")

        data, _ = self.client.post(ORDER_REVISE_PATH, TR_REVISE, body, api=f"주문{action}")
        out = data.get("output") or {}
        result = {
            "status": "SUBMITTED",
            "new_order_no": out.get("ODNO", ""),
            "message": str(data.get("msg1", "")).strip(),
            **base,
        }
        logger.info("%s 전송 완료 원주문=%s", action, order_no)
        self._record("order_revised" if kind == "01" else "order_cancelled", result)
        return result
