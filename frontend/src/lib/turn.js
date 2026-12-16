/* 에이전트 턴 상태 — SSE 이벤트 하나를 받아 새 턴을 돌려주는 순수 함수.
   (DOM 이 없으니 node --test 로 검증한다.)

   턴의 모양
     notes     완성된 턴의 추론 요약·중간 텍스트 (llm_turn 이 올 때마다)
     liveThink/liveText  생성 중인 조각. llm_turn 이 오면 지우고 notes 로 확정한다
     rows      도구 행(kind=tool, pending→결과)과 기타 저널 행(kind=event)
     step      마지막으로 끝난 모델 응답의 단계 번호. 행·메모마다 step 을 붙여 두면
               steps.js 가 단계 타임라인으로 묶는다 (단계 번호가 없는 주문 이벤트는 이 값)
     charts    도구 결과로 서버가 만든 차트. 같은 id 는 교체한다
     answer / foot / endedAt  끝났을 때 */

export function newAgentTurn(id, stamp, now) {
  return {
    id, role: "agent", stamp, startedAt: now, endedAt: null, label: "모델 응답 대기",
    notes: [], liveThink: "", liveText: "", rows: [], charts: [], answer: null, foot: null, seq: 0, step: 0,
  };
}

// 결과를 못 받은 도구 행이 영원히 돌지 않게 한다 (중단·오류)
function drain(rows) {
  return rows.map(r => r.kind === "tool" && r.pending
    ? { ...r, pending: false, record: { tool: r.name, ok: false, error: "결과를 받지 못했다" } }
    : r);
}

export function finishTurn(t, now, extra = {}) {
  return { ...t, liveThink: "", liveText: "", rows: drain(t.rows), endedAt: now, ...extra };
}

export function applyEvent(t, name, d, now = Date.now()) {
  const seq = t.seq + 1;
  switch (name) {
    case "delta": {
      if (d.kind === "fallback") return { ...t, liveThink: "", liveText: "" };
      if (d.kind === "thinking") return { ...t, liveThink: t.liveThink + d.text };
      if (d.kind === "text") return { ...t, liveText: t.liveText + d.text, label: "응답 생성 중" };
      return t;
    }
    case "journal": {
      if (d.event === "llm_turn") {
        const step = d.step ?? t.step + 1;
        const notes = [...t.notes];
        if (d.thinking) notes.push({ kind: "think", step, text: d.thinking });
        if (d.text) notes.push({ kind: "md", step, text: d.text });
        const calls = d.tool_calls || [];
        const rows = [...t.rows, ...calls.map((c, i) => ({ kind: "tool", id: `${seq}-${i}`, name: c.name, step, args: c.input, pending: true }))];
        return { ...t, seq, step, notes, rows, liveThink: "", liveText: "", label: calls.length ? "도구 실행 중" : "모델 응답 대기" };
      }
      if (d.event === "tool_call") {
        // 같은 도구를 병렬로 부를 수 있다 — 이름이 같은 가장 오래된 대기 행에 채운다
        const idx = t.rows.findIndex(r => r.kind === "tool" && r.pending && r.name === d.tool);
        const rows = [...t.rows];
        if (idx >= 0) rows[idx] = { ...rows[idx], pending: false, record: d };
        else rows.push({ kind: "tool", id: `${seq}-x`, name: d.tool, step: d.step ?? t.step, pending: false, record: d });
        return { ...t, seq, rows };
      }
      return { ...t, seq, rows: [...t.rows, { kind: "event", id: `${seq}-e`, step: d.step ?? t.step, record: d }] };
    }
    case "chart": {
      const charts = t.charts.some(c => c.id === d.id)
        ? t.charts.map(c => c.id === d.id ? d : c)
        : [...t.charts, d];
      return { ...t, charts };
    }
    case "answer": {
      // 마지막 턴의 텍스트는 llm_turn 저널로 한 번, answer 로 또 한 번 온다. 답은 한 번만 보인다.
      const last = t.notes[t.notes.length - 1];
      const notes = last && last.kind === "md" && last.text.trim() === (d.answer || "").trim()
        ? t.notes.slice(0, -1) : t.notes;
      return finishTurn({ ...t, notes }, now, {
        answer: d.answer || "",
        foot: { summary: d.summary + (d.charts ? ` · 차트 ${d.charts}개` : ""), truncated: !!d.truncated },
      });
    }
    case "error":
      return finishTurn({ ...t, seq, rows: [...t.rows, { kind: "event", id: `${seq}-err`, step: t.step, record: { event: "오류", ok: false, message: d.message } }] }, now);
    default:
      return t;
  }
}
