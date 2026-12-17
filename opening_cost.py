# -*- coding: utf-8 -*-
"""Import means a cost basis: turn "holdings without a trade log" into opening buys.

Why this layer exists: the cost price is replayed from the trade log (moving
weighted average), not a stored field. Any entry point that writes holdings
without a trade — the demo portfolio, CSV import — leaves cost empty, so the
home "Total return" card can only show a dash.

All three entry points (demo portfolio / CSV import / manual add) now share one
convention: **cost = the latest price available at the moment of import**
(live quote during the session, previous close when the market is closed), and
the trade note records that timestamp. The user can re-set it later from the
trade page, either in bulk or per ticker.

Deliberately conservative:
- only tickers with no trade log at all are created; existing costs are never
  overwritten;
- tickers without a usable price are reported as missing instead of being
  written at 0;
- dates follow US Eastern, since a US trading day is an Eastern date.
"""

from __future__ import annotations

from data_feed import close_on, fetch_quotes
from storage import load_profile, load_trades, save_trades
from transactions import ET_TZ, build_opening_trades, et_today  # noqa: F401


def latest_prices(codes: list) -> tuple:
    """Latest available price per ticker, plus a human-readable timestamp.

    During the session fetch_quotes returns the live price and the Eastern time
    of the quote; when the market is closed the same feed returns the previous
    close with that close's timestamp, so no session detection is needed here.
    Only when the feed fails entirely do we fall back to close_on.

    Returns ({code: price}, {code: stamp}, missing_codes)
    """
    clean = []
    for c in codes or []:
        code = str(c or "").strip().upper()
        if code and code not in clean:
            clean.append(code)
    prices, stamps, missing = {}, {}, []
    if not clean:
        return prices, stamps, missing
    try:
        quotes = fetch_quotes(clean) or {}
    except Exception:
        quotes = {}
    fallback = []
    for code in clean:
        q = quotes.get(code) or {}
        try:
            px = float(q.get("price")) if q.get("price") is not None else None
        except (TypeError, ValueError):
            px = None
        if px and px > 0:
            prices[code] = px
            t = str(q.get("time") or "").strip()[:16]
            stamps[code] = f"{t} ET" if t else "latest available price"
        else:
            fallback.append(code)
    for code in fallback:
        try:
            px, used = close_on(code, et_today())
        except Exception:
            px, used = None, ""
        try:
            px = float(px) if px else None
        except (TypeError, ValueError):
            px = None
        if px and px > 0:
            prices[code] = px
            stamps[code] = f"{used or et_today()} close"
        else:
            missing.append(code)
    return prices, stamps, missing


def ensure_opening_cost(profile: str, portfolio: list = None,
                        save: bool = True, prices: dict = None) -> dict:
    """Add an opening buy for every holding that has no trade log yet.

    prices: prices the caller already knows ({code: price}) — the purchase price
    typed into the add-holding form, or the cost column of an imported CSV. Codes
    with a given price are opened at exactly that price and stamped as a custom
    price; the rest fall back to the latest available price. One code path serves
    both "I know my cost" and "I don't, estimate it".

    Returns {"added": [...], "missing": [...], "stamps": {...},
    "on_date": "...", "custom": [codes opened at a caller-supplied price]};
    an empty "added" means there was nothing to create.
    """
    data = load_trades(profile) or {}
    trades = list(data.get("trades") or [])
    holdings = list(portfolio) if portfolio is not None else list(load_profile(profile) or [])
    empty = {"added": [], "missing": [], "stamps": {}, "on_date": "", "custom": []}
    if not holdings:
        return empty

    have = {str(t.get("code") or "").strip().upper() for t in trades}
    todo = [h for h in holdings
            if str(h.get("code") or "").strip().upper() not in have
            and float(h.get("quantity") or 0) > 0]
    if not todo:
        return empty

    on_date = et_today()
    given = {}
    for code, px in (prices or {}).items():
        c = str(code or "").strip().upper()
        try:
            v = float(px) if px is not None else None
        except (TypeError, ValueError):
            v = None
        if c and v and v > 0:
            given[c] = v

    need = [h for h in todo
            if str(h.get("code") or "").strip().upper() not in given]
    if need:
        prices_map, stamps, missing = latest_prices([h.get("code") for h in need])
    else:
        prices_map, stamps, missing = {}, {}, []
    for code, px in given.items():
        prices_map[code] = px
        stamps[code] = f"{on_date} custom price"

    new, added, no_price = build_opening_trades(
        todo, trades, prices_map, on_date, stamp_by_code=stamps)
    if new and save:
        data["trades"] = trades + new
        save_trades(profile, data)
    missing_all = []
    for code in list(missing) + list(no_price):
        if code not in missing_all:
            missing_all.append(code)
    return {"added": added, "missing": missing_all,
            "stamps": stamps, "on_date": on_date,
            "custom": [c for c in added if c in given]}


def cost_notice(result: dict) -> str:
    """Turn ensure_opening_cost's result into one readable sentence."""
    result = result or {}
    added = result.get("added") or []
    missing = result.get("missing") or []
    if not added and not missing:
        return ""
    parts = []
    custom = set(result.get("custom") or [])
    if added:
        n_custom = len([c for c in added if c in custom])
        stamps = result.get("stamps") or {}
        whens = sorted({str(v).replace(" ET", "").replace(" close", "")
                        .replace(" custom price", "").strip()
                        for v in stamps.values() if str(v).strip()})
        tail = f" (price timestamp {', '.join(whens[:2])})" if whens else ""
        if n_custom and n_custom == len(added):
            parts.append(f"Cost basis created for {len(added)} holdings at the "
                         f"purchase price you entered")
        elif n_custom:
            parts.append(f"Cost basis created for {len(added)} holdings: {n_custom} used "
                         f"the purchase price you entered, the rest are estimated at the "
                         f"latest available price{tail} — refine them in "
                         f"\"Reset cost basis\" on the Trade page")
        else:
            parts.append(f"Cost basis created for {len(added)} holdings at the latest "
                         f"available price{tail}; this is an estimate — use "
                         f"\"Reset cost basis\" on the Trade page to enter real fills")
    if missing:
        parts.append(f"{len(missing)} holdings had no usable price and were skipped: "
                     + ", ".join(missing[:6]) + ("…" if len(missing) > 6 else ""))
    return "; ".join(parts)
