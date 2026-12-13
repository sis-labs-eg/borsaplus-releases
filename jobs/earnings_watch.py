#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Weekly earnings watch: company disclosures that carry financial results -> refresh those stocks'
fundamentals (data only, no push, no build).

1. Read the disclosure list from Numbstr (company + general) for the last N days (default 7).
2. Keep the ones whose headline says results/statements (نتائج أعمال، القوائم المالية، نتائج مالية،
   قوائم مالية، أرباح، خسائر) — dividend/coupon/BoD-minutes items are skipped.
3. Pull the ticker out of the headline: "(COMI.CA)" or "(COMI)".
4. For each ticker not seen before, run fund_scan.py --only CODE --fresh (S&P via stockanalysis,
   1 request/second), then fund_extras.py --apply so profiles/analyst targets/aliases survive.
5. Remember handled disclosures in earnings_seen.json.

usage: earnings_watch.py [--days 7] [--dry] [--max 6]
Exit 0 on success; prints one line per refreshed ticker.
"""
import sys, os, re, json, html, subprocess, urllib.request, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SEEN = os.path.join(HERE, 'earnings_seen.json')
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"}
RESULT_WORDS = ['نتائج أعمال', 'نتائج الاعمال', 'نتائج مالية', 'القوائم المالية', 'قوائم مالية',
                'النتائج المالية', 'نتائج النشاط', 'أرباح', 'ارباح', 'خسائر', 'الميزانية العمومية']


def get(url, timeout=25):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read().decode('utf-8', 'replace')


def strip_tags(s):
    s = re.sub(r'<[^>]+>', ' ', s or '')
    return re.sub(r'\s+', ' ', html.unescape(s)).strip()



def load_seen():
    """Handled disclosures. CI runners start with an empty disk, so Firestore first, file second."""
    try:
        import state as _state
        s = _state.get('earnings_seen')
        if s:
            return s
    except Exception as e:
        print('state read failed:', str(e)[:80])
    try:
        return json.load(open(SEEN, encoding='utf-8'))
    except Exception:
        return {}


def save_seen(seen):
    try:
        json.dump(seen, open(SEEN, 'w', encoding='utf-8'), ensure_ascii=False)
    except Exception:
        pass
    try:
        import state as _state
        if not _state.put('earnings_seen', seen):
            print('STATE WRITE FAILED - earnings_seen did not persist')
    except Exception as e:
        print('state write failed:', str(e)[:80])


def disclosures():
    out = []
    for page in ('https://numbstr.com/disclosures/company', 'https://numbstr.com/disclosures/general'):
        try:
            h = get(page)
        except Exception as e:
            print('fetch fail', page, str(e)[:80])
            continue
        for blk in h.split('<div class="card mb-4">')[1:]:
            m = re.search(r'href="(https://numbstr\.com/disclosures/[0-9a-f\-]{8,40})"', blk)
            if not m:
                continue
            url = m.group(1)
            tm = re.search(r'</a>\s*<small[^>]*>\s*(\d{2}/\d{2}/\d{4})\s*</small>', blk)
            title = strip_tags(blk[:blk.find('</a>') + 4])
            out.append({'id': url.rsplit('/', 1)[-1][:12], 'title': title, 'url': url,
                        'date': tm.group(1) if tm else ''})
    return out


def main():
    dry = '--dry' in sys.argv
    days = int(sys.argv[sys.argv.index('--days') + 1]) if '--days' in sys.argv else 7
    mx = int(sys.argv[sys.argv.index('--max') + 1]) if '--max' in sys.argv else 6
    seen = load_seen()

    cutoff = datetime.datetime.now() - datetime.timedelta(days=days)
    codes, picked = [], []
    for it in disclosures():
        if it['id'] in seen:
            continue
        if not any(w in it['title'] for w in RESULT_WORDS):
            continue
        try:
            d = datetime.datetime.strptime(it['date'], '%d/%m/%Y')
        except Exception:
            d = None
        if d and d < cutoff:
            seen[it['id']] = 'old'
            continue
        m = re.search(r'\(([A-Z][A-Z0-9]{1,9})(?:\.CA)?\)', it['title'])
        if not m:
            seen[it['id']] = 'no code'
            continue
        code = m.group(1)
        picked.append((code, it))
        if code not in codes:
            codes.append(code)

    print('results disclosures in window:', len(picked), '| tickers:', ','.join(codes) or '-')
    if not codes:
        print('nothing to refresh')
        return 0

    todo = codes[:mx]
    for code, it in picked:
        print(('DRY ' if dry else '') + 'disclosure', code, '|', it['title'][:70])
    if dry:
        return 0

    env = dict(os.environ)
    r = subprocess.run([sys.executable, os.path.join(HERE, 'fund_scan.py'), '--only', ','.join(todo), '--fresh'],
                       capture_output=True, text=True, env=env, cwd=HERE)
    tail = (r.stdout or r.stderr).strip().splitlines()[-3:]
    print('fund_scan:', ' | '.join(tail)[:300])
    if r.returncode != 0:
        print('fund_scan failed rc', r.returncode)
        return 1
    r2 = subprocess.run([sys.executable, os.path.join(HERE, 'fund_extras.py'), '--apply'],
                        capture_output=True, text=True, env=env, cwd=HERE)
    print('fund_extras:', (r2.stdout or r2.stderr).strip().splitlines()[-1][:200])

    # say honestly which tickers the source had nothing for
    got, empty = [], []
    try:
        F = json.load(open(os.path.join(HERE, 'fund_latest.json'), encoding='utf8'))
        for code in todo:
            rec = ((F.get('d') or {}).get(code) or {})
            (got if (rec.get('rev') or rec.get('ni') or rec.get('eps') or rec.get('fy')) else empty).append(code)
        print('with data:', ','.join(got) or '-', '| no data from source:', ','.join(empty) or '-')
    except Exception as e:
        print('verify skipped', str(e)[:60])
    for code, it in picked:
        seen[it['id']] = code
    save_seen(seen)
    print('refreshed:', ','.join(got) or '-')
    return 0


if __name__ == '__main__':
    sys.exit(main())
