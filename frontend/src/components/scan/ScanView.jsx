import { useEffect, useState } from "react";
import { api } from "../../api.js";
import { questionFor } from "../../lib/scan.js";
import ConditionScreen from "./ConditionScreen.jsx";
import HtsPanel from "./HtsPanel.jsx";
import ResultTable from "./ResultTable.jsx";
import SignalScreen from "./SignalScreen.jsx";

const TABS = [["conditions", "조건검색"], ["signals", "신호검색"], ["hts", "내 HTS 조건"]];

/** 검색 화면 — 조건검색(HTS [0150]) · 신호검색(HTS 신호검색) · 내 HTS 조건(KIS).
 *  조건·신호검색은 탭을 옮겨도 편집 중인 식과 결과가 남도록 숨기기만 한다. */
export default function ScanView({ tab, onTab, onOpenChart, onAsk }) {
  const [catalog, setCatalog] = useState(null);
  const [catalogError, setCatalogError] = useState("");
  const [hts, setHts] = useState({});

  useEffect(() => {
    api.scan.catalog().then(setCatalog).catch(e => setCatalogError(e.message));
  }, []);

  async function runHts(it) {
    setHts(s => ({ ...s, busy: true, error: "" }));
    const t0 = performance.now();
    try {
      const result = await api.scan.htsRun(it.seq);
      setHts({ result, seq: it.seq, name: it.name, busy: false, error: "", ms: performance.now() - t0 });
    } catch (e) {
      setHts(s => ({ ...s, busy: false, error: e.message }));
    }
  }

  const question = hts.result ? questionFor(hts.result, { title: "HTS 조건검색", criteria: `HTS 조건식 "${hts.name}"` }) : "";

  return (
    <div className="scan-wrap">
      <div className="scan-top">
        <div className="seg" role="tablist" aria-label="검색 종류">
          {TABS.map(([v, l]) => <button key={v} role="tab" aria-selected={tab === v} aria-pressed={tab === v} onClick={() => onTab(v)}>{l}</button>)}
        </div>
        <span className="scan-top-note">
          {tab === "hts" ? "KIS 실시간 · HTS [0110] 에 서버 저장한 조건식" : "DB 일 배치 기준 (장 마감 후 적재) · 주기 [일]"}
        </span>
        {catalogError && <span className="sp-note bad">{catalogError}</span>}
        {catalog && !catalog.db && tab !== "hts" && <span className="sp-note bad">DB 가 연결돼 있지 않다 — 조건·신호검색은 finance_db 가 필요하다</span>}
      </div>
      {catalog && (
        <>
          <div hidden={tab !== "conditions"}><ConditionScreen catalog={catalog} onOpenChart={onOpenChart} onAsk={onAsk} /></div>
          <div hidden={tab !== "signals"}><SignalScreen catalog={catalog} onOpenChart={onOpenChart} onAsk={onAsk} /></div>
        </>
      )}
      {tab === "hts" && (
        <div className="layout scan">
          <aside className="card scan-side">
            {catalog && <HtsPanel hts={catalog.hts} busy={hts.busy} active={hts.seq} onRun={runHts} />}
          </aside>
          <div className="main scan-main">
            <div className="scan-head">
              <div className="sh-title">
                <h2>HTS 조건검색 결과</h2>
                {hts.result && <span className="sh-count"><b>{hts.result.results.length}</b>종목{hts.result.truncated ? " (상위만)" : ""}</span>}
              </div>
              <span className="spacer" />
              {hts.result && <span className="sh-basis">KIS 실시간{hts.ms ? ` · ${(hts.ms / 1000).toFixed(1)}초` : ""}</span>}
              <button className="primary" disabled={!question} onClick={() => onAsk(question)}>에이전트에게 분석 요청</button>
            </div>
            {hts.error && <div className="scan-msg bad">{hts.error}</div>}
            {hts.result?.message && <div className="scan-msg">{hts.result.message}</div>}
            {hts.busy && <div className="scan-msg"><span className="spin" /> 검색 중…</div>}
            {!hts.result && !hts.busy && !hts.error && (
              <div className="scan-empty">
                <p className="wt">HTS 에 저장한 조건식을 고르세요</p>
                <p className="wd">KIS 가 지금 시세로 계산해 돌려준다.</p>
              </div>
            )}
            {hts.result && !hts.busy && <ResultTable result={hts.result} onOpenChart={onOpenChart} />}
          </div>
        </div>
      )}
    </div>
  );
}
