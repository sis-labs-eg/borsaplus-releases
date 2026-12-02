#!/usr/bin/env python3
"""Daily EGX scan: TradingView public scanner -> compact JSON -> Firestore scan/latest (read by the app).
Rule (same as the app text): close > 200-day average, 12-month return > 0, daily value traded >= 10M EGP.
usage: daily_scan.py [--dry]"""
import json,sys,urllib.request,datetime,hashlib
from fcm_tok import token,call
COLS=["name","description","logoid","close","change","Perf.Y","Perf.1M","SMA200","average_volume_30d_calc","price_52_week_high","RSI","Volatility.M","sector","industry","market_cap_basic",
"price_earnings_ttm","return_on_equity","debt_to_equity","free_cash_flow_ttm","earnings_per_share_diluted_yoy_growth_ttm","earnings_per_share_basic_ttm","dividends_yield_current","dividend_payout_ratio_ttm",
"total_debt","ebitda_ttm","net_debt","book_value_per_share_fq","total_revenue_ttm","net_income_ttm","price_book_fq","total_equity_fq","cash_f_operating_activities_ttm","capital_expenditures_ttm",
"total_shares_outstanding","return_on_equity_fy","total_assets_fq","total_liabilities_fq","ebit_ttm","gross_profit_ttm","enterprise_value_ebitda_ttm"]
# Some EGX listings reach TradingView only under their ISIN, so the scanner returns the ISIN as the
# symbol. Map those to the exchange ticker so the app shows a readable code (and so fundamentals,
# which are keyed by ticker, resolve). Extend this map when a new listing shows up as EGS...
ISIN_FIX={"EGS370O1C013":"NAPR",   # National Printing (Reuters NAPR.CA)
          "EGS3I0S1C019":"FCMD",   # Future Care For Medical Industries (company short name FCMI)
          "EGS659O1C015":"MKIT"}   # Misr Kuwait Investment & Trading
FK={"price_earnings_ttm":"pe","return_on_equity":"roe","debt_to_equity":"de","free_cash_flow_ttm":"fcf","earnings_per_share_diluted_yoy_growth_ttm":"epsg","earnings_per_share_basic_ttm":"eps","dividends_yield_current":"dy","dividend_payout_ratio_ttm":"po","total_debt":"td","ebitda_ttm":"ebitda","net_debt":"nd","book_value_per_share_fq":"bv","total_revenue_ttm":"rev","net_income_ttm":"ni","price_book_fq":"pb","total_equity_fq":"eq","cash_f_operating_activities_ttm":"cfo","capital_expenditures_ttm":"capex","market_cap_basic":"mc","RSI":"rsi","SMA200":"ma200","price_52_week_high":"h52","Volatility.M":"vol",
"total_shares_outstanding":"shs","return_on_equity_fy":"roefy","total_assets_fq":"ta","total_liabilities_fq":"tl","ebit_ttm":"ebit","gross_profit_ttm":"gp","enterprise_value_ebitda_ttm":"evx"}
def r(x,n=4):
    return None if x is None else round(float(x),n)
def main(dry=False):
    body=json.dumps({"filter":[{"left":"type","operation":"equal","right":"stock"}],"options":{"lang":"en"},"columns":COLS,"sort":{"sortBy":"average_volume_30d_calc","sortOrder":"desc"},"range":[0,500],"markets":["egypt"]}).encode()
    d=json.load(urllib.request.urlopen(urllib.request.Request("https://scanner.tradingview.com/egypt/scan",body,{"Content-Type":"application/json"}),timeout=40))["data"]
    out=[]
    for x in d:
        v=dict(zip(COLS,x["d"]))
        c,my,av,ma=v["close"],v["Perf.Y"],v["average_volume_30d_calc"],v["SMA200"]
        if c is None or my is None or av is None: continue
        liq=c*av/1e6
        h=v["price_52_week_high"]
        p=1 if (ma is not None and c>ma and my>0 and liq>=10) else 0
        f={}
        for k,s in FK.items():
            if v.get(k) is not None: f[s]=r(v[k],4)
        # anything TradingView does not publish, computed from figures it does publish.
        # Kept in its own map (k) so the app labels every one of them «محسوبة».
        k2={}
        shs=f.get("shs") or (f["mc"]/c if f.get("mc") and c else None)
        if shs and shs>0:
            if "eps" not in f and f.get("ni") is not None: k2["eps"]=r(f["ni"]/shs,4)
            if "bv" not in f and f.get("eq") is not None: k2["bv"]=r(f["eq"]/shs,4)
            if "mc" not in f: k2["mc"]=r(c*shs,0)
        mc2=f.get("mc") or k2.get("mc")
        if "pe" not in f and f.get("ni") is not None and f["ni"]>0 and mc2: k2["pe"]=r(mc2/f["ni"],2)
        if "pb" not in f and f.get("eq") is not None and f["eq"]>0 and mc2: k2["pb"]=r(mc2/f["eq"],2)
        if "roe" not in f and f.get("ni") is not None and f.get("eq") is not None and f["eq"]>0: k2["roe"]=r(f["ni"]/f["eq"]*100,2)
        if "roe" not in f and f.get("roefy") is not None:
            f["roe"]=f["roefy"]; f["roefy_src"]=1  # published ROE for the fiscal year, not TTM
        if "fcf" not in f and f.get("cfo") is not None and f.get("capex") is not None: k2["fcf"]=r(f["cfo"]+f["capex"],0)
        eps2=f.get("eps") or k2.get("eps")
        if "po" not in f and f.get("dy") is not None and eps2 and eps2>0 and c: k2["po"]=r(c*f["dy"]/eps2,1)
        out.append({"s":ISIN_FIX.get(v["name"],v["name"]),"en":v["description"],"lg":v["logoid"],"c":r(c,3),"dc":r(v["change"],2),"m":r(my,1),"o":r((c/h-1)*100,1) if h else None,"l":r(liq,1),"p":p,"sec":v["sector"],"ind":v["industry"],"f":f,"k":k2})
    if len(out)<150: print("too few stocks",len(out)); return 1
    fp=hashlib.md5(",".join("%s:%s"%(o["s"],o["c"]) for o in sorted(out,key=lambda o:o["s"])).encode()).hexdigest()
    cairo=datetime.datetime.utcnow()+datetime.timedelta(hours=2)
    t=token()
    P="projects/borsa-plus-f0779/databases/(default)/documents/scan/latest"
    prev=call("GET","https://firestore.googleapis.com/v1/"+P,tok=t)
    pf=(prev.get("fields") or {}) if isinstance(prev,dict) else {}
    pfp=pf.get("fp",{}).get("stringValue"); pasof=pf.get("asof",{}).get("stringValue")
    asof=cairo.strftime("%Y-%m-%d")
    fin=1 if (cairo.weekday() in (6,0,1,2,3) and cairo.hour*60+cairo.minute>=15*60) else 0
    if pfp==fp and pasof:
        asof=pasof  # same closes as last run (holiday or no trading): keep the old date, do not pass it off as fresh
    payload=json.dumps({"asof":asof,"fin":fin,"n":len(out),"u":out},ensure_ascii=False,separators=(",",":"))
    print("stocks",len(out),"pass",sum(o["p"] for o in out),"asof",asof,"final",fin,"same-as-before" if pfp==fp else "new","bytes",len(payload))
    if dry: return 0
    now=datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    res=call("PATCH","https://firestore.googleapis.com/v1/"+P,{"fields":{"asof":{"stringValue":asof},"fp":{"stringValue":fp},"at":{"timestampValue":now},"json":{"stringValue":payload}}},tok=t)
    print("firestore:","ok" if "name" in res else res); return 0 if "name" in res else 2
if __name__=="__main__": sys.exit(main("--dry" in sys.argv))
