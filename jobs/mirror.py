#!/usr/bin/env python3
"""Mirror the live Borsa Plus docs into the project the app reads.

The producers write the canonical docs in borsa-plus-f0779. The app (build 3.7+)
reads borsa-plus-5827a: the native side fetches docs/scan_latest, the web layer
fetches docs/session_latest, docs/funds_latest, docs/fund_latest, docs/sharia_latest,
docs/calls_latest and notices. This job copies each canonical doc across under both
its canonical name and docs/<name>, and mirrors the newest notices, so the app sees
fresh data without changing any producer.

It also drops the old seed notices (their `at` is a plain string, not a timestamp)
so the news list stays ordered by time.
"""
import json, sys, datetime, urllib.parse
from fcm_tok import token, call
import fund_nav
import hero_live
import pubdocs

SRC = "https://firestore.googleapis.com/v1/projects/borsa-plus-f0779/databases/(default)/documents"
DST = "https://firestore.googleapis.com/v1/projects/borsa-plus-5827a/databases/(default)/documents"
DOCS = ["session/latest", "scan/latest", "funds/latest", "fund/latest", "sharia/latest", "calls/latest",
        "studies/latest", "content/offfloor", "content/portfolio", "content/index"]
NOTICE_N = 25
problems = []


def flat(path):
    return path.replace("/", "_")


def mirror_docs(tok):
    n = 0
    for d in DOCS:
        r = call("GET", "%s/%s" % (SRC, d), tok=tok)
        if "_http" in r:
            problems.append("read %s: %s %s" % (d, r["_http"], r["_body"][:120]))
            continue
        fields = r.get("fields") or {}
        if d == "session/latest":
            # While today's session is live, the app copy must not carry yesterday's
            # i30/c30 close: the hero card reads it before the live feed and would
            # freeze on yesterday's close all session. Stripping here means every
            # producer's mirror step (and pubdocs, which aggregates the copied doc)
            # carries the live-ready copy; session_scan writes the real close back
            # after the close, which then mirrors through unchanged.
            fields, stripped = hero_live.stripped_session_fields(fields)
            if stripped:
                print("session/latest: stripped stale i30/c30 for the live session")
        for target in (d, "docs/" + flat(d)):
            w = call("PATCH", "%s/%s" % (DST, target), {"fields": fields}, tok=tok)
            if "_http" in w:
                problems.append("write %s: %s %s" % (target, w["_http"], w["_body"][:120]))
            else:
                n += 1
    return n


def drop_seed_notices(tok):
    r = call("GET", "%s/notices?pageSize=300&orderBy=%s" % (DST, urllib.parse.quote("at desc")), tok=tok)
    dropped = 0
    for doc in r.get("documents") or []:
        at = (doc.get("fields") or {}).get("at") or {}
        if "stringValue" in at:
            name = doc["name"].split("/documents/")[-1]
            d = call("DELETE", "%s/%s" % (DST, name), tok=tok)
            if "_http" not in d:
                dropped += 1
    return dropped


def mirror_notices(tok):
    q = "?pageSize=%d&orderBy=%s" % (NOTICE_N, urllib.parse.quote("at desc"))
    r = call("GET", "%s/notices%s" % (SRC, q), tok=tok)
    n = 0
    for doc in r.get("documents") or []:
        nid = doc["name"].split("/")[-1]
        w = call("PATCH", "%s/notices/%s" % (DST, nid), {"fields": doc.get("fields") or {}}, tok=tok)
        if "_http" in w:
            problems.append("notice %s: %s" % (nid, w["_http"]))
        else:
            n += 1
    return n


CAIRO = datetime.timezone(datetime.timedelta(hours=2))


def funds_get(tok):
    r = call("GET", "%s/funds/latest" % SRC, tok=tok)
    try:
        return json.loads(r["fields"]["json"]["stringValue"])
    except Exception:
        return None


def funds_put(tok, obj):
    body = {"fields": {"json": {"stringValue": json.dumps(obj, ensure_ascii=False)},
                       "asof": {"stringValue": obj.get("asof") or ""}}}
    r = call("PATCH", "%s/funds/latest?updateMask.fieldPaths=json&updateMask.fieldPaths=asof" % SRC, body, tok=tok)
    return "_http" not in r


def refresh_funds(tok):
    """Once a day after the close: fill the CI funds' unit prices from snduk.com."""
    now = datetime.datetime.now(CAIRO)
    doc = funds_get(tok)
    if not doc:
        return "no funds doc"
    stale = [f for f in doc.get("funds", []) if f.get("s") in ("CEX", "CTI", "CMS", "EGX30ETF")
             and (f.get("d") or "") < now.strftime("%Y-%m-%d")]
    if not stale:
        return "already current"
    if not (now.hour >= 16 or now.hour <= 7):
        return "outside the refresh window"
    try:
        return fund_nav.refresh(tok, lambda: doc, lambda o: funds_put(tok, o))
    except Exception as e:
        return "fund_nav failed: %s" % e


def main():
    tok = token()
    try:
        print("funds:", refresh_funds(tok))
    except Exception as e:
        print("funds skipped:", e)
    d = mirror_docs(tok)
    s = drop_seed_notices(tok)
    nn = mirror_notices(tok)
    # aggregate docs for the read-optimised app (docs/pub_live, docs/pub_daily); nothing is replaced
    try:
        pub = pubdocs.main(tok)
    except Exception as e:
        pub = {"error": "%s: %s" % (type(e).__name__, e)}
    problems.extend(pubdocs.problems)
    print(json.dumps({"docs": d, "seed_dropped": s, "notices": nn, "pub": pub,
                      "problems": problems}, ensure_ascii=False))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
