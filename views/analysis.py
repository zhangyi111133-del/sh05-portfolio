# -*- coding: utf-8 -*-
"""Analysis page: rebalancing gaps, drawdown checks, actions and rule backtest."""
import hashlib
import time

import pandas as pd
import streamlit as st

from data_feed import fetch_histories, fetch_quotes
from views.common import profile_selector, quote_stamp
import portfolio_ops as pops
from portfolio_ops import apply_rules_edit, rules_edit_rows
from rebalance import (DEFAULT_DROP_THRESHOLD, DEFAULT_UNDERWEIGHT_GAP,
                       backtest_rules, build_holding_rows,
                       build_rebalance_report, compute_summary, get_rules)
from stock_library import get_stock_name
from storage import append_advice_record, load_profile, save_profile
from technical import technical_position
from ui import (build_backtest_figure, metric_card, page_banner, sec_title,
                style_holdings_df)


def render_analysis_page() -> None:
    """Render gap, drawdown and action analysis for a saved portfolio."""
    page_banner("📊 Analysis",
                "Rebalancing-gap checks, drawdown detection and rule-based actions for a saved portfolio (advice only, no trading)")

    sel_profile = profile_selector("analysis_profile_sel", "Portfolio to analyse",
                                   follow_active=False)

    an_portfolio = (st.session_state.portfolio
                    if sel_profile == st.session_state.active_profile
                    else load_profile(sel_profile))
    if not an_portfolio:
        st.info("This portfolio is empty. Add holdings on the 💼 Portfolio page first.")
        return

    an_codes = [h["code"] for h in an_portfolio]
    an_quotes = fetch_quotes(an_codes) if an_codes else {}
    an_total, an_target, an_n = compute_summary(an_portfolio, an_quotes)
    _stamp = quote_stamp(an_quotes)
    if _stamp:
        st.caption(_stamp)
    missing = [h["code"] for h in an_portfolio if h["code"] not in an_quotes]
    if missing:
        st.warning(f"{len(missing)} holdings have no latest quote ({', '.join(missing)}). "
                   "Market value, actual weights, gaps and rebalancing amounts only cover priced holdings, so conclusions may be biased.")

    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown(metric_card("Market value", f"${an_total:,.2f}",
                                f"Portfolio {sel_profile} at the latest quote"),
                    unsafe_allow_html=True)
    with c2:
        st.markdown(metric_card("Target total", f"{an_target:.1f}%", "Sum of target weights", "gold"),
                    unsafe_allow_html=True)
    with c3:
        st.markdown(metric_card("Holdings", str(an_n), "Assets in this portfolio"),
                    unsafe_allow_html=True)

    an_hist_map = fetch_histories(an_codes) if an_codes else {}

    an_df = build_holding_rows(an_portfolio, an_quotes, an_total)

    # Technical position: price percentile over the past 250 closes. Informational only.
    tech_cells, tech_ok = [], 0
    for code in an_df["Ticker"].tolist():
        t = technical_position(an_hist_map.get(code))
        if t is None:
            tech_cells.append("--")
            continue
        tech_ok += 1
        tag = t["level"] if t["level"] in ("High", "Low") else ""
        tech_cells.append(f"{t['pctile']:.0f}% {tag}".strip())
    an_df.insert(an_df.columns.get_loc("Currency"), "Technical Position", tech_cells)

    st.dataframe(style_holdings_df(an_df), width="stretch", hide_index=True,
                 key=f"analysis_holdings_{st.session_state.nav_epoch}")
    st.caption(
        f"Technical position = price percentile over the past 250 closes ({tech_ok}/{len(an_df)} computable). "
        "≥80% is red (near one-year high), ≤20% green (near one-year low), -- means insufficient daily bars. "
        "This column is informational and does not affect gap or drawdown rules."
    )

    # ==================== Per-stock rule parameters ====================
    st.markdown("---")
    sec_title("⚙️ Rule Parameters")
    st.caption("Each stock has its own drawdown trigger and underweight-gap threshold. New holdings default to: "
               f"drawdown {DEFAULT_DROP_THRESHOLD}%, gap {DEFAULT_UNDERWEIGHT_GAP}%.")

    with st.expander("Adjust per-stock parameters", expanded=False):
        st.caption("Edit both thresholds directly in the table, then click 💾 Save parameters once. "
                   "The previous version had four inputs per stock and saved on every keystroke.")
        rule_src = pd.DataFrame([
            {"Ticker": h["code"],
             "Name": get_stock_name(h["code"]),
             "Drop Threshold %": int(get_rules(h)[0]),
             "Gap Threshold %": int(get_rules(h)[1])}
            for h in an_portfolio
        ])
        with st.form(f"rule_form_{sel_profile}_{st.session_state.nav_epoch}",
                     clear_on_submit=False, border=False):
            rule_out = st.data_editor(
                rule_src,
                width="stretch",
                hide_index=True,
                num_rows="fixed",
                disabled=["Ticker", "Name"],
                key=f"rule_editor_{sel_profile}_{st.session_state.nav_epoch}",
                column_config={
                    "Drop Threshold %": st.column_config.NumberColumn(
                        "Drop Threshold %", min_value=1, max_value=50, step=1,
                        help="Trigger a drawdown alert beyond this percentage; risk tiers derive from T / 2×T"),
                    "Gap Threshold %": st.column_config.NumberColumn(
                        "Gap Threshold %", min_value=1, max_value=20, step=1,
                        help="Actual weight below target by more than this gap is treated as underweight"),
                },
            )
            submitted_rules = st.form_submit_button("💾 Save parameters")
        if submitted_rules:
            new_list, errors, changed_n = pops.apply_rules_edit(
                an_portfolio, pops.rules_edit_rows(rule_out)
            )
            if errors:
                st.error("Parameters are outside the allowed range; nothing was saved: " + "; ".join(errors))
            else:
                save_profile(sel_profile, new_list)
                if sel_profile == st.session_state.active_profile:
                    st.session_state.portfolio = new_list
                st.toast(f"✅ Parameters saved ({changed_n} stocks changed)")
                st.rerun()

    st.markdown("---")

    # ==================== Rebalancing check ====================
    sec_title("🔍 Rebalancing Check")
    st.caption(
        "Rules: underweight/overweight and drawdown triggers are set per stock (see Rule Parameters above). "
        "Drawdown window: last 3 months (66 trading days); add condition = underweight and drawdown triggered. "
        "Risk-tier boundaries follow each stock's own drawdown threshold (open Risk Tiers below)."
    )
    report = build_rebalance_report(an_portfolio, an_quotes, an_hist_map)
    rule_df = pd.DataFrame(report["rows"])
    st.dataframe(rule_df, width="stretch", hide_index=True,
                 key=f"analysis_rules_{st.session_state.nav_epoch}")

    with st.popover("📌 Risk Tiers"):
        st.markdown("**Boundaries use the stock's drawdown threshold T from Rule Parameters (default 10%)**")
        st.markdown(
            "• **① Normal** — drawdown ≤ T (default ≤10%): inside the stock's own tolerance, no action\n"
            "• **② Medium** — T < drawdown ≤ 2×T (default 10%-20%): beyond the threshold, drawdown alert\n"
            "• **③ High** — drawdown > 2×T (default >20%): deep drawdown, review and consider the add rule\n"
            "• Example: with T = 8%, the tiers become ①≤8% / ②8%-16% / ③>16%."
        )

    # ==================== Action suggestions ====================
    st.markdown("---")
    sec_title("📋 Action Suggestions")
    st.caption("Suggested amount = target value − current value (positive = buy, negative = sell); "
               "reference shares are rounded down at the latest price (whole shares, minimum 1, -- below one share). "
               "The system only advises and never executes a trade.")
    s = report["summary"]
    a1, a2, a3 = st.columns(3)
    with a1:
        st.markdown(metric_card("Suggested buy total", f"${s['Total Buy (USD)']:,.0f}",
                                "Reference amount to fill underweight holdings", "green"), unsafe_allow_html=True)
    with a2:
        st.markdown(metric_card("Suggested sell total", f"${s['Total Sell (USD)']:,.0f}",
                                "Reference amount to reduce overweight holdings", "red"), unsafe_allow_html=True)
    with a3:
        st.markdown(metric_card("Holdings to watch", str(s["Watch Count"]),
                                "Underweight or drawdown triggered", "gold"), unsafe_allow_html=True)
    adv_df = pd.DataFrame(report["advices"])
    st.dataframe(adv_df, width="stretch", hide_index=True,
                 key=f"analysis_advice_{st.session_state.nav_epoch}")

    # ==================== Persistent advice history ====================
    rules_digest = "|".join(f"{h['code']}:{get_rules(h)[0]}:{get_rules(h)[1]}" for h in sorted(an_portfolio, key=lambda x: x["code"]))
    fp_src = "|".join([
        sel_profile,
        rules_digest,
        str(sorted((h["code"], h["quantity"], h["target_weight"]) for h in an_portfolio)),
        str(sorted((a["Ticker"], a["Action"], a["Suggested Amount (USD)"], str(a["Reference Shares"]))
                   for a in report["advices"])),
        f"{an_total:.2f}",
    ])
    fingerprint = hashlib.md5(fp_src.encode("utf-8")).hexdigest()
    per_stock_rules = {h["code"]: {"drop_threshold": get_rules(h)[0], "underweight_gap": get_rules(h)[1]} for h in an_portfolio}
    append_advice_record(sel_profile, {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "thresholds": {"mode": "per_stock", "per_stock": per_stock_rules},
        "total_value": round(an_total, 2),
        "summary": report["summary"],
        "advices": report["advices"],
        "fingerprint": fingerprint,
    })

    st.markdown("---")
    with st.expander("🧪 Rule Backtest", expanded=False):
        st.caption("Historical advice records now live in 💼 Portfolio → 🕘 Activity Timeline. This panel only runs the rule backtest.")
        bt_range = st.selectbox("Backtest window", ["3 months", "6 months", "1 year"], index=1, key="bt_range")
        lookback_days = {"3 months": 66, "6 months": 130, "1 year": 250}[bt_range]
        names_map = {h["code"]: get_stock_name(h["code"]) for h in an_portfolio}
        bt = backtest_rules(an_portfolio, an_hist_map,
                            lookback=lookback_days, names=names_map)
        if bt.get("error"):
            st.warning(bt["error"])
        else:
            st.caption(
                f"Backtest {bt['start']} to {bt['end']} · {bt['days']} trading days · "
                "holding quantities and target weights held constant; the same rules are replayed daily on closing prices"
            )
            b1, b2, b3, b4 = st.columns(4)
            with b1:
                st.markdown(metric_card("Trigger days", str(bt["trigger_days"]),
                                        f"Days with a watched holding / {bt['days']} days", "gold"),
                            unsafe_allow_html=True)
            with b2:
                st.markdown(metric_card("Buy-signal days", str(bt["add_days"]),
                                        "Days meeting the add condition", "green"),
                            unsafe_allow_html=True)
            with b3:
                st.markdown(metric_card("Sell-signal days", str(bt["reduce_days"]),
                                        "Days with an overweight holding", "red"),
                            unsafe_allow_html=True)
            with b4:
                st.markdown(metric_card("Avg watched", f"{bt['avg_watch']:.2f}",
                                        "Average watched holdings per day"),
                            unsafe_allow_html=True)
            fig = build_backtest_figure(bt["daily"])
            st.plotly_chart(fig, width="stretch",
                            key=f"bt_chart_{st.session_state.nav_epoch}",
                            config={"displayModeBar": False, "scrollZoom": False})
            st.caption("Gold line = watched holdings (underweight / overweight / drawdown triggered); "
                       "green bars = buy signals; red bars = sell signals")
            st.dataframe(bt["per_stock"], width="stretch", hide_index=True,
                         key=f"bt_stock_{st.session_state.nav_epoch}")
