#!/usr/bin/env python3
"""Upsert a batch of notices into Firestore notices/<id> (idempotent: same id = same doc).
usage: write_notices.py FILE.json [--push] [--dry]
FILE.json: list of {id, kind, title, body, url?, at?, stock?, src?}
Uses .fcm-sa.json (service key, never share). No push unless --push.
Only data fields are copied; kind is forced to a safe set so an item can never pose as an app release."""
import sys, json, argparse, datetime
from fcm_tok import token, call
p = argparse.ArgumentParser(); p.add_argument('file'); p.add_argument('--push', action='store_true'); p.add_argument('--dry', action='store_true')
p.add_argument('--as-news', action='store_true', help='store off-floor items as kind=news so app builds before the offfloor kind shipped still show them')
a = p.parse_args()
items = json.load(open(a.file, encoding='utf-8'))
if isinstance(items, dict): items = items.get('items') or [items]
SAFE = {'offfloor', 'news', 'disclosure', 'alert'}
t = token(); P = "projects/borsa-plus-f0779"; ok = 0; bad = []
for it in items:
    i = str(it.get('id') or '').strip()
    kind = str(it.get('kind') or 'offfloor').strip()
    if kind not in SAFE: kind = 'offfloor'
    if a.as_news and kind == 'offfloor': kind = 'news'
    title = str(it.get('title') or '').strip(); body = str(it.get('body') or '').strip()
    url = str(it.get('url') or '').strip()
    at = str(it.get('at') or '').strip()
    if not i or not title or not body:
        bad.append(i or '(no id)'); continue
    if url and not url.startswith('https://'): url = ''
    try:
        ts = datetime.datetime.fromisoformat(at.replace('Z', '+00:00')).astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except Exception:
        ts = datetime.datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')
    f = {"title": {"stringValue": title}, "body": {"stringValue": body}, "kind": {"stringValue": kind}, "at": {"timestampValue": ts}}
    if url: f["url"] = {"stringValue": url}
    for k in ('stock', 'src'):
        if it.get(k): f[k] = {"stringValue": str(it[k])[:60]}
    if a.dry:
        ok += 1; continue
    r = call("PATCH", f"https://firestore.googleapis.com/v1/{P}/databases/(default)/documents/notices/{i}", {"fields": f}, tok=t)
    if "name" in r:
        ok += 1
        if a.push:
            chn = {"news": "bp_news", "disclosure": "bp_news", "alert": "bp_alert"}.get(kind, "bp_news")
            call("POST", f"https://fcm.googleapis.com/v1/{P}/messages:send",
                 {"message": {"topic": "all", "notification": {"title": title, "body": body},
                              "data": {"kind": kind}, "android": {"priority": "HIGH", "notification": {"channel_id": chn}}}}, tok=t)
    else:
        bad.append(i + ' ' + json.dumps(r, ensure_ascii=False)[:120])
print("written:", ok, "skipped/failed:", len(bad), ("dry" if a.dry else ""))
for b in bad[:10]: print(" -", b)
# A caller must be able to tell a real write from a silent no-op: last night every item failed
# on a disabled key, this still printed "written: 0" and the feed quietly lost the batch.
if bad and not a.dry:
    print("WRITE FAILED for %d item(s)" % len(bad))
    sys.exit(1)
