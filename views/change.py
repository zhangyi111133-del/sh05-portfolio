# -*- coding: utf-8 -*-
"""Fundamental-change page: quarterly YoY, valuation band and target-weight gap."""
import html
import time

import streamlit as st

from change_report import (FOCUS_GAP, build_rows, conclusion, focus_items,
                           sorted_rows, summary_counts)
from change_ai import build_payload as build_ai_payload
from change_ai import generate_ai
from change_data import iter_items
from advisor import DEFAULT_MODEL, is_configured, load_config
from data_feed import fetch_quotes
from views.common import PAGE_TREND, goto, profile_selector, quote_stamp
from rebalance import compute_summary
from stock_library import get_stock_name
from storage import load_profile
from ui import (metric_card, page_banner, report_box, report_lead,
                report_table, report_tag, sec_title)
from valuation import src_label

CHANGE_HEADERS = ["Holding", "Latest period", "Revenue YoY", "Net income YoY", "Gross margin",
                  "GM change", "Direction", "Target", "Actual", "Gap"]


def _pct(v, spec="{:+.1f}%"):
    """Percentage: None → '--' (missing is not zero)."""
    return "--" if v is None else spec.format(v)


def _px(v, spec="${:,.2f}"):
    return "--" if v is None else spec.format(v)


def _cls(v):
    if v is None:
        return "flat"
    return "up" if v > 0 else ("down" if v < 0 else "flat")


def _change_cells(rows: list) -> list:
    """Cells of the per-stock table (shared by the final table and the partial one)."""
    cells = []
    for r in rows:
        period = html.escape(r.get("report_label") or "—")
        src = str(r.get("src") or "")
        src_short = ("SEC 10-Q/10-K" if src.startswith("SEC")
                     else ("Eastmoney F10 (redistributed)" if src else ""))
        if "Eastmoney" in str(r.get("gm_source") or "") and src_short.startswith("SEC"):
            src_short += " (GM: Eastmoney)"
        if r.get("is_etf"):
            gm_v, gm_d = "--", "--"
        else:
            gm_v = _pct(r.get("gross_margin"), "{:.1f}%")
            gm_d = _pct(r.get("gm_delta"), "{:+.1f}pp")
        cells.append([
            f'<span class="code">{html.escape(str(r["code"]))}</span>'
            f'<div class="sub">{html.escape(str(r.get("name") or ""))}</div>',
            f'<span class="sub">{period}</span>'
            + (f'<div class="sub" style="color:#5E6C84">Source: {src_short}</div>' if src_short else ""),
            f'<span class="{_cls(r.get("rev_yoy"))}">{_pct(r.get("rev_yoy"))}</span>',
            f'<span class="{_cls(r.get("np_yoy"))}">{_pct(r.get("np_yoy"))}</span>',
            gm_v,
            f'<span class="{_cls(r.get("gm_delta"))}">{gm_d}</span>',
            report_tag(r["tag"], r["tag_cls"]),
            f'{r["target_weight"]:.0f}%',
            "--" if r.get("actual_weight") is None else f'{r["actual_weight"]:.1f}%',
            f'<span class="{_cls(r.get("gap"))}">{_pct(r.get("gap"), "{:+.1f}pp")}</span>',
        ])
    return cells


def render_change_page() -> None:
    """Render the fundamental-change page."""
    page_banner("📄 Fundamentals",
                "Quarterly YoY, valuation band and target-weight gap: fundamentals and rebalancing need in one view")

    sel_profile = profile_selector("change_profile_sel", "Portfolio to analyse",
                                   follow_active=False)
    portfolio = (st.session_state.portfolio
                 if sel_profile == st.session_state.active_profile
                 else load_profile(sel_profile))
    if not portfolio:
        st.info("This portfolio is empty. Add holdings on the 💼 Portfolio page first.")
        return

    codes = [h["code"] for h in portfolio]
    quotes = fetch_quotes(codes) if codes else {}
    missing_quotes = [h["code"] for h in portfolio if h["code"] not in quotes]
    _stamp = quote_stamp(quotes)
    if _stamp:
        st.caption(_stamp)
    total_value, _, _ = compute_summary(portfolio, quotes)
    # With a missing quote the total market value is incomplete, so "actual weight"
    # would spread the gap over the holdings that do have quotes and every gap would
    # be inflated. Show "--" instead of a wrong rebalancing hint.
    overall_ok = not missing_quotes and total_value > 0

    items, as_of_list, verifies = [], [], []
    started = time.perf_counter()
    n_total = len(portfolio)
    # Reserve the slot before fetching: each finished holding is drawn immediately,
    # with no need to wait for the whole portfolio.
    partial_slot = st.empty()
    with st.status("Loading financials (SEC first) and valuation in parallel…", expanded=False) as status:
        for done, (item, meta) in enumerate(
                iter_items(portfolio, quotes, total_value, overall_ok), 1):
            # English mirror: the Tencent quote feed returns Chinese short names, so the
            # library's English description is used for display (logic is unchanged).
            item["name"] = get_stock_name(item.get("code") or "") or item.get("name") or ""
            items.append(item)
            if meta.get("verify"):
                verifies.append(meta["verify"])
            if meta.get("as_of"):
                as_of_list.append(meta["as_of"])
            done_codes = ", ".join(i["code"] for i in items if not i.get("is_etf"))
            status.update(label=f"Completed {done}/{n_total}: {done_codes}")
            if done < n_total:
                partial = sorted_rows(build_rows(items))
                partial_slot.markdown(
                    f"<div class='sub'>Loading {done}/{n_total}: available rows are shown first, "
                    "the remaining holdings are fetched in parallel…</div>"
                    + report_table(CHANGE_HEADERS, _change_cells(partial),
                                   num_cols=[2, 3, 4, 5, 7, 8, 9]),
                    unsafe_allow_html=True)
        elapsed = time.perf_counter() - started
        status.update(label=f"Data ready ({elapsed:.1f} s · {n_total} holdings fetched in parallel)",
                      state="complete", expanded=False)
    partial_slot.empty()

    rows = sorted_rows(build_rows(items))
    counts = summary_counts(rows)

    as_of = max(as_of_list) if as_of_list else "—"
    rule_conclusion = conclusion(rows)
    focuses = focus_items(rows)

    ai_cfg = load_config()
    ai_model = ai_cfg.get("model") or DEFAULT_MODEL
    ai_payload, ai_fp = build_ai_payload(
        sel_profile, rows, focuses, total_value, as_of, rule_conclusion, ai_model,
        overall_ok=overall_ok, missing_quotes=missing_quotes)
    ai_state_key = f"change_ai_state_{sel_profile}"
    ai_state = st.session_state.get(ai_state_key)
    if ai_state and ai_state.get("fingerprint") != ai_fp:
        st.session_state.pop(ai_state_key, None)
        ai_state = None

    def _run_ai(cache_bust: str = "") -> None:
        """The only blocking AI action; the rule-based view is already rendered."""
        with st.spinner("AI is interpreting the data (usually 3–5 s, cached by data)…"):
            res = generate_ai(ai_payload, ai_fp, cache_bust)
        if res.get("ok"):
            st.session_state[ai_state_key] = {
                "fingerprint": ai_fp,
                "result": res,
                "model": res.get("model") or ai_model,
                "elapsed": res.get("elapsed"),
                "at": res.get("at"),
            }
            st.rerun()
        st.warning(res.get("error") or "AI interpretation failed; the rule-based content is kept")

    value_text = f"${total_value:,.2f}"
    if missing_quotes:
        value_text = ("unavailable" if total_value <= 0
                      else f"${total_value:,.2f} (excludes {len(missing_quotes)} holdings without quotes)")
    st.caption(f"Viewing **{sel_profile}** · {len(portfolio)} holdings · "
               f"market value {value_text} · currency USD · data as of {as_of} · "
               f"this page loaded in {elapsed:.1f} s (financials 12 h / valuation 15 min / daily bars 12 h cache)")
    if missing_quotes:
        st.warning("No quote for: " + ", ".join(missing_quotes)
                   + ". Actual weights and gaps are not calculated (shown as --) so the gap is not spread over other holdings.")

    # ---------- KPI ----------
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.markdown(metric_card("Quarterly revenue growth",
                                f"{counts['n_up_rev']} / {counts['n_stock']}",
                                "Stocks with the latest filed quarter", "green"), unsafe_allow_html=True)
    with k2:
        st.markdown(metric_card("Quarterly net income decline",
                                f"{counts['n_down_np']}",
                                "Any negative growth counts; the watch rule is ≤ -20%", "red"), unsafe_allow_html=True)
    with k3:
        st.markdown(metric_card("Price below the 25th percentile",
                                f"{counts['n_cheap']}",
                                "Price percentile approximation, not a PE percentile"), unsafe_allow_html=True)
    with k4:
        gaps = [r for r in rows if r.get("gap") is not None and abs(r["gap"]) >= FOCUS_GAP]
        st.markdown(metric_card("Weight gap ≥ 5 pp",
                                f"{len(gaps)}",
                                "Target vs actual; only the two largest gaps are listed below", "gold"),
                    unsafe_allow_html=True)

    # ---------- Conclusion ----------
    st.markdown("---")
    sec_title("One-line Conclusion")
    st.markdown(report_lead(html.escape(rule_conclusion)), unsafe_allow_html=True)

    if ai_state and ai_state.get("result", {}).get("ok"):
        res = ai_state["result"]
        st.markdown(report_tag("AI interpretation", "t-mid"), unsafe_allow_html=True)
        st.markdown(report_lead(html.escape(res["conclusion"])), unsafe_allow_html=True)
        st.caption(f"AI interpretation · {ai_state.get('model') or ai_model} · "
                   f"generated {ai_state.get('at') or '—'} · "
                   f"{ai_state.get('elapsed') or '—'} s · "
                   "rewrites only the facts produced by the rules; adds no tickers or numbers")
        c1, c2, _ = st.columns([1.2, 1.2, 3])
        with c1:
            if st.button("Regenerate", key=f"ai_regen_{sel_profile}"):
                _run_ai(str(time.time()))
        with c2:
            if st.button("Hide AI interpretation", key=f"ai_hide_{sel_profile}"):
                st.session_state.pop(ai_state_key, None)
                st.rerun()
    elif is_configured(ai_cfg):
        if st.button("✨ Rewrite this conclusion and watch list with AI (usually 3–5 s, cached by data)",
                     key=f"ai_run_{sel_profile}"):
            _run_ai()
        st.caption("The rule-based view appears first; AI does not delay first load and is called only on click.")
    else:
        st.caption("AI interpretation is off: ARK_API_KEY is not configured. The rule-based view is unaffected.")

    # ---------- Per-stock change ----------
    sec_title("Per-stock Fundamental Change (Quarterly)")
    st.markdown(report_table(CHANGE_HEADERS, _change_cells(rows),
                             num_cols=[2, 3, 4, 5, 7, 8, 9]), unsafe_allow_html=True)

    # Runtime sources: beyond the designed priority (sidebar table), what was actually used now.
    def _mix(counter: dict) -> str:
        if not counter:
            return "—"
        return ", ".join(f"{k} {v}" for k, v in
                         sorted(counter.items(), key=lambda kv: -kv[1]))

    fin_mix, val_mix, kl_mix, kl_times = {}, {}, {}, []
    for r in rows:
        if r.get("is_etf"):
            continue
        src_all = str(r.get("src") or "")
        fin_key = "SEC" if src_all.startswith("SEC") else ("Eastmoney F10" if src_all else "missing")
        fin_mix[fin_key] = fin_mix.get(fin_key, 0) + 1
        val_key = {"stats": "stockanalysis", "quote": "Tencent quotes",
                   "calc": "computed locally"}.get(str(r.get("pe_src") or ""), "missing")
        val_mix[val_key] = val_mix.get(val_key, 0) + 1
        kl_key = {"sa": "stockanalysis", "em": "Eastmoney", "tx": "Tencent",
                  "sina": "Sina"}.get(str(r.get("kline_src") or ""), "missing")
        kl_mix[kl_key] = kl_mix.get(kl_key, 0) + 1
        if r.get("kline_at"):
            kl_times.append(str(r["kline_at"]))
    prov = (f"Runtime sources · financials {_mix(fin_mix)}; valuation {_mix(val_mix)}; "
            f"daily bars {_mix(kl_mix)}")
    if kl_times:
        prov += f" (daily bars last cached {max(kl_times)})"
    prov += ". Per-request result and latency are in the sidebar 🔍 Fetch Log (This Session)."
    st.caption(prov)

    data_gaps = [r["code"] for r in rows
                 if not r.get("is_etf") and r.get("rev_yoy") is None
                 and r.get("np_yoy") is None]
    if data_gaps:
        st.caption("Financial data unavailable (shown as --, not counted as 0): " + ", ".join(data_gaps))
    st.caption("Direction thresholds are fixed: revenue ≥20% and net income ≥50% is “Strong improvement”; ≥10%/≥20% is “Strong”; "
               "both positive is “Improving”; positive revenue with a small negative net income is “Steady improvement” / “Margin pressure”; "
               "both negative is “Weakening”. A net-income YoY ≤ -80% with growing revenue is marked “One-off shock” and needs a manual check for exceptional items. "
               "Gross margin uses SEC GrossProfit first; when a company does not report that line (e.g. LLY, AMZN), "
               "the same quarter's Eastmoney margin is used and labelled in the row source.")
    if verifies:
        st.caption("Official cross-check (same quarter: SEC filing vs third-party redistribution): "
                   + "; ".join(verifies[:3])
                   + ". A difference ≤ 0.5% is treated as the same basis; larger differences need a filing-basis check.")

    # ---------- Valuation ----------
    st.markdown("---")
    sec_title("Price Percentile and Valuation")
    val_cells = []
    n_etf = 0
    for r in rows:
        if r.get("is_etf"):
            n_etf += 1
            continue
        val_cells.append([
            f'<span class="code">{html.escape(str(r["code"]))}</span>'
            f'<div class="sub">{html.escape(str(r.get("name") or ""))}</div>',
            _px(r.get("pe"), "{:.2f}") + (
                f'<div class="sub" style="color:#5E6C84">Source: {src_label(r.get("pe_src"))}</div>'
                if r.get("pe_src") else ""),
            _px(r.get("pb"), "{:.2f}") + (
                f'<div class="sub" style="color:#5E6C84">Source: {src_label(r.get("pb_src"))}</div>'
                if r.get("pb_src") and r.get("pb_src") != r.get("pe_src") else ""),
            "--" if r.get("pctile") is None else f"{r['pctile']:.1f}%",
            report_tag(r["val_tag"], r["val_tag_cls"]),
            _pct(r.get("dist_high_pct"), "{:+.1f}%"),
        ])
    st.markdown(report_table(
        ["Holding", "PE (TTM)", "PB", "Price percentile (not PE)", "Price state", "From 52-week high"],
        val_cells, num_cols=[1, 2, 3, 5]), unsafe_allow_html=True)
    note = "The percentile is the current price's position in the last 250 closing prices. A true historical PE percentile needs a daily EPS series, "
    note += "which free sources do not provide. With roughly stable EPS, price and PE/PB percentiles move together, so this table uses the price percentile as an approximation. "
    note += "When EPS changes sharply (e.g. NVDA's doubled net income), the approximation distorts; use the PE/PB columns for the valuation call."
    if n_etf:
        note += f" {n_etf} ETF / index funds in the portfolio do not have PE/PB and are excluded from this table."
    st.caption(note)
    calc_rows = [r for r in rows if r.get("pe_src") == "calc"]
    quote_rows = [r for r in rows
                  if "quote" in (r.get("pe_src"), r.get("pb_src")) and not r.get("is_etf")]
    if quote_rows:
        # PE/PB filled from the quote feed when the statistics page is unavailable:
        # still TTM, but the field comes from the quote vendor and may differ from
        # S&P Global at the decimal level. Say so instead of hiding the substitution.
        st.caption("PE/PB for these tickers fell back to the quote feed (the statistics page returned nothing this run "
                   "and no usable local snapshot existed): "
                   + ", ".join(str(r["code"]) for r in quote_rows)
                   + ". The basis is still TTM, but the vendor may differ from S&P Global at the decimal level.")
    if calc_rows:
        st.caption("Rows marked Source: Calculated had no PE on the statistics page or in the quote, "
                   "so it is computed here as market cap / TTM net profit ("
                   + ", ".join(str(r["code"]) for r in calc_rows)
                   + "); loss-makers or missing market cap are left as -- rather than forced.")
    miss_rows = [r for r in rows
                 if not r.get("is_etf") and r.get("pe") is None and r.get("pb") is None]
    if miss_rows:
        st.caption("PE / PB unavailable on all three paths (statistics page, quote, local calculation): "
                   + ", ".join(str(r["code"]) for r in miss_rows) + ".")
    stale_rows = [r for r in rows if r.get("stats_stale")]
    if stale_rows:
        stale_on = ", ".join(sorted({str(r.get("stats_at") or "—") for r in stale_rows}))
        st.caption(f"Valuation below is a local snapshot (as of {stale_on}): the statistics page "
                   "could not be reached this time, so the last good fetch is shown. PE/PB are still "
                   "usable, but check the date.")
    if st.button("📍 Open Price Trend for technical position (first holding by default)",
                 key="btn_change_to_trend"):
        goto(PAGE_TREND)

    # ---------- Watch items ----------
    st.markdown("---")
    sec_title("Key Watch Items")
    ai_comments = {}
    ai_missing = []
    ai_active = bool(ai_state and ai_state.get("result", {}).get("ok"))
    if ai_active:
        ai_comments = ai_state["result"].get("comments") or {}
        ai_missing = ai_state["result"].get("missing") or []
    if focuses:
        boxes = []
        for f in focuses:
            sid = f.get("signal_id") or ""
            body = f["body"]
            tag = ""
            if ai_comments:
                if ai_comments.get(sid):
                    body = ai_comments[sid]
                    tag = report_tag("AI interpretation", "t-mid") + " "
                else:
                    ai_missing.append(sid)
            boxes.append(report_box(f["level"], html.escape(f["title"]),
                                    tag + html.escape(body)))
        st.markdown("".join(boxes), unsafe_allow_html=True)
        if ai_comments:
            st.caption(f"AI rewrote {len(ai_comments)} explanations; titles, levels and order still come from the rules, "
                       "and no watch item was added or removed.")
            if ai_missing:
                st.caption("AI explanation missing for these items; the rule text is shown instead: "
                           + ", ".join(sorted(set(ai_missing))))
            with st.expander("Show the rule text (to check that AI did not change facts)"):
                for f in focuses:
                    st.markdown(f"**{f['title']}**: {f['body']}")
        elif ai_active:
            st.caption("This run produced only the conclusion; all watch-item explanations fell back to the rule text.")
        else:
            st.caption("These items are triggered by fixed rules and sorted by severity; no AI model is called, so refresh gives the same result. "
                       "Weight gaps use the two largest deviations only: Wind Alice's holdings have no target weights, while this system puts "
                       "the fundamental view and the target weight on the same screen.")
    else:
        st.info("No watch rule fired this period (no sharp decline, no low-price/high-growth combination, and all weight gaps below 5 pp).")
        if ai_active:
            st.caption("There is no watch item to rewrite; the AI conclusion above still uses rule facts only.")
        else:
            st.caption("These items are triggered by fixed rules and sorted by severity; no AI model is called, so refresh gives the same result.")

    # ---------- Method notes ----------
    with st.expander("Method and notes"):
        st.markdown(
            "- **Reporting period**: the latest filed quarter for US stocks; A-share cumulative data would need converting to a single quarter first.\n"
            "- **Quarterly vs TTM**: all YoY here compares the latest quarter with the same quarter last year, not TTM; TTM metrics remain on the Holdings Snapshot page.\n"
            "- **Valuation**: PE is TTM from the stockanalysis statistics page (S&P Global data); the percentile is a price-percentile approximation, not a true historical PE series percentile.\n"
            "- **ETFs**: passive index products have no company financials; PE/PB and consensus do not apply and are marked as such.\n"
            "- **Consensus**: the fourth section of the supervisor's template comes from Wind plus sell-side research. This project has no such source and does not show it, so third-party rumours are not presented as consensus.\n"
            "- **Source priority**: official SEC EDGAR 10-Q/10-K XBRL facts first; when SEC has not filed the latest period, Eastmoney US F10 (third-party redistribution) fills in, with the overlapping-quarter difference shown below the table. In NVDA / MSFT / LLY / AMZN overlap tests the revenue difference was 0.00%.\n"
            "- **Valuation and quotes**: PE/PB from stockanalysis (S&P Global), quotes from the Tencent endpoint; both are third-party (L3), as noted on the page.\n"
            "- **Broker layer**: IBKR and other broker data are not connected (they need TWS / IB Gateway running plus market-data subscriptions); the field registry keeps the extension point but it is unused."
        )