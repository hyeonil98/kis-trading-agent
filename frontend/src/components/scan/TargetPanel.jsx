const MARKETS = [["ALL", "전체"], ["KOSPI", "코스피"], ["KOSDAQ", "코스닥"]];

/** 대상변경 — 시장과 제외 종목 (HTS [대상변경]) */
export default function TargetPanel({ catalog, target, onChange, onClose }) {
  const toggle = id => {
    const set = new Set(target.excludes);
    if (set.has(id)) set.delete(id); else set.add(id);
    onChange({ ...target, excludes: catalog.excludes.map(x => x.id).filter(x => set.has(x)) });
  };
  return (
    <div className="tpanel" role="dialog" aria-label="대상변경">
      <div className="tp-head"><b>대상변경</b><span className="spacer" /><button className="icon" aria-label="닫기" onClick={onClose}>×</button></div>
      <div className="tp-sec">
        <div className="tp-label">시장</div>
        <div className="seg sm" role="group" aria-label="시장">
          {MARKETS.map(([v, l]) => <button key={v} aria-pressed={target.market === v} onClick={() => onChange({ ...target, market: v })}>{l}</button>)}
        </div>
      </div>
      <div className="tp-sec">
        <div className="tp-label">제외 종목</div>
        <div className="tp-grid">
          {catalog.excludes.map(x => (
            <label key={x.id} className="chk" title={x.hint}>
              <input type="checkbox" checked={target.excludes.includes(x.id)} onChange={() => toggle(x.id)} /> {x.label}
            </label>
          ))}
        </div>
        <p className="sp-note">종목상태(관리·경고·주의·과열·정지)는 KIS 투자지표의 최근 값이다 (전 종목 갱신 주 1회).</p>
      </div>
      <div className="tp-foot">
        <button onClick={() => onChange({ market: "ALL", excludes: [...catalog.default_excludes] })}>기본값</button>
        <span className="spacer" />
        <button className="primary" onClick={onClose}>확인</button>
      </div>
    </div>
  );
}

export function targetSummary(catalog, target) {
  const market = MARKETS.find(m => m[0] === target.market)?.[1] ?? target.market;
  const n = target.excludes.length;
  return `${market}${n ? ` · 제외 ${n}` : ""}`;
}
