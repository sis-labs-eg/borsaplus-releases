#!/usr/bin/env python3
"""Rebuild the app's content docs from their sources (server-side, no build needed).

  content/offfloor  <- every notices doc with kind=offfloor (title/body/url/at), newest first
  content/portfolio <- the paper-portfolio definition (capital/start/cash/positions/notes)
  content/index     <- the registry of published content pages the app lists

Run after publishing any off-floor item (write_notices.py FILE.json) so the app's
off-floor section updates live. usage: content_sync.py [--dry]
"""
import json, sys, datetime
from fcm_tok import token, call

P = "projects/borsa-plus-f0779"
BASE = f"https://firestore.googleapis.com/v1/{P}/databases/(default)/documents/"
DRY = "--dry" in sys.argv


def sv(f, k):
    return (f.get(k) or {}).get("stringValue", "")


def iso(f, k):
    v = (f.get(k) or {})
    s = v.get("timestampValue") or v.get("stringValue") or ""
    if not s:
        return ""
    return s.replace("Z", "+00:00")


def put(path, doc, t):
    body = {"fields": {"json": {"stringValue": json.dumps(doc, ensure_ascii=False)}}}
    if DRY:
        print("dry", path, len(json.dumps(doc, ensure_ascii=False)))
        return True
    r = call("PATCH", BASE + path, body, tok=t)
    ok = "name" in r
    print(("ok " if ok else "FAIL ") + path, "" if ok else json.dumps(r, ensure_ascii=False)[:200])
    return ok


def main():
    t = token()
    r = call("GET", BASE + "notices?pageSize=300", None, tok=t)
    items = []
    for d in r.get("documents", []):
        f = d.get("fields", {})
        if sv(f, "kind") != "offfloor":
            continue
        items.append({"t": sv(f, "title"), "b": sv(f, "body"), "url": sv(f, "url"), "at": iso(f, "at")})
    items.sort(key=lambda x: x["at"], reverse=True)
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=2)))
    today = now.strftime("%Y-%m-%d")
    put("content/offfloor", {
        "title": "التداول خارج المقصورة",
        "updated": today,
        "blocks": [{"type": "item", "t": i["t"], "b": i["b"], "at": i["at"], "url": i["url"]} for i in items],
    }, t)
    print("offfloor items:", len(items))


if __name__ == "__main__":
    main()
