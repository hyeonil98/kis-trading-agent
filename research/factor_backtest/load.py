"""Bulk read (SELECT only) -> local pickles."""
import time, pandas as pd
from dbx import q
t0=time.time()
# --- KR meta
kospi = q("SELECT short_code, security_group_code g, korean_name nm FROM tb_kospi_stock_info")
kosdaq = q("SELECT short_code, korean_name nm FROM tb_kosdaq_stock_info"); kosdaq["g"]="KQ"
meta = pd.concat([kospi.assign(mkt="KOSPI"), kosdaq.assign(mkt="KOSDAQ")]).drop_duplicates("short_code")
meta.to_pickle("kr_meta.pkl")
usmeta = q("SELECT symbol, exchange_code, security_type, english_name FROM tb_us_stock_info")
usmeta.to_pickle("us_meta.pkl")
# --- KR daily
parts=[]
for y in range(1998, 2027):
    d=q("SELECT short_code c, stck_bsop_date d, stck_clpr p, prdy_vrss v, acml_tr_pbmn tv FROM daily_stock_prices "
        "WHERE stck_bsop_date BETWEEN %s AND %s", [f"{y}-01-01", f"{y}-12-31"])
    parts.append(d); print("KR",y,len(d),round(time.time()-t0),flush=True)
pd.concat(parts).to_pickle("kr_daily.pkl")
# --- KR investor flow
f=q("SELECT short_code c, trade_date d, frgn_ntby_tr_pbmn f, orgn_ntby_tr_pbmn o FROM tb_kis_investor_daily")
f.to_pickle("kr_flow.pkl"); print("flow",len(f),flush=True)
# --- US daily
parts=[]
for y in range(2009, 2027):
  for h in [("01-01","06-30"),("07-01","12-31")]:
    d=q("SELECT symbol s, trade_date d, close_price p, change_rate r, amount tv FROM us_daily_prices "
        "WHERE trade_date BETWEEN %s AND %s", [f"{y}-{h[0]}", f"{y}-{h[1]}"])
    parts.append(d); print("US",y,h[0],len(d),round(time.time()-t0),flush=True)
pd.concat(parts).to_pickle("us_daily.pkl")
print("done", round(time.time()-t0))
