#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Keep the parts of fund/latest that fund_scan.py does NOT produce.

fund_scan.py rebuilds fund_latest.json from stockanalysis only, so a weekly run drops the profile
fields (hq, ceo, isin, board, holders, subs, activity, web), the analyst consensus (af), the
collector's TTM block for stocks S&P misses, and the ISIN->ticker aliases (NAPR/FCMD/MKIT).

usage:
  python3 fund_extras.py --save     # snapshot the extras from the current fund_latest.json
  python3 fund_extras.py --apply    # put the snapshot back into fund_latest.json and upload
  python3 fund_extras.py --apply --no-upload
"""
import json, os, sys

D = os.path.dirname(os.path.abspath(__file__))
FUND = os.path.join(D, 'fund_latest.json')
EXTRAS = os.path.join(D, 'fund_extras.json')
PROFILE = ['hq', 'ceo', 'ceo_source', 'isin', 'board', 'holders', 'subs', 'activity', 'web',
           'desc', 'founded', 'ipo', 'list', 'af', 'pe', 'pes', 'epsfy']
ALIAS = {'NAPR': 'EGS370O1C013', 'FCMD': 'EGS3I0S1C019', 'MKIT': 'EGS659O1C015'}


def save():
    F = json.load(open(FUND, encoding='utf8'))
    keep = {}
    for code, rec in F['d'].items():
        e = {k: rec[k] for k in PROFILE if k in rec}
        if rec.get('t') and rec.get('src') == 'collector':
            e['t'] = rec['t']; e['tas'] = rec.get('tas', '')
        if e:
            keep[code] = e
    json.dump({'saved': F.get('asof'), 'd': keep}, open(EXTRAS, 'w', encoding='utf8'),
              ensure_ascii=False, separators=(',', ':'))
    print('saved extras for', len(keep), 'codes')


def apply(upload=True):
    F = json.load(open(FUND, encoding='utf8'))
    E = json.load(open(EXTRAS, encoding='utf8'))['d']
    n = 0
    for code, e in E.items():
        rec = F['d'].setdefault(code, {})
        for k, v in e.items():
            rec.setdefault(k, v) if k in ('t', 'tas') else rec.setdefault(k, v)
        n += 1
    for new, old in ALIAS.items():
        if old in F['d'] and new not in F['d']:
            F['d'][new] = dict(F['d'][old]); n += 1
    F['n'] = len(F['d'])
    js = json.dumps(F, ensure_ascii=False, separators=(',', ':'))
    open(FUND, 'w', encoding='utf8').write(js)
    print('applied extras to', n, 'codes, docs', F['n'], 'bytes', len(js.encode()))
    if not upload:
        return
    sys.path.insert(0, D)
    from fcm_tok import token, call
    r = call('PATCH', 'https://firestore.googleapis.com/v1/projects/borsa-plus-f0779/databases/(default)/documents/fund/latest',
             {'fields': {'asof': {'stringValue': F.get('asof', '')}, 'json': {'stringValue': js}}}, tok=token())
    print('firestore:', 'ok' if 'name' in r else r)


if __name__ == '__main__':
    if '--save' in sys.argv:
        save()
    if '--apply' in sys.argv:
        apply(upload='--no-upload' not in sys.argv)
