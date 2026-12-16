import { ORDER_STATES, orderAside, orderState } from "../lib/orderState.js";

const PROVIDERS = ["claude", "ollama", "mock"];

function Chip({ on, text }) {
  return (
    <span className={"chip" + (on ? " ok" : "")}>
      <span className={"dot " + (on ? "on" : "off")} />
      <span>{text}</span>
    </span>
  );
}

export function providerReady(s, p) {
  if (p === "claude") return !!s?.llm?.anthropic_key;
  if (p === "ollama") return !!s?.llm?.ollama_ready;
  return true;
}

export default function Header({ status, provider, onProvider, theme, onTheme, onReset, running = false, view = "chat", onView }) {
  const s = status;
  const st = s ? ORDER_STATES[orderState(s)] : null;
  const market = s ? (s.market_open ? "장중" : (s.trading_day ? "장 마감" : "휴장일")) : "—";
  const themeIcon = theme === "light" ? "☀" : (theme === "dark" ? "☾" : "◐");
  return (
    <header className="hdr">
      <div className="brand">
        <span className="mark">K</span>
        <span>한국주식 에이전트</span>
        <span className="env">{s?.env ?? "—"}</span>
      </div>
      <nav className="views" aria-label="화면">
        <button aria-current={view === "chat" ? "page" : undefined} onClick={() => onView?.("chat")}>대화</button>
        <button aria-current={view === "chart" ? "page" : undefined} onClick={() => onView?.("chart")}>차트</button>
        <button aria-current={view === "scan" ? "page" : undefined} onClick={() => onView?.("scan")}>검색</button>
      </nav>
      <span className="acct">{s?.account ?? "—"}</span>
      <span className="sep" />
      <Chip on={!!s?.market_open} text={market} />
      <Chip on={!!s?.db_available} text={s ? (s.db_available ? "DB 연결" : "DB 없음") : "DB"} />
      <span className={st ? st.cls : "order-chip blocked"} title="주문 권한은 .env 와 서버 플래그로만 바뀐다">
        <span className="dot" style={{ background: "currentColor" }} />
        <span>{st ? st.label : "—"}</span>
      </span>
      <span className="spacer" />
      <select title="LLM 공급자" value={provider} onChange={e => onProvider(e.target.value)}>
        {PROVIDERS.map(p => (
          <option key={p} value={p} disabled={!providerReady(s, p)}>
            {providerReady(s, p) ? p : `${p} (설정 없음)`}
          </option>
        ))}
      </select>
      <span className="model" title={s?.llm?.base_url || s?.llm?.model}>
        {s ? s.llm.model + (s.llm.provider === "claude" ? ` · ${s.llm.effort}` : "") : "—"}
      </span>
      <button className="icon" title={`테마: ${theme} (클릭하여 변경)`} onClick={onTheme}>{themeIcon}</button>
      <button onClick={onReset} disabled={running} title={running ? "답변이 끝난 뒤에 비울 수 있다" : "에이전트의 대화 기억을 비운다"}>문맥 초기화</button>
    </header>
  );
}

export function OrderBanner({ status }) {
  if (!status) return null;
  const st = ORDER_STATES[orderState(status)];
  return (
    <div
      className={`banner ${st.tone}`}
      role={st.tone === "danger" ? "alert" : "status"}
      style={{ borderRadius: 0, borderWidth: "0 0 1px" }}
    >
      <span className="sym">{st.sym}</span>
      <span>{st.strong && <b>{st.strong}</b>}{st.text}</span>
      <span className="spacer" />
      <span className="aside">{orderAside(status)}</span>
    </div>
  );
}
