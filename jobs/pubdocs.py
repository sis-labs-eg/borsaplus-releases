#!/usr/bin/env python3
"""Publish the app's read-optimised aggregate docs (docs/pub_live, docs/pub_daily).

Why: build 3.12 reads 12 requests / 36 documents on every page load (the native side
reloads the page on start, on every resume, on the 15-minute timer and on pull-to-refresh)
and 25 documents every minute while the page is alive (the notices query). Measured usage
was ~5.5k document reads a day for one user.

These two documents carry the same data:
  docs/pub_live   session summary + the 25 newest notices      (~21 KB, changes hourly/16:32)
  docs/pub_daily  scan + sharia + studies + funds + calls + content pages  (~185 KB, changes daily)

Nothing is replaced: every existing doc keeps being written exactly as before, so builds up
to 3.12 keep working unchanged. Only build 3.13+ reads the aggregates.

Runs at the end of mirror.py, so it aggregates what was just copied into the app project.
"""
import json
import sys
import time
import datetime
import urllib.parse

from fcm_tok import call

DST = "https://firestore.googleapis.com/v1/projects/borsa-plus-5827a/databases/(default)/documents"
NOTICE_N = 25          # same number mirror.py copies, so the news list is identical
MAX_DOC = 900000       # Firestore allows 1 MiB per document; keep a margin
CAIRO = datetime.timezone(datetime.timedelta(hours=2))
problems = []


def sval(f, k):
    return ((f or {}).get(k) or {}).get("stringValue", "")


def doc_json(tok, path):
    """The `json` string field of a doc in the app project, parsed."""
    r = call("GET", "%s/%s" % (DST, path), tok=tok)
    if "_http" in r:
        problems.append("read %s: %s" % (path, r["_http"]))
        return None
    raw = sval(r.get("fields") or {}, "json")
    if not raw:
        problems.append("read %s: no json field" % path)
        return None
    try:
        return json.loads(raw)
    except Exception as e:
        problems.append("parse %s: %s" % (path, e))
        return None


def notices(tok):
    q = "?pageSize=%d&orderBy=%s" % (NOTICE_N, urllib.parse.quote("at desc"))
    r = call("GET", "%s/notices%s" % (DST, q), tok=tok)
    if "_http" in r:
        problems.append("read notices: %s" % r["_http"])
        return None
    out = []
    for d in r.get("documents") or []:
        f = d.get("fields") or {}
        at = f.get("at") or {}
        out.append({
            "id": d["name"].split("/")[-1],
            "title": sval(f, "title"),
            "body": sval(f, "body"),
            "kind": sval(f, "kind") or "info",
            "at": at.get("timestampValue") or at.get("stringValue") or "",
            "url": sval(f, "url"),
            "version": sval(f, "version"),
        })
    return out


def put(tok, name, obj):
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > MAX_DOC:
        problems.append("%s too large: %d bytes" % (name, len(raw)))
        return None
    body = {"fields": {"json": {"stringValue": raw},
                       "v": {"integerValue": str(obj["v"])},
                       "at": {"stringValue": obj["at"]}}}
    r = call("PATCH", "%s/docs/%s?updateMask.fieldPaths=json&updateMask.fieldPaths=v&updateMask.fieldPaths=at"
             % (DST, name), body, tok=tok)
    if "_http" in r:
        problems.append("write %s: %s %s" % (name, r["_http"], (r.get("_body") or "")[:160]))
        return None
    return len(raw.encode("utf-8"))


def main(tok=None, dry=False):
    from fcm_tok import token as _token
    tok = tok or _token()
    now = datetime.datetime.now(CAIRO)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%S")
    v = int(time.time())

    session = doc_json(tok, "docs/session_latest")
    nw = notices(tok)

    scan = doc_json(tok, "docs/scan_latest")
    sharia = doc_json(tok, "docs/sharia_latest")
    studies = doc_json(tok, "studies/latest")
    funds = doc_json(tok, "docs/funds_latest")
    calls = doc_json(tok, "docs/calls_latest")
    c_index = doc_json(tok, "content/index")
    c_port = doc_json(tok, "content/portfolio")
    c_off = doc_json(tok, "content/offfloor")

    live = {"v": v, "at": stamp, "session": session, "notices": nw or []}
    daily = {"v": v, "at": stamp, "scan": scan, "sharia": sharia, "studies": studies,
             "funds": funds, "calls": calls,
             "content": {"index": c_index, "portfolio": c_port, "offfloor": c_off}}

    out = {"at": stamp, "notices": len(nw or [])}
    # never publish a partial aggregate over a good one: the app would lose a section (and an
    # empty notices list would blank the news drawer on a fresh install), so a failed read
    # leaves the previous document in place and only turns the run red
    skip = {}
    if session is None or nw is None:
        skip["pub_live"] = "session" if session is None else "notices"
    for k in ("scan", "sharia", "studies"):
        if daily.get(k) is None:
            skip["pub_daily"] = k
    for name, obj, need in (("pub_live", live, ("session", "notices")),
                            ("pub_daily", daily, ("scan", "sharia", "studies"))):
        if name in skip:
            problems.append("%s skipped, missing %s" % (name, skip[name]))
            out[name] = "skipped"
            continue
        missing = [k for k in need if obj.get(k) is None]
        if missing:
            problems.append("%s skipped, missing %s" % (name, ",".join(missing)))
            out[name] = "skipped"
            continue
        size = None if dry else put(tok, name, obj)
        out[name] = ("dry %d" % len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
                     if dry else (size if size else "FAIL"))
    out["problems"] = problems
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    print(json.dumps(main(dry=a.dry), ensure_ascii=False))
    sys.exit(1 if problems else 0)
