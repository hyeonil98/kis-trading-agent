import { sentenceParts } from "../../lib/condition.js";
import { paramError, SIDE_LABEL, sideOf, signalTitle } from "../../lib/signal.js";

/** 신호 설정 — 이름 안에 변수 칸: "이평 [골든크로스]([5],[20])" (HTS 신호 이름 그대로) */
export default function SignalSetup({ sig, params, onChange, onAdd, onUpdate, editingNo, full }) {
  if (!sig) {
    return (
      <div className="csetup empty">
        <p>왼쪽 트리에서 신호를 고르면 여기서 변수를 정한다.</p>
        <p className="faint">목록의 신호를 누르면 고쳐서 [수정] 할 수 있다.</p>
      </div>
    );
  }
  const err = paramError(sig, params);
  const side = sideOf(sig, params);
  const set = (name, value) => onChange({ ...params, [name]: value });
  const control = p => (p.kind === "choice" ? (
    <select key={p.name} aria-label={p.label} value={params[p.name]} onChange={e => set(p.name, e.target.value)}>
      {p.choices.map(c => <option key={c.value} value={c.value}>{c.label}</option>)}
    </select>
  ) : (
    <span key={p.name} className="cs-num">
      <input type="number" aria-label={p.label} value={params[p.name]} step={p.step || 1} min={p.min} max={p.max}
        className="tiny" onChange={e => set(p.name, e.target.value)} />
    </span>
  ));

  return (
    <div className="csetup">
      <div className="cs-title">
        <span className="cs-path">{sig.group} › {sig.sub}</span>
        <b>{sig.label}</b>
        <span className={"side-tag " + side}>{SIDE_LABEL[side]}</span>
        <span className="cs-period" title="DB 에는 일봉만 있다">주기 [일]</span>
      </div>
      <div className="cs-sentence">
        {sig.params.length
          ? sentenceParts({ ...sig, sentence: sig.name }).map((part, i) => (typeof part === "string" ? <span key={i}>{part}</span> : control(part)))
          : <span>{sig.name}</span>}
        <span className="faint"> 발생</span>
      </div>
      {sig.hint && <p className="cs-hint">{sig.hint}</p>}
      <div className="cs-actions">
        {err ? <span className="cs-err">{err}</span> : <span className="cs-hint">{signalTitle(sig, params)}</span>}
        <span className="spacer" />
        {editingNo && <button onClick={onUpdate} disabled={!!err}>{editingNo}번 수정</button>}
        <button className="primary" onClick={onAdd} disabled={!!err || full}>{full ? "10개까지" : "추가"}</button>
      </div>
    </div>
  );
}
