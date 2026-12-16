import { useMemo, useState } from "react";
import { num } from "../../lib/format.js";
import { sortRows, ymd } from "../../lib/scan.js";
import { Pct } from "../Num.jsx";

const signed = v => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(2)}%`);
const dir = v => (v > 0 ? "up" : v < 0 ? "down" : "muted");

function fmtVal(v, unit) {
  if (v == null) return "—";
  const digits = Math.abs(v) >= 100 || unit === "원" || unit === "주" || unit === "봉" || unit === "일" ? 0 : 2;
  return v.toLocaleString("ko-KR", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

/** 성과검증 요약 — 과거 시점 검색 결과의 그 뒤 수익률 vs 같은 대상 전체 평균 */
function Perf({ perf, shift }) {
  if (!perf) return null;
  const excess = perf.avg != null && perf.bench_avg != null ? perf.avg - perf.bench_avg : null;
  return (
    <div className="perf" aria-label="성과검증">
      <span className="pf-k">성과검증</span>
      <span className="pf-range">{ymd(perf.from)} → {ymd(perf.to)} ({shift}영업일 보유)</span>
      {perf.count ? (
        <>
          <span>평균 <b className={dir(perf.avg)}>{signed(perf.avg)}</b></span>
          <span>중간값 <b className={dir(perf.median)}>{signed(perf.median)}</b></span>
          <span>승률 <b>{perf.win_rate}%</b></span>
          <span>최고 <b className="up">{signed(perf.best)}</b> · 최저 <b className="down">{signed(perf.worst)}</b></span>
          {perf.bench_avg != null && (
            <span title={`같은 시장·제외 조건의 전 종목 ${num(perf.bench_n)}개 평균`}>
              대상 전체 <b className={dir(perf.bench_avg)}>{signed(perf.bench_avg)}</b>
              {excess != null && <> · 초과 <b className={dir(excess)}>{excess > 0 ? "+" : ""}{excess.toFixed(2)}%p</b></>}
            </span>
          )}
        </>
      ) : <span className="faint">검색된 종목이 없다</span>}
      <span className="pf-note">거래비용·슬리피지 제외, 종가 매수 → 최근 종가 평가</span>
    </div>
  );
}

/** 검색 결과 — HTS 처럼 촘촘한 표. 조건 값 열(A, B …)로 왜 걸렸는지 보인다 */
export default function ConditionResults({ result, onOpenChart }) {
  const [sort, setSort] = useState({ key: null, dir: "desc" });
  const shift = result.shift || 0;
  const cols = useMemo(() => [
    { key: "name", label: "종목명", left: true },
    { key: "close", label: shift ? "기준일 종가" : "현재가(종가)" },
    { key: "diff", label: "대비" },
    { key: "change_pct", label: "등락률" },
    { key: "volume", label: "거래량" },
    { key: "value", label: "거래대금(억)" },
    ...result.columns.map(c => ({ key: `v_${c.tag}`, label: `${c.tag} ${c.label}`, unit: c.unit, tag: c.tag })),
    ...(shift ? [{ key: "now", label: "최근 종가" }, { key: "ret_pct", label: "이후 수익률" }] : []),
  ], [result, shift]);
  const rows = useMemo(() => {
    const flat = result.results.map(r => ({ ...r, ...Object.fromEntries(Object.entries(r.vals || {}).map(([k, v]) => [`v_${k}`, v])) }));
    return sort.key ? sortRows(flat, sort.key, sort.dir) : flat;
  }, [result, sort]);
  const toggle = key => setSort(s => (s.key === key ? { key, dir: s.dir === "desc" ? "asc" : "desc" } : { key, dir: key === "name" ? "asc" : "desc" }));

  const cell = (c, r) => {
    switch (c.key) {
      case "name": return <span className="rn"><span className="sn">{r.name || r.ticker}</span><span className="sc">{r.ticker}</span></span>;
      case "close": case "now": return num(r[c.key]);
      case "diff": return r.diff == null ? "—" : <span className={dir(r.diff)}>{r.diff > 0 ? "▲" : r.diff < 0 ? "▼" : ""}{num(Math.abs(r.diff))}</span>;
      case "change_pct": return <Pct value={r.change_pct} />;
      case "volume": return num(r.volume);
      case "value": return r.value == null ? "—" : num(Math.round(r.value / 1e8));
      case "ret_pct": return r.ret_pct == null ? "—" : <b className={dir(r.ret_pct)}>{signed(r.ret_pct)}</b>;
      default: return fmtVal(r[c.key], c.unit);
    }
  };

  return (
    <>
      {shift > 0 && <Perf perf={result.perf} shift={shift} />}
      {!rows.length ? (
        <div className="scan-empty"><p className="wt">조건에 맞는 종목이 없다</p><p className="wd">조건을 느슨하게 하거나 수식(and → or)·대상을 바꿔 보세요.</p></div>
      ) : (
        <div className="hgrid-wrap">
          <table className="hgrid">
            <thead>
              <tr>
                <th className="rk">No</th>
                {cols.map(c => (
                  <th key={c.key} className={c.left ? "" : "num"} aria-sort={sort.key === c.key ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}>
                    <button className="th" onClick={() => toggle(c.key)} title={c.tag ? `조건 ${c.tag} 의 값` : undefined}>
                      {c.label}{sort.key === c.key && <span className="arw">{sort.dir === "asc" ? "▲" : "▼"}</span>}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={r.ticker} onClick={() => onOpenChart(r.ticker)} title="차트로 보기">
                  <td className="rk">{i + 1}</td>
                  {cols.map(c => <td key={c.key} className={(c.left ? "" : "num") + (c.tag ? " cv" : "")}>{cell(c, r)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
