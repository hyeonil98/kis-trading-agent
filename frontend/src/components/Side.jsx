import { useState } from "react";
import { num, won } from "../lib/format.js";
import { Pct, WonSigned } from "./Num.jsx";

export function BalanceCard({ balance, stamp, onRefresh }) {
  let body;
  if (!balance) body = <span className="faint">불러오는 중…</span>;
  else if (balance.error) body = <span className="faint">{balance.error}</span>;
  else {
    const b = balance;
    body = (
      <>
        {/* 총자산은 숫자 하나로 크게 — 나머지는 그 아래 작은 줄 */}
        <div className="hero">
          <span className="hl">총평가금액</span>
          <span className="hv">{won(b.total_assets)}</span>
          <span className="hs">
            <span>평가손익 <WonSigned value={b.total_pnl} /></span>
            <span>오늘 <Pct value={b.today_pnl_pct} /></span>
          </span>
        </div>
        <table className="kv"><tbody>
          <tr><th>주문가능현금</th><td>{won(b.orderable_cash)}</td></tr>
        </tbody></table>
        {b.holdings?.length ? (
          <table className="hold">
            <thead><tr>
              <th>보유종목</th><th className="n">수량</th><th className="n">평가금액</th><th className="n">손익률</th>
            </tr></thead>
            <tbody>
              {b.holdings.map(h => (
                <tr key={h.ticker}>
                  <td><span className="sn" title={h.name || h.ticker}>{h.name || h.ticker}</span><span className="sc">{h.ticker}</span></td>
                  <td className="n">{num(h.qty)}</td>
                  <td className="n">{num(h.eval_amount)}</td>
                  <td className="n"><Pct value={h.pnl_pct} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="hold-empty">보유 종목이 없다.</p>
        )}
      </>
    );
  }
  return (
    <section className="card">
      <h2>계좌 <span className="meta">{stamp}</span><span className="spacer" />
        <button className="icon" title="새로고침" onClick={onRefresh}>↻</button></h2>
      <div className="cbody">{body}</div>
    </section>
  );
}

/* 한도 값: 불리언은 예/아니오로 (false/true 를 그대로 보이지 않는다), 목록은 쉼표로 */
function LimitValue({ value }) {
  if (value === true) return <span className="yes">예</span>;
  if (value === false) return <span className="no">아니오</span>;
  if (Array.isArray(value)) return value.length ? value.join(", ") : <span className="no">제한 없음</span>;
  return String(value);
}

export function LimitsCard({ status }) {
  return (
    <section className="card">
      <h2>리스크 한도 <span className="meta">.env</span></h2>
      <div className="cbody">
        {status ? (
          <table className="kv"><tbody>
            {Object.entries(status.limits || {}).map(([k, v]) => (
              <tr key={k}><th>{k.replace(/_/g, " ")}</th><td><LimitValue value={v} /></td></tr>
            ))}
          </tbody></table>
        ) : <span className="faint">—</span>}
      </div>
    </section>
  );
}

const RISK_EVENTS = new Set(["order_rejected", "llm_error", "snapshot_failed", "tool_denied"]);

export function RecordsCard({ journal, status }) {
  const [tab, setTab] = useState("j");
  const tools = status?.tools || [];
  const read = tools.filter(t => !t.mutating), order = tools.filter(t => t.mutating);
  const tags = (list, money) => (
    <div className="toollist">
      {list.map(t => <span key={t.name} className={"tag" + (money ? " money" : "")} title={t.description}>{t.name}</span>)}
    </div>
  );
  return (
    <section className="card">
      <h2>기록</h2>
      <div className="tabs">
        <button aria-selected={tab === "j"} onClick={() => setTab("j")}>저널 <span className="count">{journal?.count ?? 0}</span></button>
        <button aria-selected={tab === "t"} onClick={() => setTab("t")}>도구 <span className="count">{tools.length}</span></button>
      </div>
      {tab === "j" ? (
        <div className="jlist">
          {journal?.error ? <span className="faint">저널 읽기 실패</span>
            : !journal ? <span className="faint">—</span>
            : journal.rows.slice(0, 150).map((r, i) => {
              const money = (r.event || "").startsWith("order_");
              const risk = r.ok === false || RISK_EVENTS.has(r.event);
              const d = String(r.tool || r.topic || r.ticker || r.detail || r.message || r.stop_reason || "");
              return (
                <div key={i} className={"jrow" + (money ? " money" : (risk ? " risk" : ""))}>
                  {/* DS 의 시각 열은 38px — HH:MM 만 들어간다. 초까지는 툴팁으로 */}
                  <span className="t" title={(r.ts || "").slice(11, 19)}>{(r.ts || "").slice(11, 16)}</span>
                  <span className="e">{r.event || ""}</span>
                  <span className="d" title={d}>{d}</span>
                </div>
              );
            })}
        </div>
      ) : (
        <div className="cbody">
          <div className="tlgroup"><b>조회 · {read.length}</b></div>{tags(read)}
          <div className="tlgroup"><b>주문 · {order.length}</b></div>{tags(order, true)}
        </div>
      )}
    </section>
  );
}
