# -*- coding: utf-8 -*-
"""
Startup warm-up warm.py — load the data every page needs before the user clicks.

Problem it solves:
Every fetcher already has a disk cache (daily bars 12 h / financials 12 h /
valuation 20 h / SEC 24 h), but the first request only fires when a page is
actually opened. So each page pays its own network wait the first time, which
looks like the app has stalled, while the network sits idle on the home page.

Approach: one background thread at session start pulls the four data families in
a fixed order, so the pages read local files afterwards:
    quotes (cheapest, used everywhere) -> price history -> financials (SEC + Eastmoney fallback) -> valuation
ETFs are skipped: no company financials and no statistics page, so warming them
only produces a burst of 404s.

Two constraints:
1. The thread never touches st.session_state; progress lives in this module and
   the sidebar polls it.
2. Any single failure is recorded and never raised — warming is an accelerator,
   not a prerequisite. Page-level fetching is unchanged: a cold page still
   falls back to the network by itself.
"""
from __future__ import annotations

import os
import threading
import time

from data_feed import (fetch_financials, fetch_histories, fetch_quotes,
                       fetch_sec_quarters, fetch_stats)
from stock_profiles import stock_type_or_fallback

_LOCK = threading.Lock()
_STATE = {
    "running": False,
    "done": 0,
    "total": 0,
    "phase": "",
    "failed": 0,
    "finished_at": "",
    "codes": 0,
}
# One round per process: a new session does not re-run it, pages fetch on demand
_STARTED = False


def status() -> dict:
    """Current progress snapshot for the sidebar."""
    with _LOCK:
        return dict(_STATE)


def _set(**kw) -> None:
    with _LOCK:
        _STATE.update(kw)


def _bump() -> None:
    with _LOCK:
        _STATE["done"] += 1


def _safe(fn, arg) -> None:
    """Record a single failure instead of raising: warming must never break a page."""
    try:
        fn(arg)
    except Exception:
        with _LOCK:
            _STATE["failed"] += 1


def start(snapshot) -> bool:
    """Start the background warm-up. False if one is running or already ran."""
    global _STARTED
    if os.environ.get("WARM_DISABLE", "").strip().lower() in ("1", "true", "yes"):
        return False      # 界面测试 / 调试时关掉，避免测试期联网
    codes = [h["code"] for h in (snapshot or []) if h.get("code")]
    if not codes:
        return False
    with _LOCK:
        if _STATE["running"] or _STARTED:
            return False
        stocks = [c for c in codes if stock_type_or_fallback(c) != "ETF"]
        _STATE.update(running=True, done=0, failed=0, phase="Quotes",
                      finished_at="", codes=len(codes),
                      total=2 + 2 * len(stocks))
        _STARTED = True
    threading.Thread(target=_run, args=(codes, stocks), daemon=True).start()
    return True


def _run(codes: list, stocks: list) -> None:
    try:
        _set(phase="Quotes")
        _safe(fetch_quotes, codes)
        _bump()

        _set(phase="Price history")
        _safe(fetch_histories, codes)
        _bump()

        # Financials: SEC facts first, Eastmoney as fallback; both must land on disk
        for code in stocks:
            _set(phase=f"Financials {code}")
            _safe(fetch_sec_quarters, code)
            _safe(fetch_financials, code)
            _bump()
            time.sleep(0.2)

        # Valuation statistics page: slowest and most rate-limited, so last
        for code in stocks:
            _set(phase=f"Valuation {code}")
            _safe(fetch_stats, code)
            _bump()
            time.sleep(0.2)
    finally:
        with _LOCK:
            _STATE["running"] = False
            _STATE["phase"] = "Done" if not _STATE["failed"] else "Partly failed"
            _STATE["finished_at"] = time.strftime("%H:%M:%S")


def reset_for_test() -> None:
    """Tests only: clear the state so start() can run again."""
    global _STARTED
    with _LOCK:
        _STATE.update(running=False, done=0, total=0, phase="", failed=0,
                      finished_at="", codes=0)
        _STARTED = False
