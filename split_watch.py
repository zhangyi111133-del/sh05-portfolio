# -*- coding: utf-8 -*-
"""Split health check split_watch.py - flag suspected splits when the stats page is silent; never touch the ledger.

Why this exists: the split date and ratio are parsed only from the stockanalysis stats page
(data_feed.parse_stats_html). When that page is redesigned or a field is renamed, the parser
quietly returns an empty dict, the UI still renders, cost basis stops being adjusted, and P&L
is computed on an unadjusted basis from then on - the user sees a plausible but wrong number.

This module does two things, and only the first one is logic:
1. Decide whether a split probably happened, using two signals that do not depend on the stats page:
   A. Quote jump: previous close / current price lands on an integer multiple (2, 3, 4, 10 ...).
   B. Share-count jump: market cap / price approximates shares outstanding; a >=1.5x change
      since the last observation on a different day. B catches what A cannot, because most
      quote feeds adjust the previous close too, which erases the visible jump.
2. Feed a page warning. Whether to book anything stays a manual decision on the trades tab.

Every result is a "suspect": a genuine 50% crash also matches A. Warning twice beats being wrong silently.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

SPLIT_WATCH_DIR = Path(__file__).resolve().parent / "split_watch"
OBS_FILE = SPLIT_WATCH_DIR / "observations.json"

DEFAULT_TOL = 0.06          # within 6% of an integer counts as an integer multiple
SHARES_JUMP_MIN = 1.5       # flag only a 1.5x share-count change, above normal issuance noise


def _num(v):
    """Convert to float; None / empty / NaN / inf all become None."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def implied_shares(q: dict):
    """Back out shares outstanding from market cap / price; None when missing or implausible."""
    cap = _num(q.get("market_cap") if q else None) or _num(q.get("market_cap_usd") if q else None)
    price = _num(q.get("price") if q else None)
    if not cap or not price or cap <= 0 or price <= 0:
        return None
    return cap / price


def _ratio_if_integer(a: float, b: float, tol: float):
    """Return (k, a/b) when a/b is close to an integer >= 2, else None."""
    if not a or not b or a <= 0 or b <= 0:
        return None
    r = a / b
    k = round(r)
    if k >= 2 and abs(r - k) / k <= tol:
        return k, r
    return None


def _confirmed_by_stats(stats: dict, ratio: float, tol: float = 0.05) -> bool:
    """If the stats page already reports a matching split, there is nothing to warn about."""
    if not stats:
        return False
    if not (stats.get("split_date") and stats.get("split_ratio")):
        return False
    try:
        known = float(stats["split_ratio"])
    except (TypeError, ValueError):
        return False
    if not ratio or ratio <= 0 or known <= 0:
        return False
    return abs(known - ratio) / ratio <= tol


def detect(quotes: dict, stats_by_code: dict | None = None, obs: dict | None = None,
           today: str | None = None, tol: float = DEFAULT_TOL,
           shares_jump_min: float = SHARES_JUMP_MIN) -> list:
    """Return suspected splits, each as
    {"code", "source", "ratio", "prev_close", "price", "note"}

    source:
        "quote_jump"  - previous close / price is near an integer (split), or the reverse (reverse split)
        "shares_jump" - share count changed by a large multiple, which survives vendor adjustment
    """
    stats_by_code = stats_by_code or {}
    obs = obs or {}
    today = today or date.today().isoformat()
    out = []

    for code, q in (quotes or {}).items():
        q = q or {}
        stats = stats_by_code.get(code) or {}
        prev, price = _num(q.get("prev_close")), _num(q.get("price"))

        # A. Quote jump
        hit = _ratio_if_integer(prev, price, tol) if prev and price else None
        if hit:
            k, r = hit
            if not _confirmed_by_stats(stats, k, tol):
                out.append({"code": code, "source": "quote_jump", "ratio": float(k),
                            "prev_close": prev, "price": price,
                            "note": f"prev close {prev:g} -> price {price:g}, about {r:.2f}x"})
            continue
        hit = _ratio_if_integer(price, prev, tol) if prev and price else None
        if hit:
            k, r = hit
            if not _confirmed_by_stats(stats, 1.0 / k, tol):
                out.append({"code": code, "source": "quote_jump", "ratio": 1.0 / k,
                            "prev_close": prev, "price": price,
                            "note": f"prev close {prev:g} -> price {price:g}, about 1:{k} reverse split"})
            continue

        # B. Share-count jump (needs a different day to compare against; same-day refreshes do not count)
        cur = implied_shares(q)
        last = _num((obs.get(code) or {}).get("shares"))
        last_date = str((obs.get(code) or {}).get("date") or "")
        if cur and last and last > 0 and last_date and last_date != today:
            r2 = cur / last
            if r2 >= shares_jump_min or r2 <= 1.0 / shares_jump_min:
                ratio = r2 if r2 >= 1 else 1.0 / r2
                k = round(ratio)
                implied = float(k) if k >= 2 and abs(ratio - k) / k <= tol else round(ratio, 2)
                if not _confirmed_by_stats(stats, implied, tol):
                    out.append({"code": code, "source": "shares_jump", "ratio": implied,
                                "prev_close": None, "price": price,
                                "note": f"share count changed about {ratio:.2f}x since {last_date}"})
    return out


def record(quotes: dict, obs: dict | None = None, today: str | None = None) -> dict:
    """Store today's implied share count so the next run can compare. Returns the new mapping."""
    today = today or date.today().isoformat()
    new = dict(obs or {})
    for code, q in (quotes or {}).items():
        s = implied_shares(q or {})
        if s:
            new[str(code)] = {"shares": s, "date": today}
    return new


def load_obs() -> dict:
    """Read the observation file; missing or corrupt both mean an empty dict, never an exception."""
    try:
        return json.loads(OBS_FILE.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def save_obs(obs: dict) -> None:
    """Persist observations; a write failure only costs one comparison and touches no ledger data."""
    try:
        SPLIT_WATCH_DIR.mkdir(parents=True, exist_ok=True)
        OBS_FILE.write_text(json.dumps(obs, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
