import { useMemo, useState } from "react";
import { num } from "../../lib/format.js";
import { sortRows } from "../../lib/scan.js";
import { Pct } from "../Num.jsx";

const COLS = [
  { key: "name", label: "종목", render: r => <span className="rn"><span className="sn">{r.name || r.ticker}</span><span className="sc">{r.ticker}</span></span> },
  { key: "close", label: "현재가", num: true, render: r => num(r.close) },
  { key: "change_pct", label: "등락률", num: true, render: r => <Pct value={r.change_pct} /> },
  { key: "volume", label: "거래량", num: true, render: r => num(r.volume) },
];

/** 내 HTS 조건(KIS) 결과 표 — 열 머리를 눌러 정렬, 행을 누르면 차트 화면으로 */
export default function ResultTable({ result, onOpenChart }) {
  const [sort, setSort] = useState({ key: null, dir: "desc" });
  const rows = useMemo(() => {
    const list = result?.results || [];
    return sort.key ? sortRows(list, sort.key, sort.dir) : list;
  }, [result, sort]);

  if (!result) return null;
  if (!rows.length) return <div className="scan-empty"><p className="wt">조건에 맞는 종목이 없다</p></div>;

  const toggle = key => setSort(s => (s.key === key ? { key, dir: s.dir === "desc" ? "asc" : "desc" } : { key, dir: key === "name" ? "asc" : "desc" }));
  return (
    <div className="scan-tbl">
      <table className="dt">
        <thead>
          <tr>
            <th className="num rk">#</th>
            {COLS.map(c => (
              <th key={c.key} className={c.num ? "num" : ""} aria-sort={sort.key === c.key ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}>
                <button className="th" onClick={() => toggle(c.key)}>
                  {c.label}{sort.key === c.key && <span className="arw">{sort.dir === "asc" ? " ▲" : " ▼"}</span>}
                </button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={r.ticker} onClick={() => onOpenChart(r.ticker)} title="차트로 보기">
              <td className="num rk">{i + 1}</td>
              {COLS.map(c => <td key={c.key} className={c.num ? "num" : ""}>{c.render(r)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
