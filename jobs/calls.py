#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Forward test of the global spillover study: dated, falsifiable calls with a timestamped log.

  calls.py --init    log the calls + baseline once (refuses if already started)
  calls.py --snap    append today's EGX30 / USDEGP / SPY / EEM snapshot (idempotent per day), then --check
  calls.py --check   resolve every call whose date passed, log each status change with a timestamp,
                     recompute hit rate, PATCH Firestore calls/latest (data only)
State file: calls_state.json (backup). Sources: TradingView scanner, same as session_scan.py.
"""
import json, os, sys, datetime, urllib.request
D = os.path.dirname(os.path.abspath(__file__)); ST = os.path.join(D, 'calls_state.json')
UA = 'Mozilla/5.0'; TZ = datetime.timezone(datetime.timedelta(hours=2))
URL = 'https://firestore.googleapis.com/v1/projects/borsa-plus-f0779/databases/(default)/documents/calls/latest'
END = '2027-03-01'

def now(): return datetime.datetime.now(TZ).strftime('%Y-%m-%d %H:%M')
def today(): return datetime.datetime.now(TZ).strftime('%Y-%m-%d')

def tv(region, ticks):
    b = json.dumps({"symbols": {"tickers": ticks, "query": {"types": []}}, "columns": ["close", "change"]}).encode()
    r = urllib.request.Request('https://scanner.tradingview.com/%s/scan' % region, b, {'User-Agent': UA, 'Content-Type': 'application/json'})
    return {x['s']: x['d'] for x in json.loads(urllib.request.urlopen(r, timeout=25).read())['data']}

def snapshot():
    e = tv('egypt', ['EGX:EGX30']); f = tv('forex', ['FX_IDC:USDEGP']); a = tv('america', ['AMEX:SPY', 'AMEX:EEM'])
    return {'d': today(), 'egx': e['EGX:EGX30'][0], 'egx_c': e['EGX:EGX30'][1], 'usd': f['FX_IDC:USDEGP'][0],
            'spy': a['AMEX:SPY'][0], 'spy_c': a['AMEX:SPY'][1], 'eem': a['AMEX:EEM'][0], 'at': now()}

CALLS = [
 {'id': 'C1', 'due': END, 't': 'EGX30 بالجنيه يقفل يوم 1 مارس 2027 أعلى من إغلاق 30 نوفمبر', 'why': 'التعويم والتضخم والصدمات القريبة غالبًا موجبة للمؤشر بالجنيه على 3 شهور (الخلاصة 2 و3)'},
 {'id': 'C2', 'due': END, 't': 'الدولار/الجنيه يوم 1 مارس 2027 أعلى من سعره عند بداية الاختبار', 'why': 'الجنيه هو قناة الانتقال الأولى وبيضعف مع الوقت (الخلاصة 1)'},
 {'id': 'C3', 'due': END, 't': 'EGX30 بالدولار يكسب أقل من EGX30 بالجنيه خلال الفترة', 'why': 'المكسب الاسمي بالجنيه أغلبه ظاهرة عملة (الخلاصة 5). بيتحسب من C1 وC2: عائد الجنيه ناقص عائد الدولار'},
 {'id': 'C4', 'due': '2026-12-31', 'win': ['2026-12-01', '2026-12-31'], 't': 'EGX30 ما يقفلش في ديسمبر 2026 تحت -10% من إغلاق 30 نوفمبر في أي جلسة', 'why': 'من غير صدمة مالية عالمية، أقصى هبوط شهري في الأحداث كان أقل من 10% (جدول الأحداث)'},
 {'id': 'C5', 'due': END, 'win': ['2026-12-01', END], 't': 'ارتباط التغير اليومي لـEGX30 مع S&P 500 (SPY) خلال الفترة يطلع أقل من 0.30', 'why': 'الارتباط ضعيف هيكليًا 0.10-0.16 ويقفز لـ0.3-0.4 في الأزمات العالمية بس (الأنظمة الأربعة)'},
 {'id': 'C6', 'due': END, 'win': ['2026-12-01', END], 'cond': True, 't': 'شرطي: لو الدولار/الجنيه ارتفع 5% أو أكتر على أي 20 جلسة، يبقى EGX30 على نفس الفترة موجب', 'why': 'الأسهم المصرية تحوط ضد ضعف الجنيه على 3 شهور فأكتر. لو الشرط ما حصلش تتسجل «لم يتحقق الشرط» وما تتحسبش'},
]

def load():
    if os.path.exists(ST):
        return json.load(open(ST, encoding='utf8'))
    # CI: no disk between runs, so the state comes back from Firestore
    try:
        import state
        return state.get('calls_state')
    except Exception as e:
        print('state read failed:', e)
        return None

def save(s):
    s['updated'] = now()
    res = [c for c in s['calls'] if c['status'] in ('hit', 'miss')]
    s['hits'] = sum(1 for c in res if c['status'] == 'hit'); s['resolved'] = len(res)
    s['rate'] = round(100.0 * s['hits'] / len(res), 1) if res else None
    s['pending'] = sum(1 for c in s['calls'] if c['status'] == 'pending')
    js = json.dumps(s, ensure_ascii=False, separators=(',', ':'))
    try:
        open(ST, 'w', encoding='utf8').write(js)
    except Exception:
        pass
    try:
        import state
        state.put('calls_state', s)
    except Exception as e:
        print('state write failed:', e)
    sys.path.insert(0, D)
    from fcm_tok import token, call
    # a real Firestore timestamp next to the human string, so freshness checks can read it
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    r = call('PATCH', URL, {'fields': {'updated': {'stringValue': s['updated']},
                                       'at': {'timestampValue': stamp},
                                       'json': {'stringValue': js}}}, tok=token())
    print('hits %s/%s rate %s pending %s | firestore %s' % (s['hits'], s['resolved'], s['rate'], s['pending'], 'ok' if 'name' in r else r))

def corr(x, y):
    n = len(x)
    if n < 20: return None
    mx, my = sum(x) / n, sum(y) / n
    sx = sum((a - mx) ** 2 for a in x) ** .5; sy = sum((b - my) ** 2 for b in y) ** .5
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy) if sx and sy else None

def evaluate(s):
    sn = sorted(s['snaps'], key=lambda r: r['d']); b = s['base']; t = today()
    def log(c, st, note):
        c['status'] = st; c['resolved_at'] = now(); c['note'] = note
        s['log'].append({'at': now(), 'id': c['id'], 'event': st, 'note': note}); print(c['id'], st, note)
    for c in s['calls']:
        if c['status'] != 'pending' or t < c['due']: continue
        last = [r for r in sn if r['d'] >= c['due']] or None
        if not last: continue   # no snapshot on/after the due date yet
        r = last[0]; i = c['id']
        if i == 'C1':
            log(c, 'hit' if r['egx'] > b['egx'] else 'miss', 'EGX30 %.1f مقابل %.1f (%s)' % (r['egx'], b['egx'], r['d']))
        elif i == 'C2':
            log(c, 'hit' if r['usd'] > b['usd'] else 'miss', 'USDEGP %.2f مقابل %.2f (%s)' % (r['usd'], b['usd'], r['d']))
        elif i == 'C3':
            e = r['egx'] / b['egx']; u = e / (r['usd'] / b['usd'])
            log(c, 'hit' if u < e else 'miss', 'بالجنيه %+.1f%% وبالدولار %+.1f%%' % ((e - 1) * 100, (u - 1) * 100))
        elif i == 'C4':
            w = [x for x in sn if c['win'][0] <= x['d'] <= c['win'][1]]
            if len(w) < 10: log(c, 'void', 'لقطات أقل من 10، مش كفاية للحكم'); continue
            lo = min(x['egx'] for x in w); dd = (lo / b['egx'] - 1) * 100
            log(c, 'hit' if dd > -10 else 'miss', 'أدنى إغلاق مسجل %.1f (%+.1f%%) من %d لقطة' % (lo, dd, len(w)))
        elif i == 'C5':
            w = [x for x in sn if c['win'][0] <= x['d'] <= c['win'][1]]
            k = corr([x['egx_c'] for x in w], [x['spy_c'] for x in w])
            if k is None: log(c, 'void', 'لقطات أقل من 20'); continue
            log(c, 'hit' if k < 0.30 else 'miss', 'الارتباط %.2f على %d جلسة' % (k, len(w)))
        elif i == 'C6':
            w = [x for x in sn if c['win'][0] <= x['d'] <= c['win'][1]]; trig = []
            for a in range(len(w)):
                for z in range(a + 1, min(a + 21, len(w))):
                    if w[z]['usd'] / w[a]['usd'] - 1 >= 0.05: trig.append((a, z))
            if not trig: log(c, 'not_triggered', 'الدولار/الجنيه ما ارتفعش 5% على أي 20 جلسة'); continue
            ok = [w[z]['egx'] > w[a]['egx'] for a, z in trig]
            log(c, 'hit' if all(ok) else 'miss', 'الشرط حصل %d مرة، EGX30 موجب في %d منها' % (len(ok), sum(ok)))

def main():
    a = sys.argv[1:]
    s = load()
    if '--init' in a:
        if s: raise SystemExit('already started %s' % s['started'])
        e = {'d': '2026-11-30', 'egx': 51151.8, 'egx_c': 0.8}
        sp = snapshot()
        base = {'d': '2026-11-30', 'egx': 51151.8, 'usd': sp['usd'], 'spy': sp['spy'], 'eem': sp['eem'],
                'note': 'EGX30 إغلاق 30 نوفمبر (TradingView). باقي الأرقام لقطة %s وقت بدء الاختبار' % sp['at']}
        s = {'started': now(), 'end': END, 'base': base, 'calls': [dict(c, status='pending') for c in CALLS], 'snaps': [sp],
             'log': [{'at': now(), 'id': '-', 'event': 'start', 'note': 'اتسجل %d توقعات قبل ما أي نتيجة تظهر' % len(CALLS)}] +
                    [{'at': now(), 'id': c['id'], 'event': 'logged', 'note': c['t']} for c in CALLS],
             'study': 'global-spillover-study 2026-12-01 (EGX30 data to 2026-10-27)'}
        print('started', json.dumps(base, ensure_ascii=False)); save(s); return
    if not s: raise SystemExit('run --init first')
    if '--snap' in a:
        from trading_day import close_is_final, refuse_reason
        if not close_is_final():
            print('GUARD: no %s snap - %s' % (today(), refuse_reason()))
        else:
            sp = snapshot()
            prev = [r for r in s['snaps'] if r['d'] < sp['d']]
            last = max(prev, key=lambda r: r['d']) if prev else None
            if last and last.get('egx') == sp['egx'] and last.get('egx_c') == sp['egx_c']:
                print('GUARD: feed still shows %s numbers - it has not rolled to %s, no snap' % (last['d'], sp['d']))
            else:
                s['snaps'] = [r for r in s['snaps'] if r['d'] != sp['d']] + [sp]
                print('snap', sp)
    evaluate(s); save(s)

if __name__ == '__main__': main()
