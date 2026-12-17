# -*- coding: utf-8 -*-
"""Price trend, range statistics, technical position and drawdown."""
import pandas as pd
import streamlit as st

from data_feed import RANGE_DAYS, fetch_history, fetch_stats
from rebalance import analyze_trend
from stock_library import get_stock_name
from technical import (LEVEL_WINDOW, LONG_WINDOW, RANGE_WINDOW, rsi_label,
                       technical_position)
from ui import build_trend_figure, metric_card, page_banner, sec_title
from views.common import quote_stamp


def render_trend_page(quotes: dict) -> None:
    """Render the price trend and technical-position page."""
    page_banner("📈 Price Trend",
                "Closing-price trend, period high, drawdown and technical position (percentile, RSI, support and resistance)")
    _stamp = quote_stamp(quotes)
    if _stamp:
        st.caption(_stamp)

    codes = [h["code"] for h in st.session_state.portfolio]
    options = codes + ["✏️ Enter another ticker"]
    sel_col, range_col = st.columns([2, 1])
    with sel_col:
        trend_asset = st.selectbox("Ticker to view", options=options)
        if trend_asset == "✏️ Enter another ticker":
            trend_asset = st.text_input(
                "US ticker", placeholder="e.g. AAPL / MSFT / NVDA"
            ).strip().upper()
    with range_col:
        trend_range = st.selectbox("Time range", options=list(RANGE_DAYS.keys()), index=3)

    if not trend_asset:
        st.info("Enter or select a ticker.")
        return

    hist = fetch_history(trend_asset)
    if hist.empty:
        st.error(f"Could not load price history for {trend_asset}. Try again later or check the ticker.")
        return

    n = RANGE_DAYS[trend_range]
    view = hist.tail(n) if n else hist

    stats = analyze_trend(view)
    asset_name = get_stock_name(trend_asset)

    m1, m2, m3 = st.columns(3)
    with m1:
        st.markdown(
            metric_card("Latest close", f"${stats['last_val']:,.2f}",
                        f"{asset_name} · {view['date'].iloc[-1]:%Y-%m-%d}", "gold"),
            unsafe_allow_html=True,
        )
    with m2:
        st.markdown(
            metric_card("Period high", f"${stats['high_val']:,.2f}",
                        f"Reached on {stats['high_date']:%Y-%m-%d}"),
            unsafe_allow_html=True,
        )
    with m3:
        dd_color = "red" if stats["drawdown"] < 0 else "green"
        st.markdown(
            metric_card("From period high", f"{stats['drawdown']:+.2f}%",
                        f"Drawdown-check reference ({trend_range})", dd_color),
            unsafe_allow_html=True,
        )

    ext = fetch_stats(trend_asset) or {}
    tech = technical_position(hist)
    if tech:
        st.markdown("")
        sec_title("Technical Position")
        t1, t2, t3, t4 = st.columns(4)
        pct_color = "red" if tech["pctile"] >= 80 else ("green" if tech["pctile"] <= 20 else "")
        with t1:
            st.markdown(
                metric_card("Range position", f"{tech['pctile']:.0f}%",
                            f"{tech['level']} · {tech['dist_high_pct']:+.1f}% from the 52-week high", pct_color),
                unsafe_allow_html=True,
            )
        with t2:
            dev20 = tech["dev20_pct"]
            st.markdown(
                metric_card("MA20 deviation", f"{dev20:+.2f}%",
                            f"MA20 ${tech['ma20']:,.2f}",
                            "red" if dev20 < 0 else "green"),
                unsafe_allow_html=True,
            )
        with t3:
            dev60 = tech["dev60_pct"]
            st.markdown(
                metric_card("MA60 deviation", f"{dev60:+.2f}%",
                            f"MA60 ${tech['ma60']:,.2f}",
                            "red" if dev60 < 0 else "green"),
                unsafe_allow_html=True,
            )
        with t4:
            rsi = tech["rsi14"]
            site_rsi = ext.get("rsi14")
            if pd.isna(rsi):
                rsi_text, rsi_color = "--", ""
            else:
                rsi_text = f"{rsi:.1f}"
                rsi_color = "red" if rsi >= 70 else ("green" if rsi <= 30 else "")
            rsi_note = f"{rsi_label(rsi)} · local Wilder"
            if not pd.isna(rsi) and site_rsi is not None:
                try:
                    rsi_note += f" · site {float(site_rsi):.2f} (diff {rsi - float(site_rsi):+.2f})"
                except (TypeError, ValueError):
                    pass
            st.markdown(
                metric_card("RSI(14)", rsi_text, rsi_note, rsi_color),
                unsafe_allow_html=True,
            )

        t5, t6, t7, t8 = st.columns(4)
        with t5:
            if tech["no_resistance"]:
                st.markdown(metric_card("Effective resistance", "--", "No valid level within 20% above"),
                            unsafe_allow_html=True)
            else:
                st.markdown(
                    metric_card("Effective resistance", f"${tech['resistance']:,.2f}",
                                f"{tech['resistance_touches']} touches · {tech['dist_res_pct']:+.1f}% from price",
                                "gold"),
                    unsafe_allow_html=True,
                )
        with t6:
            if tech["no_support"]:
                st.markdown(metric_card("Effective support", "--", "No valid level within 20% below"),
                            unsafe_allow_html=True)
            else:
                st.markdown(
                    metric_card("Effective support", f"${tech['support']:,.2f}",
                                f"{tech['support_touches']} touches · {tech['dist_sup_pct']:+.1f}% from price",
                                "gold"),
                    unsafe_allow_html=True,
                )
        with t7:
            st.markdown(
                metric_card("Range high", f"${tech['range_high']:,.2f}",
                            f"High of the last {RANGE_WINDOW} sessions · {tech['dist_range_high_pct']:+.1f}% from price"),
                unsafe_allow_html=True,
            )
        with t8:
            st.markdown(
                metric_card("Range low", f"${tech['range_low']:,.2f}",
                            f"Low of the last {RANGE_WINDOW} sessions · {tech['dist_range_low_pct']:+.1f}% from price"),
                unsafe_allow_html=True,
            )
        st.caption(
            f"Effective levels use k=3 fractal highs and lows over the last {LEVEL_WINDOW} sessions, "
            "clustered with a 0.5×ATR14 tolerance. Touch counts are swing-point hits, and only levels within "
            "20% above or below the current price are considered. Range high/low use the last "
            f"{RANGE_WINDOW} sessions and are not the same as effective resistance/support. "
            f"The percentile ranks the close over the last {LONG_WINDOW} sessions; 0% is the range low and 100% the range high. "
            "Range position is that same percentile, using the same function and window as the Price Percentile on the Fundamentals page, "
            "so the two numbers should always match. All technical indicators are calculated locally; the daily bars are third-party (L3). "
            "Exchanges publish raw prices only, not RSI or support/resistance. "
            "These values are informational and do not affect rebalancing weights or trade simulation."
        )

    fig = build_trend_figure(view, stats)
    st.plotly_chart(
        fig, width="stretch",
        key=f"trend_chart_{st.session_state.nav_epoch}",
        config={"displayModeBar": False, "scrollZoom": False},
    )
    _src_name = {"sa": "stockanalysis (split-adjusted)", "em": "Eastmoney adjusted",
                 "tx": "Tencent adjusted"}.get(hist.attrs.get("source"), "Sina unadjusted (fallback)")
    st.caption(
        f"Close line · ★ period high · Source: {_src_name} · "
        f"Daily bars {hist['date'].iloc[0]:%Y-%m-%d} to {hist['date'].iloc[-1]:%Y-%m-%d}"
    )
