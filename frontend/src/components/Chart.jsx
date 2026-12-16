import { useEffect, useRef } from "react";
import { renderChart } from "../charts/draw.js";

/** 서버가 도구 결과 원본으로 만든 차트 스펙을 SVG 로 그린다 (그리기는 charts/draw.js). */
/* 종목 하나의 흐름 차트면 "크게 보기" → 차트 화면(HTS 형)으로 */
const OPENABLE = new Set(["candle", "line", "bars"]);

export default function Chart({ spec, onOpen }) {
  const host = useRef(null);
  useEffect(() => {
    const fig = renderChart(spec);
    if (!fig || !host.current) return undefined;
    host.current.replaceChildren(fig);
    return () => fig._disconnect?.();
  }, [spec]);
  const canOpen = onOpen && spec.ticker && OPENABLE.has(spec.type);
  return (
    <div className="chart-wrap">
      <div ref={host} />
      {canOpen && (
        <button className="act open" onClick={() => onOpen(spec.ticker, spec.source === "get_minute_chart" ? "m" : "D")}>
          크게 보기 ↗
        </button>
      )}
    </div>
  );
}
