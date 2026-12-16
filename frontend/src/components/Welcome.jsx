import { ORDER_STATES, orderState } from "../lib/orderState.js";

/* 의도별 시작점. 카드를 누르면 질문이 입력창에 들어간다 (바로 보내지 않는다). */
export const STARTERS = [
  { key: "종목", title: "종목 하나 깊게 보기", q: "삼성전자 지금 들어갈 만한가? 일봉 흐름과 RSI·수급까지 봐줘" },
  { key: "검색", title: "조건으로 종목 찾기", q: "코스피에서 RSI 40 이하 + 거래량 평균 3배 종목 5개 찾아줘" },
  { key: "계좌", title: "내 계좌 점검", q: "내 잔고와 당일 손익 정리하고, 비중이 큰 종목 위험도 알려줘" },
  { key: "시장", title: "오늘 시장 훑기", q: "오늘 거래량 상위 10종목 중 눌림목 후보 골라줘" },
];

export default function Welcome({ status, onPick }) {
  const st = status ? ORDER_STATES[orderState(status)] : null;
  return (
    <section className="welcome" aria-label="시작하기">
      <div className="wh">
        <h1 className="wt">무엇을 확인할까요?</h1>
        <p className="wd">
          에이전트가 실시간 시세(KIS)와 적재된 과거 데이터(finance_db)를 도구로 조회해 답합니다.
          도구 호출은 시작하는 즉시 보이고, 조회한 시세·지표·수급은 답변 아래에 차트로 붙습니다.
        </p>
        {status && (
          <div className="wstat">
            <span className={"chip" + (status.market_open ? " ok" : "")}>{status.market_open ? "장중" : (status.trading_day ? "장 마감" : "휴장일")}</span>
            <span className={"chip" + (status.db_available ? " ok" : " warn")}>{status.db_available ? "과거 데이터 사용 가능" : "과거 데이터 없음 — 실시간 도구만"}</span>
            <span className={"chip" + (st.tone === "danger" ? " bad" : st.tone === "warn" ? " warn" : "")}>{st.label}</span>
            <span className="chip">{status.llm.provider} · {status.llm.model}</span>
          </div>
        )}
      </div>
      <div className="starters">
        {STARTERS.map(s => (
          <button key={s.key} className="starter" onClick={() => onPick(s.q)}>
            <span className="sk">{s.key}</span>
            <span className="st">{s.title}</span>
            <span className="sq">{s.q}</span>
          </button>
        ))}
      </div>
    </section>
  );
}
