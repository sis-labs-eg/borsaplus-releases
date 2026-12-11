#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Merge a published sharia screening into Firestore sharia/latest (data only, no build).

The published lists (كاشف، نور البورصة، EGXBot، مؤشر EGX33) are JavaScript pages, so the reading is done
in the cloud browser and written to a small JSON file; this script does the safe part: merge, record the
source date, never drop a stock, never touch another source's flags, and PATCH the doc the app reads.

input file shape:
  {"source": "kasheif", "date": "2026-12-01",
   "verdicts": {"COMI": "no", "ABUK": "ok", "RAYA": "wait", "XYZ": "hidden"},
   "purif": {"COMI": 1.2}}

verdict codes map to the app's v field: ok (متوافق), no (غير متوافق), wait (في انتظار القوائم المالية),
hidden (تم حجب إعلان الموقف الشرعي).

usage:
  sharia_refresh.py --from FILE [--dry]
  sharia_refresh.py --check        # print each source's date and how stale it is
"""
import json, sys, argparse, datetime

URL = 'https://firestore.googleapis.com/v1/projects/borsa-plus-f0779/databases/(default)/documents/sharia/latest'
V = {'ok': 'ok', 'no': 'no', 'wait': 'wait', 'hidden': 'hidden'}
# Sources that are dead: their stored date never moves again, so a staleness gate must not
# count them as "the list is old". They stay in the doc for the record, nothing else.
DEAD = {'halalinv', 'murakib'}
# murakib.com: the domain is now a parked for-sale page (checked 2026-12-11), so the list can never move again.
# Its last known list stays in the doc as history, and it no longer counts as a live source in the gate.
NAMES = {'kasheif': 'كاشف', 'noor': 'نور البورصة', 'egxbot': 'EGXBot (غير رسمي)', 'egx33': 'مؤشر الشريعة EGX33',
         'islamicly': 'إسلاميكلي', 'murakib': 'المراقب', 'halalinv': 'حلال إنفستفاي'}


def load(tok_call, token):
    r = tok_call('GET', URL, tok=token)
    if 'fields' not in r:
        raise SystemExit('sharia/latest not readable: %s' % r)
    return json.loads(r['fields']['json']['stringValue'])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--from', dest='src', default='')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--max-age', type=int, default=0,
                    help='with --check: exit 3 when a live source or the doc is older than this many days')
    a = ap.parse_args()
    sys.path.insert(0, '/downloads/egx11')
    from fcm_tok import token, call
    doc = load(call, token())
    stocks = doc.setdefault('stocks', {})
    srcs = doc.setdefault('srcs', [])

    if a.check:
        today = datetime.date.today()
        worst = 0
        for s in srcs:
            try:
                age = (today - datetime.date.fromisoformat(s.get('date', ''))).days
            except Exception:
                age = -1
            dead = s.get('id') in DEAD
            print('%-10s %-28s date=%s age=%sd%s' % (s.get('id'), s.get('name'), s.get('date'), age,
                                                     '  (dead source, not counted)' if dead else ''))
            if not dead:
                worst = max(worst, age)
        try:
            doc_age = (today - datetime.date.fromisoformat(doc.get('asof') or '')).days
        except Exception:
            doc_age = -1
        try:
            read_age = (today - datetime.date.fromisoformat(doc.get('read') or '')).days
        except Exception:
            read_age = -1
        print('stocks', len(stocks), 'asof', doc.get('asof'),
              '| oldest live source %dd, asof %dd, last read %s (%s)'
              % (worst, doc_age, doc.get('read') or 'never', ('%dd' % read_age) if read_age >= 0 else 'n/a'))
        # The gate asks "did the scheduled read run", not "did a source publish": a source can sit
        # on the same list for weeks while the read itself keeps landing every Monday and Friday.
        # Until a read carries its own `read` stamp, fall back to asof so an older doc still gates.
        if read_age >= 0:
            gate_age, gate_name = read_age, 'last read %s' % doc.get('read')
        else:
            gate_age, gate_name = doc_age, 'asof %s (no read stamp yet)' % doc.get('asof')
        if a.max_age and (gate_age < 0 or gate_age > a.max_age):
            print('STALE: %s is %s old - older than %dd'
                  % (gate_name, ('%dd' % gate_age) if gate_age >= 0 else '?', a.max_age))
            sys.exit(3)
        return

    if not a.src:
        raise SystemExit('pass --from FILE or --check')
    data = json.load(open(a.src, encoding='utf8'))
    src = str(data.get('source') or '').strip()
    date = str(data.get('date') or '').strip()
    verdicts = data.get('verdicts') or {}
    purif = data.get('purif') or {}
    read = str(data.get('read') or '').strip()   # when the browser read this list, YYYY-MM-DD
    if src not in NAMES:
        raise SystemExit('unknown source %r (known: %s)' % (src, ','.join(NAMES)))
    if not date:
        raise SystemExit('the file must carry the published date of the list')
    changed = same = unknown = 0
    for sym, v in verdicts.items():
        v = V.get(str(v).strip().lower())
        if not v:
            continue
        rec = stocks.get(sym)
        if rec is None:
            unknown += 1
            continue
        before = (rec.get('v'), (rec.get('src') or {}).get(src))
        rec['v'] = v
        rec.setdefault('src', {})[src] = 1
        if sym in purif:
            rec['pr'] = purif[sym]
        if before != (rec['v'], 1):
            changed += 1
        else:
            same += 1
    # record the source date (keep the note, refresh the date)
    hit = False
    for s in srcs:
        if s.get('id') == src:
            if s.get('date') != date:
                print('source %s: %s -> %s' % (src, s.get('date'), date))
                s['date'] = date
            hit = True
    if not hit:
        srcs.append({'id': src, 'name': NAMES[src], 'kind': 'screen', 'date': date, 'note': ''})
    doc['asof'] = max([s.get('date', '') for s in srcs] + [doc.get('asof') or ''])
    # read = when the reading itself ran, carried by the input file. asof only moves when a source
    # publishes something new, so freshness is judged on read: a Monday where nothing changed keeps
    # asof at the old date and moves read forward. A merge of an old file never invents a read.
    if read:
        doc['read'] = max([doc.get('read') or '', read])
    js = json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
    print('%s %s: changed %d, unchanged %d, codes not in the universe %d' % (src, date, changed, same, unknown))
    print('stocks', len(stocks), 'asof', doc['asof'], 'read', doc.get('read') or '(not recorded)', 'bytes', len(js.encode()))
    if a.dry:
        print('dry run, not uploaded')
        return
    fields = {'asof': {'stringValue': doc['asof']}, 'json': {'stringValue': js}}
    if doc.get('read'):   # top-level too, so the watchdog reads the read stamp without parsing json
        fields['read'] = {'stringValue': doc['read']}
    r = call('PATCH', URL, {'fields': fields}, tok=token())
    print('firestore:', 'ok' if 'name' in r else r)


if __name__ == '__main__':
    main()
