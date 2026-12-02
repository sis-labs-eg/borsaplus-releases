#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Keep the home hero card live during the session without an app build.

The hero (extras.js heroLive) reads Firestore session/latest first:
    if (S.i30 !== undefined && S.i30 !== null) -> shows S.i30 with the close label
and only falls back to the live feed (window.MKT_LIVE, refreshed every 60s) when i30 is absent.

session/latest is written once a day by session_scan.py after the close, so during the next
session the hero keeps showing yesterday's close while the indices board below it is live.

This job removes i30/c30 from session/latest on a session day, while the market is open and before
today's close has been written, so the hero falls back to the live EGX30. Nothing else in the doc
changes: the session summary card does not read i30/c30 (only heroLive does). session_scan.py writes
i30/c30 back at 16:32 with the real close, so the close label returns by itself.

usage: hero_live.py [--dry]
"""
import json, sys, datetime, urllib.request

TZ = datetime.timezone(datetime.timedelta(hours=2))  # Cairo
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"}
FS = "https://firestore.googleapis.com/v1/projects/borsa-plus-f0779/databases/(default)/documents/"
MUB = "https://www.mubasher.info/api/v1/tadawuly/marketIndex/EGX/indices"


def get_json(url):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25))


def main():
    dry = "--dry" in sys.argv
    today = datetime.datetime.now(TZ).date().isoformat()
    try:
        idx = get_json(MUB)["data"]
    except Exception as e:
        print("mubasher failed:", str(e)[:120])
        return 1
    egx30 = next((o for o in idx if o.get("code") == "EGX30"), None)
    live_date = (egx30 or {}).get("priceDate") or ""
    print("mubasher EGX30 priceDate=%s value=%s | today(cairo)=%s" % (live_date, (egx30 or {}).get("value"), today))
    if live_date != today:
        print("no session today (priceDate is not today) - nothing to do")
        return 0

    from fcm_tok import token, call
    t = token()
    r = call("GET", FS + "session/latest", tok=t)
    if "fields" not in r:
        print("session/latest unreadable:", json.dumps(r, ensure_ascii=False)[:200])
        return 1
    doc = json.loads(r["fields"]["json"]["stringValue"])
    print("session/latest d=%s at=%s i30=%s c30=%s" % (doc.get("d"), doc.get("at"), doc.get("i30"), doc.get("c30")))
    if doc.get("d") == today:
        print("today's close is already written - leaving the close in place")
        return 0
    if "i30" not in doc and "c30" not in doc:
        print("i30/c30 already absent - hero is already on the live feed")
        return 0

    doc.pop("i30", None)
    doc.pop("c30", None)
    if dry:
        print("DRY would write without i30/c30; keys would be:", ",".join(doc.keys()))
        return 0
    w = call("PATCH", FS + "session/latest?updateMask.fieldPaths=json",
             {"fields": {"json": {"stringValue": json.dumps(doc, ensure_ascii=False)}}}, tok=t)
    if "name" not in w:
        print("WRITE FAILED", json.dumps(w, ensure_ascii=False)[:200])
        return 1
    back = json.loads(call("GET", FS + "session/latest", tok=t)["fields"]["json"]["stringValue"])
    print("written. session/latest now d=%s at=%s i30=%s c30=%s keys=%s" % (
        back.get("d"), back.get("at"), back.get("i30"), back.get("c30"), ",".join(back.keys())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
