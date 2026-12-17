# -*- coding: utf-8 -*-
"""Snapshot page: explain each holding in plain language."""
import html

import streamlit as st

from data_feed import fetch_financials, fetch_quotes, fetch_stats
from fundamentals import (compute_fundamentals, has_fundamentals,
                          merge_metrics, metrics_from_provider)
from views.common import fmt_money as _fmt_money, profile_selector, quote_stamp
from rebalance import compute_summary
from stock_library import get_stock_name
from stock_profiles import get_profile, stock_type_or_fallback
from storage import load_profile, load_trades
from transactions import apply_trades, position_rows, totals as pnl_totals
from ui import metric_card, page_banner, sec_title


def _fmt_market_cap(market_cap: float, stock_type: str) -> str:
    """Format Tencent's market-cap field, whose unit is USD 100 million."""
    if stock_type == "ETF":
        return "—"
    if market_cap <= 0:
        return "—"
    if market_cap >= 10000:
        return f"${market_cap / 10000:.2f}T"
    return f"${market_cap / 10:,.0f}B"


def render_snapshot_page() -> None:
    """Render business profiles, market value and the latest quote per holding."""
    page_banner("📘 Snapshot",
                "What each holding does, how large it is and how it is trading today")

    # Read-only portfolio selector, independent of the active profile.
    sel_profile = profile_selector("snapshot_profile_sel", "Portfolio to review")

    portfolio = (st.session_state.portfolio
                 if sel_profile == st.session_state.active_profile
                 else load_profile(sel_profile))
    codes = [h["code"] for h in portfolio]
    quotes = fetch_quotes(codes) if codes else {}
    total_value, total_target, n_holdings = compute_summary(portfolio, quotes)
    _stamp = quote_stamp(quotes)
    if _stamp:
        st.caption(_stamp)

    if not portfolio:
        st.info("This portfolio is empty. Add holdings on the 💼 Portfolio page first.")
        return

    st.caption(f"Reviewing **{sel_profile}** · {len(portfolio)} holdings · "
               f"market value ${total_value:,.2f} · target total {total_target:.1f}%")
    missing = [h["code"] for h in portfolio if h["code"] not in quotes]
    if missing:
        st.warning(f"{len(missing)} holdings have no latest quote ({', '.join(missing)}). "
                   "Market value and unrealized P&L only cover priced holdings, so both are lower than the true figure.")

    # Headline cards.
    pnl_positions, _ = apply_trades(load_trades(sel_profile)["trades"])
    pnl_rows = position_rows(portfolio, pnl_positions, quotes)
    pnl = pnl_totals(pnl_rows, pnl_positions)
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.markdown(metric_card("Holdings", str(n_holdings), "Stocks and ETFs in this portfolio"), unsafe_allow_html=True)
    with c2:
        st.markdown(metric_card("Market value", f"${total_value:,.0f}", "Latest price × quantity", "gold"),
                    unsafe_allow_html=True)
    with c3:
        st.markdown(metric_card("Target total", f"{total_target:.1f}%", "Sum of target weights"), unsafe_allow_html=True)
    with c4:
        st.markdown(metric_card(
            "Unrealized P&L (intraday)",
            _fmt_money(pnl["unrealized"]) if pnl["unrealized"] is not None else "—",
            f"{pnl['n_with_quote']}/{pnl['n_total']} priced with cost basis · unrealized excludes dividends",
            ("red" if (pnl["unrealized"] or 0) < 0 else "green") if pnl["unrealized"] is not None else "",
        ), unsafe_allow_html=True)

    st.markdown("---")
    sec_title("Holding by holding")

    # Fetch fundamentals once and combine them with the profile and quote on the same card.
    fund_map = {}
    with st.spinner("Loading fundamental metrics…"):
        for h in portfolio:
            code = h["code"]
            if stock_type_or_fallback(code) == "ETF":
                continue
            q = quotes.get(code) or {}
            stats = fetch_stats(code) or {}
            provider = metrics_from_provider(stats)
            local = compute_fundamentals(fetch_financials(code),
                                         q.get("market_cap_usd"), q.get("pb"))
            metrics = merge_metrics(provider, local)
            pe = stats.get("pe_ttm") if stats.get("pe_ttm") is not None else q.get("pe_ttm")
            pb = stats.get("pb") if stats.get("pb") is not None else q.get("pb")
            if has_fundamentals(metrics, pe, pb):
                fund_map[code] = {"pe": pe, "pb": pb, **metrics}

    def _num(val, spec):
        return "--" if val is None else spec.format(val)

    def _fund_note(fund):
        bits = []
        if fund.get("report_date"):
            bits.append(f"report date {fund['report_date']}")
        for key in ("roe_basis", "provider"):
            if fund.get(key):
                bits.append(str(fund[key]))
        if fund.get("provider_as_of"):
            bits.append(f"as of {fund['provider_as_of']}")
        return " · ".join(bits) or "fundamentals unavailable"

    cards_html = []
    for h in portfolio:
        code = h["code"]
        q = quotes.get(code)
        name = get_stock_name(code) or code
        stype = stock_type_or_fallback(code)
        desc = get_profile(code)
        if not desc:
            desc = "Profile not yet available. Other market data still displays normally."
        price = f"${q['price']:,.2f}" if q else "--"
        chg = (f"{q['change_pct']:+.2f}%" if q else "--")
        if q and q["change_pct"] > 0:
            chg_cls = "green"
        elif q and q["change_pct"] < 0:
            chg_cls = "red"
        else:
            chg_cls = ""
        cap = _fmt_market_cap((q or {}).get("market_cap", 0.0), stype)
        weight = h["target_weight"]
        actual = (q["price"] * h["quantity"] / total_value * 100) if q and total_value > 0 else 0.0

        fund = fund_map.get(code)
        if fund:
            roe_v, yoy_v = fund["roe_ttm"], fund["rev_yoy_ttm"]
            roe_s = _num(roe_v, "{:.1f}%")
            roe_cls = "green" if (roe_v is not None and roe_v >= 20) else ("gray" if roe_v is None else "")
            yoy_s = _num(yoy_v, "{:+.1f}%")
            yoy_cls = "green" if (yoy_v is not None and yoy_v > 0) else (
                "red" if (yoy_v is not None and yoy_v < 0) else "gray")
            funds = (
                '<div class="sc-funds">'
                f'<span>PE(TTM)<b>{_num(fund["pe"], "{:.1f}")}</b></span>'
                f'<span>PB<b>{_num(fund["pb"], "{:.1f}")}</b></span>'
                f'<span title="TTM net income ÷ {html.escape(str(fund.get("roe_basis") or "equity"))}">'
                f'ROE<b class="{roe_cls}">{roe_s}</b></span>'
                f'<span>Gross margin<b>{_num(fund["gross_margin_ttm"], "{:.1f}%")}</b></span>'
                f'<span>Revenue YoY (TTM)<b class="{yoy_cls}">{yoy_s}</b></span>'
                f'<span class="sc-note">{html.escape(_fund_note(fund))}</span>'
                '</div>'
            )
        elif stype == "ETF":
            funds = ('<div class="sc-funds"><span class="sc-note">'
                     'ETF / index fund · no company financials; PE / PB / ROE not applicable</span></div>')
        else:
            funds = ('<div class="sc-funds"><span class="sc-note">'
                     'Fundamentals unavailable (rate limit or no filing data)</span></div>')

        cards_html.append(
            '<div class="stock-card">'
            f'<div class="sc-head"><span class="sc-code">{html.escape(str(code))}</span>'
            f'<span class="sc-name">{html.escape(str(name))}</span>'
            f'<span class="sc-type">{html.escape(str(stype))}</span></div>'
            f'<div class="sc-desc">{html.escape(str(desc))}</div>'
            '<div class="sc-metrics">'
            f'<span>Market cap<b>{cap}</b></span>'
            f'<span>Price<b>{price}</b></span>'
            f'<span>Today<b class="{chg_cls}">{chg}</b></span>'
            f'<span>Target weight<b>{weight:.0f}%</b></span>'
            f'<span>Actual weight<b>{actual:.1f}%</b></span>'
            '</div>'
            f'{funds}</div>'
        )

    if cards_html:
        st.markdown("".join(cards_html), unsafe_allow_html=True)

    st.markdown("---")
    st.caption("Profiles are built-in summaries for common US stocks and ETFs. Quotes come from the Tencent feed. "
               "PE / PB / ROE / gross margin / revenue growth are **TTM levels** "
               "(stockanalysis statistics page, S&P Global; Eastmoney US F10 four-quarter sum as fallback), "
               "answering how much the business earns now. For the latest quarter's direction, use the 📄 Fundamental Changes page. "
               "ROE = TTM net income ÷ average shareholders' equity. "
               "Fundamental metrics are informational only and do not change rebalancing weights or trade simulations.")
