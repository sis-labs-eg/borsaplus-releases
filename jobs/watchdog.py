#!/usr/bin/env python3
"""Freshness watchdog: shouts when the feed or a daily doc goes stale.

Fails the workflow (so GitHub emails the owner) and writes ops_alerts/watchdog.
Phone push is reserved for two cases only: the feed dead 12h+ in a row, or the news
publish failing three runs straight. Routine staleness is a red run, not a ping.

Staleness is judged against the producer's own schedule, not a fixed age: a doc is only
stale when a scheduled run that should already have written it has come and gone (plus a
grace window for the run to finish). A doc simply waiting for its next run, or for the
weekend gap between Thursday and Sunday, never fails.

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

# Producers this watchdog guards, keyed by the doc they write. Times are UTC because the
# workflow cron is UTC and Cairo's offset moves with DST; a fixed Cairo hour would drift.
# days use Python weekday(): Mon=0 .. Sun=6.
SCHED = {
    "calls/latest": {"hour": 14, "minute": 45, "days": {6, 0, 1, 2, 3}, "grace": 180},  # calls.yml, 16:45 Cairo in winter
    "scan/latest": {"hour": 13, "minute": 15, "days": {6, 0, 1, 2, 3}, "grace": 180},   # session-scan.yml, 15:15 Cairo in winter
    # The weekly slot only starts counting once the weekly schedule exists: `since` is the first
    # Friday it actually ran, so an older Friday never reads as a missed run.
    "sharia/latest": {"hour": 8, "minute": 10, "days": {0, 4}, "grace": 360, "since": "2026-12-11"},  # sharia-refresh.yml, Monday + Friday 10:10 Cairo
}


APP = "https://firestore.googleapis.com/v1/projects/borsa-plus-5827a/databases/(default)/documents/"
# The phone reads borsa-plus-5827a only. The producers write f0779 and mirror.py carries each doc
# across, so these two documents are the app's whole view of the world: if the mirror stops, the
# app keeps showing yesterday's data and nothing else complains.
APP_DOCS = {"pub_live": 6.0, "pub_daily": 6.0}      # name -> hours before it is worth a warning
# The two fires whose output the phone must have the same afternoon (UTC), with the grace that
# covers GitHub delivering a scheduled run late (it routinely runs them 1-2 hours behind).
CRITICAL = [("session-scan", "scan/latest", 13, 15), ("session-docs", "session/latest", 14, 32)]
CRITICAL_GRACE = 120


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


def _ts(v):
    try:
        return datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except Exception:
        return None


def _cairo_date(v):
    """sharia/latest carries its freshness as a date (asof), not a timestamp."""
    try:
        return datetime.datetime.strptime(str(v).strip(), "%Y-%m-%d").replace(tzinfo=TZ)
    except Exception:
        return None


def _cairo_local(v):
    """calls.py writes its 'updated' as 'YYYY-MM-DD HH:MM' in Cairo wall-clock time."""
    try:
        return datetime.datetime.strptime(str(v).strip(), "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    except Exception:
        return None


def doc_stamp(t, path):
    """Newest usable write time on a doc, plus which field it came from.

    Accepts a real timestampValue (scan/latest, session/latest) and the plain string form
    calls.py has always written, so neither producer has to change for this to work.
    """
    r = call("GET", BASE + path, tok=t)
    f = r.get("fields") or {}
    for k in ("at", "updated"):
        v = (f.get(k) or {}).get("timestampValue")
        if v:
            d = _ts(v)
            if d:
                return d, k + " timestampValue"
    v = (f.get("updated") or {}).get("stringValue")
    if v:
        d = _cairo_local(v)
        if d:
            return d, "updated stringValue (Cairo local)"
    v = (f.get("read") or {}).get("stringValue")
    if v:
        d = _cairo_date(v)
        if d:
            return d, "read stringValue (date, Cairo midnight)"
    v = (f.get("asof") or {}).get("stringValue")
    if v:
        d = _cairo_date(v)
        if d:
            return d, "asof stringValue (date, Cairo midnight)"
    js = (f.get("json") or {}).get("stringValue")
    if js:
        try:
            o = json.loads(js) or {}
        except Exception:
            o = {}
        for k in ("at", "updated"):
            d = _cairo_local(o.get(k))
            if d:
                return d, "json." + k + " (Cairo local)"
        d = _cairo_date(o.get("read"))
        if d:
            return d, "json.read (date, Cairo midnight)"
        d = _cairo_date(o.get("asof"))
        if d:
            return d, "json.asof (date, Cairo midnight)"
    return None, None


def last_scheduled(hour, minute, days, now_utc, since=None):
    """The most recent scheduled run time at or before now, ignoring slots before `since`."""
    floor = None
    if since:
        try:
            floor = datetime.datetime.fromisoformat(since).replace(tzinfo=TZ).astimezone(UTC)
        except Exception:
            floor = None
    for back in range(0, 14):
        d = (now_utc - datetime.timedelta(days=back)).astimezone(UTC)
        if d.weekday() in days:
            cand = d.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if cand <= now_utc and (floor is None or cand >= floor):
                return cand
    return None


def freshness(t, path, now_utc, checked):
    """Problem string, or None. Only stale once a scheduled run had its grace and still nothing newer."""
    cfg = SCHED[path]
    key = path.split("/")[0]
    stamp, how = doc_stamp(t, path)
    # A date-only stamp (sharia/latest's asof) sits at Cairo midnight, always before that day's
    # slot, so it is compared by calendar day, not by instant.
    date_only = bool(how) and "date" in how
    last = last_scheduled(cfg["hour"], cfg["minute"], cfg["days"], now_utc, cfg.get("since"))
    due = (last + datetime.timedelta(minutes=cfg["grace"])) if last else None
    checked[key + "_last_write"] = iso(stamp) if stamp else None
    checked[key + "_write_from"] = how
    checked[key + "_age_hours"] = round((now_utc - stamp).total_seconds() / 3600.0, 1) if stamp else None
    checked[key + "_last_scheduled"] = iso(last) if last else None
    if stamp is None:
        if due and now_utc >= due:
            return "%s has no readable timestamp (a run was due at %s)" % (path, iso(last))
        return None
    if due and now_utc >= due:
        if date_only:
            if stamp.astimezone(TZ).date() < last.astimezone(TZ).date():
                return "%s stale: last write %s, the run at %s never landed" % (path, iso(stamp), iso(last))
        elif stamp < last:
            return "%s stale: last write %s, the run at %s never landed" % (path, iso(stamp), iso(last))
    return None


def app_stamp(t, name):
    """The updateTime of one of the app's aggregate docs, or (None, http error)."""
    r = call("GET", APP + "docs/" + name, tok=t)
    if "_http" in r:
        return None, r["_http"]
    return _ts(r.get("updateTime") or ""), None


def app_copy_fresh(t, now_utc, checked):
    """Warnings when the phone's copy of a section is older than it should ever be."""
    out = []
    for name, limit_h in APP_DOCS.items():
        stamp, err = app_stamp(t, name)
        key = "app_" + name
        age = round((now_utc - stamp).total_seconds() / 3600.0, 1) if stamp else None
        checked[key + "_write"] = iso(stamp) if stamp else None
        checked[key + "_age_hours"] = age
        if err:
            out.append("the app copy docs/%s could not be read (HTTP %s)" % (name, err))
        elif stamp is None:
            out.append("the app copy docs/%s has no readable updateTime" % name)
        elif age is not None and age > limit_h:
            out.append("the app copy docs/%s is %.1fh old: the mirror has not carried a fresh copy"
                       % (name, age))
    return out


CRITICAL_MISSED = []   # (label, slot) filled by critical_fires, consumed by main()


def dispatch_recovery(t, label, slot):
    """Re-dispatch a missed afternoon workflow once per Cairo date instead of only
    failing the run. Deduped via ops_state/recovery_<date>_<label> in f0779, so the
    every-30-minutes watchdog cannot spam dispatches while a doc stays unwritten.
    The dispatched workflow's own trading-day guard still decides whether writing
    today's close is allowed, so a late dispatch can never stamp a stale row."""
    wf = {"session-scan": "session-scan.yml", "session-docs": "session-docs.yml"}.get(label)
    repo = (os.environ.get("BP_REPO") or os.environ.get("GITHUB_REPOSITORY") or "").strip()
    gh = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if not wf or not repo or not gh:
        print("recovery for %s skipped (no repo/token in env)" % label)
        return
    key = "recovery_%s_%s" % (slot.astimezone(TZ).date().isoformat(), label)
    if get_state(t, key):
        print("recovery for %s already dispatched today" % label)
        return
    import urllib.request, urllib.error
    req = urllib.request.Request(
        "https://api.github.com/repos/%s/actions/workflows/%s/dispatches" % (repo, wf),
        data=json.dumps({"ref": "main"}).encode(),
        method="POST",
        headers={"Authorization": "Bearer " + gh,
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json",
                 "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            print("recovery dispatched %s -> %s (HTTP %s)" % (label, wf, r.status))
    except Exception as e:
        print("recovery dispatch for %s failed: %s" % (label, str(e)[:200]))
        return
    call("PATCH", BASE + "ops_state/" + key,
         {"fields": {"json": {"stringValue": json.dumps(
             {"at": iso(datetime.datetime.now(UTC)), "workflow": wf,
              "slot": iso(slot)}, ensure_ascii=False)}}}, tok=t)


def critical_fires(t, now_utc, cairo, checked):
    """One clear line per afternoon fire that never landed on a trading day."""
    if cairo.weekday() not in (6, 0, 1, 2, 3):
        return []
    out = []
    for label, path, hour, minute in CRITICAL:
        slot = now_utc.replace(hour=hour, minute=minute, second=0, microsecond=0)
        checked["fire_%s_expected" % label.replace("-", "_")] = iso(slot)
        if now_utc < slot + datetime.timedelta(minutes=CRITICAL_GRACE):
            continue
        stamp, how = doc_stamp(t, path)
        checked["fire_%s_write" % label.replace("-", "_")] = iso(stamp) if stamp else None
        if stamp is None or stamp < slot:
            out.append("the %s run (expected %s UTC) has not written %s yet"
                       % (label, slot.strftime("%H:%M"), path))
            CRITICAL_MISSED.append((label, slot))
    return out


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

    for path in SCHED:
        p = freshness(t, path, n, checked)
        if p:
            problems.append(p)

    # --- warnings, not failures: the app's copies and the two fires the afternoon depends on.
    # They are printed as GitHub annotations so a run page shows them without an email per event.
    warns = app_copy_fresh(t, n, checked) + critical_fires(t, n, cairo, checked)
    for w in warns:
        print("::warning::" + w)

    # Recovery, not just a red run: dispatch today's missed afternoon workflow once.
    # Same Cairo calendar day as the slot only - in the small hours the slot belongs
    # to yesterday's session and its guard would refuse the write anyway (the
    # evening backstop crons cover a dropped fire until then).
    for label, slot in CRITICAL_MISSED:
        if slot.astimezone(TZ).date() == cairo.date() and cairo.hour <= 23:
            try:
                dispatch_recovery(t, label, slot)
            except Exception as e:
                print("recovery for %s raised: %s" % (label, str(e)[:200]))

    topic = os.environ.get("BP_ALERT_TOPIC", "").strip()
    push_on = os.environ.get("BP_ALERT_PUSH", "").strip() == "1" and bool(topic)
    if pushes and push_on:
        for title, body in pushes[:2]:
            r = push(t, title, body, topic)
            print("push:", "ok" if "name" in r else json.dumps(r, ensure_ascii=False)[:200])
    elif pushes:
        print("push skipped (disabled): " + " | ".join(p[0] for p in pushes[:2]))

    parts = list(problems) + ["WARN: " + w for w in warns]
    msg = "; ".join(parts) if parts else "ok"
    alert(t, "fail" if problems else ("warn" if warns else "ok"), msg, checked)
    print(("FAIL " if problems else "OK ") + msg)
    print(json.dumps(checked, ensure_ascii=False))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
