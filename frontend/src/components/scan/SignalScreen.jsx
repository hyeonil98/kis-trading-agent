import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api.js";
import { deleteCondition, loadSaved, renameCondition, saveCondition } from "../../lib/condition.js";
import { questionFor, ymd } from "../../lib/scan.js";
import {
  defaultParams, encodeSignals, fromSavedSignals, MAX_SIGNALS, requestError, SIGNAL_SAVED_KEY, toRequestSignal,
} from "../../lib/signal.js";
import ConditionTree from "./ConditionTree.jsx";
import SignalList from "./SignalList.jsx";
import SignalResults from "./SignalResults.jsx";
import SignalSetup from "./SignalSetup.jsx";
import TargetPanel, { targetSummary } from "./TargetPanel.jsx";

const DRAFT_KEY = "hts.sig.draft";
const KEY = SIGNAL_SAVED_KEY;

function loadDraft() {
  try {
    const d = JSON.parse(localStorage.getItem(DRAFT_KEY) || "null");
    return d && Array.isArray(d.items) ? d : null;
  } catch {
    return null;
  }
}

/** 신호검색 — 신호 트리 · 변수 설정 · 신호 목록(발생 횟수·제외) · 봉 범위·기준봉·하나라도/모두 · 결과 · 차트 화살표 */
export default function SignalScreen({ catalog, onOpenChart, onAsk }) {
  const sigs = useMemo(() => Object.fromEntries(catalog.signals.map(s => [s.id, s])), [catalog]);
  const tree = useMemo(() => catalog.signals.map(s => ({ ...s, sentence: s.name })), [catalog]);
  const draft = useMemo(loadDraft, []);
  const first = catalog.signal_presets[0];
  const [items, setItems] = useState(() => fromSavedSignals(draft?.items ?? first.signals, sigs));
  const [window_, setWindow] = useState(draft?.window ?? first.window);
  const [ago, setAgo] = useState(draft?.ago ?? 0);
  const [mode, setMode] = useState(draft?.mode ?? first.mode);
  const [target, setTarget] = useState(draft?.target ?? { market: "ALL", excludes: [...catalog.default_excludes] });
  const [name, setName] = useState(draft?.name ?? "");
  const [loaded, setLoaded] = useState(draft?.loaded ?? "");
  const [dirty, setDirty] = useState(draft?.dirty ?? false);
  const [saved, setSaved] = useState(() => loadSaved(localStorage, KEY));
  const [note, setNote] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [showTarget, setShowTarget] = useState(false);
  const [picked, setPicked] = useState(null);
  const [selected, setSelected] = useState(null);
  const [setup, setSetup] = useState(null);
  const [run, setRun] = useState({ busy: false });
  const t0 = useRef(0);

  const live = items.filter(it => it.on !== false);
  const error = requestError(items, sigs, window_);
  const request = () => live.map(it => toRequestSignal(it, sigs[it.id]));

  useEffect(() => {
    localStorage.setItem(DRAFT_KEY, JSON.stringify({
      items: items.map(it => ({ ...toRequestSignal(it, sigs[it.id]), on: it.on !== false })), window: window_, ago, mode, target, name, loaded, dirty,
    }));
  }, [items, window_, ago, mode, target, name, loaded, dirty, sigs]);

  const touch = () => { setDirty(true); setNote(""); };

  function add(id, params) {
    if (items.length >= MAX_SIGNALS) return;
    setItems(list => [...list, { id, params, min_count: 1, exclude: false, on: true }]);
    setSelected(items.length);
    touch();
  }
  function change(i, patch) { setItems(list => list.map((it, k) => (k === i ? { ...it, ...patch } : it))); touch(); }
  function move(i, d) {
    const j = i + d;
    if (j < 0 || j >= items.length) return;
    setItems(list => { const n = [...list]; [n[i], n[j]] = [n[j], n[i]]; return n; });
    setSelected(j);
    touch();
  }
  function remove(i) { setItems(list => list.filter((_, k) => k !== i)); setSelected(null); setSetup(null); touch(); }
  function selectRow(i) { setSelected(i); setPicked(items[i].id); setSetup(structuredClone(items[i].params)); }
  function pickTree(id) { setPicked(id); setSelected(null); setSetup(defaultParams(sigs[id])); }

  function load(key) {
    if (!key) return;
    const [kind, ...rest] = key.split(":");
    const nm = rest.join(":");
    const src = kind === "p" ? catalog.signal_presets.find(p => p.name === nm) : saved.find(s => s.name === nm);
    if (!src) return;
    setItems(fromSavedSignals(kind === "p" ? src.signals : src.items, sigs));
    if (src.window) setWindow(src.window);
    if (src.mode) setMode(src.mode);
    setAgo(src.ago ?? 0);
    if (src.target) setTarget(src.target);
    setName(src.name);
    setLoaded(kind === "s" ? src.name : "");
    setDirty(false);
    setSelected(null); setSetup(null); setPicked(null); setConfirmDelete(false);
    setNote(kind === "p" ? `추천 신호 세트 "${src.name}" — 저장하면 내 신호 세트가 된다` : `"${src.name}" 을 불러왔다`);
  }
  function save() {
    try {
      const nm = name.trim();
      const existed = saved.some(s => s.name === nm) && nm !== loaded;
      const entry = { name, items: items.map(it => ({ ...toRequestSignal(it, sigs[it.id]), on: it.on !== false })), window: window_, ago, mode, target };
      setSaved(saveCondition(localStorage, entry, KEY));
      setLoaded(nm); setName(nm); setDirty(false);
      setNote(existed ? `"${nm}" 을 덮어썼다` : `"${nm}" 저장됨 (이 브라우저) · 차트 화면의 [신호 세트]에서도 고를 수 있다`);
    } catch (e) { setNote(e.message); }
  }
  function rename() {
    try { setSaved(renameCondition(localStorage, loaded, name, KEY)); setLoaded(name.trim()); setNote(`이름을 "${name.trim()}" 으로 바꿨다`); } catch (e) { setNote(e.message); }
  }
  function remove_() {
    if (!confirmDelete) { setConfirmDelete(true); return; }
    setSaved(deleteCondition(localStorage, loaded, KEY));
    setNote(`"${loaded}" 삭제됨`); setLoaded(""); setConfirmDelete(false);
  }
  function fresh() {
    setItems([]); setName(""); setLoaded(""); setDirty(false); setPicked(null); setSetup(null); setSelected(null); setConfirmDelete(false);
    setNote("새 신호 세트");
  }

  async function search() {
    if (error || run.busy) return;
    const body = { signals: request(), window: window_, ago, mode, target, limit: 1000 };
    setRun(r => ({ ...r, busy: true, error: "" }));
    t0.current = performance.now();
    try {
      const result = await api.scan.signals(body);
      const shown = live.filter(it => !it.exclude).map(it => ({ id: it.id, params: toRequestSignal(it, sigs[it.id]).params }));
      setRun({ busy: false, result, ms: performance.now() - t0.current, sig: encodeSignals(shown) });
    } catch (e) {
      setRun(r => ({ ...r, busy: false, error: e.message }));
    }
  }

  const sig = picked ? sigs[picked] : null;
  const res = run.result;
  const criteria = res ? `${res.window}봉 이내 ${res.mode === "all" ? "모두" : "하나라도"} 발생 — ${res.stats.map(s => `${s.exclude ? "제외 " : ""}${s.name}${s.min_count > 1 ? ` ${s.min_count}회↑` : ""}`).join(" · ")}` : "";
  const question = res ? questionFor(res, { title: "신호검색", criteria }) : "";
  const saveLabel = loaded && name.trim() && name.trim() !== loaded ? "다른 이름으로 저장" : "저장";

  return (
    <div className="cscreen">
      <section className="card cs-main" aria-label="신호검색">
        <div className="cs-toolbar">
          <select aria-label="신호 세트 불러오기" value="" onChange={e => load(e.target.value)}>
            <option value="">신호 세트 불러오기…</option>
            <optgroup label="내 신호 세트">
              {saved.length ? saved.map(s => <option key={s.name} value={`s:${s.name}`}>{s.name}</option>) : <option disabled>(저장한 신호 세트 없음)</option>}
            </optgroup>
            <optgroup label="추천 신호 세트">
              {catalog.signal_presets.map(p => <option key={p.name} value={`p:${p.name}`}>{p.name}</option>)}
            </optgroup>
          </select>
          <input type="text" className="cs-name" aria-label="신호 세트 이름" placeholder="새 신호 세트" maxLength={40} value={name}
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
          <ConditionTree conditions={tree} picked={picked} onPick={pickTree} onAdd={id => add(id, defaultParams(sigs[id]))}
            full={items.length >= MAX_SIGNALS} placeholder="신호 찾기 (예: 골든, 장악형)" />
          <div className="cs-right">
            <SignalSetup sig={sig} params={setup || (sig ? defaultParams(sig) : null)} onChange={setSetup}
              onAdd={() => add(picked, structuredClone(setup || defaultParams(sig)))}
              onUpdate={() => { change(selected, { params: structuredClone(setup) }); }}
              editingNo={selected != null && items[selected]?.id === picked ? selected + 1 : null}
              full={items.length >= MAX_SIGNALS} />
            <SignalList items={items} sigs={sigs} selected={selected} onSelect={selectRow} onChange={change}
              onMove={move} onRemove={remove} onClear={() => { setItems([]); setSelected(null); touch(); }} />
          </div>
        </div>

        <div className="cs-run">
          <label className="sp-sort" title="검색 기준 봉 (0 = 최근 거래일)">
            검색 기준
            <select value={ago} onChange={e => { setAgo(Number(e.target.value)); touch(); }}>
              {Array.from({ length: catalog.signal_limits.ago + 1 }, (_, n) => <option key={n} value={n}>{n}봉전</option>)}
            </select>
          </label>
          <label className="sp-sort" title="기준봉부터 N봉 안에 발생">
            봉 범위
            <select value={window_} onChange={e => { setWindow(Number(e.target.value)); touch(); }}>
              {catalog.windows.map(w => <option key={w} value={w}>{w === 1 ? "기준봉만" : `${w}봉 이내`}</option>)}
            </select>
          </label>
          <div className="seg" role="group" aria-label="신호 조합">
            <button aria-pressed={mode === "any"} onClick={() => { setMode("any"); touch(); }} title="신호 중 하나라도 (OR)">하나라도</button>
            <button aria-pressed={mode === "all"} onClick={() => { setMode("all"); touch(); }} title="신호가 모두 (AND)">모두</button>
          </div>
          <span className="cs-run-msg">{error ? <span className="bad">{error}</span> : (
            <span className="faint">{live.filter(it => !it.exclude).length}개 신호 {mode === "all" ? "모두" : "중 하나라도"} {window_ === 1 ? "기준봉에" : `${window_}봉 안에`} 발생{live.some(it => it.exclude) ? ` · ${live.filter(it => it.exclude).length}개 제외` : ""}</span>
          )}</span>
          <span className="spacer" />
          <button className="primary cs-go" onClick={search} disabled={!!error || run.busy}>{run.busy ? "검색 중…" : "검색"}</button>
        </div>
      </section>

      <section className="card cs-results" aria-label="신호검색 결과">
        <div className="scan-head">
          <div className="sh-title">
            <h2>검색결과</h2>
            {res && <span className="sh-count"><b>{res.count.toLocaleString("ko-KR")}</b>종목{res.count > res.results.length ? ` (상위 ${res.results.length})` : ""}</span>}
          </div>
          <span className="spacer" />
          {res && (
            <span className="sh-basis">
              {res.window > 1 ? `${ymd(res.from_date)} ~ ` : ""}{ymd(res.trade_date)}{res.ago ? ` (${res.ago}봉전 기준)` : ""} · {targetSummary(catalog, target)}{run.ms ? ` · ${(run.ms / 1000).toFixed(1)}초` : ""}
            </span>
          )}
          <button className="primary" disabled={!question} onClick={() => onAsk(question)}>에이전트에게 분석 요청</button>
        </div>
        {run.error && <div className="scan-msg bad">{run.error}</div>}
        {run.busy && <div className="scan-msg"><span className="spin" /> 검색 중… (250일 신고가는 처음 한 번 10초 남짓)</div>}
        {!res && !run.busy && !run.error && (
          <div className="scan-empty">
            <p className="wt">신호를 고르고 [검색]</p>
            <p className="wd">결과 행을 누르면 차트가 열리고 신호가 난 봉에 화살표(▲ 매수 · ▼ 매도)가 그려진다. 신호별 통계의 "발생 후"는 발생일 종가 → 최근 종가.</p>
          </div>
        )}
        {res && !run.busy && <SignalResults result={res} onOpenChart={t => onOpenChart(t, "D", run.sig)} />}
        {res && !run.busy && <p className="pf-note sr-foot">발생 후 수익률은 거래비용·슬리피지 제외, 신호가 난 날 종가에 샀다고 보고 최근 종가로 평가. 과거 결과가 미래를 보장하지 않는다.</p>}
      </section>
    </div>
  );
}
