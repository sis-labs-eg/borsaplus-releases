#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Append today's EGX30 close to the stored series used by the quarterly backtest.

Sources: TradingView scanner (EGX:EGX30 close + change), same call session_scan.py uses.
Writes Firestore doc idx/EGX30 = {json:{src, at, d:[{d,v,c}]}} and a local backup file
egx30_daily.json next to this script. Idempotent per date: re-running the same day replaces
that day's row instead of appending a duplicate.

usage: index_daily.py [--dry]
"""
import json, os, sys, datetime, urllib.request

D = os.path.dirname(os.path.abspath(__file__))
LOCAL = os.path.join(D, 'egx30_daily.json')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36'
TZ = datetime.timezone(datetime.timedelta(hours=2))


def get(url, data, timeout=30):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': UA, 'Content-Type': 'application/json'})
    return urllib.request.urlopen(req, timeout=timeout).read().decode('utf-8', 'ignore')


def tv_close():
    body = json.dumps({"symbols": {"tickers": ["EGX:EGX30"], "query": {"types": []}},
                       "columns": ["close", "change"]}).encode()
    d = json.loads(get('https://scanner.tradingview.com/egypt/scan', body))
    for row in d.get('data', []):
        if row['s'].endswith('EGX30'):
            return float(row['d'][0]), float(row['d'][1])
    raise SystemExit('EGX30 not in the TradingView answer')


def load_remote():
    sys.path.insert(0, D)
    from fcm_tok import token, call
    r = call('GET', 'https://firestore.googleapis.com/v1/projects/borsa-plus-f0779/databases/(default)/documents/idx/EGX30', tok=token())
    if 'fields' in r and 'json' in r['fields']:
        return json.loads(r['fields']['json']['stringValue'])
    return {'d': []}


def main():
    dry = '--dry' in sys.argv
    close, chg = tv_close()
    today = datetime.datetime.now(TZ).strftime('%Y-%m-%d')
    from trading_day import close_is_final, refuse_reason
    if not close_is_final():
        print('GUARD: not writing a %s row - %s' % (today, refuse_reason()))
        return 3
    try:
        doc = load_remote()
    except Exception as e:
        print('remote read failed, using local backup:', e)
        doc = json.load(open(LOCAL, encoding='utf8')) if os.path.exists(LOCAL) else {'d': []}
    prev = [r for r in doc.get('d', []) if r.get('d') < today]
    if prev:
        last = max(prev, key=lambda r: r['d'])
        if abs(float(last.get('v', 0)) - close) < 1e-9 and abs(float(last.get('c', 0)) - chg) < 1e-9:
            print('GUARD: feed still shows %s numbers (%.2f, %+.2f%%) - it has not rolled to %s, not writing' % (last['d'], close, chg, today))
            return 3
    rows = [r for r in doc.get('d', []) if r.get('d') != today]
    rows.append({'d': today, 'v': close, 'c': chg})
    rows.sort(key=lambda r: r['d'])
    doc = {'src': 'TradingView EGX:EGX30 close', 'at': today, 'd': rows}
    js = json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
    open(LOCAL, 'w', encoding='utf8').write(js)
    print('EGX30 %s close %.2f (%+.2f%%) rows %d' % (today, close, chg, len(rows)))
    if dry:
        print('dry run, not uploaded')
        return
    from fcm_tok import token, call
    r = call('PATCH', 'https://firestore.googleapis.com/v1/projects/borsa-plus-f0779/databases/(default)/documents/idx/EGX30',
             {'fields': {'json': {'stringValue': js}}}, tok=token())
    print('firestore:', 'ok' if 'name' in r else r)
    return 0 if 'name' in r else 2


if __name__ == '__main__':
    sys.exit(main())
