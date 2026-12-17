# -*- coding: utf-8 -*-
"""Valuation resolution (valuation.py) - where PE / PB come from. Pure functions, no network.

Three paths, in order of trust:
1. `stats`: the stockanalysis statistics page (S&P Global data) - the standard PE(TTM) / PB;
2. `quote`: Tencent quote fields (PE 39 / PB 51) - the normal fallback when that page fails;
3. `calc`: computed locally as market cap / TTM net profit, using only the quote market cap and
   the financial rows already fetched. Returns None for loss-makers, missing market cap, or an
   implausible result - never forces a number.

Kept as its own module so `change_data` stays pure orchestration and this logic can be tested
offline. The Chinese baseline has the same structure; only the labels differ.
"""
from fundamentals import compute_fundamentals

PE_MIN, PE_MAX = 0.01, 1000.0   # plausible range for a computed PE
SRC_LABEL = {"stats": "Statistics page", "quote": "Quote", "calc": "Calculated"}


def _num(v):
    """To float; anything invalid (None / empty / NaN / inf) becomes None."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def pe_from_calc(market_cap_usd, net_profit_ttm):
    """PE computed locally: market cap / TTM net profit. None if loss-making or missing."""
    cap, profit = _num(market_cap_usd), _num(net_profit_ttm)
    if not cap or not profit or cap <= 0 or profit <= 0:
        return None
    pe = cap / profit
    return pe if PE_MIN <= pe <= PE_MAX else None


def ttm_net_profit(fin_rows, market_cap_usd=None):
    """TTM net profit from the Eastmoney rows; None when fewer than four quarters or a gap."""
    if not fin_rows:
        return None
    try:
        metrics = compute_fundamentals(fin_rows, market_cap=market_cap_usd, pb=None)
    except Exception:
        return None
    return _num(metrics.get("net_profit_ttm")) if isinstance(metrics, dict) else None


def resolve_valuation(stats: dict | None, quote: dict | None, fin_rows: list | None,
                      market_cap_usd=None) -> dict:
    """Resolve PE / PB for one ticker and record where each came from.

    Returns {"pe", "pe_src", "pb", "pb_src", "net_profit_ttm"}; the source keys are
    "stats" / "quote" / "calc" / "" (missing).
    """
    stats = stats or {}
    quote = quote or {}
    cap = market_cap_usd or quote.get("market_cap_usd") or quote.get("market_cap")

    pe, pe_src = _num(stats.get("pe_ttm")), "stats"
    if pe is None:
        pe, pe_src = _num(quote.get("pe_ttm")), "quote"
    profit = ttm_net_profit(fin_rows, cap)
    if pe is None:
        pe = pe_from_calc(cap, profit)
        pe_src = "calc" if pe is not None else ""
    pb, pb_src = _num(stats.get("pb")), "stats"
    if pb is None:
        pb, pb_src = _num(quote.get("pb")), "quote"
        if pb is None:
            pb_src = ""
    return {"pe": pe, "pe_src": pe_src, "pb": pb, "pb_src": pb_src,
            "net_profit_ttm": profit}


def src_label(src: str) -> str:
    """Source key -> short page label (the Chinese baseline returns Chinese labels)."""
    return SRC_LABEL.get(str(src or ""), "")
