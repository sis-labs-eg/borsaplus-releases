#!/usr/bin/env python3
"""Daily unit-price refresh for the CI funds the app lists.

snduk.com publishes every Egyptian fund's unit price together with its date. The
app's funds/latest doc still carried CI Export, CI Telecom and CI Sharia Equity at
late-November prices, so this fills them in. It reads the doc, changes only the
entries it can price, and writes it back; the mirror job copies it to the app project.
"""
import re
import html
import json
import datetime
import urllib.request

URL = "https://snduk.com/eg/page/mutual-funds-prices-today?lang=ar"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/120 Safari/537.36")
MONTHS = {"يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4, "مايو": 5,
          "يونيو": 6, "يوليو": 7, "أغسطس": 8, "اغسطس": 8, "سبتمبر": 9,
          "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12}
# app symbol -> the fund's name on snduk.com
FUNDS = {
    "CEX": "صندوق سي اي تصدير",
    "CTI": "صندوق سي اي تكنولوجيا",
    "CMS": "صندوق مصر شريعة إكويتي",
}
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=40).read().decode("utf8", "ignore")


def plain(h):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", h, flags=re.S)
    t = re.sub(r"<[^>]+>", "|", t)
    t = html.unescape(t).translate(AR_DIGITS)
    t = t.replace("٫", ".").replace("٬", "")
    t = re.sub("[\u200e\u200f\u202a-\u202e]", "", t)
    t = re.sub(r"\s+", " ", t)
    return re.sub(r"(\| ?)+", "|", t)


ROW = r"[^|]*\|[^|]*\|(\d{1,2}) ([^ |]+) (\d{4})\|([0-9]+(?:\.[0-9]+)?)"


def prices(text):
    out = {}
    for sym, name in FUNDS.items():
        for m in re.finditer(re.escape(name), text):
            mm = re.match(re.escape(name) + ROW, text[m.start():m.start() + 300])
            if not mm:
                continue
            day, month, year, price = mm.groups()
            mon = MONTHS.get(month.strip())
            if not mon:
                continue
            out[sym] = {"c": float(price), "d": "%s-%02d-%02d" % (year, mon, int(day))}
            break
    return out


def refresh(tok, get_doc, put_doc, log=print):
    """get_doc() -> parsed funds json or None; put_doc(json) -> True on success."""
    doc = get_doc()
    if not doc:
        return "no funds doc"
    text = plain(fetch())
    found = prices(text)
    changed = []
    for f in doc.get("funds", []):
        p = found.get(f.get("s"))
        if not p:
            continue
        if f.get("d") == p["d"] and f.get("c") == p["c"]:
            continue
        old = f.get("c")
        if old and p["d"] != f.get("d"):
            try:
                f["m"] = round((p["c"] / float(old) - 1.0) * 100.0, 2)
            except Exception:
                pass
        f["c"] = p["c"]
        f["d"] = p["d"]
        changed.append((f["s"], p["c"], p["d"]))
    if changed:
        doc["asof"] = max(f.get("d") or "" for f in doc.get("funds", []))
        ok = put_doc(doc)
        log("funds updated: %s -> write %s" % (changed, ok))
    else:
        log("funds: nothing new (%s)" % sorted(found))
    return changed
