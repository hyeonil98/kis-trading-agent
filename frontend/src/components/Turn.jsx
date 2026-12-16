import { useState } from "react";
import { msText } from "../lib/format.js";
import {
  argSummary, eventLabel, groupSteps, orderGates, prettyPreview, resultSummary, stepsSummary, toolLabel,
} from "../lib/steps.js";
import Chart from "./Chart.jsx";
import Markdown from "./Markdown.jsx";

const FAIL_EVENTS = new Set(["order_rejected", "order_blocked", "order_unknown", "llm_error", "snapshot_failed", "tool_denied", "오류"]);

/* 도구 행. **호출을 시작할 때** 스피너로 먼저 그리고, 결과가 오면 교체한다.
   40초 걸리는 호출을 결과가 올 때만 그리면 그동안 화면이 멈춘 것처럼 보인다.
   한 줄은 사람이 읽는 말(현재가 조회 · 005930 → 186,200원), 펼치면 원래 도구명·인자·결과. */
function ToolRow({ row }) {
  if (row.pending) {
    const args = row.args && typeof row.args === "object" ? argSummary(row.name, row.args) : "";
    return (
      <div className="tl-tool">
        <div className="ev run">
          <span className="sym"><span className="spin" /></span>
          <span className="nm">{toolLabel(row.name)}</span>
          <span className="args">{args ? `${args} · ` : ""}실행 중…</span>
          <span className="ms" />
          {row.orderEvent && <Gates gates={orderGates(row.orderEvent)} />}
        </div>
      </div>
    );
  }
  const r = row.record;
  const ok = r.ok !== false;
  const name = r.tool || row.name || "";
  const money = !!r.mutating || !!row.orderEvent;
  const args = argSummary(name, r.args);
  const result = ok ? resultSummary(name, r.result_preview) : "";
  const line = [args, result && `→ ${result}`].filter(Boolean).join(" ");
  return (
    <details className="tl-tool">
      <summary className={"ev" + (ok ? "" : " fail") + (money ? " money" : "")}>
        <span className="sym">{ok ? "✓" : "✗"}</span>
        <span className="nm" title={name}>{toolLabel(name)}</span>
        <span className="args" title={line}>{line}</span>
        <span className="ms">{msText(r.elapsed_ms)}</span>
        {r.error && <span className="err">{r.error}</span>}
        {row.orderEvent && <Gates gates={orderGates(row.orderEvent)} />}
      </summary>
      <div className="tl-detail">
        <div className="tl-kv"><span>도구</span><code>{name}</code></div>
        {r.args && <div className="tl-kv"><span>인자</span><pre>{JSON.stringify(r.args, null, 2)}</pre></div>}
        {r.result_preview && <div className="tl-kv"><span>결과</span><pre>{prettyPreview(r.result_preview)}</pre></div>}
      </div>
    </details>
  );
}

/* 주문 3단 관문 — 어느 관문에서 멈췄는지. ✓ 통과 · ✗ 막힘 · ■ DRY-RUN 에서 멈춤 · ○ 가지 않음 */
const GATE_SYM = { ok: "✓", fail: "✗", stop: "■", wait: "○" };

function Gates({ gates }) {
  return (
    <span className="gates">
      {gates.map((g, i) => (
        <span key={g.key} className={"gate " + g.state}>
          <span className="g-sym">{GATE_SYM[g.state]}</span>
          {i + 1}. {g.label}
          {g.note && <span className="g-note">{g.note}</span>}
        </span>
      ))}
    </span>
  );
}

function EventRow({ record: r }) {
  const money = (r.event || "").startsWith("order_");
  const fail = r.ok === false || FAIL_EVENTS.has(r.event);
  const detail = r.detail || r.message || r.topic || r.error || "";
  const gates = money ? orderGates(r) : null;
  const what = money && r.side ? `${r.side === "BUY" ? "매수" : "매도"} ${r.ticker} ${r.qty}주` : detail;
  return (
    <div className={"tl-tool"}>
      <div className={"ev" + (fail ? " fail" : "") + (money ? " money" : "")}>
        <span className="sym">{fail ? "✗" : (money ? "₩" : "·")}</span>
        <span className="nm" title={r.event}>{eventLabel(r.event)}</span>
        <span className="args" title={detail}>{what}</span>
        <span className="ms" />
        {gates && <Gates gates={gates} />}
      </div>
    </div>
  );
}

/* 한 단계 = 모델 응답 한 번 + 그 응답이 부른 도구들 */
function Step({ s, index }) {
  return (
    <li className={"tl-step " + s.status}>
      <div className="tl-head">
        <span className="tl-dot">{s.status === "running" ? <span className="spin" /> : s.status === "fail" ? "!" : index}</span>
        <span className="tl-title">{s.title}</span>
        <span className="tl-meta">{s.meta}</span>
      </div>
      <div className="tl-body">
        {s.think.map((text, i) => (
          <details key={i} className="think">
            <summary>생각 <span className="think-peek">{text.replace(/\s+/g, " ").slice(0, 80)}</span></summary>
            <div className="think-body"><p>{text}</p></div>
          </details>
        ))}
        {s.texts.map((text, i) => <Markdown key={i} text={text} />)}
        {s.rows.length > 0 && (
          <div className="evs">
            {s.rows.map(row => row.kind === "tool" ? <ToolRow key={row.id} row={row} /> : <EventRow key={row.id} record={row.record} />)}
          </div>
        )}
      </div>
    </li>
  );
}

/** 답변 원문(마크다운) 복사. 메모·메신저에 붙여 넣을 때 표가 그대로 남는다. */
const COPY_OK = "done", COPY_FAIL = "fail";
const COPY_LABELS = { idle: "답변 복사", [COPY_OK]: "복사됨", [COPY_FAIL]: "복사 실패" };

function CopyButton({ text }) {
  const [state, setState] = useState("idle");  // idle | done | fail
  async function copy() {
    let ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch {
      ok = legacyCopy(text);  // 클립보드 API 가 막힌 환경(포커스 없음·비보안 출처)
    }
    setState(ok ? COPY_OK : COPY_FAIL);
    setTimeout(() => setState("idle"), 1500);
  }
  return <button className="act" onClick={copy} aria-live="polite">{COPY_LABELS[state]}</button>;
}

function legacyCopy(text) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed"; ta.style.opacity = "0";
  document.body.append(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  return ok;
}

export function UserTurn({ turn }) {
  return (
    <div className="turn user">
      <div className="who"><span className="lbl">USER</span><span className="stamp">{turn.stamp}</span></div>
      <div className="content">{turn.text}</div>
    </div>
  );
}

export function AgentTurn({ turn, now, onOpenChart }) {
  const running = turn.endedAt == null;
  const elapsed = (((running ? now : turn.endedAt) - turn.startedAt) / 1000).toFixed(1) + "s";
  const steps = groupSteps(turn);
  const failed = steps.some(s => s.status === "fail");
  // 끝나면 작업 과정을 접는다. 실패가 있으면 펼친 채로 둔다 — 실패는 놓치면 안 된다.
  const [userOpen, setUserOpen] = useState(null);
  const open = userOpen ?? (running || failed);
  const charts = turn.charts.length > 0 && (
    <div className="charts">{turn.charts.map(c => <Chart key={c.id} spec={c} onOpen={onOpenChart} />)}</div>
  );
  const live = running && (
    <li className="tl-step running live">
      <div className="tl-head">
        <span className="tl-dot"><span className="spin" /></span>
        <span className="tl-title">{turn.label === "도구 실행 중" ? "도구 결과 기다리는 중" : turn.liveText ? "답변 쓰는 중" : "생각하는 중"}</span>
        <span className="tl-meta">{elapsed}</span>
      </div>
      {(turn.liveThink || turn.liveText) && (
        <div className="tl-body">
          {turn.liveThink && <div className="think-live">{turn.liveThink}</div>}
          {turn.liveText && <div className="md" style={{ whiteSpace: "pre-wrap" }}>{turn.liveText}</div>}
        </div>
      )}
    </li>
  );
  return (
    <div className="turn">
      <div className="who">
        <span className="lbl">AGENT</span><span className="stamp">{turn.stamp}</span>
        {!running && <span className="stamp">{elapsed}</span>}
      </div>
      <div className="content">
        <details className="tl-wrap" open={open} onToggle={e => { if (e.currentTarget.open !== open) setUserOpen(e.currentTarget.open); }}>
          <summary className="tl-sum">
            {running ? <span className="spin" /> : <span className={"tl-sum-sym" + (failed ? " fail" : "")}>{failed ? "!" : "✓"}</span>}
            <span>{running ? "작업 중" : "작업 과정"}</span>
            <span className="tl-meta">{steps.length ? stepsSummary(steps) : ""}{running ? ` · ${elapsed}` : ""}</span>
          </summary>
          <ol className="tl">
            {steps.map((s, i) => <Step key={s.step} s={s} index={i + 1} />)}
            {live}
          </ol>
        </details>
        {/* 답이 오기 전에는 차트가 과정 아래에 쌓이고, 답이 오면 결론 → 근거 차트 순으로 */}
        {turn.answer == null ? charts : (
          <div className="answer">
            <Markdown text={turn.answer} fallback="(답이 없다)" />
            {charts}
          </div>
        )}
      </div>
      {turn.foot && (
        <div className="foot">
          <span>{turn.foot.summary}</span>
          {turn.foot.truncated && <span className="chip warn">턴/토큰 한도에서 잘림</span>}
          {turn.answer && <CopyButton text={turn.answer} />}
        </div>
      )}
    </div>
  );
}
