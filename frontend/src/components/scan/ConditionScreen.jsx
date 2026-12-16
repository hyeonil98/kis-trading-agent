import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api.js";
import {
  autoExpression, checkExpression, defaultParams, deleteCondition, dropFromExpression, fromSaved,
  loadSaved, MAX_ITEMS, paramError, remapExpression, renameCondition, saveCondition, tagOf, toRequestItem,
} from "../../lib/condition.js";
import { questionFor, ymd } from "../../lib/scan.js";
import ConditionList from "./ConditionList.jsx";
import ConditionResults from "./ConditionResults.jsx";
import ConditionSetup from "./ConditionSetup.jsx";
import ConditionTree from "./ConditionTree.jsx";
import ExpressionEditor from "./ExpressionEditor.jsx";
import TargetPanel, { targetSummary } from "./TargetPanel.jsx";

const DRAFT_KEY = "hts.cond.draft";
const SHIFT_LABEL = s => (s ? `${s}영업일 전` : "최근 (기준일)");

function loadDraft() {
  try {
    const d = JSON.parse(localStorage.getItem(DRAFT_KEY) || "null");
    return d && Array.isArray(d.items) ? d : null;
  } catch {
    return null;
  }
}

/** HTS [0150] 조건검색 — 툴바 · 조건 트리 · 설정 · 조건 목록 · 수식 · 결과 */
export default function ConditionScreen({ catalog, onOpenChart, onAsk }) {
  const conds = useMemo(() => Object.fromEntries(catalog.conditions.map(c => [c.id, c])), [catalog]);
  const draft = useMemo(loadDraft, []);
  const first = catalog.presets[0];
  const [items, setItems] = useState(() => fromSaved(draft?.items ?? first.items, conds));
  const [expr, setExpr] = useState(draft?.expr ?? first.expression);
  const [manual, setManual] = useState(draft?.manual ?? first.expression !== autoExpression(first.items));
  const [target, setTarget] = useState(draft?.target ?? { market: "ALL", excludes: [...catalog.default_excludes] });
  const [name, setName] = useState(draft?.name ?? "");
  const [loaded, setLoaded] = useState(draft?.loaded ?? "");
  const [dirty, setDirty] = useState(draft?.dirty ?? false);
  const [saved, setSaved] = useState(() => loadSaved(localStorage));
  const [note, setNote] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [showTarget, setShowTarget] = useState(false);

  const [picked, setPicked] = useState(null);          // 트리에서 고른 지표 id
  const [selected, setSelected] = useState(null);      // 목록에서 고른 행
  const [setup, setSetup] = useState(null);            // 설정 패널의 params

  const [mode, setMode] = useState("all");             // all 전체검색 · within 결과내검색
  const [shift, setShift] = useState(0);               // 성과검증: N영업일 전 시점으로 검색
  const [run, setRun] = useState({ busy: false });
  const t0 = useRef(0);

  const expression = manual ? expr : autoExpression(items);
  const enabledTags = items.map((it, i) => (it.on === false ? null : tagOf(i))).filter(Boolean);
  const exprError = items.length ? checkExpression(expression, enabledTags) : "조건을 추가하세요";
  const itemError = items.map(it => paramError(conds[it.id], it.params)).find(Boolean) || "";

  useEffect(() => {
    localStorage.setItem(DRAFT_KEY, JSON.stringify({ items: items.map(it => toRequestItem(it, conds[it.id])), expr, manual, target, name, loaded, dirty }));
  }, [items, expr, manual, target, name, loaded, dirty, conds]);

  const touch = () => { setDirty(true); setNote(""); };
  const editExpr = v => { setExpr(v); setManual(true); touch(); };

  /* ── 조건 목록 조작 (수식 문자도 함께 옮긴다) ── */

  function addItem(id, params) {
    if (items.length >= MAX_ITEMS) return;
    const tag = tagOf(items.length);
    setItems(list => [...list, { id, params, on: true }]);
    if (manual) setExpr(e => (e.trim() ? `${e} and ${tag}` : tag));
    setSelected(items.length);
    touch();
  }

  function updateItem(i, params) {
    setItems(list => list.map((it, k) => (k === i ? { ...it, params } : it)));
    touch();
  }

  function toggleOn(i) {
    const turningOff = items[i].on !== false;
    setItems(list => list.map((it, k) => (k === i ? { ...it, on: !turningOff } : it)));
    if (manual) setExpr(e => (turningOff ? dropFromExpression(e, tagOf(i)) : (e.trim() ? `${e} and ${tagOf(i)}` : tagOf(i))));
    touch();
  }

  function move(i, d) {
    const j = i + d;
    if (j < 0 || j >= items.length) return;
    setItems(list => { const n = [...list]; [n[i], n[j]] = [n[j], n[i]]; return n; });
    if (manual) setExpr(e => remapExpression(e, { [tagOf(i)]: tagOf(j), [tagOf(j)]: tagOf(i) }));
    setSelected(j);
    touch();
  }

  function remove(i) {
    setItems(list => list.filter((_, k) => k !== i));
    if (manual) {
      setExpr(e => {
        const dropped = dropFromExpression(e, tagOf(i));
        const map = {};
        for (let k = i + 1; k < items.length; k++) map[tagOf(k)] = tagOf(k - 1);
        return remapExpression(dropped, map);
      });
    }
    setSelected(null);
    setSetup(null);
    touch();
  }

  function clearAll() {
    setItems([]);
    setExpr("");
    setManual(false);
    setSelected(null);
    touch();
  }

  function agoAll(n) {
    setItems(list => list.map(it => ("ago" in it.params ? { ...it, params: { ...it.params, ago: String(n) } } : it)));
    setNote(`모든 조건의 기준봉을 ${n}봉전으로 바꿨다`);
    setDirty(true);
  }

  function selectRow(i) {
    setSelected(i);
    setPicked(items[i].id);
    setSetup(structuredClone(items[i].params));
  }

  function pickTree(id) {
    setPicked(id);
    setSelected(null);
    setSetup(defaultParams(conds[id]));
  }

  /* ── 내 조건식 ── */

  function load(key) {
    if (!key) return;
    const [kind, ...rest] = key.split(":");
    const nm = rest.join(":");
    const src = kind === "p" ? catalog.presets.find(p => p.name === nm) : saved.find(s => s.name === nm);
    if (!src) return;
    const list = fromSaved(src.items, conds);
    setItems(list);
    setExpr(src.expression || autoExpression(list));
    setManual(!!src.expression && src.expression !== autoExpression(list));
    if (src.target) setTarget(src.target);
    setName(src.name);
    setLoaded(kind === "s" ? src.name : "");
    setDirty(false);
    setSelected(null);
    setSetup(null);
    setPicked(null);
    setConfirmDelete(false);
    setNote(kind === "p" ? `추천 조건식 "${src.name}" — 저장하면 내 조건식이 된다` : `"${src.name}" 을 불러왔다`);
  }

  function save() {
    try {
      const existed = saved.some(s => s.name === name.trim()) && name.trim() !== loaded;
      setSaved(saveCondition(localStorage, { name, items: items.map(it => toRequestItem(it, conds[it.id])), expression, target }));
      setLoaded(name.trim());
      setName(name.trim());
      setDirty(false);
      setNote(existed ? `"${name.trim()}" 을 덮어썼다` : `"${name.trim()}" 저장됨 (이 브라우저)`);
    } catch (e) {
      setNote(e.message);
    }
  }

  function rename() {
    try {
      setSaved(renameCondition(localStorage, loaded, name));
      setLoaded(name.trim());
      setNote(`이름을 "${name.trim()}" 으로 바꿨다`);
    } catch (e) {
      setNote(e.message);
    }
  }

  function remove_() {
    if (!confirmDelete) { setConfirmDelete(true); return; }
    setSaved(deleteCondition(localStorage, loaded));
    setNote(`"${loaded}" 삭제됨`);
    setLoaded("");
    setConfirmDelete(false);
  }

  function fresh() {
    clearAll();
    setName("");
    setLoaded("");
    setDirty(false);
    setPicked(null);
    setSetup(null);
    setConfirmDelete(false);
    setNote("새 조건식");
  }

  /* ── 검색 ── */

  const prev = run.result;
  const canWithin = !!prev?.results?.length;
  const blocked = exprError || itemError;

  async function search() {
    if (blocked || run.busy) return;
    const universe = mode === "within" && canWithin ? prev.results.map(r => r.ticker) : undefined;
    const body = { items: items.map(it => toRequestItem(it, conds[it.id])), expression, target, shift, limit: 1000, ...(universe ? { universe } : {}) };
    setRun(r => ({ ...r, busy: true, error: "" }));
    t0.current = performance.now();
    try {
      const result = await api.scan.conditions(body);
      setRun({ busy: false, result, ms: performance.now() - t0.current, criteria: `${result.expression} (${result.used.filter(u => u.on).map(u => `${u.tag}: ${u.text}`).join(" · ")})` });
    } catch (e) {
      setRun(r => ({ ...r, busy: false, error: e.message }));
    }
  }

  const editingCond = picked ? conds[picked] : null;
  const question = run.result && !run.result.shift ? questionFor(run.result, { title: "조건검색", criteria: run.criteria }) : "";
  const saveLabel = loaded && name.trim() && name.trim() !== loaded ? "다른 이름으로 저장" : "저장";

  return (
    <div className="cscreen">
      <section className="card cs-main" aria-label="조건검색">
        <div className="cs-toolbar">
          <select aria-label="조건식 불러오기" value="" onChange={e => load(e.target.value)}>
            <option value="">조건식 불러오기…</option>
            <optgroup label="내 조건식">
              {saved.length ? saved.map(s => <option key={s.name} value={`s:${s.name}`}>{s.name}</option>) : <option disabled>(저장한 조건식 없음)</option>}
            </optgroup>
            <optgroup label="추천 조건식">
              {catalog.presets.map(p => <option key={p.name} value={`p:${p.name}`}>{p.name}</option>)}
            </optgroup>
          </select>
          <input type="text" className="cs-name" aria-label="조건식 이름" placeholder="새 조건식" maxLength={40} value={name}
            onChange={e => { setName(e.target.value); setConfirmDelete(false); }} />
          {dirty && <span className="cs-dirty" title="저장하지 않은 변경">●</span>}
          <button onClick={fresh}>새로작성</button>
          <button onClick={save} disabled={!items.length || !name.trim()}>{saveLabel}</button>
          <button onClick={rename} disabled={!loaded || !name.trim() || name.trim() === loaded}>이름변경</button>
          <button onClick={remove_} disabled={!loaded} className={confirmDelete ? "danger" : ""}>{confirmDelete ? "정말 삭제" : "삭제"}</button>
          <span className="spacer" />
          <div className="cs-target">
            <button onClick={() => setShowTarget(s => !s)} aria-expanded={showTarget}>대상변경 <span className="faint">{targetSummary(catalog, target)}</span></button>
            {showTarget && <TargetPanel catalog={catalog} target={target} onChange={t => { setTarget(t); touch(); }} onClose={() => setShowTarget(false)} />}
          </div>
        </div>
        {note && <p className="cs-note">{note}</p>}

        <div className="cs-body">
          <ConditionTree conditions={catalog.conditions} picked={picked} onPick={pickTree}
            onAdd={id => addItem(id, defaultParams(conds[id]))} full={items.length >= MAX_ITEMS} />
          <div className="cs-right">
            <ConditionSetup cond={editingCond} params={setup || (editingCond ? defaultParams(editingCond) : null)}
              onChange={setSetup}
              onAdd={() => addItem(picked, structuredClone(setup || defaultParams(editingCond)))}
              onUpdate={() => updateItem(selected, structuredClone(setup))}
              editingTag={selected != null && items[selected]?.id === picked ? tagOf(selected) : null}
              full={items.length >= MAX_ITEMS} />
            <ConditionList items={items} conds={conds} selected={selected} onSelect={selectRow} onToggle={toggleOn}
              onMove={move} onRemove={remove} onClear={clearAll} onAgoAll={agoAll} />
            <ExpressionEditor value={expression} manual={manual} enabledTags={enabledTags} onChange={editExpr}
              onAuto={() => { setManual(false); touch(); }} />
          </div>
        </div>

        <div className="cs-run">
          <div className="seg" role="group" aria-label="검색 범위">
            <button aria-pressed={mode === "all"} onClick={() => setMode("all")}>전체검색</button>
            <button aria-pressed={mode === "within"} onClick={() => setMode("within")} disabled={!canWithin}
              title={canWithin ? `직전 결과 ${prev.results.length}종목 안에서${prev.count > prev.results.length ? ` (전체 ${prev.count}종목 중 거래대금 상위 ${prev.results.length}종목만)` : ""}` : "먼저 한 번 검색하세요"}>결과내검색</button>
          </div>
          <label className="sp-sort" title="과거 시점으로 검색해 그 뒤 수익률을 본다 (HTS 성과검증)">
            검색 시점
            <select value={shift} onChange={e => setShift(Number(e.target.value))}>
              {catalog.shifts.map(s => <option key={s} value={s}>{s ? `${SHIFT_LABEL(s)} (성과검증)` : SHIFT_LABEL(s)}</option>)}
            </select>
          </label>
          {mode === "within" && canWithin && prev.count > prev.results.length && (
            <span className="cs-run-msg bad" title="결과내검색 대상은 1000종목까지">직전 {prev.count.toLocaleString("ko-KR")}종목 중 상위 {prev.results.length}종목 안에서만</span>
          )}
          <span className="cs-run-msg">{blocked ? <span className="bad">{itemError ? `조건 오류: ${itemError}` : exprError}</span> : <code className="expr">{expression}</code>}</span>
          <span className="spacer" />
          <button className="primary cs-go" onClick={search} disabled={!!blocked || run.busy}>{run.busy ? "검색 중…" : "검색"}</button>
        </div>
      </section>

      <section className="card cs-results" aria-label="검색 결과">
        <div className="scan-head">
          <div className="sh-title">
            <h2>검색결과</h2>
            {run.result && <span className="sh-count"><b>{run.result.count.toLocaleString("ko-KR")}</b>종목{run.result.count > run.result.results.length ? ` (상위 ${run.result.results.length})` : ""}{run.result.universe ? ` · 결과내 ${run.result.universe}종목 중` : ""}</span>}
          </div>
          <span className="spacer" />
          {run.result && (
            <span className="sh-basis">
              {ymd(run.result.trade_date)} 종가 기준{run.result.shift ? ` (${run.result.shift}영업일 전)` : ""} · {targetSummary(catalog, target)}{run.ms ? ` · ${(run.ms / 1000).toFixed(1)}초` : ""}
            </span>
          )}
          <button className="primary" disabled={!question} onClick={() => onAsk(question)} title={run.result?.shift ? "성과검증 결과는 넘기지 않는다" : ""}>에이전트에게 분석 요청</button>
        </div>
        {run.result && (
          <div className="scan-crit">
            <code className="expr">{run.result.expression}</code>
            {run.result.used.filter(u => u.on).map(u => <span key={u.tag} className="chip"><b>{u.tag}</b>{u.text}</span>)}
          </div>
        )}
        {run.error && <div className="scan-msg bad">{run.error}</div>}
        {run.busy && <div className="scan-msg"><span className="spin" /> 검색 중… (250봉 신고가·고가 대비 조건은 10초 남짓)</div>}
        {!run.result && !run.busy && !run.error && (
          <div className="scan-empty">
            <p className="wt">조건식을 만들고 [검색]</p>
            <p className="wd">결과 행을 누르면 차트가 열린다. 검색 시점을 과거로 두면 그때 걸린 종목이 이후 얼마나 움직였는지(성과검증) 본다.</p>
          </div>
        )}
        {run.result && !run.busy && <ConditionResults result={run.result} onOpenChart={onOpenChart} />}
      </section>
    </div>
  );
}

