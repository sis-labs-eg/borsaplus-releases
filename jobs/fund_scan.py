#!/usr/bin/env python3
"""Weekly fundamentals fallback: stockanalysis.com (S&P Global data) -> Firestore fund/latest.
Fetches 4 pages per stock at 1 request/second (about 15 min). Cache in fundcache/ so a rerun resumes.
usage: fund_scan.py [--only A,B] [--no-upload] [--fresh]"""
import re,sys,json,time,os,html,urllib.request,datetime
UA="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
D=os.path.dirname(os.path.abspath(__file__)); C=os.path.join(D,'fundcache'); os.makedirs(C,exist_ok=True)
args=sys.argv[1:]
DELAY=1.0
if '--delay' in args:
    DELAY=float(args[args.index('--delay')+1])
BLOCKED=[0]      # total throttled/blocked responses this run
CONSEC=[0]       # consecutive blocks with no successful request in between
ABORT=[False]    # the source stopped answering entirely
MAX_CONSEC=10    # give up only when it stops answering at all, not on the first 429
def get(url,tries=3):
    if ABORT[0]: return None
    for i in range(tries):
        try:
            h=urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":UA}),timeout=25).read().decode('utf8','ignore')
            CONSEC[0]=0
            return h
        except urllib.error.HTTPError as e:
            if e.code==404: return None
            if e.code in (403,429):
                BLOCKED[0]+=1; CONSEC[0]+=1; print('blocked',e.code,url,flush=True)
                if '--stop-on-block' in args:
                    print('aborting at first block, nothing written',flush=True); sys.exit(4)
                if CONSEC[0]>=MAX_CONSEC:
                    ABORT[0]=True
                    print('source stopped answering: %d blocks in a row - finishing with what we have'%CONSEC[0],flush=True)
                    return None
                # back off, then move on to the next page/stock instead of dropping the whole run
                back=min(30*CONSEC[0],120); print('backoff %ds'%back,flush=True); time.sleep(back)
                return None
            time.sleep(3*(i+1))
        except Exception: time.sleep(3*(i+1))
    return None
def page(code,sub):
    f=os.path.join(C,f"{code}_{sub or 'q'}.html".replace('/','_'))
    if os.path.exists(f) and '--fresh' not in args and time.time()-os.path.getmtime(f)<86400*3:
        return open(f,encoding='utf8').read()
    if '--cache-only' in args: return None
    h=get(f"https://stockanalysis.com/quote/egx/{code}/{sub}"); time.sleep(DELAY)
    if h: open(f,'w',encoding='utf8').write(h)
    return h
def series(h,key):
    m=re.search(r'[{,]'+key+r':\[([^\]]*)\]',h or '')
    if not m: return []
    out=[]
    for x in m.group(1).split(','):
        try: out.append(float(x))
        except: out.append(None)
    return out
def first(h,key):
    for x in series(h,key):
        if x is not None: return x
    return None
def text(h):
    t=re.sub(r'<script.*?</script>|<style.*?</style>','',h,flags=re.S); t=re.sub(r'<[^>]+>','|',t); t=html.unescape(t); t=re.sub(r'\s+',' ',t); return re.sub(r'(\| ?)+','|',t)
def one(code):
    r={}
    fin=page(code,'financials/'); bs=page(code,'financials/balance-sheet/'); q=page(code,''); co=page(code,'company/')
    st=page(code,'statistics/')
    if not (fin or q): return None
    if st:
        # published ratios straight off the statistics page (same S&P data), used when TradingView
        # has no figure of its own for this stock
        t=text(st)
        for k,pat in [('spe',r'\|PE Ratio\|([\d.,]+)\|'),('spb',r'\|PB Ratio\|([\d.,]+)\|'),
                      ('sroe',r'\|Return on Equity \(ROE\)\|([\d.,\-]+)%\|'),('spo',r'\|Payout Ratio\|([\d.,]+)%\|'),
                      ('sevx',r'\|EV / EBITDA\|([\d.,]+)\|')]:
            m=re.search(pat,t)
            if m:
                try: r[k]=float(m.group(1).replace(',',''))
                except Exception: pass
    if fin:
        m=re.search(r'datekey:\[("[^\]]*)\]',fin)
        if m: r['fy']=m.group(1).split(',')[0].strip('"')[:10]
        for k,src in [('eps','epsdil'),('ni','netinccmn'),('rev','revenue'),('fcf','fcf'),('cfo','ncfo'),('capex','capex'),('td','debt'),('ebitda','ebitda'),('gp','gp'),('ebit','opinc')]:
            v=first(fin,src)
            if v is not None: r[k]=v
        nc=first(fin,'netcash')
        if nc is not None: r['nd']=-nc
        e=[x for x in series(fin,'epsdil')[:2]]
        if len(e)==2 and e[0] is not None and e[1] not in (None,0) and e[1]>0: r['epsg']=round((e[0]/e[1]-1)*100,1)
    if bs:
        for k,src in [('eq','equity'),('bv','bvps')]:
            v=first(bs,src)
            if v is not None: r[k]=v
    if r.get('bv') is not None and (r.get('eq') is None or (r['bv']>0)!=(r['eq']>0)): r.pop('bv',None)
    if q:
        t=text(q)
        m=re.search(r'Dividend\|([\d.]+) \(([\d.]+)%\)',t)
        if m: r['dy']=float(m.group(2))
        m=re.search(r'About EGX:[A-Z0-9]+\|(.*?)\|\[Read more\]',t)
        if m: r['desc']=m.group(1)[:420]
        for k,pat in [('ind',r'\|Industry\|([^|]+)\|'),('found',r'\|Founded\|(\d{4})\|'),('emp',r'\|Employees\|([\d,]+)\|')]:
            m=re.search(pat,t)
            if m: r[k]=m.group(1)
    if co:
        i=co.find('Key Executives')
        if i>=0:
            seg=co[i:i+6000]; seg=seg[:seg.find('</table>')]
            tds=[html.unescape(re.sub(r'<[^>]+>','',x)).strip() for x in re.findall(r'<td[^>]*>(.*?)</td>',seg,flags=re.S)]
            ex=[[tds[j],tds[j+1]] for j in range(0,len(tds)-1,2) if tds[j]]
            if ex: r['ex']=ex[:6]
        m=re.search(r'\|Website\|([^|]+)\|',text(co))
        if m: r['web']=m.group(1)
    return r or None
def main():
    sys.path.insert(0,D)
    scan=json.load(open('/tmp/scan.json')) if os.path.exists('/tmp/scan.json') else None
    syms=None
    lst=get("https://stockanalysis.com/list/egyptian-stock-exchange/") if '--cache-only' not in args else open('/tmp/sa_list.html').read()
    sa=sorted(set(re.findall(r'/quote/egx/([A-Za-z0-9]+)/',lst or '')))
    if not sa: print("FAIL: symbol list empty"); sys.exit(2)
    sa=[s.upper() for s in sa]
    if '--only' in args: sa=args[args.index('--only')+1].split(',')
    # stocks whose fundamentals were not refreshed last time go first, so a limit late in the run
    # cannot starve the same stocks twice in a row
    last={}
    try: last=json.load(open(os.path.join(D,'fund_scan_last.json'),encoding='utf8'))
    except Exception: last={}
    if '--only' not in args:
        stale=[s for s in sa if not last.get(s)]
        sa=stale+sorted([s for s in sa if last.get(s)],key=lambda s:last.get(s))
        print('stale first:',len(stale),'never refreshed, of',len(sa),flush=True)
    if '--stats-only' in args:
        n=0
        for s in sa:
            if page(s,'statistics/'): n+=1
        print('stats pages cached',n,'of',len(sa))
        return
    out={}; t0=time.time()
    for n,s in enumerate(sa):
        try: r=one(s)
        except Exception as e: print("err",s,e); r=None
        if r: out[s]=r
        if n%25==0: print(n,len(sa),s,int(time.time()-t0),'s',flush=True)
    # a run that ended early (blocks, abort) must merge into what is published, never replace it
    complete=(len(out)>=len(sa)) and not ABORT[0]
    partial=('--only' in args) or not complete
    if not complete: print('incomplete sweep: %d of %d stocks - merging into published records'%(len(out),len(sa)),flush=True)
    path=os.path.join(D,'fund_latest.json')
    if partial:
        # --only refreshes a handful of stocks: merge into what is already published instead of
        # replacing the whole document (a partial payload would wipe the other 260+ records).
        try:
            base=json.load(open(path,encoding='utf8'))
            if not isinstance(base.get('d'),dict): base={"asof":datetime.date.today().isoformat(),"d":{}}
        except Exception:
            base={"asof":datetime.date.today().isoformat(),"d":{}}
        base['d'].update(out)
        base['n']=len(base['d'])
        payload=base
    else:
        payload={"asof":datetime.date.today().isoformat(),"src":"stockanalysis.com (S&P Global Market Intelligence)","n":len(out),"d":out}
    js=json.dumps(payload,ensure_ascii=False,separators=(',',':'))
    today=datetime.date.today().isoformat()
    for s in out: last[s]=today
    try: json.dump(last,open(os.path.join(D,'fund_scan_last.json'),'w',encoding='utf8'))
    except Exception as e: print('last-fetch state not saved',e,flush=True)
    print("stocks",len(out),"docs",len(payload.get('d') or {}),"partial" if partial else "full","bytes",len(js.encode()))
    open(path,'w',encoding='utf8').write(js)
    if complete and len(out)<150: print("FAIL: too few stocks"); sys.exit(3)
    if '--no-upload' in args: return
    from fcm_tok import token,call
    fields={"asof":{"stringValue":payload["asof"]},"json":{"stringValue":js}}
    r=call("PATCH","https://firestore.googleapis.com/v1/projects/borsa-plus-f0779/databases/(default)/documents/fund/latest",{"fields":fields},tok=token())
    print("firestore:", "ok" if "name" in r else r)
main()
