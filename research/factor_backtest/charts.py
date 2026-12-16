import json, glob
import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt, matplotlib.dates
plt.rcParams["font.family"] = "Malgun Gothic"
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["axes.spines.top"] = False
plt.rcParams["axes.spines.right"] = False
QC = ["#c0392b", "#e67e22", "#95a5a6", "#5dade2", "#1f4e9c"]  # Q1 (worst) .. Q5 (best)
LBL = {"MOM_12_1": "모멘텀(12-1)", "LOWVOL": "저변동성", "FLOW_FRGN+ORGN": "수급(외국인+기관)",
       "FLOW_FRGN": "수급(외국인)", "FLOW_ORGN": "수급(기관)"}
MK = {"KR": "국내", "US": "미국"}

for mkt in ["KR", "US"]:
    try:
        res = json.load(open(f"res_{mkt}.json", encoding="utf-8"))
    except FileNotFoundError:
        continue
    names = list(res)
    ncol = min(3, len(names)); nrow = -(-len(names) // ncol)
    fig, axes = plt.subplots(nrow, ncol, figsize=(5.4 * ncol, 4.0 * nrow), squeeze=False)
    for ax in axes.flat[len(names):]: ax.axis("off")
    for ax, n in zip(axes.flat, names):
        s = pd.read_pickle(f"series_{mkt}_{n}.pkl")
        for q in range(1, 6):
            eq = (1 + s[("net", q)]).cumprod()
            ax.plot(eq.index, eq.values, color=QC[q - 1], lw=1.6 if q in (1, 5) else 1, label=f"Q{q}")
        ew = (1 + s[("extra", "EW")]).cumprod()
        ax.plot(ew.index, ew.values, color="k", ls="--", lw=1, label="유니버스 동일가중(비용 전)")
        if len(s) > 60:
            ax.set_yscale("log")
        ax.xaxis.set_major_locator(matplotlib.dates.AutoDateLocator(maxticks=6)); ax.tick_params(axis="x", labelsize=8)
        ax.set_title(f"{MK[mkt]} · {LBL[n]}  (IC {res[n]['IC_mean']:.3f})", fontsize=11)
        ax.grid(alpha=.25)
    axes[0][0].legend(fontsize=8, frameon=False)
    fig.suptitle(f"{MK[mkt]} 5분위 누적수익 (거래비용 차감, Q5=팩터 상위)", fontsize=13)
    fig.tight_layout(); fig.savefig(f"chart_{mkt}_cum.png", dpi=130); plt.close(fig)

    # quintile CAGR bars
    fig, ax = plt.subplots(figsize=(1.6 * len(names) + 4, 3.8))
    w = 0.15
    x = np.arange(len(names))
    for q in range(1, 6):
        ax.bar(x + (q - 3) * w, [100 * res[n]["quintile_net"][str(q)]["CAGR"] for n in names], w, color=QC[q - 1], label=f"Q{q}")
    ax.set_xticks(x, [LBL[n] for n in names]); ax.axhline(0, color="k", lw=.6)
    ax.set_ylabel("연환산 수익률(%, 비용 후)"); ax.legend(ncol=5, fontsize=8, frameon=False)
    ax.set_title(f"{MK[mkt]} 분위별 CAGR — 단조 증가하면 팩터가 작동"); ax.grid(axis="y", alpha=.25)
    fig.tight_layout(); fig.savefig(f"chart_{mkt}_quintile.png", dpi=130); plt.close(fig)

    # rolling IC
    fig, ax = plt.subplots(figsize=(10, 3.4))
    for n in names:
        s = pd.read_pickle(f"series_{mkt}_{n}.pkl")[("extra", "IC")]
        if len(s) >= 24:
            ax.plot(s.rolling(12).mean(), label=LBL[n])
        else:
            ax.plot(s, marker="o", ms=3, label=LBL[n] + " (월별)")
    ax.axhline(0, color="k", lw=.6); ax.grid(alpha=.25); ax.legend(fontsize=8, frameon=False)
    ax.set_title(f"{MK[mkt]} 순위 IC 12개월 이동평균"); fig.tight_layout(); fig.savefig(f"chart_{mkt}_ic.png", dpi=130); plt.close(fig)

# summary table
rows = []
for mkt in ["KR", "US"]:
    try:
        res = json.load(open(f"res_{mkt}.json", encoding="utf-8"))
    except FileNotFoundError:
        continue
    for n, v in res.items():
        q5, q1, ew = v["quintile_net"]["5"], v["quintile_net"]["1"], v["universe_ew"]
        rows.append({"시장": MK[mkt], "팩터": LBL[n], "기간": v["period"], "종목수": round(v["avg_n"]),
                     "Q5 CAGR": q5["CAGR"], "Q5 샤프": q5["Sharpe"], "Q5 MDD": q5["MDD"],
                     "Q1 CAGR": q1["CAGR"], "EW CAGR": ew["CAGR"], "EW 샤프": ew["Sharpe"],
                     "L/S CAGR(비용후)": v["long_short_net"].get("CAGR"), "L/S 샤프": v["long_short_net"].get("Sharpe"),
                     "Q5 월회전율": v["turnover_monthly"]["5"], "IC": v["IC_mean"], "IC t": v["IC_t"], "IC>0 비율": v["IC_hit"]})
df = pd.DataFrame(rows)
df.to_csv("summary.csv", index=False, encoding="utf-8-sig")
pd.set_option("display.width", 250)
print(df.round(3).to_string())
