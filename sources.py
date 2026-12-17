# -*- coding: utf-8 -*-
"""Field-level data-source registry used by the sidebar panel."""
from __future__ import annotations

TIERS = {
    "L1": "Official: exchange / issuer filing",
    "L2": "Broker: trading channel / broker API",
    "L3": "Third party: licensed data vendor / aggregator",
    "L4": "News: media / research / community",
}

FIELD_SOURCES = [
    {
        "field": "Quarterly financials (revenue / net income / gross profit)",
        "source": "SEC EDGAR companyfacts (XBRL facts from 10-Q / 10-K)",
        "tier": "L1",
        "note": "Official filings; refreshed within the 40-day filing window. Quarterly values are rebuilt from 3-month facts; Q4 is 12-month minus 9-month.",
        "fallback": "Eastmoney US F10 (L3 third-party redistribution; fills when SEC has not yet published the latest period)",
    },
    {
        "field": "Latest filing period (fill)",
        "source": "Eastmoney US F10 · RPT_USF10_FN_GMAININDICATOR",
        "tier": "L3",
        "note": "Redistributed company filing data; overlapping-quarter revenue cross-check against SEC showed 0.00% difference in NVDA / MSFT tests.",
        "fallback": "None (table shows — when unavailable)",
    },
    {
        "field": "PE / PB / ROE / TTM scale",
        "source": "stockanalysis statistics page (data vendor S&P Global)",
        "tier": "L3",
        "note": "TTM basis, updated daily; ETFs have no statistics page and a 404 is treated as not applicable.",
        "fallback": "Eastmoney TTM sum from the latest four quarters",
    },
    {
        "field": "Real-time quote (price / change / market cap)",
        "source": "Tencent US quote qt.gtimg.cn",
        "tier": "L3",
        "note": "Exchange matching data redistributed by a third party; no SLA on the free endpoint, cached for 300 seconds.",
        "fallback": "None (page shows -- on failure)",
    },
    {
        "field": "Daily bars (technical-indicator input)",
        "source": "stockanalysis daily API (S&P Global; split / dividend adjusted)",
        "tier": "L3",
        "note": "Up to 5 years or 1,255 bars per request; 12-hour disk cache, only this source's cache is accepted.",
        "fallback": "Eastmoney adjusted → Tencent adjusted → Sina unadjusted",
    },
    {
        "field": "Technical indicators (MA / RSI / support-resistance / range position)",
        "source": "Calculated locally (technical.py pure functions)",
        "tier": "L3",
        "note": "Derived from the daily bars and inherits their tier. Exchanges do not publish RSI or support levels, only raw prices. RSI uses the locally calculated Wilder value; vendor RSI is a check only.",
        "fallback": "Not applicable (no third-party indicator conclusions)",
    },
    {
        "field": "Target weight / actual weight / gap",
        "source": "Local portfolio configuration + the quotes above",
        "tier": "—",
        "note": "No external data; actual weight = price × quantity ÷ portfolio market value.",
        "fallback": "—",
    },
    {
        "field": "Broker data (positions / trades / quotes)",
        "source": "Not connected",
        "tier": "L2",
        "note": "IBKR paper account is a future option: it needs TWS / IB Gateway running or the Client Portal API, and market data is mostly subscription-based. Not connected in this project; the extension point is reserved.",
        "fallback": "—",
    },
    {
        "field": "News / research / consensus estimates",
        "source": "Not used",
        "tier": "L4",
        "note": "Sell-side consensus estimates in the fourth Wind Alice template section belong here and are deliberately not shown, so news is not presented as fact.",
        "fallback": "—",
    },
]

TIER_CLASS = {"L1": "t-good", "L2": "t-good", "L3": "t-mid", "L4": "t-na", "—": "t-na"}


def source_rows():
    """Return the registry as [(field, source, tier, note)]."""
    return [(f["field"], f["source"], f["tier"], f["note"]) for f in FIELD_SOURCES]


def tier_summary() -> dict:
    """Count fields currently active at each tier."""
    counts = {"L1": 0, "L2": 0, "L3": 0, "L4": 0}
    for f in FIELD_SOURCES:
        if f["tier"] in counts:
            counts[f["tier"]] += 1
    return counts


def render_sidebar_panel() -> None:
    """Sidebar expander showing the data-source hierarchy and field registry."""
    import streamlit as st

    from ui import report_table, report_tag

    counts = tier_summary()
    with st.expander("📚 Data Sources & Priority"):
        st.caption("Principle: official (L1) → broker (L2) → third party (L3) → news (L4). "
                   f"Currently active: L1 {counts['L1']} fields, L3 {counts['L3']} fields; "
                   "L2 and L4 are not connected.")
        rows = []
        for f in FIELD_SOURCES:
            rows.append([
                f["field"],
                f"{report_tag(f['tier'], TIER_CLASS.get(f['tier'], 't-na'))}<div class='sub'>{f['source']}</div>",
            ])
        st.markdown(report_table(["Field", "Source / Tier"], rows), unsafe_allow_html=True)
        st.caption("When the same field has two sources, the values are cross-checked. "
                   "Each fundamental-change row shows whether the primary value came from SEC or Eastmoney, "
                   "and the overlapping-quarter difference is shown below the table.")


def render_fetch_log_panel() -> None:
    """Sidebar "Fetch log" expander: what actually happened at runtime.

    FIELD_SOURCES above is the designed priority; this panel is the observed result of
    the current session, answering "why did it fall back to the backup source today",
    "which endpoint is failing" and "which numbers actually came from the disk cache".
    """
    import streamlit as st

    import fetch_log
    from ui import report_table, report_tag

    stats = fetch_log.stats()
    events = fetch_log.recent(24)
    with st.expander("🔍 Fetch Log (This Session)"):
        st.caption(f"{stats['total']} requests this session: {stats['fail']} failed, "
                   f"{stats['cached']} cache hits, {stats['slow']} slow (≥3 s).")
        if not events:
            st.caption("No external request has been made in this session yet.")
            return

        rows = []
        for e in events:
            tier = e.get("layer") or "—"
            bad = not e.get("ok") and not e.get("cached")
            status = report_tag("Failed", "t-bad") if bad else (
                report_tag("Cache", "t-na") if e.get("cached") else report_tag("OK", "t-good"))
            ms = e.get("ms") or 0
            rows.append([
                f"<span class='sub'>{e.get('ts', '')[-8:]}</span>",
                report_tag(tier, TIER_CLASS.get(tier, "t-na")),
                f"{e.get('source', '')}<div class='sub'>{e.get('action', '')}</div>",
                e.get("ticker") or "—",
                status,
                f"<span class='sub'>{ms} ms</span>",
            ])
        st.markdown(report_table(["Time", "Tier", "Source / Action", "Ticker", "Result", "Latency"],
                                 rows), unsafe_allow_html=True)

        errs = [e for e in events if not e.get("ok") and not e.get("cached") and e.get("detail")]
        if errs:
            st.caption("Latest failures: " + "; ".join(
                f"{e.get('ticker') or e.get('source')} {e.get('detail')}"[:70] for e in errs[:3]))
        by = stats.get("by_source") or {}
        if by:
            st.caption("Successful sources: " + ", ".join(
                f"{k} {v}" for k, v in sorted(by.items(), key=lambda kv: -kv[1])))
        st.caption("Full detail is appended per day to logs/fetch_YYYY-MM-DD.jsonl and kept for 14 days; "
                   "a logging failure never affects data retrieval.")
