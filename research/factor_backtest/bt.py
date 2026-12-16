"""Monthly-rebalanced quintile factor backtest (KR / US). Reads local pickles only."""
import json, sys
import numpy as np, pandas as pd

MKT = sys.argv[1]  # KR | US
OUT = {}

# ---------------------------------------------------------------- load / clean
if MKT == "KR":
    d = pd.read_pickle("kr_daily.pkl")
    meta = pd.read_pickle("kr_meta.pkl")
    d["d"] = pd.to_datetime(d["d"])
    for c in ["p", "v", "tv"]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    # common stocks only: 6-digit code ending in 0 (excl. preferred), drop ETF/ETN/REIT/fund groups, SPAC
    bad = set(meta.loc[meta["g"].isin(["EF", "EN", "BC", "RT", "MF", "IF", "SW", "SR", "PF", "FS", "DR"]), "short_code"])
    bad |= set(meta.loc[meta["nm"].fillna("").str.contains("스팩|리츠|ETN|KODEX|TIGER"), "short_code"])
    ok = d["c"].str.fullmatch(r"\d{5}0") & ~d["c"].isin(bad)
    d = d[ok]
    base = d["p"] - d["v"]  # previous (adjusted) close implied by KRX change
    d["r"] = np.where(base > 0, d["v"] / base, np.nan)
    d.loc[d["r"].abs() > 0.35, "r"] = np.nan
    px = d.pivot_table(index="d", columns="c", values="p")
    ret = d.pivot_table(index="d", columns="c", values="r")
    tv = d.pivot_table(index="d", columns="c", values="tv")
    MIN_PX, TOPN = 1000, 500
    BUY_COST, SELL_COST = 0.00015, 0.00015 + 0.0020   # 수수료 0.015% 양방향 + 증권거래세 0.20%(매도)
    START = "2001-01-01"
else:
    d = pd.read_pickle("us_daily.pkl")
    meta = pd.read_pickle("us_meta.pkl")
    d["d"] = pd.to_datetime(d["d"])
    for c in ["p", "r", "tv"]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    stocks = set(meta.loc[meta["security_type"].astype(str) == "2", "symbol"])
    d = d[d["s"].isin(stocks)].rename(columns={"s": "c", "r": "cr"})
    d = d.sort_values(["c", "d"])
    rp = d.groupby("c")["p"].pct_change()
    rc = d["cr"] / 100
    d["r"] = np.where((rp - rc).abs() > 0.05, rc, rp)   # fall back to vendor change rate on jumps
    d.loc[(d["r"] > 3) | (d["r"] < -0.95), "r"] = np.nan
    px = d.pivot_table(index="d", columns="c", values="p")
    ret = d.pivot_table(index="d", columns="c", values="r")
    tv = d.pivot_table(index="d", columns="c", values="tv")
    MIN_PX, TOPN = 5, 1000
    BUY_COST, SELL_COST = 0.0010, 0.0010              # 수수료+슬리피지 가정 0.10% 양방향
    START = "2011-06-01"

# trading calendar: days with broad coverage
cnt = px.notna().sum(axis=1)
cal = cnt[cnt > cnt.rolling(20, min_periods=1).median() * 0.5].index
px, ret, tv = px.reindex(index=cal), ret.reindex(index=cal, columns=px.columns), tv.reindex(index=cal, columns=px.columns)
idx = (1 + ret.fillna(0)).cumprod().where(px.notna())          # total-return index (NaN when not traded)
idx_ff = idx.ffill(limit=5)
me = pd.Series(cal, index=cal).groupby([cal.year, cal.month]).last().values  # month-end dates
me = pd.DatetimeIndex(me)
I = idx_ff.loc[me]
P = px.ffill(limit=5).loc[me]
mret = I.pct_change(fill_method=None).shift(-1)                 # return over next month (t -> t+1)

# ---------------------------------------------------------------- factors
liq = tv.rolling(60, min_periods=40).mean().loc[me]
vol = ret.rolling(252, min_periods=200).std().loc[me] * np.sqrt(252)
mom = I.shift(1) / I.shift(12) - 1
factors = {"MOM_12_1": mom, "LOWVOL": -vol}

if MKT == "KR":
    fl = pd.read_pickle("kr_flow.pkl")
    fl["d"] = pd.to_datetime(fl["d"])
    for c in ["f", "o"]:
        fl[c] = pd.to_numeric(fl[c], errors="coerce")
    F = fl.pivot_table(index="d", columns="c", values="f").reindex(index=cal, columns=px.columns)
    O = fl.pivot_table(index="d", columns="c", values="o").reindex(index=cal, columns=px.columns)
    have = F.notna().sum(axis=1) > 100
    tv20 = tv.rolling(20, min_periods=15).sum()
    def flow(x):
        s = x.rolling(20, min_periods=15).sum() * 1e6 / tv20     # 순매수대금(백만원) / 거래대금(원)
        return s.where(have, np.nan).loc[me]
    factors["FLOW_FRGN+ORGN"] = flow(F.add(O, fill_value=0).where(F.notna() | O.notna()))
    factors["FLOW_FRGN"] = flow(F)
    factors["FLOW_ORGN"] = flow(O)

# universe: price filter, liquidity top-N, has a price at t
univ = (P >= MIN_PX) & liq.notna() & I.notna()
liq_rank = liq.where(univ).rank(axis=1, ascending=False)
univ &= liq_rank <= TOPN
dates = [t for t in me if t >= pd.Timestamp(START)][:-1]   # last month has no forward return

# ---------------------------------------------------------------- backtest
def stats(r, periods=12):
    r = r.dropna()
    if len(r) < 6:
        return {}
    eq = (1 + r).cumprod()
    yrs = len(r) / periods
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    vol_ = r.std() * np.sqrt(periods)
    return {"CAGR": cagr, "Vol": vol_, "Sharpe": r.mean() * periods / vol_ if vol_ > 0 else np.nan,
            "MDD": (eq / eq.cummax() - 1).min(), "Months": len(r)}

res = {}
for name, f in factors.items():
    fdates = [t for t in dates if f.loc[t][univ.loc[t]].notna().sum() >= 50]
    if not fdates:
        continue
    q_gross = {q: [] for q in range(1, 6)}
    q_net = {q: [] for q in range(1, 6)}
    q_to = {q: [] for q in range(1, 6)}
    prev_w = {q: pd.Series(dtype=float) for q in range(1, 6)}
    ics, ew, nsz = [], [], []
    for t in fdates:
        s = f.loc[t][univ.loc[t]].dropna()
        fr = mret.loc[t].reindex(s.index).fillna(0.0)   # missing next-month price -> 0 return (halts)
        fr = fr.clip(-0.99, 5)
        qs = pd.qcut(s.rank(method="first"), 5, labels=[1, 2, 3, 4, 5])
        ics.append(s.corr(fr, method="spearman"))
        ew.append(fr.mean()); nsz.append(len(s))
        for q in range(1, 6):
            names = qs.index[qs == q]
            w = pd.Series(1 / len(names), index=names)
            pw = prev_w[q]
            allc = w.index.union(pw.index)
            to = (w.reindex(allc, fill_value=0) - pw.reindex(allc, fill_value=0)).abs().sum() / 2
            if pw.empty:
                to = 1.0  # initial build: buy only
                cost = BUY_COST
            else:
                cost = to * (BUY_COST + SELL_COST)
            g = (w * fr[names]).sum()
            q_gross[q].append(g); q_net[q].append((1 - cost) * (1 + g) - 1); q_to[q].append(to)
            drift = w * (1 + fr[names]); prev_w[q] = drift / drift.sum()
    nxt = dict(zip(me[:-1], me[1:]))
    ix = pd.DatetimeIndex([nxt[t] for t in fdates])
    G = pd.DataFrame(q_gross, index=ix); N = pd.DataFrame(q_net, index=ix); T = pd.DataFrame(q_to, index=ix)
    ic = pd.Series(ics, index=ix)
    ls = G[5] - G[1]
    ls_net = N[5] - N[1]
    res[name] = {
        "period": f"{ix[0]:%Y-%m}~{ix[-1]:%Y-%m}",
        "avg_n": float(np.mean(nsz)),
        "quintile_gross": {q: stats(G[q]) for q in range(1, 6)},
        "quintile_net": {q: stats(N[q]) for q in range(1, 6)},
        "turnover_monthly": {q: float(T[q].iloc[1:].mean()) for q in range(1, 6)},
        "long_short_gross": stats(ls), "long_short_net": stats(ls_net),
        "universe_ew": stats(pd.Series(ew, index=ix)),
        "IC_mean": float(ic.mean()), "IC_std": float(ic.std()),
        "ICIR_ann": float(ic.mean() / ic.std() * np.sqrt(12)),
        "IC_t": float(ic.mean() / ic.std() * np.sqrt(len(ic))), "IC_hit": float((ic > 0).mean()),
    }
    pd.concat({"gross": G, "net": N, "turnover": T, "extra": pd.DataFrame({"IC": ic, "EW": ew}, index=ix)}, axis=1).to_pickle(f"series_{MKT}_{name}.pkl")

with open(f"res_{MKT}.json", "w", encoding="utf-8") as fh:
    json.dump(res, fh, ensure_ascii=False, indent=1, default=float)
# diagnostics
print(MKT, "calendar", cal[0].date(), cal[-1].date(), "stocks", px.shape[1], "NaN-ret share", float(ret.isna().mean().mean()))
for k, v in res.items():
    print(k, v["period"], "n≈%.0f" % v["avg_n"], "IC=%.3f t=%.2f" % (v["IC_mean"], v["IC_t"]),
          "Q5net CAGR=%.1f%%" % (100 * v["quintile_net"][5]["CAGR"]), "Q1net=%.1f%%" % (100 * v["quintile_net"][1]["CAGR"]),
          "EW=%.1f%%" % (100 * v["universe_ew"]["CAGR"]), "TO5=%.0f%%" % (100 * v["turnover_monthly"][5]))
