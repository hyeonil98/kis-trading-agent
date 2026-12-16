import { useMemo, useState } from "react";

/** 조건 트리 — 분류별(대분류 › 중분류 › 지표) 또는 가나다순. 클릭 = 설정 열기, 더블클릭 = 기본값으로 추가 */
export default function ConditionTree({ conditions, picked, onPick, onAdd, full, placeholder = "지표 찾기 (예: 이격도, 골든)" }) {
  const [order, setOrder] = useState("tree");
  const [find, setFind] = useState("");
  const [closed, setClosed] = useState(() => new Set());
  const q = find.trim().toLowerCase();
  const match = c => !q || (c.label + c.sentence + c.group + c.sub + c.hint).toLowerCase().includes(q);

  const tree = useMemo(() => {
    const groups = new Map();
    for (const c of conditions) {
      if (!groups.has(c.group)) groups.set(c.group, new Map());
      const subs = groups.get(c.group);
      subs.set(c.sub, [...(subs.get(c.sub) || []), c]);
    }
    return [...groups].map(([g, subs]) => [g, [...subs]]);
  }, [conditions]);
  const flat = useMemo(() => [...conditions].sort((a, b) => a.label.localeCompare(b.label, "ko")), [conditions]);

  const toggle = key => setClosed(s => { const n = new Set(s); if (n.has(key)) n.delete(key); else n.add(key); return n; });
  const leaf = c => (
    <li key={c.id}>
      <button className={"ct-leaf" + (picked === c.id ? " on" : "")} title={c.hint || c.label}
        onClick={() => onPick(c.id)} onDoubleClick={() => !full && onAdd(c.id)}>
        {c.label}
      </button>
    </li>
  );

  return (
    <div className="ctree">
      <div className="ct-head">
        <input type="search" placeholder={placeholder} aria-label={placeholder.split(" (")[0]} value={find} onChange={e => setFind(e.target.value)} />
        <div className="seg sm" role="group" aria-label="트리 순서">
          <button aria-pressed={order === "tree"} onClick={() => setOrder("tree")}>분류별</button>
          <button aria-pressed={order === "abc"} onClick={() => setOrder("abc")}>가나다순</button>
        </div>
      </div>
      <div className="ct-body" role="tree">
        {order === "abc" || q ? (
          <ul className="ct-list">{flat.filter(match).map(leaf)}</ul>
        ) : (
          tree.map(([g, subs]) => (
            <div key={g} className="ct-group">
              <button className="ct-folder" aria-expanded={!closed.has(g)} onClick={() => toggle(g)}>
                <span className="ct-caret">{closed.has(g) ? "▸" : "▾"}</span>{g}
              </button>
              {!closed.has(g) && subs.map(([sub, list]) => (
                <div key={sub} className="ct-sub">
                  <div className="ct-subname">{sub}</div>
                  <ul className="ct-list">{list.map(leaf)}</ul>
                </div>
              ))}
            </div>
          ))
        )}
        {q && !flat.some(match) && <p className="ct-none">찾는 항목이 없다</p>}
      </div>
      <p className="ct-foot">클릭 = 설정 · 더블클릭 = 바로 추가</p>
    </div>
  );
}
