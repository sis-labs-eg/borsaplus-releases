#!/usr/bin/env python3
"""Borsa Plus ops runner (moved here from sis-labs-eg/borsaplus on 2026-12-03;
the WIF provider trusts this repository only).

Reads ops/request.json, runs one operation against the borsa-plus-f0779 project,
and prints the result as JSON. In GitHub Actions the access token comes from
Workload Identity Federation (google-github-actions/auth), so no service-account
key exists anywhere; locally fcm_tok.py falls back to .fcm-sa.json if present.

Actions
  rules-get     read the ruleset currently released on cloud.firestore
  rules-test    run ops/rules_tests.json against firestore.rules (nothing deployed)
  rules-deploy  publish firestore.rules to cloud.firestore
  device-get    read one device document  {"uid": "...", "device": "..."}
  device-list   list the device documents of one user  {"uid": "..."}
  send-token    send ONE message to ONE registration token
                {"token": "...", "title": "...", "body": "...", "kind": "update"}

There is no topic send in this file and no way to reach more than one device:
every send names a single registration token.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "jobs"))
from fcm_tok import call as _call, token as _token  # noqa: E402


def token():
    """The auth step's access token when the workflow provides one, else the
    repo's shared helper (ADC from the WIF credentials file)."""
    return (os.environ.get("GOOGLE_ACCESS_TOKEN") or "").strip() or _token()


def call(method, url, body=None, tok=None):
    return _call(method, url, body=body, tok=tok or token())

PROJ = "borsa-plus-f0779"
RULES_API = "https://firebaserules.googleapis.com/v1/projects/" + PROJ
RULESET_API = "https://firebaserules.googleapis.com/v1/"
FS_API = ("https://firestore.googleapis.com/v1/projects/" + PROJ
          + "/databases/(default)/documents")
FCM_URL = "https://fcm.googleapis.com/v1/projects/" + PROJ + "/messages:send"


def redact(tok):
    """A registration token is a credential: keep a prefix/suffix, never the whole value."""
    if not tok:
        return ""
    if len(tok) < 20:
        return "<short>"
    return tok[:8] + "..." + tok[-4:]


def failed(res):
    return isinstance(res, dict) and "_http" in res


def why(res):
    if not isinstance(res, dict):
        return str(res)[:400]
    return "HTTP %s %s" % (res.get("_http"), (res.get("_body") or "")[:400])


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


RULES_FILE = "firestore.rules"


def rules_source():
    return {"files": [{"name": RULES_FILE, "content": read(RULES_FILE)}]}


def set_project(p):
    """Point the runner at another project (the app project borsa-plus-5827a)."""
    global PROJ, RULES_API, FS_API, FCM_URL
    PROJ = p
    RULES_API = "https://firebaserules.googleapis.com/v1/projects/" + PROJ
    FS_API = ("https://firestore.googleapis.com/v1/projects/" + PROJ
              + "/databases/(default)/documents")
    FCM_URL = "https://fcm.googleapis.com/v1/projects/" + PROJ + "/messages:send"


def op_rules_get(t):
    rel = call("GET", RULES_API + "/releases/cloud.firestore", tok=t)
    if failed(rel):
        return {"ok": False, "error": "release read failed: " + why(rel)}
    name = rel.get("rulesetName") or ""
    out = {"ok": True, "release": rel.get("name"), "rulesetName": name,
           "releaseUpdateTime": rel.get("updateTime")}
    if not name:
        return out
    rs = call("GET", RULESET_API + name, tok=t)
    if failed(rs):
        out["ok"] = False
        out["error"] = "ruleset read failed: " + why(rs)
        return out
    out["rulesetCreateTime"] = rs.get("createTime")
    src = rs.get("source") or {}
    out["files"] = [{"name": f.get("name"), "content": f.get("content")}
                    for f in (src.get("files") or [])]
    if not out["files"]:
        out["raw_keys"] = sorted(rs.keys())
    return out


def op_rules_test(t):
    cases = json.loads(read("ops/rules_tests.json"))
    # The v1 API takes source beside the suite, and a test case carries only
    # expectation/request/resource/functionMocks; descriptions stay in the file.
    wire = [{k: v for k, v in c.items()
             if k in ("expectation", "request", "resource", "functionMocks")}
            for c in cases]
    body = {"source": rules_source(), "testSuite": {"testCases": wire}}
    res = call("POST", RULES_API + ":test", body, tok=t)
    if failed(res):
        return {"ok": False, "error": "rules test call failed: " + why(res)}
    issues = res.get("issues") or []
    results = []
    all_pass = True
    for i, case in enumerate(res.get("testResults") or []):
        desc = case.get("description") or (cases[i].get("description") if i < len(cases) else "")
        state = case.get("state")
        all_pass = all_pass and state == "SUCCESS"
        results.append({"description": desc, "state": state,
                        "expected": cases[i].get("expectation") if i < len(cases) else None,
                        "debugMessages": case.get("debugMessages") or []})
    return {"ok": bool(all_pass) and not issues, "allPassed": all_pass,
            "issues": issues, "results": results}


def op_rules_deploy(t):
    src = rules_source()
    rs = call("POST", RULES_API + "/rulesets", {"source": src}, tok=t)
    if failed(rs):
        return {"ok": False, "error": "ruleset create failed: " + why(rs)}
    name = rs.get("name")
    body = {"release": {"name": "projects/%s/releases/cloud.firestore" % PROJ,
                        "rulesetName": name}}
    rel = call("PATCH", RULES_API + "/releases/cloud.firestore", body, tok=t)
    if failed(rel):
        return {"ok": False, "error": "release update failed: " + why(rel),
                "rulesetName": name}
    check = call("GET", RULES_API + "/releases/cloud.firestore", tok=t)
    live = check.get("rulesetName") if not failed(check) else None
    return {"ok": live == name, "rulesetName": name, "liveRelease": live,
            "updateTime": check.get("updateTime") if not failed(check) else None}


def op_iam_check(t, req):
    perms = ["firebaserules.projects.test", "firebaserules.rulesets.create",
             "firebaserules.rulesets.get", "firebaserules.releases.update",
             "firebase.projects.get", "cloudfirestore.indexes.list"]
    url = "https://cloudresourcemanager.googleapis.com/v1/projects/%s:testIamPermissions" % PROJ
    res = call("POST", url, {"permissions": perms}, tok=t)
    if failed(res):
        return {"ok": False, "error": why(res)}
    return {"ok": True, "granted": res.get("permissions") or [],
            "asked": perms}


def op_device_get(t, req):
    uid, dev = req.get("uid"), req.get("device")
    if not uid or not dev:
        return {"ok": False, "error": "uid and device are required"}
    res = call("GET", "%s/users/%s/devices/%s" % (FS_API, uid, dev), tok=t)
    if failed(res):
        return {"ok": False, "error": why(res)}
    fields = res.get("fields") or {}
    shown = {}
    for k, v in fields.items():
        val = next(iter(v.values())) if isinstance(v, dict) and v else None
        shown[k] = redact(val) if k == "token" else val
    return {"ok": True, "document": res.get("name"), "updateTime": res.get("updateTime"),
            "fields": shown}


def op_device_list(t, req):
    uid = req.get("uid")
    if not uid:
        return {"ok": False, "error": "uid is required"}
    res = call("GET", "%s/users/%s/devices" % (FS_API, uid), tok=t)
    if failed(res):
        return {"ok": False, "error": why(res)}
    docs = []
    for d in res.get("documents") or []:
        fields = d.get("fields") or {}
        row = {"document": d.get("name"), "updateTime": d.get("updateTime")}
        for k, v in fields.items():
            val = next(iter(v.values())) if isinstance(v, dict) and v else None
            row[k] = redact(val) if k == "token" else val
        docs.append(row)
    return {"ok": True, "count": len(docs), "documents": docs}


def op_send_token(t, req):
    tok = (req.get("token") or "").strip()
    if not tok:
        return {"ok": False, "error": "token is required"}
    if len(tok) < 40:
        return {"ok": False, "error": "that does not look like a registration token"}
    kind = req.get("kind") or "update"
    channel = {"news": "bp_news", "alert": "bp_alert"}.get(kind, "bp_updates")
    msg = {
        "token": tok,
        "notification": {"title": req.get("title") or "Borsa Plus",
                         "body": req.get("body") or ""},
        "data": {"kind": kind},
        "android": {"priority": "HIGH",
                    "notification": {"channel_id": channel, "color": "#0B7A4B"}},
    }
    res = call("POST", FCM_URL, {"message": msg}, tok=t)
    if failed(res):
        return {"ok": False, "error": why(res), "token": redact(tok)}
    return {"ok": True, "messageName": res.get("name"), "token": redact(tok),
            "title": msg["notification"]["title"], "body": msg["notification"]["body"],
            "channel": channel}


def op_deploy_apk(t, req):
    """Publish the built APK to Firebase Hosting at /dl/borsaplus-v<ver> and
    /dl/borsaplus-latest, the same paths deploy_apk.py writes, so the public
    download link serves the build that was just released."""
    import gzip
    import hashlib
    import urllib.request

    url = (req.get("url") or "").strip()
    ver = (req.get("ver") or "").strip()
    if not url or not ver:
        return {"ok": False, "error": "url and ver are required"}
    data = urllib.request.urlopen(url, timeout=180).read()
    sha = hashlib.sha256(data).hexdigest()
    out = {"ok": False, "ver": ver, "url": url, "bytes": len(data), "sha256": sha}
    if len(data) < 500000:
        out["error"] = "downloaded file is too small to be an APK"
        return out
    want = (req.get("sha256") or "").strip().lower()
    if want and want != sha:
        out["error"] = "sha256 does not match the request"
        return out

    site = "projects/" + PROJ + "/sites/borsa-plus-f0779"
    host = "https://firebasehosting.googleapis.com/v1beta1/"
    files = {
        "/dl/borsaplus-v" + ver: data,
        "/dl/borsaplus-latest": data,
        "/index.html": b"<!doctype html><meta charset=utf-8><title>Borsa Plus</title><p>Borsa Plus</p>",
    }
    gz = {p: gzip.compress(d, mtime=0) for p, d in files.items()}
    hs = {p: hashlib.sha256(g).hexdigest() for p, g in gz.items()}
    ver_res = call("POST", host + site + "/versions", {"config": {"headers": [
        {"glob": "/dl/**", "headers": {
            "Content-Disposition": "attachment; filename=borsaplus.apk",
            "Content-Type": "application/vnd.android.package-archive",
            "Cache-Control": "public, max-age=300"}}]}}, tok=t)
    if failed(ver_res):
        out["error"] = "version create failed: " + why(ver_res)
        return out
    vn = ver_res["name"]
    out["version"] = vn
    pop = call("POST", host + vn + ":populateFiles", {"files": hs}, tok=t)
    if failed(pop):
        out["error"] = "populateFiles failed: " + why(pop)
        return out
    up = pop["uploadUrl"]
    need = pop.get("uploadRequiredHashes") or []
    sent = {}
    for p, h in hs.items():
        if h not in need:
            continue
        r = urllib.request.Request(up + "/" + h, data=gz[p], method="POST",
                                   headers={"Authorization": "Bearer " + t,
                                            "Content-Type": "application/octet-stream"})
        sent[p] = urllib.request.urlopen(r, timeout=180).status
    out["uploads"] = sent
    fin = call("PATCH", host + vn + "?update_mask=status", {"status": "FINALIZED"}, tok=t)
    if failed(fin):
        out["error"] = "finalize failed: " + why(fin)
        return out
    rel = call("POST", host + site + "/releases?versionName=" + vn, {}, tok=t)
    if failed(rel):
        out["error"] = "release failed: " + why(rel)
        return out
    out.update({"ok": True, "release": rel.get("name"), "status": fin.get("status")})
    return out



def op_users_list(t, req):
    """List the user documents (id + email only) so a uid can be matched to a person."""
    res = call("GET", FS_API + "/users?pageSize=100&mask.fieldPaths=email&mask.fieldPaths=createdAt", tok=t)
    if failed(res):
        return {"ok": False, "error": why(res)}
    out = []
    for d in res.get("documents") or []:
        f = d.get("fields") or {}
        out.append({"uid": (d.get("name") or "").split("/")[-1],
                    "email": (f.get("email") or {}).get("stringValue"),
                    "createdAt": (f.get("createdAt") or {}).get("timestampValue")})
    return {"ok": True, "count": len(out), "users": out}



def op_send_device(t, req):
    """Send to the token stored in one user's device document, so the token itself
    never leaves Firestore: {"uid": "...", "device": "...", "title": "...", "body": "..."}"""
    uid = (req.get("uid") or "").strip()
    dev = (req.get("device") or "").strip()
    if not uid or not dev:
        return {"ok": False, "error": "uid and device are required"}
    res = call("GET", FS_API + "/users/%s/devices/%s" % (uid, dev), tok=t)
    if failed(res):
        return {"ok": False, "error": "device read failed: " + why(res)}
    fields = res.get("fields") or {}
    tok = (fields.get("token") or {}).get("stringValue") or ""
    if not tok:
        return {"ok": False, "error": "that device document has no token"}
    # 1) the durable copy first: the app's bell lists the "notices" collection, so a
    #    sent notification has to exist there too, not only as a device banner.
    kind = req.get("kind") or "update"
    at = __import__("datetime").datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    doc = {"fields": {
        "at": {"timestampValue": at},
        "title": {"stringValue": req.get("title") or "Borsa Plus"},
        "body": {"stringValue": req.get("body") or ""},
        "kind": {"stringValue": kind},
    }}
    if req.get("url"):
        doc["fields"]["url"] = {"stringValue": req["url"]}
    if req.get("version"):
        doc["fields"]["version"] = {"stringValue": req["version"]}
    note = call("POST", FS_API + "/notices", doc, tok=t)
    if failed(note):
        return {"ok": False, "error": "notice write failed: " + why(note), "device": dev, "uid": uid}
    # 2) then the push to that one device
    out = op_send_token(t, {"token": tok, "title": req.get("title"),
                            "body": req.get("body"), "kind": kind})
    out["notice"] = note.get("name")
    out["noticeAt"] = at
    out["device"] = dev
    out["uid"] = uid
    out["appVersion"] = (fields.get("appVersion") or {}).get("stringValue")
    return out


def main():
    req_path = sys.argv[1] if len(sys.argv) > 1 else "ops/request.json"
    req = json.loads(read(req_path))
    if req.get("project"):
        set_project(req["project"])
    global RULES_FILE
    if req.get("rules_file"):
        RULES_FILE = req["rules_file"]
    action = req.get("action")
    out = {"action": action, "at": __import__("datetime").datetime.utcnow().isoformat() + "Z"}
    try:
        t = token()
        if action == "rules-get":
            out.update(op_rules_get(t))
        elif action == "rules-test":
            out.update(op_rules_test(t))
        elif action == "rules-deploy":
            out.update(op_rules_deploy(t))
        elif action == "iam-check":
            out.update(op_iam_check(t, req))
        elif action == "device-get":
            out.update(op_device_get(t, req))
        elif action == "device-list":
            out.update(op_device_list(t, req))
        elif action == "users-list":
            out.update(op_users_list(t, req))
        elif action == "send-token":
            out.update(op_send_token(t, req))
        elif action == "send-device":
            out.update(op_send_device(t, req))
        elif action == "deploy-apk":
            out.update(op_deploy_apk(t, req))
        else:
            out.update({"ok": False, "error": "unknown action %r" % action})
    except Exception as e:  # never fail the workflow before it records why
        out.update({"ok": False, "error": "%s: %s" % (type(e).__name__, e)})
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
