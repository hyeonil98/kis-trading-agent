import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api.js";
import { HtsChart, MA_STYLES, barLabel, mergeQuote } from "../../charts/hts.js";
import { loadSaved } from "../../lib/condition.js";
import { hhmmss, num } from "../../lib/format.js";
import { decodeSignals, encodeSignals, SIGNAL_SAVED_KEY } from "../../lib/signal.js";
import { Pct } from "../Num.jsx";
import { InvestorCard, OrderbookCard, QuoteCard } from "./QuotePanel.jsx";
import StockSearch from "./StockSearch.jsx";

const PERIOD_LABEL = { m: "분", D: "일", W: "주", M: "월" };
const DEFAULT_OPTS = { ma: [5, 20, 60, 120], bb: false, volume: true, rsi: true, macd: true };
const RECENT_KEY = "hts.recent";
const OPTS_KEY = "hts.opts";

function loadJSON(key, fallback) {
  try { return { ...fallback, ...JSON.parse(localStorage.getItem(key) || "{}") }; } catch { return fallback; }
}
function loadRecent() {
  try { return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]"); } catch { return []; }
}

/** HTS 형 차트 화면: 종목 검색 · 봉 주기 · 지표 토글 · 확대/이동 캔버스 · 현재가/호가/수급 */
export default function ChartView({ ticker, period, sig = "", status, onNavigate: navigate, onAsk }) {
  // 종목·주기를 바꿔도 신호 표시는 남는다 (HTS 종합차트처럼 차트에 걸어 둔 신호)
  const onNavigate = useCallback((t, p) => navigate(t, p, sig), [navigate, sig]);
  const canvasRef = useRef(null);
  const chartRef = useRef(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [snap, setSnap] = useState(null);
  const [snapStamp, setSnapStamp] = useState("");
  const [opts, setOpts] = useState(() => loadJSON(OPTS_KEY, DEFAULT_OPTS));
  const [recent, setRecent] = useState(loadRecent);
  const live = !!status?.market_open;
  const signals = useMemo(() => decodeSignals(sig), [sig]);
  const [marks, setMarks] = useState(null);       // { marks, signals, error }
  const [sets, setSets] = useState(null);         // 신호 세트 고르기 (추천 + 내 신호 세트)

  // 엔진은 한 번 만든다
  useEffect(() => {
    const chart = new HtsChart(canvasRef.current);
    chartRef.current = chart;
    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(canvasRef.current);
    // 테마가 바뀌면 토큰을 다시 읽어 그린다
    const mo = new MutationObserver(() => chart.request());
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onMq = () => chart.request();
    mq.addEventListener("change", onMq);
    // 캔버스 글자는 그릴 때의 글꼴로 굳는다 — 동봉 글꼴(Pretendard)이 늦게 오면 다시 그린다
    document.fonts?.ready.then(() => chart.request());
    return () => { ro.disconnect(); mo.disconnect(); mq.removeEventListener("change", onMq); chart.destroy(); };
  }, []);

  useEffect(() => {
    chartRef.current?.setOptions(opts);
    localStorage.setItem(OPTS_KEY, JSON.stringify(opts));
  }, [opts]);

  const loadCandles = useCallback(async (keepView = false) => {
    if (!ticker) return;
    if (!keepView) setLoading(true);
    try {
      const d = await api.market.candles(ticker, period, period === "D" ? 500 : 250);
      setData(d); setError("");
      if (!keepView) {
        const entry = { ticker: d.ticker, name: d.name };
        setRecent(prev => {
          const next = [entry, ...prev.filter(r => r.ticker !== d.ticker)].slice(0, 8);
          localStorage.setItem(RECENT_KEY, JSON.stringify(next));
          return next;
        });
      }
    } catch (e) {
      if (!keepView) { setData(null); chartRef.current?.setData([], period); prevKey.current = ""; }
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [ticker, period]);

  const loadSnap = useCallback(async () => {
    if (!ticker) return;
    try { setSnap(await api.market.snapshot(ticker)); setSnapStamp(hhmmss()); } catch (e) { setSnap({ errors: { all: e.message } }); }
  }, [ticker]);

  useEffect(() => { setSnap(null); setData(null); loadCandles(false); loadSnap(); }, [loadCandles, loadSnap]);

  // 신호 화살표 — DB 일봉 기준이라 일봉에서만
  useEffect(() => {
    // 종목을 바꾸면 이전 종목의 화살표를 바로 지운다 (새 봉이 신호보다 먼저 오면 날짜만 맞춰 잘못 그려진다)
    setMarks(null);
    chartRef.current?.setMarks([]);
    if (!ticker || !signals || period !== "D") return undefined;
    let off = false;
    api.scan.signalMarks({ ticker, signals, days: 500 })
      .then(r => { if (!off) { setMarks(r); chartRef.current?.setMarks(r.marks); } })
      .catch(e => { if (!off) { setMarks({ error: e.message, marks: [], signals: [] }); chartRef.current?.setMarks([]); } });
    return () => { off = true; };
  }, [ticker, period, signals]);

  // 추천 세트는 한 번 받아 두고, 내 신호 세트는 고를 때마다 다시 읽는다 (다른 탭에서 저장했을 수 있다)
  useEffect(() => {
    let off = false;
    api.scan.catalog()
      .then(cat => { if (!off) setSets({ presets: cat.signal_presets || [], saved: loadSaved(localStorage, SIGNAL_SAVED_KEY) }); })
      .catch(() => { if (!off) setSets({ presets: [], saved: loadSaved(localStorage, SIGNAL_SAVED_KEY) }); });
    return () => { off = true; };
  }, []);
  const openSets = () => setSets(s => (s ? { ...s, saved: loadSaved(localStorage, SIGNAL_SAVED_KEY) } : s));
  function applySet(key) {
    if (!key || !sets) return;
    if (key === "off") { navigate(ticker, period, ""); return; }
    const [kind, ...rest] = key.split(":");
    const nm = rest.join(":");
    const src = kind === "p" ? sets.presets.find(x => x.name === nm) : sets.saved.find(x => x.name === nm);
    const list = (kind === "p" ? src?.signals : src?.items)?.filter(x => !x.exclude && x.on !== false);
    if (list?.length) navigate(ticker, period, encodeSignals(list));
  }
  const markCount = useMemo(() => {
    const out = {};
    for (const m of marks?.marks || []) out[m.i] = (out[m.i] || 0) + 1;
    return out;
  }, [marks]);

  // 차트에 넘기는 봉 = 받은 봉 + (일봉이면) 현재가로 만든 오늘 봉. 시세가 갱신될 때마다 마지막 봉만 바뀐다.
  const quote = snap?.quote;
  const shown = useMemo(() => (data ? mergeQuote(data.candles, quote, period) : null), [data, quote, period]);
  const viewKey = data ? `${data.ticker}:${period}:${data.count}` : "";
  const prevKey = useRef("");
  useEffect(() => {
    if (!shown) return;
    const same = prevKey.current === viewKey;
    chartRef.current?.setData(shown, period, { keepView: same });
    prevKey.current = viewKey;
  }, [shown, period, viewKey]);

  // 장중에만 갱신: 현재가·호가 5초, 분봉 30초. 장 마감 뒤에는 부르지 않는다 (KIS 호출 낭비).
  useEffect(() => {
    if (!live || !ticker) return undefined;
    const a = setInterval(loadSnap, 5000);
    const b = period === "m" ? setInterval(() => loadCandles(true), 30000) : null;
    return () => { clearInterval(a); if (b) clearInterval(b); };
  }, [live, ticker, period, loadSnap, loadCandles]);

  const toggleMa = n => setOpts(o => ({ ...o, ma: o.ma.includes(n) ? o.ma.filter(x => x !== n) : [...o.ma, n].sort((a, b) => a - b) }));
  const toggle = k => setOpts(o => ({ ...o, [k]: !o[k] }));
  const q = quote;
  const name = q?.name || data?.name || recent.find(r => r.ticker === ticker)?.name || "";
  const last = shown?.at(-1);

  return (
    <div className="layout hts">
      <div className="main">
        <div className="hts-bar">
          <StockSearch onPick={t => onNavigate(t, period)} autoFocus={!ticker} />
          {ticker && (
            <div className="hts-id">
              <span className="hn">{name || ticker}</span>
              <span className="hc">{ticker}</span>
              {q?.market_name && <span className="hm">{q.market_name}</span>}
              {q ? (
                <span className={"hp " + (q.change > 0 ? "up" : q.change < 0 ? "down" : "")}>
                  {num(q.price)} <Pct value={q.change_pct} />
                </span>
              ) : last && <span className="hp">{num(last.close)}</span>}
            </div>
          )}
          <span className="spacer" />
          <div className="seg" role="group" aria-label="봉 주기">
            {["m", "D", "W", "M"].map(p => (
              <button key={p} aria-pressed={period === p} onClick={() => onNavigate(ticker, p)} disabled={!ticker}>
                {PERIOD_LABEL[p]}
              </button>
            ))}
          </div>
        </div>

        <div className="hts-bar sub">
          <div className="seg" role="group" aria-label="이동평균">
            {MA_STYLES.map(s => (
              <button key={s.n} aria-pressed={opts.ma.includes(s.n)} onClick={() => toggleMa(s.n)} title={`이동평균 ${s.n}`}>
                <svg width="14" height="6" aria-hidden="true"><line x1="0" y1="3" x2="14" y2="3" className={"ma-sw ma" + s.n} /></svg>
                {s.n}
              </button>
            ))}
            <button aria-pressed={opts.bb} onClick={() => toggle("bb")} title="볼린저 밴드 (20, 2)">BB</button>
          </div>
          <div className="seg" role="group" aria-label="보조지표">
            {[["volume", "거래량"], ["rsi", "RSI"], ["macd", "MACD"]].map(([k, label]) => (
              <button key={k} aria-pressed={opts[k]} onClick={() => toggle(k)}>{label}</button>
            ))}
          </div>
          <span className="spacer" />
          <button onClick={() => chartRef.current?.resetView()} disabled={!data} title="최근 구간으로 (더블클릭·Esc 와 같다)">처음으로</button>
          <button
            className="primary"
            disabled={!ticker}
            onClick={() => onAsk(`${name ? `${name}(${ticker})` : ticker} ${PERIOD_LABEL[period]}봉 차트 흐름을 분석해줘. 추세, 지지·저항, 보조지표(RSI·MACD) 신호를 근거와 함께`)}
          >에이전트에게 분석 요청</button>
        </div>

        {(signals || ticker) && (
          <div className="hts-bar sig" aria-label="신호 표시">
            <span className="hs-k">신호</span>
            {signals ? (
              period !== "D" ? <span className="faint">신호 화살표는 일봉에서만 (DB 일 배치)</span>
                : marks?.error ? <span className="bad">{marks.error}</span>
                : !marks ? <span className="faint"><span className="spin" /> 신호 계산 중…</span>
                : marks.signals.map(s => (
                  <span key={s.i} className={"hs-sig " + s.side} title={`최근 500봉 중 ${markCount[s.i] || 0}번 발생`}>
                    <span className="hs-ico" aria-hidden="true">{s.side === "buy" ? "▲" : s.side === "sell" ? "▼" : "◆"}</span>
                    {s.name} <b>{markCount[s.i] || 0}</b>
                  </span>
                ))
            ) : <span className="faint hide-narrow">신호검색 결과에서 종목을 열거나, 신호 세트를 고르면 발생한 봉에 화살표가 그려진다</span>}
            <span className="spacer" />
            <select aria-label="신호 세트 고르기" value="" onFocus={openSets} onMouseDown={openSets} onChange={e => applySet(e.target.value)} disabled={!ticker}>
              <option value="">신호 세트…</option>
              {signals && <option value="off">신호 끄기</option>}
              {sets?.saved.length > 0 && (
                <optgroup label="내 신호 세트">{sets.saved.map(x => <option key={x.name} value={`s:${x.name}`}>{x.name}</option>)}</optgroup>
              )}
              {sets?.presets.length > 0 && (
                <optgroup label="추천 신호 세트">{sets.presets.map(x => <option key={x.name} value={`p:${x.name}`}>{x.name}</option>)}</optgroup>
              )}
            </select>
            {signals && <button onClick={() => navigate(ticker, period, "")}>끄기</button>}
          </div>
        )}

        <div className="hts-canvas">
          <canvas
            ref={canvasRef}
            tabIndex={0}
            role="img"
            aria-label={ticker ? `${name || ticker} ${PERIOD_LABEL[period]}봉 차트. 휠로 확대, 드래그로 이동, 화살표 키로 한 봉씩 이동` : "종목을 고르면 차트가 나온다"}
          />
          {!ticker && (
            <div className="hts-empty">
              <p className="wt">차트로 볼 종목을 고르세요</p>
              <p className="wd">위 검색창에 종목명이나 6자리 코드를 입력합니다.</p>
              {recent.length > 0 && (
                <div className="hts-recent">
                  {recent.map(r => (
                    <button key={r.ticker} className="hint" onClick={() => onNavigate(r.ticker, period)}>
                      {r.name || r.ticker} <span className="faint">{r.ticker}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
          {ticker && loading && <div className="hts-over"><span className="spin" /> 불러오는 중…</div>}
          {ticker && !loading && error && <div className="hts-over bad">{error}</div>}
        </div>

        <div className="hts-foot">
          <span><span className="kbd">휠</span> 확대·축소 · <span className="kbd">드래그</span> 이동 · <span className="kbd">더블클릭</span> 처음으로 · <span className="kbd">←</span><span className="kbd">→</span> 한 봉</span>
          <span className="spacer" />
          {data && <span>{data.source} · {data.count}봉 · {live ? "장중 자동 갱신" : "장 마감 (갱신 없음)"}</span>}
        </div>

        {shown?.length > 0 && (
          <details className="hts-table">
            <summary>데이터 표 (최근 30봉)</summary>
            <div className="tbl"><table>
              <thead><tr><th>일시</th><th className="num">시가</th><th className="num">고가</th><th className="num">저가</th><th className="num">종가</th><th className="num">거래량</th></tr></thead>
              <tbody>
                {shown.slice(-30).reverse().map(c => (
                  <tr key={c.date + (c.time || "")}>
                    <td>{barLabel(c, period, true)}</td>
                    <td className="num">{num(c.open)}</td><td className="num">{num(c.high)}</td>
                    <td className="num">{num(c.low)}</td><td className="num">{num(c.close)}</td>
                    <td className="num">{num(c.volume)}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          </details>
        )}
      </div>

      <aside className="side">
        {ticker ? (
          <>
            <QuoteCard quote={q} error={snap?.errors?.quote || snap?.errors?.all} stamp={snapStamp} />
            <OrderbookCard book={snap?.orderbook} error={snap?.errors?.orderbook || snap?.errors?.all} prevClose={q?.prev_close} />
            <InvestorCard investor={snap?.investor} error={snap?.errors?.investor || snap?.errors?.all} />
          </>
        ) : (
          <section className="card"><h2>현재가</h2><div className="cbody"><span className="faint">종목을 고르면 현재가·호가·수급이 여기에 나온다.</span></div></section>
        )}
      </aside>
    </div>
  );
}
