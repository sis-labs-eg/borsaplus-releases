#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Guard: never stamp a production row with today's trading date unless today's close is final.

Why this exists: on 2026-12-03 a credential smoke test ran outside market hours and
calls/latest accepted a "2026-12-03" snapshot built from the 2026-12-02 close, and
index_daily appended a 2026-12-03 row from the same stale numbers. Both were reverted,
but the production path should refuse that by itself.

EGX trades Sun-Thu, 10:00-14:30 plus a closing auction; the closing print is final after
15:00 Cairo. Weekends and market holidays never produce a today close, and on a holiday the
feed keeps serving the previous session, so a feed that has not rolled is treated as stale.
"""
import datetime

TZ = datetime.timezone(datetime.timedelta(hours=2))
TRADING_DAYS = (6, 0, 1, 2, 3)   # Sun, Mon, Tue, Wed, Thu  (Mon=0)
FINAL_AFTER_MIN = 15 * 60        # 15:00 Cairo


def cairo_now(now=None):
    return now or datetime.datetime.now(TZ)


def close_is_final(now=None):
    """True only on a Sun-Thu trading day past 15:00 Cairo, when today's close exists."""
    n = cairo_now(now)
    return n.weekday() in TRADING_DAYS and (n.hour * 60 + n.minute) >= FINAL_AFTER_MIN


def refuse_reason(now=None):
    n = cairo_now(now)
    if n.weekday() not in TRADING_DAYS:
        return 'today is not an EGX trading day (%s)' % n.strftime('%a %Y-%m-%d')
    return "today's close is not final yet (%s Cairo, final after 15:00)" % n.strftime('%H:%M')
