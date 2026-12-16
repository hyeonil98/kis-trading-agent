import { useMemo, useState } from "react";
import { num } from "../../lib/format.js";
import { sortRows } from "../../lib/scan.js";
import { SIDE_LABEL } from "../../lib/signal.js";
import { Pct } from "../Num.jsx";

const signed = v => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(2)}%`);
const dir = v => (v > 0 ? "up" : v < 0 ? "down" : "muted");
const md = d => `${d.slice(4, 6)}/${d.slice(6, 8)}`;
const ICON = { buy: "▲", sell: "▼", watch: "◆", mix: "◆" };

/** 신호별 통계 — 누르면 그 신호가 난 종목만 */
function Stats({ stats, filter, onFilter }) {
  return (
    <div className="hgrid-wrap sstats">
      <table className="hgrid">
        <thead>
          <tr>
            <th>No</th><th>구분</th><th>신호</th><th className="num">발생 종목</th><th className="num">발생 횟수</th>
            <th className="num" title="발생일 종가 → 최근 종가 (종목별 가장 최근 발생 기준)">발생 후 평균</th>
            <th className="num" title="발생 후 오른 종목 비율">상승 비율</th>
          </tr>
        </thead>
        <tbody>
          {stats.map(s => (
            <tr key={s.i} className={(filter === s.i ? "on" : "") + (s.exclude ? " off" : "")}
              onClick={() => !s.exclude && onFilter(filter === s.i ? null : s.i)} title={s.exclude ? "제외 신호" : "눌러서 이 신호만 보기"}>
              <td className="rk">{s.i + 1}</td>
              <td>{s.exclude ? <span className="side-tag ex">제외</span> : <span className={"side-tag " + s.side}>{SIDE_LABEL[s.side]}</span>}</td>
              <td>{s.name}{s.min_count > 1 && <span className="faint"> · {s.min_count}회 이상</span>}</td>
              <td className="num">{s.exclude ? "—" : num(s.stocks)}</td>
              <td className="num">{s.exclude ? "—" : num(s.events)}</td>
              <td className="num">{s.avg_ret == null ? "—" : <b className={dir(s.avg_ret)}>{signed(s.avg_ret)}</b>}</td>
              <td className="num">{s.win_rate == null ? "—" : `${s.win_rate}%`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** 신호검색 결과 — 신호별 통계 + 종목 표(신호·발생일·발생 후 수익률·발생 매트릭스) */
export default function SignalResults({ result, onOpenChart }) {
  const [sort, setSort] = useState({ key: null, dir: "desc" });
  const [filter, setFilter] = useState(null);
  const names = useMemo(() => Object.fromEntries(result.stats.map(s => [s.i, s.name])), [result]);
  const rows = useMemo(() => {
    const list = filter == null ? result.results : result.results.filter(r => r.signals.some(s => s.i === filter));
    return sort.key ? sortRows(list, sort.key, sort.dir) : list;
  }, [result, filter, sort]);
  const toggle = key => setSort(s => (s.key === key ? { key, dir: s.dir === "desc" ? "asc" : "desc" } : { key, dir: key === "name" ? "asc" : "desc" }));
  const th = (key, label, cls = "num", title) => (
    <th className={cls} aria-sort={sort.key === key ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}>
      <button className="th" onClick={() => toggle(key)} title={title}>{label}{sort.key === key && <span className="arw">{sort.dir === "asc" ? "▲" : "▼"}</span>}</button>
    </th>
  );

  return (
    <>
      <Stats stats={result.stats} filter={filter} onFilter={setFilter} />
      {filter != null && (
        <p className="cs-note">{filter + 1}번 신호 "{names[filter]}" 가 난 {rows.length}종목 · <button className="link" onClick={() => setFilter(null)}>전체 보기</button></p>
      )}
      {!rows.length ? (
        <div className="scan-empty"><p className="wt">신호가 난 종목이 없다</p><p className="wd">봉 범위를 넓히거나 "모두" 대신 "하나라도"로 바꿔 보세요.</p></div>
      ) : (
        <div className="hgrid-wrap">
          <table className="hgrid">
            <thead>
              <tr>
                <th className="rk">No</th>
                {th("name", "종목명", "")}
                {th("close", "현재가(종가)")}
                {th("change_pct", "등락률")}
                {th("value", "거래대금(억)")}
                <th>발생 신호</th>
                {th("count", "발생", "num", "봉 범위 안 발생 횟수 (제외 신호 빼고)")}
                {th("latest", "최근 발생", "num")}
                {th("ret_pct", "발생 후", "num", "최근 발생일 종가 → 최근 종가")}
                <th className="mx-h" title={`${result.dates[0]} → ${result.dates.at(-1)}`}>발생 매트릭스 ({result.window}봉)</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, n) => (
                <tr key={r.ticker} onClick={() => onOpenChart(r.ticker)} title="차트로 보기 (신호 화살표 표시)">
                  <td className="rk">{n + 1}</td>
                  <td><span className="rn"><span className="sn">{r.name || r.ticker}</span><span className="sc">{r.ticker}</span></span></td>
                  <td className="num">{num(r.close)}</td>
                  <td className="num"><Pct value={r.change_pct} /></td>
                  <td className="num">{r.value == null ? "—" : num(Math.round(r.value / 1e8))}</td>
                  <td>
                    <span className="sigs">
                      {r.signals.slice(0, 4).map((s, k) => (
                        <span key={k} className={"sig " + s.side} title={`${names[s.i]} · ${md(s.date)} · 발생 후 ${signed(s.ret_pct)}`}>
                          <b>{s.i + 1}</b>{names[s.i]}<span className="sd">{md(s.date)}</span>
                        </span>
                      ))}
                      {r.signals.length > 4 && <span className="faint">+{r.signals.length - 4}</span>}
                    </span>
                  </td>
                  <td className="num">{r.count}</td>
                  <td className="num">{md(r.latest)}</td>
                  <td className="num"><b className={dir(r.ret_pct)}>{signed(r.ret_pct)}</b></td>
                  <td className="mx">
                    <span className={"mx-row" + (result.window > 20 ? " dense" : "")} aria-label={`발생 매트릭스: ${r.matrix.map((c, k) => (c ? `${md(result.dates[k])} ${SIDE_LABEL[c]}` : "")).filter(Boolean).join(", ")}`}>
                      {r.matrix.map((c, k) => (
                        <span key={k} className={"mx-c" + (c ? " " + c : "")} title={c ? `${md(result.dates[k])} ${SIDE_LABEL[c]} 신호` : md(result.dates[k])}>{c && result.window <= 20 ? ICON[c] : ""}</span>
                      ))}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
