#!/usr/bin/env python3
"""Freshness watchdog: shouts when the feed or a daily doc goes stale.

Fails the workflow (so GitHub emails the owner) and writes ops_alerts/watchdog.
Phone push is reserved for two cases only: the feed dead 12h+ in a row, or the news
publish failing three runs straight. Routine staleness is a red run, not a ping.

Push is OFF by default and has no topic wired: topic "all" reaches every Borsa user, and
no user notification is approved. To enable it deliberately, set BP_ALERT_PUSH=1 and
BP_ALERT_TOPIC=<topic> in the environment.
"""
import json, os, sys, datetime, urllib.parse
from fcm_tok import token, call

P = "projects/borsa-plus-f0779"
BASE = f"https://firestore.googleapis.com/v1/{P}/databases/(default)/documents/"
TZ = datetime.timezone(datetime.timedelta(hours=2))
UTC = datetime.timezone.utc


def iso(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def newest_notice(t):
    r = call("GET", BASE + "notices?pageSize=1&orderBy=" + urllib.parse.quote("at desc"), tok=t)
    docs = r.get("documents") or []
    if not docs:
        return None
    try:
        return datetime.datetime.fromisoformat(docs[0]["fields"]["at"]["timestampValue"].replace("Z", "+00:00"))
    except Exception:
        return None


def get_state(t, name):
    r = call("GET", BASE + "ops_state/" + name, tok=t)
    try:
        return json.loads(r["fields"]["json"]["stringValue"])
    except Exception:
        return None


def alert(t, severity, message, extra=None):
    fields = {"at": {"timestampValue": iso(datetime.datetime.now(UTC))},
              "severity": {"stringValue": severity},
              "message": {"stringValue": message[:900]}}
    if extra:
        fields["json"] = {"stringValue": json.dumps(extra, ensure_ascii=False)[:8000]}
    return call("PATCH", BASE + "ops_alerts/watchdog", {"fields": fields}, tok=t)


def push(t, title, body, topic):
    return call("POST", f"https://fcm.googleapis.com/v1/{P}/messages:send",
                {"message": {"topic": topic,
                             "notification": {"title": title, "body": body},
                             "data": {"kind": "alert"},
                             "android": {"priority": "HIGH",
                                         "notification": {"channel_id": "bp_alert"}}}}, tok=t)


def doc_age_hours(t, path, n):
    r = call("GET", BASE + path, tok=t)
    fields = r.get("fields") or {}
    stamp = (fields.get("at") or fields.get("updated") or {}).get("timestampValue")
    if not stamp:
        return None, None
    d = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return (n - d).total_seconds() / 3600.0, stamp


def main():
    t = token()
    n = datetime.datetime.now(UTC)
    cairo = n.astimezone(TZ)
    problems, pushes, checked = [], [], {}

    # Sun-Thu in Cairo, 10:00-16:00 is the session
    market = cairo.weekday() in (6, 0, 1, 2, 3) and 10 <= cairo.hour < 16

    nn = newest_notice(t)
    if nn is None:
        problems.append("notices feed is empty")
    else:
        age = (n - nn).total_seconds() / 3600.0
        checked["feed_age_hours"] = round(age, 1)
        checked["feed_newest"] = iso(nn)
        if market and age > 3:
            problems.append("news feed stale %.1fh during market hours (newest %s)" % (age, iso(nn)))
        if age > 12:
            problems.append("news feed dead %.1fh" % age)
            pushes.append(("Borsa Plus: feed dead", "No new notice for %.0f hours." % age))

    health = get_state(t, "news_health") or {}
    streak = int(health.get("fail_streak") or 0)
    checked["news_fail_streak"] = streak
    checked["news_last_success"] = health.get("last_success")
    if streak >= 3:
        problems.append("news publish failed %d runs in a row" % streak)
        pushes.append(("Borsa Plus: publishing failing", "News publish failed %d runs straight." % streak))

    # the daily session scan (Sun-Thu)
    if cairo.weekday() in (6, 0, 1, 2, 3):
        age, stamp = doc_age_hours(t, "scan/latest", n)
        checked["scan_age_hours"] = None if age is None else round(age, 1)
        if age is None:
            problems.append("scan/latest has no timestamp")
        elif age > 26:
            problems.append("session scan doc stale %.1fh (last %s)" % (age, stamp))

    age, stamp = doc_age_hours(t, "calls/latest", n)
    checked["calls_age_hours"] = None if age is None else round(age, 1)
    if age is None:
        problems.append("calls/latest has no timestamp")

    topic = os.environ.get("BP_ALERT_TOPIC", "").strip()
    push_on = os.environ.get("BP_ALERT_PUSH", "").strip() == "1" and bool(topic)
    if pushes and push_on:
        for title, body in pushes[:2]:
            r = push(t, title, body, topic)
            print("push:", "ok" if "name" in r else json.dumps(r, ensure_ascii=False)[:200])
    elif pushes:
        print("push skipped (disabled): " + " | ".join(p[0] for p in pushes[:2]))

    msg = "; ".join(problems) if problems else "ok"
    alert(t, "fail" if problems else "ok", msg, checked)
    print(("FAIL " if problems else "OK ") + msg)
    print(json.dumps(checked, ensure_ascii=False))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
