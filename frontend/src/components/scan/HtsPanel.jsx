import { useEffect, useState } from "react";
import { api } from "../../api.js";

/** 내 HTS 조건 — HTS [0110] 조건검색에서 "서버 저장" 한 조건식을 KIS 로 돌린다 (장중 실시간 시세 기준) */
export default function HtsPanel({ hts, onRun, busy, active }) {
  const [list, setList] = useState(null);
  const [error, setError] = useState("");
  const usable = hts?.configured && !hts?.paper;

  async function refresh() {
    setError("");
    try { setList(await api.scan.htsList()); } catch (e) { setError(e.message); setList(null); }
  }

  useEffect(() => { if (usable) refresh(); }, [usable]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!usable) {
    return (
      <div className="scan-panel">
        <p className="sp-note">
          {hts?.paper ? "KIS 조건검색은 모의투자에서 지원되지 않는다." : ".env 에 HTS ID(LOGIN_ID)가 없다. KIS 조건검색은 HTS ID 로 조회한다."}
        </p>
      </div>
    );
  }
  return (
    <div className="scan-panel">
      <div className="sp-row between">
        <span className="sp-title">저장한 조건식</span>
        <button onClick={refresh} disabled={busy}>새로고침</button>
      </div>
      {error && <p className="sp-note bad">{error}</p>}
      {list && !list.items.length && (
        <div className="hts-guide">
          <p><b>저장된 조건식이 없다.</b></p>
          <ol>
            <li>한국투자 HTS(eFriend) <b>[0110] 조건검색</b> 화면에서 조건식을 만든다</li>
            <li><b>서버 저장</b> 을 누른다 (내 PC 저장은 API 에 보이지 않는다)</li>
            <li>여기서 <b>새로고침</b></li>
          </ol>
          {list.message && <p className="faint">KIS 응답: {list.message}</p>}
        </div>
      )}
      {list?.items.length > 0 && (
        <ul className="hts-list">
          {list.items.map(it => (
            <li key={it.seq}>
              <button className={active === it.seq ? "on" : ""} onClick={() => onRun(it)} disabled={busy}>
                <span className="hn">{it.name}</span>
                <span className="hg">{it.group}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className="sp-note">KIS 가 조건식을 지금 시세로 계산한다 (최대 100종목). DB 의 조건·신호검색과 달리 장중에도 실시간이다.</p>
    </div>
  );
}
