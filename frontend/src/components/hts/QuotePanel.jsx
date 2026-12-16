import { num } from "../../lib/format.js";
import { compactNum } from "../../charts/hts.js";
import { Pct } from "../Num.jsx";

const sign = v => (v > 0 ? "up" : v < 0 ? "down" : "");

/** 현재가 — 큰 숫자 + 당일 시고저·52주·밸류에이션 */
export function QuoteCard({ quote, error, stamp }) {
  return (
    <section className="card">
      <h2>현재가 <span className="meta">{stamp}</span></h2>
      <div className="cbody">
        {!quote ? <span className="faint">{error || "불러오는 중…"}</span> : (
          <>
            <div className={"qprice " + sign(quote.change)}>
              <span className="qv">{num(quote.price)}</span>
              <span className="qc">
                {quote.change > 0 ? "▲" : quote.change < 0 ? "▼" : ""}{num(Math.abs(quote.change))}
                {" "}<Pct value={quote.change_pct} />
              </span>
            </div>
            {quote.halt && <span className="chip bad">거래정지</span>}
            {quote.issue_status && quote.issue_status !== "정상" && <span className="chip warn">{quote.issue_status}</span>}
            <table className="kv"><tbody>
              <tr><th>시가 / 전일</th><td>{num(quote.open)} / {num(quote.prev_close)}</td></tr>
              <tr><th>고가</th><td className="up">{num(quote.high)}</td></tr>
              <tr><th>저가</th><td className="down">{num(quote.low)}</td></tr>
              <tr><th>거래량</th><td>{num(quote.volume)}</td></tr>
              <tr><th>거래대금</th><td>{compactNum(quote.value)}원</td></tr>
              <tr><th>상한 / 하한</th><td>{num(quote.upper_limit)} / {num(quote.lower_limit)}</td></tr>
              <tr><th>52주 최고</th><td>{num(quote.week52_high)}</td></tr>
              <tr><th>52주 최저</th><td>{num(quote.week52_low)}</td></tr>
              <tr><th>PER / PBR</th><td>{quote.per || "—"} / {quote.pbr || "—"}</td></tr>
              <tr><th>시가총액</th><td>{quote.market_cap_bil ? `${num(quote.market_cap_bil)}억` : "—"}</td></tr>
            </tbody></table>
          </>
        )}
      </div>
    </section>
  );
}

/** 호가 10단. 매도는 위(높은 가격부터), 매수는 아래. 잔량 막대는 최대 잔량 대비 */
export function OrderbookCard({ book, error, prevClose }) {
  const asks = book ? [...book.asks].reverse() : [];
  const bids = book ? book.bids : [];
  const maxQty = Math.max(1, ...asks.map(a => a.qty), ...bids.map(b => b.qty));
  const rate = p => (prevClose ? ((p / prevClose - 1) * 100) : null);
  const row = (side, lv) => (
    <tr key={side + lv.price} className={side}>
      <td className="bq">{side === "ask" && <><span className="bar" style={{ width: `${(lv.qty / maxQty) * 100}%` }} /><span className="n">{num(lv.qty)}</span></>}</td>
      <td className={"bp " + sign(rate(lv.price))}>{num(lv.price)}<span className="br">{rate(lv.price) == null ? "" : (rate(lv.price) > 0 ? "+" : "") + rate(lv.price).toFixed(2) + "%"}</span></td>
      <td className="bq">{side === "bid" && <><span className="bar" style={{ width: `${(lv.qty / maxQty) * 100}%` }} /><span className="n">{num(lv.qty)}</span></>}</td>
    </tr>
  );
  return (
    <section className="card">
      <h2>호가 <span className="meta">10단</span></h2>
      <div className="cbody">
        {!book ? <span className="faint">{error || "불러오는 중…"}</span> : (
          <table className="book">
            <thead><tr><th>매도잔량</th><th>호가</th><th>매수잔량</th></tr></thead>
            <tbody>
              {asks.map(a => row("ask", a))}
              {bids.map(b => row("bid", b))}
            </tbody>
            <tfoot><tr>
              <td className="n">{num(book.total_ask_qty)}</td>
              <td className="tc">{book.expected_price ? `예상 ${num(book.expected_price)}` : "총잔량"}</td>
              <td className="n">{num(book.total_bid_qty)}</td>
            </tr></tfoot>
          </table>
        )}
      </div>
    </section>
  );
}

/** 투자자별 순매수 (최근 5일) */
export function InvestorCard({ investor, error }) {
  const rows = investor?.rows?.slice(0, 5) || [];
  const cell = v => <td className={"n " + sign(v)}>{v > 0 ? "+" : ""}{compactNum(v)}</td>;
  return (
    <section className="card">
      <h2>투자자 순매수 <span className="meta">주</span></h2>
      <div className="cbody">
        {!investor ? <span className="faint">{error || "불러오는 중…"}</span> : !rows.length ? <span className="faint">자료 없음</span> : (
          <table className="hold">
            <thead><tr><th>일자</th><th className="n">외국인</th><th className="n">기관</th><th className="n">개인</th></tr></thead>
            <tbody>
              {rows.map(r => (
                <tr key={r.date}>
                  <td>{r.date.slice(4, 6)}/{r.date.slice(6, 8)}</td>
                  {cell(r.foreign_qty)}{cell(r.institution_qty)}{cell(r.personal_qty)}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
