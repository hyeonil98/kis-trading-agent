/* 주문 권한 3단계.
   디자인 프로토타입은 칩을 눌러 상태를 바꿨지만 여기서는 **읽기 전용**이다.
   권한은 .env(ALLOW_ORDERS/DRY_RUN)와 서버의 --allow-orders 로만 바뀐다 —
   브라우저에서 켤 수 있으면 그게 안전장치가 아니다. */
export const ORDER_STATES = {
  blocked: {
    cls: "order-chip blocked", label: "주문 차단", tone: "info", sym: "·",
    text: "주문 API 가 호출되지 않는다. 모든 주문 요청은 거부된다.",
  },
  dry: {
    cls: "order-chip dry", label: "DRY-RUN", tone: "warn", sym: "~",
    strong: "검증 모드다.", text: " 리스크 한도는 실제로 검사하지만 주문은 전송되지 않는다.",
  },
  live: {
    cls: "order-chip live", label: "실주문 가능", tone: "danger", sym: "!",
    strong: "실주문이 켜져 있다.", text: " 리스크 한도를 통과한 주문이 실제 계좌로 전송된다.",
  },
};

/* 표시 상태는 **.env 기준**이다. 웹 서버가 --allow-orders 없이 떠서 이 화면에서는
   주문이 거부된다 해도 "DRY-RUN" 으로 낮춰 보이면 안 된다 — .env 가 실주문이면
   같은 계좌를 CLI 로 열었을 때 실제로 돈이 나간다. 화면이 .env 보다 차분해 보이는
   쪽으로 틀리면 그게 사고의 출발점이다. 웹 계층의 거부는 배너 우측에 따로 적는다. */
export function orderState(s) {
  if (!s.orders_enabled) return "blocked";
  if (s.dry_run) return "dry";
  return "live";
}

export function orderAside(s) {
  if (s.orders_live && !s.web?.order_tools_allowed) return "서버가 --allow-orders 없이 떠서 웹에서는 거부된다";
  return ".env 설정";
}
