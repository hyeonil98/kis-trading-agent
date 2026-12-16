import { useEffect, useRef, useState } from "react";
import { api } from "../../api.js";

/** 종목 검색 — 이름 일부나 6자리 코드. ↑↓ 로 고르고 Enter. */
export default function StockSearch({ onPick, autoFocus = false }) {
  const [q, setQ] = useState("");
  const [items, setItems] = useState([]);
  const [open, setOpen] = useState(false);
  const [sel, setSel] = useState(0);
  const [err, setErr] = useState("");
  const box = useRef(null);

  useEffect(() => {
    const text = q.trim();
    if (!text) { setItems([]); setErr(""); return undefined; }
    const t = setTimeout(async () => {
      try {
        const r = await api.market.search(text);
        setItems(r.results || []); setSel(0); setOpen(true); setErr("");
      } catch (e) { setErr(e.message); setItems([]); }
    }, 180);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    const close = e => { if (box.current && !box.current.contains(e.target)) setOpen(false); };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, []);

  function choose(it) {
    if (!it) return;
    onPick(it.ticker, it.name);
    setQ(""); setItems([]); setOpen(false);
  }

  function onKey(e) {
    if (e.key === "ArrowDown") { e.preventDefault(); setSel(s => Math.min(items.length - 1, s + 1)); setOpen(true); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setSel(s => Math.max(0, s - 1)); }
    else if (e.key === "Enter") {
      e.preventDefault();
      if (items[sel]) choose(items[sel]);
      else if (/^[0-9A-Za-z]{6}$/.test(q.trim())) choose({ ticker: q.trim().toUpperCase(), name: "" });
    } else if (e.key === "Escape") setOpen(false);
  }

  return (
    <div className="ssearch" ref={box}>
      <input
        type="search"
        role="combobox"
        aria-expanded={open && items.length > 0}
        aria-controls="ssearch-list"
        aria-label="종목 검색"
        placeholder="종목명 또는 코드"
        value={q}
        autoFocus={autoFocus}
        onChange={e => setQ(e.target.value)}
        onFocus={() => items.length && setOpen(true)}
        onKeyDown={onKey}
      />
      {open && (items.length > 0 || err) && (
        <ul className="ssearch-list" id="ssearch-list" role="listbox">
          {err && <li className="faint">{err}</li>}
          {items.map((it, i) => (
            <li
              key={it.ticker}
              role="option"
              aria-selected={i === sel}
              className={i === sel ? "on" : ""}
              onPointerDown={e => { e.preventDefault(); choose(it); }}
              onPointerEnter={() => setSel(i)}
            >
              <span className="sn">{it.name || it.ticker}</span>
              <span className="sc">{it.ticker}</span>
              <span className="sm">{it.market}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
