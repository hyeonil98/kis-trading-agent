import { SIDE_LABEL, sideOf, signalTitle } from "../../lib/signal.js";

/** 신호 목록 — 사용 · 신호명(변수) · 구분 · 발생 횟수 · 제외 · 순서 (미래에셋 [0544] 신호별 설정) */
export default function SignalList({ items, sigs, selected, onSelect, onChange, onMove, onRemove, onClear }) {
  return (
    <div className="clist slist">
      <div className="cl-bar">
        <b>신호 목록</b>
        <span className="faint">{items.length}/10</span>
        <span className="spacer" />
        <button className="sm" onClick={() => selected != null && onMove(selected, -1)} disabled={selected == null || selected === 0} aria-label="위로">▲</button>
        <button className="sm" onClick={() => selected != null && onMove(selected, 1)} disabled={selected == null || selected >= items.length - 1} aria-label="아래로">▼</button>
        <button className="sm" onClick={() => selected != null && onRemove(selected)} disabled={selected == null}>삭제</button>
        <button className="sm" onClick={onClear} disabled={!items.length}>전체삭제</button>
      </div>
      {items.length ? (
        <table className="sl-grid">
          <thead>
            <tr><th>사용</th><th>No</th><th className="sl-name">신호</th><th>구분</th><th title="봉 범위 안에서 이 횟수 이상 발생">발생</th><th title="이 신호가 난 종목은 뺀다">제외</th></tr>
          </thead>
          <tbody>
            {items.map((it, i) => {
              const sig = sigs[it.id];
              const side = sideOf(sig, it.params);
              return (
                <tr key={i} className={(selected === i ? "on" : "") + (it.on === false ? " off" : "")} onClick={() => onSelect(i)}>
                  <td onClick={e => e.stopPropagation()}>
                    <input type="checkbox" aria-label={`${i + 1}번 사용`} checked={it.on !== false} onChange={() => onChange(i, { on: it.on === false })} />
                  </td>
                  <td className="sl-no">{i + 1}</td>
                  <td className="sl-name">{signalTitle(sig, it.params)}</td>
                  <td>{it.exclude ? <span className="side-tag ex">제외</span> : <span className={"side-tag " + side}>{SIDE_LABEL[side]}</span>}</td>
                  <td onClick={e => e.stopPropagation()}>
                    <span className="sl-cnt">
                      <input type="number" className="tiny" aria-label={`${i + 1}번 발생 횟수`} min={1} max={60} value={it.min_count}
                        onChange={e => onChange(i, { min_count: e.target.value })} disabled={it.exclude} />회↑
                    </span>
                  </td>
                  <td onClick={e => e.stopPropagation()}>
                    <input type="checkbox" aria-label={`${i + 1}번 제외`} checked={!!it.exclude} onChange={() => onChange(i, { exclude: !it.exclude })} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : <p className="cl-empty">트리에서 신호를 더블클릭하거나 설정 후 [추가]</p>}
    </div>
  );
}
