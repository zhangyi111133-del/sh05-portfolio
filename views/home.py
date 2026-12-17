# -*- coding: utf-8 -*-
"""Home page: feature overview cards and current portfolio summary."""
import streamlit as st

from storage import load_trades
from transactions import pnl_snapshot
from views.common import PAGES, demo_button, goto, is_empty_portfolio
from ui import feature_card, metric_card, overview_card, render_hero, sec_title


def _fmt(v, signed=True):
    """Money formatter: return figures carry a sign, cost / market value do not."""
    if v is None:
        return "—"
    return f"${v:+,.2f}" if signed else f"${v:,.2f}"


def _render_kpi_strip(quotes: dict) -> None:
    """Always-visible KPI row: market value / today's P&L / total return / dividends.

    Same source as the trade page (one replay of trades + dividends), so the home
    and detail pages cannot disagree. Without a trade log the return figures stay
    hidden rather than showing 0 as if it were real performance.
    """
    data = load_trades(st.session_state.active_profile)
    trades = data.get("trades") or []
    incomes = data.get("income") or []
    snap = pnl_snapshot(st.session_state.portfolio, quotes or {}, trades, incomes)
    # Whether P&L can be shown depends on having a cost basis, not on having a
    # trade log: an import-created opening buy already carries a cost, and the old
    # gate wrongly showed a dash for those portfolios.
    has_cost = (snap.get("n_with_cost") or 0) > 0
    has_pnl = has_cost or bool(snap.get("realized")) or bool(snap.get("dividend_n"))
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.markdown(metric_card(
            "Portfolio value", _fmt(snap.get("market_value"), signed=False),
            "At the latest quote"), unsafe_allow_html=True)
    with c2:
        n_today = snap.get("today_codes") or 0
        day_sub = (f"{snap['today_pct']:+.2f}% · today's buys at cost"
                   if n_today else f"{snap['today_pct']:+.2f}% · from the prior close")
        st.markdown(metric_card(
            "Today's P&L", _fmt(snap.get("today_pnl")),
            day_sub if snap.get("today_pct") is not None
            else "Quote has no change %",
            "red" if (snap.get("today_pnl") or 0) < 0 else "green"),
            unsafe_allow_html=True)
    with c3:
        pct = snap.get("total_return_pct")
        st.markdown(metric_card(
            "Total return (incl. dividends)", _fmt(snap.get("total_return")) if has_pnl else "—",
            (f"{pct:+.2f}% / invested {_fmt(snap.get('invested'), signed=False)}"
             if pct is not None
             else ("Price difference + dividends" if has_pnl
                   else "No cost basis yet — set it on the Trade page")),
            "red" if (snap.get("total_return") or 0) < 0 else "green"),
            unsafe_allow_html=True)
    with c4:
        st.markdown(metric_card(
            "Dividends received (net)", _fmt(snap.get("dividend_net"), signed=False),
            f"Gross {_fmt(snap.get('dividend_gross'), signed=False)} · tax {_fmt(snap.get('dividend_tax'), signed=False)}"),
            unsafe_allow_html=True)

    n_total = snap.get("n_total") or 0
    n_cost = snap.get("n_with_cost") or 0
    if n_total > n_cost:
        st.caption(f"⚠️ {n_total - n_cost} holdings have no cost basis yet and are "
                   "excluded from the total return; use \"Reset cost basis\" on "
                   "Stock Management → Trade.")
    if snap.get("today_codes"):
        st.caption("Today's P&L is a cash-flow figure: what you bought or opened today "
                   "counts from the purchase price, holdings carried overnight count from "
                   "the prior close, and anything sold today is settled at the sale price.")


def _render_empty_state() -> None:
    """Guidance for an empty portfolio instead of a bare $0.00."""
    st.info("This portfolio has no holdings yet — nothing is pre-filled. Once you add "
            "or import holdings, the cost basis is created at the latest available "
            "price automatically, and you can reset it to your real fills at any time.")
    c1, c2, c3 = st.columns([1, 1, 1.2])
    with c1:
        if st.button("✏️ Add holdings", key="home_empty_add", use_container_width=True):
            goto(PAGES[1])
    with c2:
        if demo_button("home_empty_demo", "📦 Load demo portfolio"):
            st.rerun()
    with c3:
        st.caption("Three steps: ① add tickers and quantities under Portfolio → Holdings; "
                   "② or bulk import a CSV from Import / Export; ③ set each target weight, "
                   "adding up to 100%.")


def render_home_page(total_value: float, total_target: float, n_holdings: int,
                    n_with_quote: int = None, quotes: dict = None) -> None:
    """Render the home page with the KPI strip, module shortcuts and portfolio summary."""
    render_hero(total_value=total_value, n_holdings=n_holdings, total_target=total_target)

    if n_holdings > 0:
        _render_kpi_strip(quotes or {})
        st.caption("These KPIs share one source with Portfolio → Trade Log: total return = unrealized + realized + "
                   "net dividends, and dividends never change the cost price; paid dividends are booked automatically from "
                   "the holding at the close before the ex-date, unpaid ones are only flagged and stay out of the total, "
                   "and special cases can still be entered by hand under Trade Log.")

    if n_holdings == 0 and is_empty_portfolio():
        _render_empty_state()

    if n_with_quote is not None and n_holdings > n_with_quote:
        st.warning(f"{n_holdings - n_with_quote} holdings have no latest quote. "
                   "The home total only covers priced holdings, so the true total is higher.")

    sec_title("Modules")
    st.caption("Seven analysis modules. Use the shortcut buttons above or the navigation "
               "bar on the left; the cards below explain what each module does.")

    # Quick navigation: one row of buttons instead of a button under each card.
    # nav_epoch ensures a fresh widget key after switching pages, so the old selection
    # cannot keep a button from responding on return.
    quick_sel = st.segmented_control(
        "Quick access",
        options=PAGES[1:],
        key=f"home_quick_nav_{st.session_state.nav_epoch}",
        label_visibility="collapsed",
    )
    if quick_sel:
        goto(quick_sel)

    card_defs = [
        ("💼", "Portfolio", "Add, edit or remove holdings; manage several saved portfolios and see market value and target gap in real time"),
        ("🔎", "Ticker Library", "Browse the curated US stock and ETF list; search by ticker or name and add a ticker to the portfolio in one click"),
        ("📊", "Analysis", "Select a saved portfolio and run rebalancing-gap checks, drawdown detection and rule-based action suggestions"),
        ("📘", "Snapshot", "Understand each holding: what the business does, current market value, asset type and latest quote"),
        ("📈", "Trends", "Review closing-price history, period high and drawdown, plus range position, support/resistance and moving-average deviation"),
        ("📄", "Fundamental Changes", "Quarterly revenue and earnings growth, valuation percentile and target drift on one page"),
        ("🤖", "AI Advisor", "AI-assisted portfolio explanation, beginner allocation template, rebalance walkthrough and free-form Q&A"),
    ]
    for row_start in range(0, len(card_defs), 3):
        cols = st.columns(3)
        for col, (icon, title, desc) in zip(cols, card_defs[row_start:row_start + 3]):
            with col:
                st.markdown(feature_card(icon, title, desc), unsafe_allow_html=True)

    st.markdown("---")
    sec_title("Current Portfolio")
    ov1, ov2, ov3, ov4 = st.columns(4)
    with ov1:
        st.markdown(overview_card("Active portfolio", st.session_state.active_profile,
                                  "Last used profile"),
                    unsafe_allow_html=True)
    with ov2:
        st.markdown(overview_card("Market value", f"${total_value:,.2f}", "At the latest quote"),
                    unsafe_allow_html=True)
    with ov3:
        st.markdown(overview_card("Holdings", str(n_holdings), "Assets in this portfolio"),
                    unsafe_allow_html=True)
    with ov4:
        st.markdown(overview_card("Target total", f"{total_target:.1f}%", "Sum of target weights", "gold"),
                    unsafe_allow_html=True)
