import { useState } from "react";
import { describeItem, paramError, tagOf } from "../../lib/condition.js";

/** 조건 목록 — ☑ 사용 · 지표(A, B, C …) · 내용. 행 선택 → 설정에서 [수정], ▲▼ 순서, 삭제, 봉전기준 일괄 */
export default function ConditionList({ items, conds, selected, onSelect, onToggle, onMove, onRemove, onClear, onAgoAll }) {
  const [ago, setAgo] = useState("0");
  const agoOk = /^\d+$/.test(ago) && Number(ago) <= 20;
  return (
    <div className="clist">
      <div className="cl-bar">
        <span className="cl-title">조건 <b>{items.length}</b>/20</span>
        <span className="spacer" />
        <button className="sm" aria-label="위로" disabled={selected == null || selected === 0} onClick={() => onMove(selected, -1)}>▲</button>
        <button className="sm" aria-label="아래로" disabled={selected == null || selected === items.length - 1} onClick={() => onMove(selected, 1)}>▼</button>
        <button className="sm" disabled={selected == null} onClick={() => onRemove(selected)}>삭제</button>
        <button className="sm" disabled={!items.length} onClick={onClear}>전체삭제</button>
        <span className="cl-sep" />
        <label className="cl-ago" title="모든 조건의 기준봉(N봉전)을 한 번에 바꾼다 (HTS 봉전기준)">
          봉전기준
          <input type="number" min="0" max="20" className="tiny" value={ago} onChange={e => setAgo(e.target.value)} />
        </label>
        <button className="sm" disabled={!agoOk || !items.length} onClick={() => onAgoAll(Number(ago))}>적용</button>
      </div>
      <div className="cl-grid" role="listbox" aria-label="조건 목록">
        <div className="cl-row head" aria-hidden="true">
          <span>사용</span><span>지표</span><span>내용</span>
        </div>
        {items.map((it, i) => {
          const cond = conds[it.id];
          const err = paramError(cond, it.params);
          return (
            <div key={i} role="option" aria-selected={selected === i}
              className={"cl-row" + (selected === i ? " on" : "") + (it.on === false ? " off" : "") + (err ? " bad" : "")}
              onClick={() => onSelect(i)}>
              <span onClick={e => e.stopPropagation()}>
                <input type="checkbox" aria-label={`${tagOf(i)} 사용`} checked={it.on !== false} onChange={() => onToggle(i)} />
              </span>
              <span className="cl-tag">{tagOf(i)}</span>
              <span className="cl-text">
                {describeItem(cond, it.params)}
                {err && <em className="cl-err"> · {err}</em>}
              </span>
            </div>
          );
        })}
        {!items.length && <div className="cl-empty">트리에서 지표를 골라 [추가] 하세요</div>}
      </div>
    </div>
  );
}
