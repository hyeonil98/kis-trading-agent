import { paramError, sentenceParts } from "../../lib/condition.js";

/** 조건 설정 — HTS 처럼 문장 안에 입력칸: "[0]봉전 종가가 [20]일 이동평균 [상향돌파] ([1]봉 이내)" */
export default function ConditionSetup({ cond, params, onChange, onAdd, onUpdate, editingTag, full }) {
  if (!cond) {
    return (
      <div className="csetup empty">
        <p>왼쪽 트리에서 지표를 고르면 여기서 설정한다.</p>
        <p className="faint">목록의 조건을 누르면 그 조건을 고쳐 [수정] 할 수 있다.</p>
      </div>
    );
  }
  const err = paramError(cond, params);
  const set = (name, value) => onChange({ ...params, [name]: value });

  const control = p => {
    const v = params[p.name];
    if (p.kind === "choice") {
      return (
        <select key={p.name} aria-label={p.label} value={v} onChange={e => set(p.name, e.target.value)}>
          {p.choices.map(c => <option key={c.value} value={c.value}>{c.label}</option>)}
        </select>
      );
    }
    if (p.kind === "range") {
      return (
        <span key={p.name} className="cs-range">
          <input type="text" inputMode="decimal" aria-label={`${p.label} 하한`} placeholder="하한" value={v.min}
            onChange={e => set(p.name, { ...v, min: e.target.value })} />
          <span className="cs-u">{p.unit} 이상 ~</span>
          <input type="text" inputMode="decimal" aria-label={`${p.label} 상한`} placeholder="상한" value={v.max}
            onChange={e => set(p.name, { ...v, max: e.target.value })} />
          <span className="cs-u">{p.unit} 이하</span>
        </span>
      );
    }
    return (
      <span key={p.name} className="cs-num">
        <input type="number" aria-label={p.label} value={v} step={p.step || 1} min={p.min} max={p.max}
          className={p.name === "ago" || p.name === "within" ? "tiny" : ""}
          onChange={e => set(p.name, e.target.value)} />
        {p.name === "within" && <span className="cs-u">봉 이내</span>}
      </span>
    );
  };

  return (
    <div className="csetup">
      <div className="cs-title">
        <span className="cs-path">{cond.group} › {cond.sub}</span>
        <b>{cond.label}</b>
        <span className="cs-period" title="DB 에는 일봉만 있다">주기 [일]</span>
      </div>
      <div className="cs-sentence">
        {sentenceParts(cond).map((part, i) => (typeof part === "string" ? <span key={i}>{part}</span> : control(part)))}
      </div>
      {cond.hint && <p className="cs-hint">{cond.hint}</p>}
      {cond.params.some(p => p.name === "within") && (
        <p className="cs-hint">N봉 이내 = 기준봉부터 N봉 안에 한 번이라도 조건이 맞으면 포함</p>
      )}
      <div className="cs-actions">
        {err && <span className="cs-err">{err}</span>}
        <span className="spacer" />
        {editingTag && <button onClick={onUpdate} disabled={!!err}>{editingTag} 수정</button>}
        <button className="primary" onClick={onAdd} disabled={!!err || full}>{full ? "20개까지" : "추가"}</button>
      </div>
    </div>
  );
}
