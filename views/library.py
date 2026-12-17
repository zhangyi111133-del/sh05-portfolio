# -*- coding: utf-8 -*-
"""Ticker Library: search the built-in universe and add a ticker to the portfolio."""
import pandas as pd
import streamlit as st

from views.common import PAGE_MANAGE, goto
from stock_library import search_stocks
from ui import page_banner, sec_title


def render_library_page() -> None:
    """Render the curated US stock and ETF library."""
    page_banner("🔎 Ticker Library",
                "Curated US stock and ETF universe supported by the quote feed. Browse, search and add in one click.")
    f1, f2 = st.columns([3, 1])
    with f1:
        kw = st.text_input("Search ticker / name / sector",
                           placeholder="e.g. AAPL / Apple / Technology / VOO", key="lib_search")
    with f2:
        type_filter = st.radio("Type", ["All", "Stock", "ETF"], horizontal=True, key="lib_type")

    items = search_stocks(kw, type_filter)
    hint = " (add a keyword to narrow the list)" if len(items) > 12 else ""
    st.caption(f"{len(items)} tickers{hint} · 9 sector groups; any valid US ticker can also be entered manually on the Portfolio page")

    if not items:
        st.info("No matching ticker. Try another keyword.")
        return

    # Read-only code table.
    df = pd.DataFrame(items)
    df.columns = ["Ticker", "Name", "Type", "Sector"]
    st.dataframe(df, width="stretch", hide_index=True, height=320)

    # Add to the current portfolio.
    st.markdown("---")
    sec_title("Add to current portfolio")
    options = [f"{s['code']} · {s['name']}" for s in items]
    # Reset the picker when the search result changes.
    if "lib_pick" in st.session_state and st.session_state["lib_pick"] not in options:
        del st.session_state["lib_pick"]
    sel_col, btn_col = st.columns([3, 1])
    with sel_col:
        sel_code = st.selectbox("Select ticker", options=options, key="lib_pick")
    with btn_col:
        add_lib_btn = st.button("➕ Add to portfolio", key="btn_lib_add")

    if add_lib_btn:
        code = sel_code.split(" · ")[0]
        st.session_state.pending_ticker = code
        st.toast(f"{code} selected. Continue on the Portfolio page to set quantity and target weight.")
        goto(PAGE_MANAGE)
