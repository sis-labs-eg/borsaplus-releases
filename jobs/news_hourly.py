#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hourly news + disclosures scan for the Borsa Plus app's «الأخبار والإفصاحات» section.

Pulls three public sources, keeps only Egyptian-market items, verifies every item's URL
before publishing, dedups by source id, and writes the new ones into Firestore
notices/ as kind=news or kind=disclosure — data only: no push, no build, no update notice.

Sources
  disclosures : numbstр.com/disclosures (company + general) — EGX company disclosures
  news        : alborsaanews.com/feed (البورصة نيوز) — market/business RSS
  news        : alouroba.com/feed (العروبة) — economy section only
  news        : almalnews.com/sitemap1.xml (جريدة المال) — no RSS; news sitemap, headline in slug
  news        : amwalalghad.com/feed/atom/ (أموال الغد) — Atom (the RSS path serves HTML)
  news        : hapijournal.com/feed/ (حابي جورنال) — RSS
  news        : skynewsarabia.com/rss (سكاي نيوز عربية) — general RSS, relevance filter keeps market items

usage: news_hourly.py [--dry] [--max 12] [--max-age-hours 6] [--only disclosures|news]
Exit code 0 always unless a hard failure (no source reachable AND nothing to post).
"""
import sys, os, re, json, html, subprocess, urllib.request, urllib.parse
import email.utils, datetime, hashlib
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
SEEN = os.path.join(HERE, "news_hourly_seen.json")
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"}
TIMEOUT = 20

# market relevance: a headline must carry one of these to enter the app
KW = ["بورصة", "البورصة", "مؤشر", "مؤشرات", "أسهم", "سهم", "إفصاح", "افصاح", "إفصاحات",
      "رأس المال السوقي", "رأس المال السوقى", "الشركات المقيدة", "المقيدة بالبورصة",
      "EGX", "توزيع", "عمومية", "اكتتاب", "نتائج أعمال", "شطب", "الطروحات", "طروحات",
      "زيادة رأس المال", "تخارج", "صفقة", "التداول", "الأوراق المالية"]


def get(url, timeout=TIMEOUT):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read().decode("utf-8", "replace")


def strip_tags(s):
    s = re.sub(r"<script.*?</script>", " ", s or "", flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def relevant(t):
    return any(k in t for k in KW)


def ok_url(u):
    """Verify the item's own page answers 200 before we publish a link to it.

    urllib refuses a URL whose path is not ASCII, and جريدة المال writes Arabic slugs, so every
    almalnews item was being reported as a dead link and dropped: 25 candidates an hour, none of
    them ever published. Percent-encode the path first, then check.
    """
    try:
        p = urllib.parse.urlsplit(u)
        path = urllib.parse.quote(p.path, safe="/%")
        q = urllib.parse.quote(p.query, safe="=&%")
        u2 = urllib.parse.urlunsplit((p.scheme, p.netloc, path, q, ""))
        r = urllib.request.urlopen(urllib.request.Request(u2, headers=UA), timeout=15)
        return 200 <= r.getcode() < 300
    except Exception:
        return False


# ---------------- sources ----------------

def disclosures():
    """EGX company disclosures via Numbstr (public headlines, source page keeps the PDF)."""
    out = []
    for page, label in (("https://numbstr.com/disclosures/company", "إفصاحات الشركات"),
                        ("https://numbstr.com/disclosures/general", "إفصاحات عامة")):
        try:
            h = get(page)
        except Exception as e:
            print("fetch fail", page, str(e)[:80])
            continue
        for blk in h.split('<div class="card mb-4">')[1:]:
            m = re.search(r'href="(https://numbstr\.com/disclosures/[0-9a-f\-]{8,40})"', blk)
            if not m:
                continue
            url = m.group(1)
            tm = re.search(r'</a>\s*<small[^>]*>\s*(\d{2}/\d{2}/\d{4})\s*</small>', blk)
            date = tm.group(1) if tm else ""
            title = strip_tags(blk[:blk.find("</a>") + 4])
            title = re.sub(r'^\s*', '', title)
            if not title or len(title) < 12:
                continue
            tick = sorted(set(re.findall(r'href="https://numbstr\.com/market/([A-Z0-9]{2,10})"', blk)))
            uid = url.rsplit("/", 1)[-1]
            out.append({"kind": "disclosure", "sid": "dc-" + uid[:12], "title": title,
                        "url": url, "date": date, "ticks": tick, "label": label, "src": "numbstr.com"})
    return out


def rss(url, srcname):
    try:
        h = get(url)
    except Exception as e:
        print("fetch fail", url, str(e)[:80])
        return []
    out = []
    for it in re.findall(r"<item>(.*?)</item>", h, re.S):
        t = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", it, re.S)
        l = re.search(r"<link>(.*?)</link>", it, re.S)
        d = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
        de = re.search(r"<description>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</description>", it, re.S)
        if not (t and l):
            continue
        title = html.unescape(strip_tags(t.group(1)))
        link = html.unescape(l.group(1).strip())
        cats = [html.unescape(strip_tags(c)) for c in re.findall(r"<category>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</category>", it, re.S)]
        when = None
        if d:
            try:
                when = email.utils.parsedate_to_datetime(d.group(1).strip())
            except Exception:
                when = None
        summ = html.unescape(strip_tags(de.group(1)))[:300] if de else ""
        aid = re.search(r"/(\d{5,10})(?:/|$)", link)
        # md5, not hash(): hash() is salted per process, so a fallback id must be stable across runs for dedup to work
        sid = "nw-%s-%s" % (srcname.split(".")[0][:4], aid.group(1) if aid else hashlib.md5(link.encode()).hexdigest()[:10])
        out.append({"kind": "news", "sid": sid, "title": title, "url": link, "date": "",
                    "cats": cats, "summ": summ, "src": srcname, "when": when, "label": srcname})
    return out


def alouroba():
    items = rss("https://www.alouroba.com/feed", "alouroba.com")
    return [it for it in items if relevant(it["title"])]


def alborsaa():
    items = rss("https://www.alborsaanews.com/feed", "alborsaanews.com")
    return [it for it in items if relevant(it["title"])]


def atom(url, srcname, label):
    """Atom variant of rss() — amwalalghad's RSS path serves HTML, only /feed/atom/ is real XML."""
    try:
        h = get(url)
    except Exception as e:
        print("fetch fail", url, str(e)[:80])
        return []
    out = []
    for it in re.findall(r"<entry>(.*?)</entry>", h, re.S):
        t = re.search(r"<title[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", it, re.S)
        l = re.search(r'<link[^>]*href="([^"]+)"', it)
        d = re.search(r"<(?:published|updated)>(.*?)</(?:published|updated)>", it, re.S)
        if not (t and l):
            continue
        title = html.unescape(strip_tags(t.group(1)))
        link = html.unescape(l.group(1).strip())
        when = None
        if d:
            try:
                when = datetime.datetime.fromisoformat(d.group(1).strip().replace("Z", "+00:00"))
            except Exception:
                when = None
        sid = "nw-%s-%s" % (srcname.split(".")[0][:4], hashlib.md5(link.encode()).hexdigest()[:10])
        out.append({"kind": "news", "sid": sid, "title": title, "url": link, "date": "",
                    "cats": [], "summ": "", "src": srcname, "when": when, "label": label})
    return out


def almalnews():
    """جريدة المال: no RSS feed exists; sitemap1.xml is newest-first with the headline in the URL slug."""
    try:
        h = get("https://almalnews.com/sitemap1.xml")
    except Exception as e:
        print("fetch fail almalnews sitemap", str(e)[:80])
        return []
    out = []
    for m in re.finditer(r"<loc>(https://almalnews\.com/(\d+)/([^/<]+)/)</loc>\s*<lastmod>([^<]+)</lastmod>", h):
        url, aid, slug, lastmod = m.group(1), m.group(2), m.group(3), m.group(4)
        t = urllib.parse.unquote(slug)
        t = re.sub(r"(?<!\d)-|-(?!\d)", " ", t)   # keep hyphens only inside numbers (18-2)
        title = re.sub(r"\s+", " ", t).strip()
        if not title or len(title) < 12 or not relevant(title):
            continue
        try:
            # almalnews stamps Cairo wall-clock time with a literal "Z": an article published 09:09
            # Cairo shows lastmod 09:09:16Z. Reading that as UTC put every item 2 hours into the
            # future (verified 2026-12-03: 22 stored notices all exactly +2h). Read it as Cairo
            # local time, DST included, so `at` is the real UTC publish time.
            naive = datetime.datetime.fromisoformat(lastmod.strip().replace("Z", ""))
            when = naive.replace(tzinfo=ZoneInfo("Africa/Cairo"))
        except Exception:
            when = None
        out.append({"kind": "news", "sid": "nw-almal-" + aid, "title": title, "url": url, "date": "",
                    "cats": [], "summ": "", "src": "almalnews.com", "when": when, "label": "جريدة المال"})
        if len(out) >= 25:
            break
    return out


def amwal():
    return atom("https://amwalalghad.com/feed/atom/", "amwalalghad.com", "أموال الغد")


def hapi():
    items = rss("https://hapijournal.com/feed/", "hapijournal.com")
    for it in items:
        it["label"] = "حابي جورنال"
    return [it for it in items if relevant(it["title"])]


def skynews():
    items = rss("https://www.skynewsarabia.com/rss", "skynewsarabia.com")
    for it in items:
        it["label"] = "سكاي نيوز عربية"
    return [it for it in items if relevant(it["title"])]


# ---------------- main ----------------

def main():
    dry = "--dry" in sys.argv
    mx = int(sys.argv[sys.argv.index("--max") + 1]) if "--max" in sys.argv else 12
    age_h = float(sys.argv[sys.argv.index("--max-age-hours") + 1]) if "--max-age-hours" in sys.argv else 12.0
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
    disc_days = float(sys.argv[sys.argv.index("--disc-days") + 1]) if "--disc-days" in sys.argv else 3.0
    cap = {"disclosure": int(sys.argv[sys.argv.index("--max-disc") + 1]) if "--max-disc" in sys.argv else 10,
           "news": int(sys.argv[sys.argv.index("--max-news") + 1]) if "--max-news" in sys.argv else 6}

    seen = {}
    try:
        import state as _state
        seen = _state.get("news_hourly_seen") or {}
    except Exception as e:
        print("state read failed:", e)
    if not seen:
        try:
            seen = json.load(open(SEEN, encoding="utf-8"))
        except Exception:
            pass

    pool = []
    if only in ("", "disclosures"):
        pool += disclosures()
    # fixed-income listing boilerplate (T-bills, bond listings, securitization amendments) is not
    # company disclosure: it flooded the app's newest-60 window on 2026-12-01 and pushed the
    # off-floor topics out of view. Drop it at intake.
    EXC_DISC = ["أذون الخزانة", "اذون الخزانة", "قيد سندات", "سندات تساهيل", "سندات الإسكان",
                "سندات الاسكان", "للتوريق", "تعديل بيانات قيد", "شطب قيد سندات",
                "سندات الخزانة", "اعادة فتح الاكتتاب", "إعادة فتح الاكتتاب"]
    pool = [it for it in pool if not (it.get("kind") == "disclosure" and any(x in it.get("title", "") for x in EXC_DISC))]
    if only in ("", "news"):
        pool += alborsaa() + alouroba() + almalnews() + amwal() + hapi() + skynews()

    # dedup inside the batch, keep first
    uniq, ids = [], set()
    for it in pool:
        if it["sid"] in ids:
            continue
        ids.add(it["sid"]); uniq.append(it)

    now = datetime.datetime.now(datetime.timezone.utc)
    fresh, old, dup = [], 0, 0
    for it in uniq:
        if it["sid"] in seen:
            dup += 1
            continue
        when = it.get("when")
        if when is None and it["kind"] == "disclosure" and it.get("date"):
            try:
                d = datetime.datetime.strptime(it["date"], "%d/%m/%Y").replace(tzinfo=datetime.timezone.utc, hour=12)
                when = d
            except Exception:
                when = None
        if when is not None:
            if when.tzinfo is None:
                when = when.replace(tzinfo=datetime.timezone.utc)
            lim_h = disc_days * 24 if it["kind"] == "disclosure" else age_h
            if (now - when).total_seconds() > lim_h * 3600:
                old += 1
                seen[it["sid"]] = it["date"] or "old"   # never publish it later either
                continue
        fresh.append(it)

    from collections import Counter
    byk = Counter((i["kind"], i["src"]) for i in uniq)
    print("pool %d unique %s, seen %d, too old %d, to check %d" % (len(uniq), dict(byk), dup, old, len(fresh)))

    to_post, dead, per = [], 0, {"disclosure": 0, "news": 0}
    for it in fresh:
        if len(to_post) >= mx or per[it["kind"]] >= cap[it["kind"]]:
            continue
        if not ok_url(it["url"]):
            dead += 1
            print("  link dead, skipped:", it["url"][:90])
            continue
        to_post.append(it); per[it["kind"]] += 1

    notices = []
    for it in to_post:
        if it["kind"] == "disclosure":
            ticks = (" · " + "، ".join(it["ticks"])) if it["ticks"] else ""
            body = "إفصاح من الشركة" + ticks + ((" · " + it["date"]) if it["date"] else "") + \
                   ". المصدر: Numbstr (" + it["label"] + ") نقلًا عن البورصة المصرية، والنص الكامل على الرابط."
        else:
            body = "خبر من " + it["label"] + ((" · " + it["date"]) if it["date"] else "") + ". المصدر: " + it["src"] + "."
            if it.get("summ"):
                body += " ملخص المصدر: " + it["summ"]
        notices.append({"id": it["sid"], "kind": it["kind"], "title": it["title"][:300], "body": body[:1200],
                        "url": it["url"], "at": (it["when"].astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                                                  if it.get("when") else now.strftime("%Y-%m-%dT%H:%M:%SZ")),
                        "src": it["src"]})

    for n in notices:
        print(("DRY " if dry else "post ") + n["kind"] + " | " + n["title"][:80])

    wrote = True
    if notices and not dry:
        tmp = os.path.join(HERE, "_news_batch.json")
        json.dump(notices, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        r = subprocess.run([sys.executable, os.path.join(HERE, "write_notices.py"), tmp],
                           capture_output=True, text=True)
        print("write:", (r.stdout or r.stderr).strip()[:300])
        # "written:" appears even when every item failed, so compare the count, not the word:
        # anything short of all of them counts as a failed batch and stays unseen for the retry.
        m = re.search(r"written:\s*(\d+)", r.stdout or "")
        n_ok = int(m.group(1)) if m else -1
        wrote = (r.returncode == 0 and n_ok == len(notices))
        if not wrote:
            print("WRITE FAILED - items left unseen so the next run retries them")
        else:
            for n in notices:
                seen[n["id"]] = n["at"]

    if not dry:
        try:
            json.dump(seen, open(SEEN, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass
        # state lives in Firestore so each CI run sees what the last one published
        try:
            import state as _state
            prev = _state.get("news_health") or {}
            iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            health = {"last_run": iso, "last_posted": len(notices),
                      "fail_streak": 0 if wrote else int(prev.get("fail_streak") or 0) + 1,
                      "last_success": iso if wrote else prev.get("last_success")}
            _state.put("news_health", health)
            if not _state.put("news_hourly_seen", seen):
                print("STATE WRITE FAILED - seen list did not persist")
        except Exception as e:
            print("state write failed:", e)
    print("posted %d, dead links %d" % (len(notices), dead))
    return 0 if wrote else 1


if __name__ == "__main__":
    sys.exit(main())
