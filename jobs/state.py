#!/usr/bin/env python3
"""Small JSON state store on Firestore (ops_state/<name>) so CI runs share state.

GitHub runners are disposable: news_hourly_seen.json and calls_state.json cannot live on disk
between runs. Both read and write here; a local file stays as a fallback for manual runs.
"""
import json
from fcm_tok import token, call
P = "projects/borsa-plus-f0779"
BASE = f"https://firestore.googleapis.com/v1/{P}/databases/(default)/documents/ops_state"

def get(name, tok=None):
    r = call("GET", f"{BASE}/{name}", tok=tok or token())
    try:
        return json.loads(r["fields"]["json"]["stringValue"])
    except Exception:
        return None

def put(name, obj, tok=None):
    r = call("PATCH", f"{BASE}/{name}?updateMask.fieldPaths=json",
             {"fields": {"json": {"stringValue": json.dumps(obj, ensure_ascii=False)}}}, tok=tok or token())
    ok = "name" in r
    if not ok:
        print("STATE WRITE FAILED %s %s" % (name, json.dumps(r, ensure_ascii=False)[:200]))
    return ok
