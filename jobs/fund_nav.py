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
ETF_URL = "https://stockanalysis.com/quote/egx/EGX30ETF/"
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
MON3 = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
        "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}


def fetch(url=URL):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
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


def etf_price():
    """EGX30ETF is a listed fund, not a mutual fund: snduk has no price for it.
    stockanalysis.com quotes it (the same source fund_scan.py already uses)."""
    t = plain(fetch(ETF_URL))
    m = re.search(r"\|([0-9][0-9,]*\.[0-9]+)\|[^|]*\|At close: ([A-Z][a-z]{2}) (\d{1,2}), (\d{4})\|", t)
    if not m:
        return None
    price, mon, day, year = m.groups()
    if mon not in MON3:
        return None
    return {"c": float(price.replace(",", "")),
            "d": "%s-%02d-%02d" % (year, MON3[mon], int(day))}


def refresh(tok, get_doc, put_doc, log=print):
    """get_doc() -> parsed funds json or None; put_doc(json) -> True on success."""
    doc = get_doc()
    if not doc:
        return "no funds doc"
    text = plain(fetch())
    found = prices(text)
    try:
        etf = etf_price()
        if etf:
            found["EGX30ETF"] = etf
    except Exception as e:
        log("etf price unavailable: %s" % e)
    changed = []
    for f in doc.get("funds", []):
        p = found.get(f.get("s"))
        if not p:
            continue
        if f.get("d") == p["d"] and f.get("c") == p["c"]:
            continue
        # m is the monthly change, produced elsewhere: leave it alone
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
