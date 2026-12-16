import { pctParts, wonParts } from "../lib/format.js";

/** 등락률: 부호 + 삼각기호 + 색 (색만으로 방향을 전하지 않는다). */
export function Pct({ value }) {
  const p = pctParts(value);
  return (
    <span className={p.cls}>
      {p.arrow && <span className="arw">{p.arrow}</span>}
      {p.text}
    </span>
  );
}

/** 손익 금액: 양수 + 부호, 방향 색. */
export function WonSigned({ value }) {
  const p = wonParts(value);
  return <span className={p.cls}>{p.text}</span>;
}
