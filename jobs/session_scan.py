#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the "ملخص جلسة اليوم" numbers and write them to Firestore doc session/latest.

Sources:
  - TradingView scanner (plain HTTP): index levels/change, market breadth (calculated), traded value and volume.
  - FoudaLens trading-summary (mirror that credits the Egyptian Exchange): investor net buy/sell by nationality
    and by investor type. Used ONLY when the page shows today's session and does not say it failed to reach
    the exchange. Its totals are never mixed with ours.

usage: session_scan.py [--dry] [--quiet]
"""
import sys, json, re, html, datetime, urllib.request

TZ = datetime.timezone(datetime.timedelta(hours=2))  # Africa/Cairo (EET, no DST since 2023 practice in app data)
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36'
AR_MONTHS = {'يناير':1,'فبراير':2,'مارس':3,'أبريل':4,'مايو':5,'يونيو':6,'يوليو':7,'أغسطس':8,'سبتمبر':9,'أكتوبر':10,'نوفمبر':11,'ديسمبر':12}

def get(url, data=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': UA, 'Content-Type': 'application/json'})
    return urllib.request.urlopen(req, timeout=timeout).read().decode('utf-8', 'ignore')

def tv_indices():
    body = json.dumps({"symbols": {"tickers": ["EGX:EGX30", "EGX:EGX70", "EGX:EGX100"], "query": {"types": []}},
                       "columns": ["close", "change"]}).encode()
    d = json.loads(get('https://scanner.tradingview.com/egypt/scan', body))
    out = {}
    for row in d.get('data', []):
        out[row['s'].split(':')[1]] = (row['d'][0], row['d'][1])
    return out

def tv_market():
    body = json.dumps({"filter": [{"left": "change", "operation": "nempty"}],
                       "columns": ["name", "close", "change", "volume", "Value.Traded"],
                       "sort": {"sortBy": "Value.Traded", "sortOrder": "desc"},
                       "range": [0, 500]}).encode()
    d = json.loads(get('https://scanner.tradingview.com/egypt/scan', body))
    up = dn = fl = 0
    val = vol = 0.0
    for r in d.get('data', []):
        ch, v, tv = r['d'][2], r['d'][3], r['d'][4]
        if isinstance(ch, (int, float)):
            if ch > 0: up += 1
            elif ch < 0: dn += 1
            else: fl += 1
        if isinstance(tv, (int, float)): val += tv
        if isinstance(v, (int, float)): vol += v
    return {'up': up, 'dn': dn, 'fl': fl, 'val': round(val / 1e9, 2), 'vol': round(vol / 1e9, 2), 'n': len(d.get('data', []))}

def fouda_investors(today):
    """Returns (dict|None, note). None means: not usable, show غير متاح."""
    try:
        t = get('https://foudalens.com/ar/trading-summary')
    except Exception as e:
        return None, 'fetch failed: %s' % e
    txt = re.sub(r'<script.*?</script>|<style.*?</style>', '', t, flags=re.S)
    txt = html.unescape(re.sub(r'<[^>]+>', ' ', txt))
    txt = re.sub(r'\s+', ' ', txt)
    m = re.search(r'(\d{1,2})\s+(' + '|'.join(AR_MONTHS) + r')\s+(\d{4})', txt)
    page_date = None
    if m:
        try: page_date = datetime.date(int(m.group(3)), AR_MONTHS[m.group(2)], int(m.group(1)))
        except Exception: page_date = None
    stale = 'مقدرناش نوصل' in txt
    if page_date != today:
        return None, 'page date %s != today %s' % (page_date, today)
    if stale:
        return None, 'mirror says it could not reach the exchange'

    # nationality block and investor-type block are parsed from their own slices so a figure
    # from another section can never be mistaken for this one
    nat_i = txt.find('صافي التعاملات حسب الجنسية')
    typ_i = txt.find('نصيب كل نوع')
    if nat_i < 0 or typ_i < 0:
        return None, 'sections not found'
    nat = txt[nat_i:nat_i + 700]
    typ = txt[typ_i:typ_i + 320]

    def num(m):
        v = float(m.group(1).replace(',', ''))
        return round(v * (1000 if m.group(2) == 'مليار' else 1), 1)  # millions EGP

    def nat_fig(label):
        m = re.search(label + r'\s*صافي\s*(بيع|شراء)\s*([+\-]?[\d.,]+)\s*(مليار|مليون)', nat)
        if not m:
            return None
        v, unit = m.group(2), m.group(3)
        if m.group(1) == 'بيع' and not v.startswith('-'):
            v = '-' + v
        return round(float(v.replace(',', '')) * (1000 if unit == 'مليار' else 1), 1)

    def typ_fig(label):
        m = re.search(label + r'\s+[\d.]+%\s+[\d.]+%\s*([+\-]?[\d.,]+)\s*(مليار|مليون)', typ)
        return num(m) if m else None

    inv = {
        'eg': nat_fig('مصريين'), 'ar': nat_fig('عرب'), 'fo': nat_fig('أجانب'),
        'ind': typ_fig('أفراد'), 'ins': typ_fig('مؤسسات'),
        'd': page_date.isoformat(), 'src': 'FoudaLens عن البورصة المصرية',
    }
    if any(inv[k] is None for k in ('eg', 'ar', 'fo', 'ind', 'ins')):
        return None, 'could not parse nationality figures'

    # the same page carries the cross split (each nationality by investor type) under
    # "كل جنسية: أفراد ومؤسسات"; parsed from its own slice, and only when all six figures are there
    x_i = txt.find('كل جنسية: أفراد ومؤسسات')
    if x_i >= 0:
        xs = txt[x_i:x_i + 900]
        NAT = {'مصريين': 'eg', 'عرب': 'ar', 'أجانب': 'fo'}
        def mil(v, unit):
            return round(float(v.replace(',', '')) * (1000 if unit == 'مليار' else 1), 1)
        cross = {'ind': {}, 'ins': {}}
        # each nationality block reads: <nationality> أفراد <net> شراء .. بيع .. مؤسسات <net> شراء .. بيع ..
        for p in re.split(r'(?=مصريين\s+أفراد|عرب\s+أفراد|أجانب\s+أفراد)', xs):
            m = re.match(r'(مصريين|عرب|أجانب)\s+أفراد\s+([+\-]?[\d.,]+)\s*(مليار|مليون)', p)
            if not m:
                continue
            k = NAT[m.group(1)]
            cross['ind'][k] = mil(m.group(2), m.group(3))
            mi = re.search(r'مؤسسات\s+([+\-]?[\d.,]+)\s*(مليار|مليون)', p)
            if mi:
                cross['ins'][k] = mil(mi.group(1), mi.group(2))
        if all(k in cross[t] for t in ('ind', 'ins') for k in ('eg', 'ar', 'fo')):
            inv['x'] = cross
    return inv, 'ok'

def main():
    dry = '--dry' in sys.argv
    quiet = '--quiet' in sys.argv
    now = datetime.datetime.now(TZ)
    today = now.date()
    from trading_day import close_is_final, refuse_reason
    if not close_is_final(now):
        print('GUARD: not writing a %s session row - %s' % (today.isoformat(), refuse_reason(now)))
        return 3
    data = {'d': today.isoformat(), 'at': now.strftime('%H:%M'), 'isrc': 'TradingView'}
    try:
        ix = tv_indices()
        for k, key in (('EGX30', 'i30'), ('EGX70', 'i70'), ('EGX100', 'i100')):
            if k in ix:
                data[key] = round(ix[k][0], 2) if ix[k][0] is not None else None
                data['c' + key[1:]] = round(ix[k][1], 2) if ix[k][1] is not None else None
        mk = tv_market()
        data.update({'up': mk['up'], 'dn': mk['dn'], 'fl': mk['fl'], 'val': mk['val'], 'vol': mk['vol']})
    except Exception as e:
        print('tradingview failed:', e)
        return 2
    inv, note = fouda_investors(today)
    if inv and inv.get('d') and inv['d'] != today.isoformat():
        print('GUARD: investor page is dated %s, not today %s - refusing to stamp today with older data' % (inv['d'], today.isoformat()))
        return 3
    data['inv'] = inv
    data['invnote'] = note
    payload = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    if not quiet:
        print(payload)
    if dry:
        return 0
    from fcm_tok import token, call
    t = token()
    P = 'projects/borsa-plus-f0779/databases/(default)/documents/session/latest'
    body = {'fields': {'json': {'stringValue': payload}, 'at': {'timestampValue': now.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}}}
    r = call('PATCH', 'https://firestore.googleapis.com/v1/' + P, body, tok=t)
    print('firestore:', 'ok' if 'name' in r else r)
    return 0 if 'name' in r else 2

if __name__ == '__main__':
    sys.exit(main())
