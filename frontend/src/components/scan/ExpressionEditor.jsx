import { useState } from "react";
import { checkExpression, tokenize, toggleOperator, unwrapRange, wrapRange } from "../../lib/condition.js";

/** 수식 편집 — 문자 클릭(Shift+클릭 = 범위) 후 ( ) · ! · 해제, 연산자 클릭 = and ↔ or, 직접 입력도 된다 */
export default function ExpressionEditor({ value, manual, enabledTags, onChange, onAuto }) {
  const [range, setRange] = useState(null);           // [from, to] 문자
  const { tokens = [] } = tokenize(value);
  const error = checkExpression(value, enabledTags);

  const pick = (tag, shift) => setRange(r => (shift && r ? [r[0], tag] : [tag, tag]));
  const apply = fn => { if (range) { onChange(fn(value, range[0], range[1])); } };
  const inRange = tag => {
    if (!range) return false;
    const [a, b] = [range[0], range[1]].sort();
    return tag >= a && tag <= b;
  };

  return (
    <div className="cexpr">
      <div className="ce-bar">
        <span className="ce-title">조건식</span>
        <span className="ce-tokens" aria-label="수식 토큰">
          {tokens.map((tk, i) => {
            if (tk.t === "id") {
              return <button key={i} className={"tk id" + (inRange(tk.v) ? " sel" : "")} title="클릭 = 선택, Shift+클릭 = 범위" onClick={e => pick(tk.v, e.shiftKey)}>{tk.v}</button>;
            }
            if (tk.t === "op") {
              return <button key={i} className={"tk op " + tk.v} title="눌러서 and ↔ or" onClick={() => onChange(toggleOperator(value, i))}>{tk.v}</button>;
            }
            return <span key={i} className="tk sym">{tk.t}</span>;
          })}
        </span>
        <span className="spacer" />
        <button className="sm" disabled={!range} onClick={() => apply((v, a, b) => wrapRange(v, a, b, "paren"))} title="선택 범위를 괄호로">( )</button>
        <button className="sm" disabled={!range} onClick={() => apply((v, a, b) => wrapRange(v, a, b, "not"))} title="선택 범위를 부정 (NOT)">!</button>
        <button className="sm" disabled={!range} onClick={() => apply(unwrapRange)} title="선택 범위의 괄호·! 해제">해제</button>
        <button className="sm" disabled={!manual} onClick={() => { setRange(null); onAuto(); }} title="A and B and C … 로 되돌린다">자동</button>
      </div>
      <input type="text" className={"ce-input" + (error ? " bad" : "")} aria-label="조건식 직접 입력" spellCheck={false}
        value={value} onChange={e => onChange(e.target.value)} placeholder="A and (B or !C)" />
      <p className={"ce-msg" + (error ? " bad" : "")}>
        {error || "계산 순서: ! (not) → and → or. 괄호로 바꾼다."}
      </p>
    </div>
  );
}
