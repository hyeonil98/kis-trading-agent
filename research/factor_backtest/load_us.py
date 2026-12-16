import time, os, pandas as pd
from dbx import q
t0=time.time(); os.makedirs("us_parts", exist_ok=True)
for y in range(2009, 2027):
  for h in [("01-01","06-30"),("07-01","12-31")]:
    fn=f"us_parts/{y}_{h[0]}.pkl"
    if os.path.exists(fn): continue
    for att in range(4):
        try:
            d=q("SELECT symbol s, trade_date d, close_price p, change_rate r, amount tv FROM us_daily_prices WHERE trade_date BETWEEN %s AND %s", [f"{y}-{h[0]}", f"{y}-{h[1]}"]); break
        except Exception as e:
            print("retry",e,flush=True); time.sleep(20*(att+1))
    d.to_pickle(fn); print("US",y,h[0],len(d),round(time.time()-t0),flush=True)
import glob
pd.concat([pd.read_pickle(f) for f in sorted(glob.glob("us_parts/*.pkl"))]).to_pickle("us_daily.pkl"); print("done")
