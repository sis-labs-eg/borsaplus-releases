#!/usr/bin/env python3
"""Write official EGX company disclosures into the app's notices table.

Input: a JSON file with rows scraped in the browser from
  https://www.egx.com.eg/ar/NewsSearch.aspx?com=&word=&from=DD/MM/YYYY&to=DD/MM/YYYY&isin=&sec_id=20
Each row: {"id": "<NewsID>", "title": "...", "date": "DD/MM/YYYY"}
usage: egx_disc.py FILE.json [--date DD/MM/YYYY] [--dry]

Only rows whose page date matches --date (default: today, Cairo) are written. Ids are the official
NewsID, so a re-run is idempotent. The page carries no per-item time, so `at` is midnight Cairo of that
date and the body states the date instead of inventing a clock time.
"""
import sys, json, argparse, datetime, subprocess, os, re

HERE = os.path.dirname(os.path.abspath(__file__))
CAIRO = datetime.timezone(datetime.timedelta(hours=2))

p = argparse.ArgumentParser()
p.add_argument('file')
p.add_argument('--date', default=None, help='DD/MM/YYYY (default: today in Cairo)')
p.add_argument('--dry', action='store_true')
a = p.parse_args()

today = datetime.datetime.now(CAIRO).date()
target = a.date or today.strftime('%d/%m/%Y')
rows = json.load(open(a.file, encoding='utf-8'))
if isinstance(rows, dict):
    rows = rows.get('items') or rows.get('rows') or []

seen, keep = {}, []
for r in rows:
    nid = str(r.get('id') or '').strip()
    if not nid.isdigit() or nid in seen:
        continue
    if str(r.get('date') or '').strip() != target:
        continue
    title = str(r.get('title') or '').strip()
    if not title:
        continue
    seen[nid] = 1
    keep.append((int(nid), nid, title))

keep.sort(key=lambda x: -x[0])          # newest NewsID first: the site's own order
at = datetime.datetime.strptime(target, '%d/%m/%Y').replace(tzinfo=CAIRO)
at_utc = at.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
COUPON = re.compile('توريق|صكوك|كوبون')   # bond / securitisation notices, not company news
items = [{"id": "egx-" + nid,
          "kind": "coupon" if COUPON.search(title) else "disclosure",
          "title": ("كوبون | " + title)[:300] if COUPON.search(title) else title[:300],
          "body": "إفصاح رسمي من البورصة المصرية بتاريخ %s. النص الكامل على صفحة الإفصاح الرسمية." % target,
          "url": "https://www.egx.com.eg/ar/NewsDetails.aspx?NewsID=" + nid,
          "at": at_utc, "src": "البورصة المصرية"} for _, nid, title in keep]

print('rows=%d unique_for_%s=%d' % (len(rows), target, len(items)))
if not items:
    print('nothing to write')
    sys.exit(0)
if a.dry:
    for it in items[:5]:
        print(' ', it['id'], it['title'][:70])
    sys.exit(0)
tmp = '/tmp/egx_disc_batch.json'
json.dump(items, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
r = subprocess.run([sys.executable, os.path.join(HERE, 'write_notices.py'), tmp])
sys.exit(r.returncode)
