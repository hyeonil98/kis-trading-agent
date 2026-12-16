import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import Header, { OrderBanner } from "./components/Header.jsx";
import { BalanceCard, LimitsCard, RecordsCard } from "./components/Side.jsx";
import { AgentTurn, UserTurn } from "./components/Turn.jsx";
import Welcome from "./components/Welcome.jsx";
import ChartView from "./components/hts/ChartView.jsx";
import ScanView from "./components/scan/ScanView.jsx";
import { chartHash, parseRoute, scanHash } from "./lib/route.js";
import { hhmmss } from "./lib/format.js";
import { applyEvent, finishTurn, newAgentTurn } from "./lib/turn.js";

/* 피드 바닥에서 이 정도 안쪽이면 "바닥에 붙어 있다"고 본다 */
const STICK_PX = 80;
const THEMES = ["auto", "light", "dark"];

function applyTheme(next) {
  if (next === "auto") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.dataset.theme = next;
  localStorage.setItem("theme", next);
}

export default function App() {
  const [status, setStatus] = useState(null);
  const [balance, setBalance] = useState(null);
  const [balStamp, setBalStamp] = useState("");
  const [journal, setJournal] = useState(null);
  const [provider, setProvider] = useState("");
  const [steps, setSteps] = useState("10");
  const [q, setQ] = useState("");
  const [turns, setTurns] = useState([]);
  const [busyNote, setBusyNote] = useState("대기");
  const [now, setNow] = useState(Date.now());
  const [theme, setTheme] = useState(() => localStorage.getItem("theme") || "auto");
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));

  useEffect(() => {
    const on = () => setRoute(parseRoute(window.location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);

  // 대화로 갔다가 "차트" 탭을 누르면 보던 종목·주기로 돌아온다
  const lastChart = useRef({ ticker: "", period: "D", sig: "" });
  if (route.view === "chart" && route.ticker) lastChart.current = { ticker: route.ticker, period: route.period, sig: route.sig || "" };
  const lastScan = useRef("conditions");
  if (route.view === "scan") lastScan.current = route.tab;

  const go = useCallback(hash => { if (window.location.hash !== hash) window.location.hash = hash; }, []);
  const openChart = useCallback((ticker, period = "D", sig = "") => go(chartHash(ticker, period, sig)), [go]);
  const [running, setRunning] = useState(false);
  const abortRef = useRef(null);
  const feedRef = useRef(null);
  const inputRef = useRef(null);
  const composerRef = useRef(null);
  // 사용자가 위로 올려 읽는 중이면 새 내용이 와도 끌어내리지 않는다
  const stickRef = useRef(true);
  const [showJump, setShowJump] = useState(false);

  useEffect(() => applyTheme(theme), [theme]);

  const loadStatus = useCallback(async () => {
    try {
      const s = await api.status();
      setStatus(s);
      setProvider(p => p || s.llm.provider);
    } catch (e) {
      setBusyNote(`API 연결 실패: ${e.message}`);
    }
  }, []);
  const loadBalance = useCallback(async () => {
    try { setBalance(await api.balance()); setBalStamp(hhmmss()); }
    catch (e) { setBalance({ error: `잔고 조회 실패: ${e.message}` }); }
  }, []);
  const loadJournal = useCallback(async () => {
    try { setJournal(await api.journal()); } catch { setJournal({ error: true, count: 0, rows: [] }); }
  }, []);

  useEffect(() => {
    loadStatus().then(loadBalance).then(loadJournal);
    const id = setInterval(() => { if (!abortRef.current) loadStatus(); }, 60000);
    return () => clearInterval(id);
  }, [loadStatus, loadBalance, loadJournal]);

  // 실행 중에는 경과 시간을 0.1초 단위로 갱신한다
  useEffect(() => {
    if (!running) return undefined;
    const id = setInterval(() => setNow(Date.now()), 100);
    return () => clearInterval(id);
  }, [running]);

  // 새 내용이 오면 — 바닥에 붙어 있을 때만 — 맨 아래로
  useEffect(() => {
    const f = feedRef.current;
    if (!f) return;
    if (stickRef.current) f.scrollTop = f.scrollHeight;
    else setShowJump(true);
  }, [turns]);

  // 차트는 React 렌더 뒤 한 프레임 늦게 그려진다(SVG 크기 측정). 내용이 자라면 — 바닥에
  // 붙어 있을 때만 — 다시 바닥으로. turns 의존 효과만으로는 이 늦은 성장을 놓친다.
  useEffect(() => {
    const f = feedRef.current;
    if (!f || !window.MutationObserver) return undefined;
    let raf = 0;
    const mo = new MutationObserver(() => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => { if (stickRef.current) f.scrollTop = f.scrollHeight; });
    });
    mo.observe(f, { childList: true, subtree: true, characterData: true });
    f.scrollTop = f.scrollHeight;  // 차트 화면에서 돌아오면 피드가 새로 붙는다 — 최신 위치로
    return () => { mo.disconnect(); cancelAnimationFrame(raf); };
  }, [route.view]);

  function onFeedScroll() {
    const f = feedRef.current;
    const atBottom = f.scrollHeight - f.scrollTop - f.clientHeight < STICK_PX;
    stickRef.current = atBottom;
    if (atBottom) setShowJump(false);
  }

  function jumpToLatest() {
    const f = feedRef.current;
    stickRef.current = true;
    setShowJump(false);
    f.scrollTo({ top: f.scrollHeight, behavior: "smooth" });
  }

  // 입력창은 내용만큼 늘어난다 (최대 높이는 CSS). "최신으로" 버튼 위치는 입력부 높이를 따른다.
  useEffect(() => {
    const ta = inputRef.current;
    if (ta) { ta.style.height = "auto"; ta.style.height = ta.scrollHeight + 2 + "px"; }
    const c = composerRef.current;
    if (c) c.parentElement.style.setProperty("--composer-h", c.offsetHeight + "px");
  }, [q]);

  // 차트 화면의 "에이전트에게 분석 요청": 대화로 돌아가 질문을 채운다 (보내는 것은 사람이)
  function askFromChart(text) {
    setQ(text);
    go("#/");
    // 대화 화면이 다시 그려진 뒤에 포커스 (hashchange → 렌더가 비동기)
    setTimeout(() => {
      const ta = inputRef.current;
      ta?.focus();
      ta?.setSelectionRange(text.length, text.length);
    }, 50);
  }

  function pick(text) {
    setQ(text);
    requestAnimationFrame(() => {
      const ta = inputRef.current;
      ta?.focus();
      ta?.setSelectionRange(text.length, text.length);
    });
  }

  const updateTurn = (id, fn) => setTurns(ts => ts.map(t => (t.id === id ? fn(t) : t)));

  async function ask() {
    const text = q.trim();
    if (!text || abortRef.current) return;
    const t0 = Date.now();
    const id = `t${t0}`;
    setTurns(ts => [...ts, { id: `u${t0}`, role: "user", text, stamp: hhmmss() }, newAgentTurn(id, hhmmss(), t0)]);
    setQ("");
    stickRef.current = true;  // 보낸 직후에는 자기 질문과 답을 따라간다
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setRunning(true);
    setNow(t0);
    try {
      await api.ask({ q: text, provider, maxSteps: steps },
        (name, data) => updateTurn(id, t => applyEvent(t, name, data)), ctrl.signal);
      updateTurn(id, t => (t.endedAt == null ? applyEvent(t, "error", { message: "결과를 받지 못했다" }) : t));
      setBusyNote("대기");
    } catch (e) {
      if (e.name === "AbortError") {
        updateTurn(id, t => finishTurn(t, Date.now()));
        setBusyNote("중단됨");
      } else {
        updateTurn(id, t => applyEvent(t, "error", { message: e.message || "연결이 끊겼다" }));
        setBusyNote("대기");
      }
    } finally {
      abortRef.current = null;
      setRunning(false);
      setNow(Date.now());
      loadJournal(); loadBalance(); loadStatus();
    }
  }

  function stop() {
    abortRef.current?.abort();
  }

  async function reset() {
    if (running) return;
    const r = await api.reset();
    setBusyNote(`문맥 비움 (${r.dropped_messages})`);
    // 지난 대화는 읽을 수 있게 두되, 에이전트가 더는 기억하지 않는다는 걸 피드에 표시한다
    setTurns(t => (t.length && t[t.length - 1].role !== "divider" ? [...t, { id: `div-${Date.now()}`, role: "divider" }] : t));
    loadStatus();
  }

  const elapsed = running && turns.length ? ((now - turns[turns.length - 1].startedAt) / 1000).toFixed(1) + "s" : null;
  const orderKey = status ? (!status.orders_enabled ? "blocked" : (status.dry_run ? "dry" : "live")) : "blocked";

  useEffect(() => { document.body.dataset.orders = orderKey; }, [orderKey]);

  return (
    <div className="app">
      <Header
        status={status}
        provider={provider}
        onProvider={setProvider}
        theme={theme}
        onTheme={() => setTheme(THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length])}
        onReset={reset}
        running={running}
        view={route.view}
        onView={v => go(
          v === "chart" ? chartHash(lastChart.current.ticker, lastChart.current.period, lastChart.current.sig)
            : v === "scan" ? scanHash(lastScan.current) : "#/",
        )}
      />
      <OrderBanner status={status} />

      {route.view === "scan" ? (
        <ScanView
          tab={route.tab}
          onTab={t => go(scanHash(t))}
          onOpenChart={openChart}
          onAsk={askFromChart}
        />
      ) : route.view === "chart" ? (
        <ChartView
          ticker={route.ticker}
          period={route.period}
          sig={route.sig}
          status={status}
          onNavigate={openChart}
          onAsk={askFromChart}
        />
      ) : (
      <div className="layout">
        <div className="main">
          <div className="body scrolly" ref={feedRef} onScroll={onFeedScroll}>
            {turns.length === 0 && <Welcome status={status} onPick={pick} />}
            {turns.map(t => (t.role === "divider"
              ? <div key={t.id} className="ctx-divider" role="separator"><span>문맥 초기화 — 여기부터 새 대화 (위 내용은 에이전트가 기억하지 않는다)</span></div>
              : t.role === "user" ? <UserTurn key={t.id} turn={t} /> : <AgentTurn key={t.id} turn={t} now={now} onOpenChart={openChart} />))}
          </div>

          {showJump && <button className="jump" onClick={jumpToLatest}>↓ 최신으로</button>}

          <div className="composer" ref={composerRef}>
            <div className="row">
              <textarea
                ref={inputRef}
                aria-label="질문"
                rows={2}
                placeholder="예) 삼성전자 지금 들어갈 만한가?"
                value={q}
                onChange={e => setQ(e.target.value)}
                onKeyDown={e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) ask(); }}
              />
              <div className="btns">
                <button className="stop" disabled={!running} onClick={stop}>중단</button>
                <button className="primary" disabled={running || !q.trim()} onClick={ask}>전송</button>
              </div>
            </div>
            <div className="row">
              <select title="최대 턴 수" value={steps} onChange={e => setSteps(e.target.value)}>
                {["6", "10", "16", "24"].map(v => <option key={v} value={v}>최대 {v}턴</option>)}
              </select>
              <span className="meter">{elapsed ? <><b>{elapsed}</b> 경과</> : busyNote}</span>
              <span className="spacer" />
              <span className="faint hide-narrow"><span className="kbd">Ctrl</span>+<span className="kbd">Enter</span> 전송</span>
            </div>
          </div>
        </div>

        <aside className="side">
          <BalanceCard balance={balance} stamp={balStamp} onRefresh={loadBalance} />
          <LimitsCard status={status} />
          <RecordsCard journal={journal} status={status} />
        </aside>
      </div>
      )}
    </div>
  );
}
