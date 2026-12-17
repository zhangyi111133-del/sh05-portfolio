# -*- coding: utf-8 -*-
"""💼 股票管理：组合管理 + 四个 Tab（持仓 / 交易 / 导入导出 / 操作时间线）。"""
import html
import re
import time
from datetime import date

import pandas as pd
import streamlit as st

import csv_import as cim
import dividends as dv
import portfolio_ops as pops
import split_watch as swatch
from data_feed import close_on, fetch_quotes, fetch_stats
from display_text import localize_text
from opening_cost import et_today
from views.common import (autosave_portfolio, auto_sync_dividends, demo_button,
                          ensure_cost_after_import, fmt_money as _fmt_money,
                          is_empty_portfolio, note_refresh, profile_selector,
                          switch_profile)
from rebalance import build_holding_rows
from stock_library import get_stock_name
from storage import (DEFAULT_NAME, MAX_PROFILE_VERSIONS, clear_advice_history,
                     clear_trades, create_baseline_version, delete_profile,
                     first_version_date, list_profiles, list_versions, load_profile,
                     load_trades, load_version, restore_version, save_profile,
                     save_trades, version_diff)
from timeline import build_timeline
from transactions import (KIND_LABEL, KIND_OPENING, SIDE_BUY, SIDE_LABEL, SIDE_SELL,
                          apply_split, apply_trades, detect_splits, income_totals,
                          next_id, next_income_id, normalize_income, normalize_trade,
                          position_asof, position_rows, reconcile_with_trades,
                          sync_holdings, totals as pnl_totals, validate_income,
                          validate_split, validate_trade)
from ui import metric_card, page_banner, sec_title, style_holdings_df


def _render_auto_dividend(profile: str, data: dict, codes: list,
                          trades: list, incomes: list) -> None:
    """Auto-book dividends: on by default, paid payouts land in the ledger by themselves.

    Only rows that are paid, held before the ex-date, not yet booked and valid get
    written; unpaid ones stay "pending payment". Turning the switch off falls back to
    the old check -> preview -> confirm flow for line-by-line review.
    """
    st.markdown("**Automatic dividend booking**")
    st.caption("Every time the app opens it reads the payout history and books dividends that "
               "are already paid, held before the ex-date and not yet recorded; unpaid ones are "
               "marked pending payment and stay out of the dividend total. Shares are replayed at "
               "the close before each ex-date and tax is estimated at the rate below — adjust the "
               "record afterwards against your broker statement if needed.")
    settings = dv.sync_settings(data)
    res = st.session_state.get("_dv_auto_result") or {}
    if res.get("status") == "booked":
        st.caption(f"Booked {res.get('count', 0)} dividend(s) this session, "
                   f"gross ${res.get('gross', 0):,.2f}.")
    elif res.get("status") == "none":
        st.caption("No paid dividends were waiting to be booked this session.")
    elif res.get("status") == "error":
        st.caption("⚠️ The last automatic sync failed; use the button below to retry.")
    if not codes:
        st.info("The portfolio has no holdings, so there is nothing to sync.")
        return

    # Auto-booking can only replay a trade log: a code that was imported straight into
    # holdings has no ex-date share count, so its dividends would be skipped silently.
    # Say so instead of quietly dropping them.
    traded_codes = {str(t.get("code") or "").upper() for t in trades if t.get("code")}
    no_trade = sorted({str(h.get("code") or "").upper()
                       for h in (st.session_state.get("portfolio") or [])
                       if str(h.get("code") or "").upper() not in traded_codes})
    if no_trade:
        st.caption(f"⚠️ {', '.join(no_trade)} has no trade record, so its share count on the "
                   "ex-date cannot be derived and those dividends are not booked automatically "
                   "(add a buy below, or generate the opening cost first).")

    c1, c2 = st.columns([1, 1])
    with c1:
        enabled = st.toggle("Auto-book paid dividends", value=settings["enabled"],
                            key="dv_auto_on",
                            help="When off, payouts are only listed for manual confirmation; "
                                 "records already written are unaffected")
    with c2:
        rate = st.number_input("Estimated withholding rate (%)", min_value=0.0, max_value=40.0,
                               value=round(settings["tax_rate"] * 100, 2), step=0.5,
                               key="dv_tax_rate",
                               help="10% is the common treaty rate; brokers may withhold 30% "
                                    "without a W-8BEN on file")
    if enabled != settings["enabled"]:
        dv.set_sync_settings(data, enabled=enabled, tax_rate=rate / 100.0)
        save_trades(profile, data)
        if enabled:
            auto_sync_dividends(profile, force=True)
        st.rerun()

    btn_col, tip_col = st.columns([1, 2])
    if btn_col.button("🔁 Check for new dividends", key="btn_fetch_auto_div"):
        dv.set_sync_settings(data, tax_rate=rate / 100.0)
        save_trades(profile, data)
        if enabled:
            auto_sync_dividends(profile, force=True)
            st.rerun()
        histories, notes = dv.fetch_histories(codes)
        st.session_state["dv_candidates"] = dv.compute_candidates(
            trades, incomes, codes, histories, tax_rate=rate / 100.0)
        st.session_state["dv_cand_notes"] = notes
    tip_col.caption("Covers roughly the last 20 payouts (~5 years), cached for 7 days; older "
                    "dividends need a manual entry.")

    for note in st.session_state.get("dv_cand_notes") or []:
        st.caption(f"⚠️ {note} could not be read; retry later or enter it by hand")
    cands = st.session_state.get("dv_candidates") or []
    if not cands:
        up = res.get("upcoming") or []
        if up:
            desc = ", ".join(f"{u['code']} {u['pay_date']} ~${u['net']:,.2f}"
                             for u in up[:3])
            st.caption(f"{len(up)} payout(s) pending payment: {desc}. They will be booked "
                       "automatically once paid and the app is opened again.")
        return

    table = pd.DataFrame([{
        "Ticker": c["code"],
        "Ex-date": c["ex_date"],
        "Pay date": c["pay_date"],
        "Per share": c["per_share"],
        "Shares pre-ex": c["shares"],
        "Gross": c["gross"],
        "Est. tax": c["tax"],
        "Net": c["net"],
        "Status": {"booked": "booked", "upcoming": "pending payment"}.get(
            c.get("status", ""), "ready"),
    } for c in cands])
    st.dataframe(
        table, width="stretch", hide_index=True, key="dv_candidate_table",
        column_config={
            "Ticker": st.column_config.TextColumn("Ticker", width="small", pinned=True),
            "Per share": st.column_config.NumberColumn("Per share", format="$%.4f"),
            "Shares pre-ex": st.column_config.NumberColumn("Shares pre-ex", format="localized"),
            "Gross": st.column_config.NumberColumn("Gross", format="$%,.2f"),
            "Est. tax": st.column_config.NumberColumn("Est. tax", format="$%,.2f"),
            "Net": st.column_config.NumberColumn("Net", format="$%,.2f"),
        },
    )
    pending = [c for c in cands if c.get("status") == "pending"]
    upcoming = [c for c in cands if c.get("status") == "upcoming"]
    gross_sum = sum(c["gross"] for c in pending)
    st.caption(f"{len(cands)} payouts: {len(cands) - len(pending) - len(upcoming)} already booked, "
               f"{len(upcoming)} pending payment, {len(pending)} ready (gross ${gross_sum:,.2f}).")
    if upcoming and not pending:
        st.caption("Ex-dividend has passed but the cash has not arrived; those rows get booked "
                   "automatically on or after the pay date, and the dividend total only counts "
                   "what has been paid.")
    if pending and st.button(f"✅ Book {len(pending)} unbooked dividends",
                             key="btn_book_auto_div", type="primary"):
        recs = []
        for cand in pending:
            rec = dv.to_income(cand, next_income_id(list(data.get("income") or []) + recs))
            if validate_income(rec, trades):
                continue
            recs.append(rec)
        if recs:
            data.setdefault("income", []).extend(recs)
            save_trades(profile, data)
            fetch_quotes.clear()
        st.session_state["dv_candidates"] = []
        st.session_state["dv_cand_notes"] = []
        st.toast(f"Booked {len(recs)} dividends; they now count towards dividends and total return")
        st.rerun()

def _mark_trade_price_edited() -> None:
    """用户自己改过成交价后，不再让行情刷新覆盖它。"""
    st.session_state["_tr_price_dirty"] = True


def render_csv_import() -> None:
    """📥 批量导入持仓：下载模板 → 上传 CSV/Excel → 逐行校验预览 → 覆盖/追加 → 落盘。

    解析与校验逻辑在 csv_import.py（纯函数、可单测）；本函数只负责界面编排。
    """
    with st.expander("📥 Import holdings (CSV / Excel)", expanded=False):
        st.caption(
            "Save the holdings list as CSV (Excel: Save As → CSV UTF-8 comma-separated). "
            "The header needs `code` / `quantity` / `target_weight`, plus an optional `cost` "
            "column (the purchase price — filled in it becomes your cost basis, empty it is "
            "estimated from the latest price at import time). Legacy Chinese headers are also accepted. "
            "Supports .csv / .xlsx and detects UTF-8 or GBK automatically."
        )
        c_dl, c_tip = st.columns([1, 2])
        with c_dl:
            st.download_button(
                "⬇️ Download CSV template",
                data=cim.build_template_bytes(),
                file_name=cim.TEMPLATE_FILENAME,
                mime="text/csv",
                key="btn_dl_csv_template",
            )
        with c_tip:
            st.caption("The template contains only the header. Example row: `QQQ,12,25,480.50` = "
                       "12 shares, 25% target, $480.50 cost basis; the cost can be left empty "
                       "(`QQQ,12,25,`) and is then estimated from the latest price at import. "
                       "Target weights should add up to 100%.")

        uploaded = st.file_uploader(
            "Select holdings file", type=["csv", "xlsx"], key="csv_uploader",
            label_visibility="collapsed",
        )
        if uploaded is None:
            return

        # ---------- 1. 解析 ----------
        try:
            df_raw, info = cim.read_table(uploaded.getvalue(), uploaded.name)
            df_std = cim.normalize_columns(df_raw)
        except cim.ImportError as exc:
            st.error(f"❌ {exc}")
            return
        st.caption(info)

        if df_std.empty:
            st.warning("The file has a header but no data rows. Fill it in and upload again.")
            return

        # ---------- 2. 行情校验（接口不可用时跳过，不让导入卡住） ----------
        codes = sorted({str(c).strip().upper() for c in df_std["code"].dropna()})
        known = None
        try:
            q_check = fetch_quotes(codes)
            # fetch_quotes 内部把网络错误吞成 {}，这里必须把「一个都没取到」
            # 当成接口不可用；否则 known=空集合 会把所有代码判成「不存在」。
            known = set(q_check.keys()) if q_check else None
            if known is None:
                st.caption("⚠️ The quote endpoint is unavailable; the ticker-existence check is skipped.")
        except Exception:
            st.caption("⚠️ The quote endpoint is unavailable; the ticker-existence check is skipped.")

        preview = cim.validate(df_std, known_codes=known)

        # ---------- 3. 预览 ----------
        n_err = int((preview["_status"] == "ERR").sum())
        show = preview.copy()
        show["name"] = show["name"].replace("", "—")
        if show["cost"].notna().any():          # only show the column when the file has costs
            show["cost"] = show["cost"].apply(
                lambda v: "" if pd.isna(v) else f"${float(v):,.2f}")
            show = show[["code", "name", "quantity", "target_weight", "cost",
                         "_status", "_note"]]
            show.columns = ["Ticker", "Name", "Quantity", "Target %", "Cost", "Status", "Note"]
        else:
            show = show[["code", "name", "quantity", "target_weight", "_status", "_note"]]
            show.columns = ["Ticker", "Name", "Quantity", "Target %", "Status", "Note"]
        st.dataframe(show, width="stretch", hide_index=True, key="csv_preview_df")

        ok_df = preview[preview["_status"] != "ERR"]
        if ok_df.empty:
            st.error("No row passed validation. Fix the Note column and upload again.")
            return
        st.caption(f"{len(ok_df)} rows can be imported"
                   + (f"; {n_err} invalid rows will be skipped" if n_err else "; all rows passed"))

        ok_sum = round(float(pd.to_numeric(ok_df["target_weight"]).sum()), 2)
        if abs(ok_sum - 100.0) > 0.5:
            st.warning(f"Target weights add up to {ok_sum:g}%, not 100%. Analysis still runs, "
                       "but check the numbers before importing.")
        else:
            st.success(f"Target weights add up to {ok_sum:g}%; validation passed.")

        # ---------- 4. 导入 ----------
        mode = st.radio("Import mode", ["Replace current portfolio", "Append to existing holdings"],
                        horizontal=True, key="csv_import_mode")
        st.caption("Replace: use the file content as the portfolio. Append: merge into current holdings; the file wins for the same ticker.")

        if st.button("✅ Confirm import", type="primary", key="btn_csv_confirm"):
            holdings, skipped = cim.build_portfolio(preview)
            # Costs typed into the file are passed through as "known prices";
            # rows without one still fall back to the latest price — same function,
            # so the two paths never diverge.
            given_cost = {str(h.get("code") or "").upper(): float(h["cost"])
                          for h in holdings if h.get("cost")}
            if mode == "Append to existing holdings":
                merged = {h["code"]: h for h in st.session_state.portfolio}
                for h in holdings:
                    merged[h["code"]] = h
                holdings = list(merged.values())
            st.session_state.portfolio = holdings
            note_refresh("after CSV import")
            autosave_portfolio("CSV holdings import")
            # Import creates the cost basis: only tickers with no trade log get an
            # opening buy; existing costs are never overwritten.
            cost_res = ensure_cost_after_import(
                st.session_state.active_profile, holdings, prices=given_cost)
            msg = f"✅ Imported {len(holdings)} holdings"
            if skipped:
                msg += f"; skipped {skipped} rows"
            if cost_res.get("added"):
                n_given = len([c for c in cost_res["added"] if c in given_cost])
                msg += f"; cost basis created for {len(cost_res['added'])}"
                if n_given:
                    msg += (f" ({n_given} used the cost from the file, "
                            f"the rest estimated from the latest price)")
            st.toast(msg)
            st.rerun()





def _bootstrap_opening(profile: str, opening_date: str, portfolio: list):
    """按指定日期（或之前最近交易日）收盘价，为现有持仓生成「期初买入」流水。

    没有真实成交价时的估算口径：系统能考的最早时点就是第一份配置快照，
    所以默认用它；页面上标注为估算，允许整批重建。
    返回 (生成条数, 取不到价格的代码)。
    """
    trades, missing = [], []
    for h in portfolio:
        code = str(h.get("code") or "").upper()
        px, used = close_on(code, opening_date)
        if px is None:
            missing.append(code)
            continue
        trades.append(normalize_trade({
            "id": f"t{len(trades) + 1:04d}",
            "kind": KIND_OPENING,
            "date": used,
            "code": code,
            "side": SIDE_BUY,
            "quantity": h.get("quantity"),
            "price": px,
            "fee": 0.0,
            "note": f"Opening cost (estimated from the {used} close)",
        }))
    if not trades:
        return 0, missing
    save_trades(profile, {"opening_date": opening_date, "trades": trades})
    return len(trades), missing





def _reset_opening_costs(profile: str, data: dict, portfolio: list,
                         prices: dict, dates: dict) -> tuple:
    """Reset cost basis: replace only the opening record of tickers with no real fills.

    Cost is replayed from the trade log (moving weighted average), not a stored
    field, so this is not "change a number" but "replace the opening fill".

    - tickers without real fills: drop the old opening record, write a new one at
      the given price, so cost equals that price immediately;
    - tickers with real fills: cost is driven by those fills; rewriting it would
      silently corrupt realized P/L, so they are skipped and reported;
    - tickers without a usable price: keep the old record, never lose an existing cost.

    Returns (changed, blocked, missing).
    """
    trades = list(data.get("trades") or [])
    traded = {str(t.get("code") or "").strip().upper() for t in trades
              if t.get("kind") != KIND_OPENING}
    seq = [t for t in trades if str(t.get("code") or "").strip().upper() in traded]
    changed, blocked, missing = [], [], []
    for h in portfolio or []:
        code = str(h.get("code") or "").strip().upper()
        qty = float(h.get("quantity") or 0)
        if not code or qty <= 0:
            continue
        if code in traded:
            blocked.append(code)
            continue
        old = [t for t in trades if str(t.get("code") or "").strip().upper() == code]
        used = (str(dates.get(code) or "").strip()
                or str(data.get("opening_date") or "").strip() or et_today())
        px = prices.get(code)
        if px is None:
            px, used = close_on(code, used)
        try:
            px = float(px) if px else None
        except (TypeError, ValueError):
            px = None
        if px is None or px <= 0:
            missing.append(code)
            seq.extend(old)                     # no price: keep what we had
            continue
        seq.append(normalize_trade({
            "id": next_id(seq),
            "kind": KIND_OPENING,
            "date": used,
            "code": code,
            "side": SIDE_BUY,
            "quantity": qty,
            "price": px,
            "fee": 0.0,
            "note": f"Reset cost basis ({used})",
        }))
        changed.append(code)
    if changed:
        data["trades"] = seq
        if not str(data.get("opening_date") or "").strip():
            data["opening_date"] = et_today()
        save_trades(profile, data)
    return changed, blocked, missing


def _render_reset_cost_panel(profile: str, data: dict) -> None:
    """🎛️ Reset cost basis: bulk by a close price, or a hand-entered price per ticker.

    Import creates the cost at the latest available price, which is an estimate.
    Real fills are only known to the user, so this panel must exist; once reset,
    cost, unrealized P/L and return recalculate in the same run.
    """
    portfolio = st.session_state.portfolio or []
    if not portfolio:
        return
    trades = data.get("trades") or []
    positions, _ = apply_trades(trades)
    traded = {str(t.get("code") or "").strip().upper() for t in trades
              if t.get("kind") != KIND_OPENING}
    default_day = str(data.get("opening_date") or "").strip() or et_today()
    try:
        default_date = date.fromisoformat(default_day[:10])
    except ValueError:
        default_date = date.today()

    with st.expander("🎛️ Reset cost basis (enter your own purchase price)", expanded=False):
        st.caption("Cost basis is computed from the trade log, not stored as a single "
                   "number, so this replaces the opening fill of each ticker. Tickers "
                   "without real fills can be changed freely; tickers with real fills "
                   "derive cost from those fills, so editing here would break realized "
                   "P/L and they are skipped.")

        rows = []
        for h in portfolio:
            code = str(h.get("code") or "").strip().upper()
            pos = positions.get(code) or {}
            cur = float(pos.get("avg_cost") or 0) or None
            rows.append({
                "Ticker": code,
                "Qty": float(pos.get("quantity", h.get("quantity") or 0) or 0),
                "Current cost": round(cur, 4) if cur else None,
                "New cost": round(cur, 4) if cur else None,
                "Open date": default_day,
                "Editable": code not in traded,
            })
        edited = st.data_editor(
            pd.DataFrame(rows), hide_index=True, width="stretch",
            key="reset_cost_editor",
            disabled=["Ticker", "Qty", "Current cost", "Editable"],
            column_config={
                "Ticker": st.column_config.TextColumn("Ticker", width="small", pinned=True),
                "Qty": st.column_config.NumberColumn("Qty", format="localized"),
                "Current cost": st.column_config.NumberColumn("Current cost", format="$%.2f"),
                "New cost": st.column_config.NumberColumn(
                    "New cost (USD)", format="$%.2f", min_value=0.0, step=0.01,
                    help="Enter your actual fill price; leave unchanged to keep the current cost"),
                "Open date": st.column_config.TextColumn(
                    "Open date", width="small", help="YYYY-MM-DD; blank keeps the existing opening date"),
                "Editable": st.column_config.CheckboxColumn(
                    "Editable", help="Tickers with real fills cannot be edited here"),
            },
        )
        if st.button("💾 Apply new cost basis", type="primary", key="btn_reset_cost"):
            prices, dates = {}, {}
            for _, r in edited.iterrows():
                if not bool(r.get("Editable")):
                    continue
                code = str(r.get("Ticker") or "").strip().upper()
                new_px, cur_px = r.get("New cost"), r.get("Current cost")
                if new_px is None or pd.isna(new_px) or float(new_px) <= 0:
                    continue
                if cur_px is not None and not pd.isna(cur_px) \
                        and abs(float(new_px) - float(cur_px)) < 1e-9:
                    continue          # untouched rows are not rewritten
                prices[code] = float(new_px)
                d = str(r.get("Open date") or "").strip()
                if d:
                    dates[code] = d
            changed, blocked, missing = _reset_opening_costs(
                profile, data, portfolio, prices, dates)
            if changed:
                new_positions, _ = apply_trades(data["trades"])
                st.session_state.portfolio = sync_holdings(
                    st.session_state.portfolio, new_positions)
                autosave_portfolio(f"reset cost basis for {len(changed)} holdings")
                fetch_quotes.clear()
                st.toast(f"Cost basis reset for {len(changed)}: " + ", ".join(changed))
            if blocked:
                st.warning("Has real fills; cost cannot be edited here: " + ", ".join(blocked))
            if missing:
                st.warning("No usable price, left unchanged: " + ", ".join(missing))
            if changed or blocked or missing:
                st.rerun()

        st.markdown("**Or: reset all of them to one close price**")
        st.caption("For \"I roughly bought this time last year\": recompute from the "
                   "close of that day (or the nearest trading day before it). The same "
                   "rule applies — only tickers without real fills are touched.")
        rc1, rc2 = st.columns([1, 1])
        with rc1:
            reset_d = st.date_input("Reference date (US trading day)", value=default_date,
                                    max_value=date.today(), key="reset_cost_date")
        with rc2:
            st.write("")
            st.write("")
            if st.button("🔄 Reset to that close", key="btn_reset_cost_by_date"):
                changed, blocked, missing = _reset_opening_costs(
                    profile, data, portfolio, {},
                    {str(h.get("code") or "").upper(): reset_d.isoformat()
                     for h in portfolio})
                if changed:
                    new_positions, _ = apply_trades(data["trades"])
                    st.session_state.portfolio = sync_holdings(
                        st.session_state.portfolio, new_positions)
                    autosave_portfolio(f"cost reset to {reset_d.isoformat()} close")
                    fetch_quotes.clear()
                    st.toast(f"Cost basis reset to the {reset_d.isoformat()} close "
                             f"for {len(changed)} holdings")
                if blocked:
                    st.warning("Has real fills, left unchanged: " + ", ".join(blocked))
                if missing:
                    st.warning("No close price available: " + ", ".join(missing))
                if changed or blocked or missing:
                    st.rerun()


def _render_flow_section(profile: str, data: dict) -> None:
    """📜 流水明细：表格 + 撤销最后一笔 / 重建期初。

    清仓后组合为空、记成交表单不再显示，但流水与撤销必须仍然可达，
    否则「卖错了想退回」只能去改文件。
    """
    from datetime import date as _date

    trades = data["trades"]

    with st.expander(f"📜 Trade Log ({len(trades)} records)", expanded=False):
        flow = pd.DataFrame([{
            "Date": t.get("date"),
            "Type": KIND_LABEL.get(t.get("kind"), "Trade"),
            "Ticker": t.get("code"),
            "Side": SIDE_LABEL.get(t.get("side"), t.get("side")),
            "Quantity": float(t.get("quantity") or 0),
            "Price": float(t.get("price") or 0),
            "Amount": float(t.get("quantity") or 0) * float(t.get("price") or 0),
            "Fee": float(t.get("fee") or 0),
            "Note": localize_text(t.get("note") or "—"),
        } for t in sorted(trades, key=lambda x: (x.get("date", ""), x.get("id", "")))])
        st.dataframe(
            flow, width="stretch", hide_index=True, key="flow_table",
            column_config={
                "Ticker": st.column_config.TextColumn("Ticker", width="small", pinned=True),
                "Quantity": st.column_config.NumberColumn("Quantity", format="localized"),
                "Price": st.column_config.NumberColumn("Price", format="$%.4f"),
                "Amount": st.column_config.NumberColumn("Amount", format="$%,.2f"),
                "Fee": st.column_config.NumberColumn("Fee", format="$%.2f"),
            },
        )

        normal = [t for t in trades if t.get("kind") != KIND_OPENING]
        if normal:
            if st.button("↩️ Undo the last trade", key="btn_undo_trade"):
                # 只撤销真正的买卖，期初记录不能这样撤（要改期初请用「重建期初成本」）
                idx = max(i for i, t in enumerate(data["trades"])
                          if t.get("kind") != KIND_OPENING)
                removed = data["trades"].pop(idx)
                save_trades(profile, data)
                new_positions, _ = apply_trades(data["trades"])
                restored = sync_holdings(st.session_state.portfolio, new_positions)
                existed = {h["code"] for h in restored}
                for code, pos in new_positions.items():
                    if code not in existed and pos["quantity"] > 0:
                        # 撤销「清仓」后代码已不在组合里：补回来，目标占比置 0 由用户改
                        restored.append({"code": code, "quantity": pos["quantity"],
                                         "target_weight": 0.0})
                st.session_state.portfolio = restored
                autosave_portfolio("sync holdings after undoing the last trade")
                fetch_quotes.clear()
                st.toast(f"Undid the {removed.get('date')} {removed.get('code')} record"
                         + ("; target weight needs manual input" if any(h.get("target_weight") == 0 for h in restored) else ""))
                st.rerun()
            if st.checkbox("Confirm clearing the entire trade log (irreversible)", key="ck_clear_trades"):
                if st.button("🗑️ Clear the trade log", key="btn_clear_trades"):
                    clear_trades(profile)
                    st.toast("Trade log cleared; current share quantities are unchanged")
                    st.rerun()
        else:
            st.caption("Only opening records exist. You can change the opening date and rebuild (this overwrites the current opening).")
            c1, c2 = st.columns(2)
            with c1:
                re_d = st.date_input("New opening date", value=_date.today(),
                                     max_value=_date.today(), key="trade_rebuild_date")
            with c2:
                if st.button("🔄 Rebuild opening cost", key="btn_rebuild_opening"):
                    n, missing = _bootstrap_opening(profile, re_d.isoformat(),
                                                    st.session_state.portfolio)
                    if n:
                        st.toast(f"Rebuilt opening cost for {n} holdings at {re_d.isoformat()}")
                    if missing:
                        st.warning("No closing price for: " + ", ".join(missing))
                    if n:
                        st.rerun()

        # ---------- 拆股 / 合股调整 ----------
        with st.expander("🔧 Split / reverse-split adjustment (manual supplement)", expanded=False):
            st.caption("The page checks the latest split automatically when opened. "
                       "Older splits, or tickers the data source cannot resolve (some ETFs), need a manual adjustment here. "
                       "A manual adjustment rescales the ticker's trades before the effective date; total cost and realized P&L stay unchanged.")
            split_codes = sorted({str(t.get("code") or "").upper() for t in trades
                                  if t.get("code")})
            if split_codes:
                s1, s2, s3 = st.columns([1, 1, 1])
                with s1:
                    sp_code = st.selectbox("Ticker", options=split_codes, key="split_code")
                with s2:
                    sp_ratio = st.number_input(
                        "Ratio (1-for-10 = 10; 10-for-1 = 0.1)",
                        min_value=0.0001, max_value=1000.0, value=1.0, step=0.01,
                        format="%.4f", key="split_ratio")
                with s3:
                    sp_date = st.date_input("Effective date (split date)", value=_date.today(),
                                            max_value=_date.today(), key="split_date")
                applied = [s for s in (data.get("splits") or [])
                           if str(s.get("code")) == sp_code
                           and str(s.get("date") or "") == sp_date.isoformat()]
                if st.button("⚖️ Apply split adjustment", key="btn_apply_split"):
                    errs = validate_split(data["trades"], sp_code, sp_ratio, sp_date.isoformat())
                    if applied:
                        errs.append(f"{sp_code} was already adjusted on {sp_date.isoformat()}; cannot apply twice")
                    if errs:
                        st.error("; ".join(errs))
                    else:
                        data["trades"] = apply_split(data["trades"], sp_code,
                                                     sp_ratio, sp_date.isoformat())
                        data.setdefault("splits", []).append({
                            "code": sp_code,
                            "date": sp_date.isoformat(),
                            "ratio": float(sp_ratio),
                            "applied_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        })
                        save_trades(profile, data)
                        new_positions, _ = apply_trades(data["trades"])
                        restored = sync_holdings(st.session_state.portfolio, new_positions)
                        existed = {h["code"] for h in restored}
                        for code, pos in new_positions.items():
                            if code not in existed and pos["quantity"] > 0:
                                restored.append({"code": code, "quantity": pos["quantity"],
                                                 "target_weight": 0.0})
                        st.session_state.portfolio = restored
                        autosave_portfolio(f"manual split {sp_code} ×{float(sp_ratio):g}")
                        fetch_quotes.clear()
                        st.toast(f"Adjusted {sp_code} trades by ×{float(sp_ratio):g} (effective {sp_date.isoformat()})")
                        st.rerun()





def render_trades_section(quotes: dict) -> None:
    """🧾 交易记录 · 成本与盈亏：记一笔成交 → 持仓数量自动变 → 全页即时重算。

    这是对导师「Alice 买卖后持仓不即时更新、买卖操作不友好」的回应：
    用户不再自己心算改数字，只记「什么时候、买卖多少股、什么价」。
    """
    profile = st.session_state.active_profile
    data = load_trades(profile)

    # ---------- 自动拆股检查 ----------
    # 数据源：stockanalysis 统计页的「最近一次拆股」（含日期与比例），随统计页一起缓存。
    # 只有生效日之前确实有该代码的流水才会应用，避免在建仓之前的旧拆股被误算。
    codes = sorted({str(t.get("code") or "").upper() for t in data["trades"] if t.get("code")})
    # 自动拆股每天只查一轮：统计页请求逐只串行，6 只持仓冷缓存约 6 秒；
    # 拆股不会在一天内反复发生，没必要每次切回本页都把页面卡住。
    split_mark = f"_split_checked_{profile}"
    today_str = date.today().isoformat()
    if codes and st.session_state.get(split_mark) != today_str:
        with st.spinner("Checking split data (first check each day takes 5–10 s, skipped afterwards)…"):
            stats_by = {}
            for c in codes:
                try:
                    stats_by[c] = fetch_stats(c)
                except Exception:
                    stats_by[c] = {}
            new_trades, split_events, split_notes = detect_splits(
                data["trades"], stats_by, data.get("splits") or [])
            st.session_state[split_mark] = today_str
        if split_events:
            data["trades"] = new_trades
            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            for ev in split_events:
                ev["applied_at"] = now_str
                data.setdefault("splits", []).append(ev)
            save_trades(profile, data)
            new_positions, _ = apply_trades(data["trades"])
            restored = sync_holdings(st.session_state.portfolio, new_positions)
            existed = {h["code"] for h in restored}
            for code_, pos in new_positions.items():
                if code_ not in existed and pos["quantity"] > 0:
                    restored.append({"code": code_, "quantity": pos["quantity"],
                                     "target_weight": 0.0})
            st.session_state.portfolio = restored
            autosave_portfolio("sync holdings after automatic split detection")
            fetch_quotes.clear()
            msg = ", ".join(f"{e['code']} ×{e['ratio']:g} ({e['date']})" for e in split_events)
            st.toast(f"Automatically applied split: {msg}")
        if split_notes:
            st.caption("Split check not applied: " + "; ".join(split_notes))

    trades = data["trades"]
    positions, replay_errors = apply_trades(trades)
    if replay_errors:
        st.warning("Some trade records could not be replayed (the record was skipped, the rest replayed): " + "; ".join(replay_errors))

    st.markdown("---")
    sec_title("🧾 Trade Log · Cost and P&L")
    _render_cost_notice("trades")
    st.caption("Recording one fill recalculates quantities, actual weights, gaps and rebalancing advice in the same rerun. "
               "Cost uses a moving weighted average; P&L is price difference plus net cash dividends. "
               "The automatic split check runs once per day when the page opens and does not re-request statistics on later visits.")

    if not trades:
        st.info("This portfolio has no trade log yet. Create the opening cost first, then record buys and sells.")
        default_d = first_version_date(profile) or date.today().isoformat()
        try:
            default_val = date.fromisoformat(default_d)
        except ValueError:
            default_val = date.today()
        c1, c2 = st.columns([1, 2])
        with c1:
            open_d = st.date_input("Opening date", value=default_val,
                                   max_value=date.today(), key="trade_open_date")
        with c2:
            st.caption("The system has no per-stock 'date added', so the earliest usable point is the first saved configuration snapshot. "
                       "The opening price uses that date's close (or the prior trading day) and is an estimate, not a real fill.")
        if st.button("📌 Generate opening cost", key="btn_bootstrap_trades", type="primary"):
            n, missing = _bootstrap_opening(profile, open_d.isoformat(), st.session_state.portfolio)
            if n:
                st.toast(f"Generated opening cost for {n} holdings")
            if missing:
                st.warning("No close price on that date for: " + ", ".join(missing))
            if n:
                st.rerun()
        # Even with no trade log the cost basis must be editable: an import may have
        # failed, or the user wants to enter the real fill price directly.
        _render_reset_cost_panel(profile, data)
        return

    # ---------- Cost and P&L ----------
    incomes = data.get("income") or []
    rows = position_rows(st.session_state.portfolio, positions, quotes, incomes)
    tot = pnl_totals(rows, positions, incomes)
    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        st.markdown(metric_card(
            "Unrealized P&L (intraday)", _fmt_money(tot["unrealized"]),
            f"{tot['n_with_quote']}/{tot['n_total']} with cost and a quote",
            "red" if (tot["unrealized"] or 0) < 0 else "green",
        ), unsafe_allow_html=True)
    with k2:
        st.markdown(metric_card("Realized P&L", _fmt_money(tot["realized"]),
                                "Cumulative price difference on sold shares",
                                "red" if (tot["realized"] or 0) < 0 else "green"),
                    unsafe_allow_html=True)
    with k3:
        st.markdown(metric_card(
            "Dividends received (net)", _fmt_money(tot["dividend_net"]),
            f"Gross {_fmt_money(tot['dividend_gross'])} · tax {_fmt_money(tot['dividend_tax'])}",
            "green" if (tot["dividend_net"] or 0) > 0 else "",
        ), unsafe_allow_html=True)
    with k4:
        pct = tot.get("total_return_pct")
        st.markdown(metric_card(
            "Total return (incl. dividends)", _fmt_money(tot["total_return"]),
            (f"{pct:+.2f}% / invested {_fmt_money(tot['invested'])}" if pct is not None
             else "Price difference + net dividends"),
            "red" if (tot["total_return"] or 0) < 0 else "green",
        ), unsafe_allow_html=True)
    with k5:
        st.markdown(metric_card("Holdings cost", _fmt_money(tot["cost"], signed=False),
                                f"{len(trades)} trades · {len(incomes)} dividends"),
                    unsafe_allow_html=True)

    if rows:
        table = pd.DataFrame([{
            "Ticker": r["code"],
            "Name": r["name"],
            "Quantity": round(r["quantity"], 2),
            "Cost Price": r["avg_cost"],
            "Current Price (intraday)": r["last"],
            "Unrealized P&L": r["unrealized"],
            "Return": r["unrealized_pct"],
            "Realized P&L": r["realized"],
            "Dividends (net)": r["dividend_net"],
            "Total return": r["total_return"],
        } for r in rows])
        st.dataframe(
            table, width="stretch", hide_index=True, key="pnl_table",
            column_config={
                "Ticker": st.column_config.TextColumn("Ticker", width="small", pinned=True),
                "Name": st.column_config.TextColumn("Name", width="medium", pinned=True),
                "Quantity": st.column_config.NumberColumn("Quantity", format="localized"),
                "Cost Price": st.column_config.NumberColumn("Cost Price", format="$%.2f"),
                "Current Price (intraday)": st.column_config.NumberColumn(
                    "Current Price (intraday)", format="$%.2f"),
                "Unrealized P&L": st.column_config.NumberColumn("Unrealized P&L", format="$%+,.2f"),
                "Return": st.column_config.NumberColumn("Return", format="percent"),
                "Realized P&L": st.column_config.NumberColumn("Realized P&L", format="$%+,.2f"),
                "Dividends (net)": st.column_config.NumberColumn("Dividends (net)", format="$%+,.2f"),
                "Total return": st.column_config.NumberColumn("Total return", format="$%+,.2f"),
            },
        )
        st.caption("Current price is the intraday quote; after the close it matches the Latest Close on the Price Trend page. "
                   "A small intraday difference is a basis difference, not an error. "
                   "Total return = unrealized + realized + net dividends; dividends never change the cost price.")
        if tot["n_with_quote"] < tot["n_with_cost"]:
            st.caption(f"⚠️ {tot['n_with_cost'] - tot['n_with_quote']} holdings have a cost record but no latest quote; "
                       "they are excluded from unrealized P&L and from portfolio market value.")
        if tot["n_with_cost"] < tot["n_total"]:
            st.caption(f"{tot['n_total'] - tot['n_with_cost']} holdings have no cost record (often added later or without an opening); "
                       "they are excluded from unrealized P&L so a missing cost is not read as a 100% gain.")

    # ---------- 记一笔成交 ----------
    codes = [h["code"] for h in st.session_state.portfolio]
    with st.expander("➕ Record a buy / sell", expanded=True):
        if not codes:
            st.info("The portfolio has no holdings. Add one under Add Holding first, then record a fill.")
            _render_flow_section(profile, data)
            return
        # 已清仓的代码不会留在持仓里；下拉框状态若指向已不存在的代码，先归位
        if st.session_state.get("tr_code") not in codes:
            st.session_state["tr_code"] = codes[0]
        c1, c2, c3 = st.columns([1.2, 1, 1])
        with c1:
            t_date = st.date_input("Trade date", value=date.today(), max_value=date.today(),
                                   key="tr_date")
        with c2:
            t_code = st.selectbox("Ticker", options=codes, key="tr_code")
        with c3:
            t_side = st.radio("Side", ["Buy", "Sell"], horizontal=True, key="tr_side")
        last_px = (quotes.get(t_code) or {}).get("price")
        # 成交价默认跟随该代码最新价：切换代码时强制重填；同代码下只要用户没手动改过，
        # 行情刷新后也跟着更新，避免页面停留太久、拿旧价当成新成交价。
        if st.session_state.get("_tr_price_for") != t_code:
            st.session_state["tr_price"] = float(last_px or 0.0)
            st.session_state["_tr_price_for"] = t_code
            st.session_state["_tr_price_dirty"] = False
        elif last_px is not None and not st.session_state.get("_tr_price_dirty"):
            st.session_state["tr_price"] = float(last_px)
        c4, c5, c6 = st.columns(3)
        with c4:
            t_qty = st.number_input("Quantity (shares)", min_value=0.0, step=1.0,
                                    key="tr_qty", help="Fractional shares are supported (e.g. 0.5)")
        with c5:
            t_price = st.number_input("Trade price (USD)", min_value=0.0, step=0.01,
                                      format="%.2f", key="tr_price",
                                      on_change=_mark_trade_price_edited)
        with c6:
            t_fee = st.number_input("Fee (USD)", min_value=0.0, step=0.01,
                                    format="%.2f", key="tr_fee")
        st.caption(f"{t_code} latest price: {_fmt_money(last_px, signed=False)}; "
                   "the trade price follows the latest price and refreshes with quotes until you edit it manually.")
        t_note = st.text_input("Note (optional)", key="tr_note",
                               placeholder="e.g. rebalancing buy / stop-loss trim")

        held = float(positions.get(t_code, {}).get("quantity", 0) or 0)
        held_on_date = position_asof(trades, t_code, t_date.isoformat())
        opening_date = next(
            (str(t.get("date") or "") for t in trades
             if t.get("kind") == KIND_OPENING and str(t.get("code") or "").upper() == t_code),
            "",
        )
        if opening_date and t_date.isoformat() < opening_date:
            st.caption(f"⚠️ {t_code}'s opening cost date is {opening_date}; recording an earlier fill would double-count the opening position. "
                       "To add earlier history, change the opening with Rebuild opening cost first.")
        if held_on_date != held:
            st.caption(f"Currently holding {held:g} shares; replaying to {t_date.isoformat()} gives only "
                       f"{held_on_date:g} shares, so a sell cannot exceed that day's holding.")
        else:
            st.caption(f"Currently holding {held:g} shares; a sell above that is blocked automatically. "
                       "After a full exit the ticker is removed from the portfolio; re-add it under Add Holding to buy again.")

        if st.button("✅ Save this fill", key="btn_add_trade", type="primary"):
            trade = normalize_trade({
                "id": next_id(trades),
                "kind": "trade",
                "date": t_date.isoformat(),
                "code": t_code,
                "side": SIDE_BUY if t_side == "Buy" else SIDE_SELL,
                "quantity": t_qty,
                "price": t_price,
                "fee": t_fee,
                "note": t_note.strip() or f"{t_side} recorded on the trade page",
            })
            errs = validate_trade(trade, held_on_date)
            if opening_date and trade["date"] < opening_date:
                errs.append(f"Trade date {trade['date']} is earlier than {trade['code']}'s opening cost date "
                            f"{opening_date}; it would double-count the opening position")
            if errs:
                st.error("Not saved: " + "; ".join(errs))
            else:
                data["trades"].append(trade)
                save_trades(profile, data)
                new_positions, _ = apply_trades(data["trades"])
                before = {h["code"] for h in st.session_state.portfolio}
                st.session_state.portfolio = sync_holdings(
                    st.session_state.portfolio, new_positions)
                autosave_portfolio(
                    f"record {SIDE_LABEL[trade['side']]} {trade['quantity']:g} shares {trade['code']}"
                    f" @ ${trade['price']:,.2f} · fee ${trade['fee']:,.2f}"
                    + (f" · note: {trade['note']}" if trade.get("note") and
                       not str(trade["note"]).startswith("Buy recorded") and
                       not str(trade["note"]).startswith("Sell recorded") else ""))
                fetch_quotes.clear()
                after = {h["code"] for h in st.session_state.portfolio}
                cleared = sorted(before - after)
                msg = f"✅ Recorded {SIDE_LABEL[trade['side']]} {trade['quantity']:g} shares {trade['code']}"
                if cleared:
                    msg += f"; {', '.join(cleared)} fully exited and removed from the portfolio (target weight not kept)"
                st.session_state["_tr_price_dirty"] = False
                st.toast(msg)
                st.rerun()

    # ---------- Record a dividend ----------
    with st.expander(f"💵 Dividends / withholding tax ({len(incomes)} booked)", expanded=False):
        _render_auto_dividend(profile, data, codes, trades, incomes)
        st.divider()
        st.markdown("**Or enter one by hand**")
        st.caption("Copy three lines from the broker statement: dividend per share, shares, and the tax actually withheld. "
                   "A dividend never changes share count or cost price; it only adds to the cash part of Total return. "
                   "For a DRIP, also record the reinvested buy as a normal fill — the two records then reconcile.")
        if not codes:
            st.info("The portfolio has no holdings, so a dividend cannot be matched to anything.")
        else:
            if st.session_state.get("dv_code") not in codes:
                st.session_state["dv_code"] = codes[0]
            d1, d2, d3 = st.columns([1, 1, 1])
            with d1:
                dv_date = st.date_input("Payment date", value=date.today(),
                                        max_value=date.today(), key="dv_date")
            with d2:
                dv_code = st.selectbox("Ticker", options=codes, key="dv_code")
            with d3:
                dv_note = st.text_input("Note (optional)", key="dv_note",
                                        placeholder="e.g. 2026 Q4 quarterly dividend")
            e1, e2, e3 = st.columns(3)
            with e1:
                dv_per = st.number_input("Dividend per share (USD)", min_value=0.0, step=0.01,
                                         format="%.4f", key="dv_per")
            with e2:
                dv_shares = st.number_input("Shares", min_value=0.0, step=1.0,
                                            key="dv_shares",
                                            help="Use the shares held on the record date; the hint below shows the position on the payment date")
            with e3:
                dv_tax = st.number_input("Withholding tax (USD)", min_value=0.0, step=0.01,
                                         format="%.2f", key="dv_tax",
                                         help="Enter what the broker actually withheld; no tax rate is assumed")
            held_on_dv = position_asof(trades, dv_code, dv_date.isoformat())
            st.caption(f"{dv_code} position on {dv_date.isoformat()}: {held_on_dv:g} shares "
                       f"(a good default for the field). Gross ${dv_per * dv_shares:,.2f}, "
                       f"net ${max(0.0, dv_per * dv_shares - dv_tax):,.2f}.")
            if st.button("✅ Save this dividend", key="btn_add_income", type="primary"):
                rec = normalize_income({
                    "id": next_income_id(incomes),
                    "date": dv_date.isoformat(),
                    "code": dv_code,
                    "per_share": dv_per,
                    "shares": dv_shares,
                    "tax": dv_tax,
                    "note": dv_note.strip() or "Dividend recorded on the trade page",
                })
                errs = validate_income(rec, trades)
                if errs:
                    st.error("This dividend was not saved: " + "; ".join(errs))
                else:
                    data.setdefault("income", []).append(rec)
                    save_trades(profile, data)
                    fetch_quotes.clear()
                    st.toast(f"✅ Recorded {rec['code']} dividend, net ${rec['net']:,.2f} "
                             "(share count and cost price unchanged)")
                    st.rerun()

            if incomes:
                inc_table = pd.DataFrame([{
                    "Date": r.get("date"),
                    "Ticker": r.get("code"),
                    "Dividend / share": float(r.get("per_share") or 0),
                    "Shares": float(r.get("shares") or 0),
                    "Gross": float(r.get("gross") or 0),
                    "Tax": float(r.get("tax") or 0),
                    "Net": float(r.get("net") or 0),
                    "Note": r.get("note") or "—",
                } for r in sorted(incomes, key=lambda x: (x.get("date", ""), x.get("id", "")))])
                st.dataframe(
                    inc_table, width="stretch", hide_index=True, key="income_table",
                    column_config={
                        "Ticker": st.column_config.TextColumn("Ticker", width="small", pinned=True),
                        "Dividend / share": st.column_config.NumberColumn(
                            "Dividend / share", format="$%.4f"),
                        "Shares": st.column_config.NumberColumn("Shares", format="localized"),
                        "Gross": st.column_config.NumberColumn("Gross", format="$%,.2f"),
                        "Tax": st.column_config.NumberColumn("Tax", format="$%,.2f"),
                        "Net": st.column_config.NumberColumn("Net", format="$%,.2f"),
                    },
                )
                if st.button("↩️ Undo the last dividend", key="btn_undo_income"):
                    idx = max(i for i, r in enumerate(data["income"]))
                    removed = data["income"].pop(idx)
                    save_trades(profile, data)
                    st.toast(f"Undid the {removed.get('date')} {removed.get('code')} dividend record")
                    st.rerun()

    # ---------- 流水明细与管理 ----------
    _render_flow_section(profile, data)

    # ---------- Reset cost basis (own purchase price) ----------
    _render_reset_cost_panel(profile, data)


def _render_portfolio_bar() -> None:
    # ==================== 组合管理（顶部显眼区） ====================
    sec_title("🗂️ Portfolio Management")
    st.caption(f"Active portfolio: **{st.session_state.active_profile}** · every action on this page applies to it")

    cm_col1, cm_col2 = st.columns([3, 4])
    with cm_col1:
        # 切换 / 载入持仓 / 清缓存 / 重建控件 key 的整套动作在 switch_profile 里
        sel_profile = profile_selector("profile_selector", "🔄 Switch portfolio")
        if sel_profile != st.session_state.active_profile:
            switch_profile(sel_profile)
    with cm_col2:
        cfg_new_name = st.text_input(
            "➕ New portfolio name (optional)",
            placeholder="Enter a new name and save = create an empty portfolio; leave blank = save the current one",
            key="cfg_name_input",
        )

    cm_b1, cm_b2, cm_b3 = st.columns([2, 2, 1])
    with cm_b1:
        save_cfg_btn = st.button("💾 Save portfolio", key="btn_save_cfg",
                                 help="New name = create and switch to an empty portfolio; blank = update the current portfolio")
    with cm_b2:
        confirm_del = st.checkbox("Confirm deleting the current portfolio", key="ck_del_cfg")
    with cm_b3:
        del_cfg_btn = st.button("🗑️ Delete portfolio", key="btn_del_cfg")

    if save_cfg_btn:
        new_name = cfg_new_name.strip()
        if new_name:
            # 输入了新名称：创建「空的新组合」并自动切换过去（从零开始添加股票）
            saved = save_profile(new_name, [])
            st.session_state.portfolio = []
            toast_msg = f"✅ Created empty portfolio '{saved}'; add holdings below"
        else:
            # 留空：覆盖保存（更新）当前组合
            saved = save_profile(st.session_state.active_profile, st.session_state.portfolio)
            toast_msg = f"✅ Saved portfolio '{saved}'"
        st.session_state.active_profile = saved
        if "cfg_name_input" in st.session_state:
            del st.session_state["cfg_name_input"]    # 保存后清空新建名称输入框
        st.toast(toast_msg)
        # 载入组合 / 记 last_used / 清缓存 / 重建下拉框 / 重跑，全部交给 switch_profile
        switch_profile(saved)
    if del_cfg_btn and confirm_del:
        if len(list_profiles()) <= 1:
            st.error("At least one portfolio must remain")
        else:
            deleted = st.session_state.active_profile
            delete_profile(deleted)
            remaining = [p for p in list_profiles() if p != deleted]
            next_profile = remaining[0] if remaining else DEFAULT_NAME
            st.toast(f"Deleted portfolio '{deleted}'; switched to '{next_profile}'")
            # 删除后自动切到剩余组合，避免当前状态指向已删除的配置
            switch_profile(next_profile)

    st.caption("Tip: a new name plus Save portfolio creates an empty **new portfolio** and switches to it; "
               "leaving the name blank and saving updates the current portfolio; Switch portfolio moves between saved portfolios, and holdings / value / trend follow.")


def _render_metrics(total_value: float, total_target: float, n_holdings: int) -> None:
    # ==================== 组合总览指标卡（实时计算） ====================
    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown(metric_card("Market value", f"${total_value:,.2f}", "At the latest quote"),
                    unsafe_allow_html=True)
    with col2:
        st.markdown(metric_card("Target total", f"{total_target:.1f}%", "Sum of target weights", "gold"),
                    unsafe_allow_html=True)
    with col3:
        st.markdown(metric_card("Holdings", str(n_holdings), "Assets in the current portfolio"),
                    unsafe_allow_html=True)


def _render_cost_notice(key: str) -> None:
    """Standing notice after an import created the cost basis.

    A toast disappears on the next rerun, but "this cost is an estimate and you
    can enter real fills" is worth keeping visible; it stays until dismissed.
    """
    notice = st.session_state.get("_import_cost_notice")
    if not notice:
        return
    c1, c2 = st.columns([9, 1])
    c1.info(notice)
    if c2.button("Got it", key=f"btn_ack_cost_{key}"):
        st.session_state.pop("_import_cost_notice", None)
        st.rerun()


def _render_holdings_tab(quotes: dict, total_value: float) -> None:
    _render_cost_notice("holdings")
    # ==================== 添加股票 ====================
    with st.expander("📐 Method and assumptions (safe to cite in the viva)", expanded=False):
        st.markdown(
            "- **Opening cost**: no real fills exist, so it is estimated from the close on the first saved snapshot date; the date can be changed and the batch rebuilt.\n"
            "- **Cost price**: moving weighted average; buy fees go into cost, sell fees reduce realized P&L.\n"
            "- **P&L**: price difference plus net cash dividends; dividends are booked separately under Trade Log, "
            "as per-share × shares − actual withholding tax, and never change the cost price.\n"
            "- **Price**: P&L and snapshot use the intraday quote; after the close it matches the Latest Close on Price Trend.\n"
            "- **Target weight**: treated as a fully invested 100% portfolio; below 100% is unmodelled cash;"
            " adding a stock proportionally compresses the others.\n"
            "- **Quantity**: driven by the trade log and not edited by hand; splits / reverse splits must be applied once under Trade Log."
        )
    sec_title("➕ Add Holding")
    # 从「常见股票代码」页跳转而来时，预填代码输入框（widget 需删除后重建再赋值）
    if "pending_ticker" in st.session_state:
        pending = str(st.session_state.pop("pending_ticker")).strip().upper()
        if pending:
            if "ticker_input" in st.session_state:
                del st.session_state["ticker_input"]
            st.session_state["ticker_input"] = pending

    a1, a2, a3, a4, a5 = st.columns([2, 1, 1, 1, 1])
    with a1:
        ticker = st.text_input("Stock / ETF ticker", placeholder="e.g. AAPL, SPY, VOO", key="ticker_input")
    with a2:
        quantity = st.number_input("Quantity", min_value=0.0, step=1.0, key="qty_input")
    with a3:
        target_weight = st.number_input("Target weight %", min_value=0.0, max_value=100.0, step=0.5, key="tgt_input")
    with a4:
        cost_in = st.number_input(
            "Purchase price USD (optional)", min_value=0.0, step=0.01, key="cost_input",
            help="Empty (0) = open at the latest available price; fill it in to use your own "
                 "cost basis, from which unrealized P&L is measured. Fees are separate — "
                 "do not add them here")
    with a5:
        st.write("")
        add_btn = st.button("➕ Add to portfolio", key="btn_add")
    st.caption("Target weights should total 100%: adding a stock automatically compresses the others proportionally; "
               "with existing holdings, the new stock must be below 100%.")

    # 添加持仓逻辑（成功后 rerun 让上方指标卡同步）
    if add_btn:
        code = ticker.strip().upper()
        if not code:
            st.error("Enter a ticker")
        elif quantity <= 0:
            st.error("Quantity must be greater than 0")
        elif target_weight <= 0:
            st.error("Target weight must be greater than 0 (10 means 10%); 0 is treated as overweight and cannot be analysed normally")
        else:
            check_quotes = fetch_quotes([code])
            if code not in check_quotes:
                st.error(f"No quote for {code}; the ticker may be wrong or the network is unavailable.")
            else:
                q = check_quotes[code]
                profile_now = st.session_state.active_profile
                tdata = load_trades(profile_now)
                code_trades = [t for t in tdata["trades"]
                               if str(t.get("code") or "").upper() == code]
                held = 0.0
                if code_trades:
                    held = float(apply_trades(code_trades)[0].get(code, {}).get("quantity", 0) or 0)
                in_hold = any(h["code"] == code for h in st.session_state.portfolio)

                if code_trades and held > 0 and in_hold:
                    st.error(f"{code} already has a trade log (currently {held:g} shares). "
                             "Change quantity under Trade Log · Record a buy / sell; "
                             "editing it here would bypass cost and realized P&L.")
                else:
                    others_now = [h for h in st.session_state.portfolio if h["code"] != code]
                    if others_now and target_weight >= 100:
                        st.error("Existing holdings need room: the new stock's target weight must be below 100%, "
                                 "otherwise the others are compressed to 0.")
                    else:
                        # 新股票按输入的目标占比，其他持仓按原比例压缩，合计保持 100%
                        qty_new = held if (code_trades and held > 0) else quantity
                        base = others_now + [{"code": code, "quantity": qty_new,
                                              "target_weight": target_weight}]
                        assigned = pops.allocate_targets(base, code, target_weight)
                        new_row = next(h for h in assigned
                                       if str(h.get("code") or "").upper() == code)
                        scaled_note = ""
                        if others_now:
                            scaled_note = (f"; the other {len(others_now)} holdings are compressed proportionally to "
                                           f"{100 - new_row['target_weight']:g}%")
                        if code_trades and held > 0:
                            # 之前手工删过持仓、流水还在：按流水恢复，数量以流水为准
                            st.session_state.portfolio = assigned
                            msg_px = float(q["price"])
                            msg = (f"✅ {code} has trade history; restored {held:g} shares from the log (original cost kept)"
                                   + scaled_note)
                        else:
                            # New ticker, or re-opened after a full exit: add an
                            # opening buy so cost is computable. Date follows US
                            # Eastern; the note keeps the price timestamp for
                            # "Reset cost basis" later. A price typed into the
                            # optional field wins; the quote only validates the ticker.
                            custom_px = bool(cost_in and float(cost_in) > 0)
                            if custom_px:
                                px = float(cost_in)
                                stamp_txt = f"custom price, entered {et_today()}"
                            else:
                                px = float(q["price"])
                                stamp = str(q.get("time") or "").strip()[:16]
                                stamp_txt = f"{stamp} ET" if stamp else "latest price"
                            est = "" if custom_px else " estimate"
                            tdata["trades"].append(normalize_trade({
                                "id": next_id(tdata["trades"]),
                                "kind": KIND_OPENING if not code_trades else "trade",
                                "date": et_today(),
                                "code": code,
                                "side": SIDE_BUY,
                                "quantity": quantity,
                                "price": px,
                                "fee": 0.0,
                                "note": (f"Opening ({stamp_txt}{est})" if not code_trades
                                         else f"Reopened after full exit ({stamp_txt}{est})"),
                            }))
                            save_trades(profile_now, tdata)
                            st.session_state.portfolio = sync_holdings(
                                assigned, apply_trades(tdata["trades"])[0])
                            msg = (f"✅ Added {get_stock_name(code)} ({code}) {quantity:g} shares; "
                                   f"cost recorded at ${px:,.2f}"
                                   + (" (the price you entered)" if cost_in and float(cost_in) > 0
                                      else " (latest price — change it on the Trade page)")
                                   + scaled_note)
                            msg_px = px
                        note_refresh("after adding a holding")
                        autosave_portfolio(
                            f"add holding {code} {quantity:g} shares @ ${msg_px:,.2f}")  # 立即落盘，刷新页面不丢失
                        fetch_quotes.clear()
                        st.toast(msg)
                        st.rerun()

    # ==================== 当前持仓 ====================
    sec_title("Current Holdings")
    if not st.session_state.portfolio:
        st.info("The portfolio is empty. Add a ticker above (e.g. AAPL / SPY / VOO), "
                "or pick one from the 🔎 Ticker Library page.")
    else:
        holdings_df = build_holding_rows(st.session_state.portfolio, quotes, total_value)
        styled = style_holdings_df(holdings_df)
        st.dataframe(
            styled, width="stretch", hide_index=True,
            key=f"holdings_{st.session_state.nav_epoch}",
            # Pin ticker / name to the left while scrolling sideways, so a wide table
            # never leaves you looking at a market value with no idea which stock it is.
            column_config={
                "Ticker": st.column_config.TextColumn("Ticker", width="small", pinned=True),
                "Name": st.column_config.TextColumn("Name", width="medium", pinned=True),
            },
        )

        # 编辑 / 删除持仓：一张可编辑表里改数量、占比，勾「删除」列后统一保存
        # （原来是「选一只 → 两个输入框 → 更新」三步 + 分隔线 + 单独删除下拉，改一只存一次盘）
        with st.expander("✏️ Edit / delete holdings", expanded=False):
            has_trades = bool(load_trades(st.session_state.active_profile)["trades"])
            if has_trades:
                st.caption("This portfolio has a trade log: here you can only change the target weight or tick Delete; "
                           "quantity comes from trades and is not edited here. Record a buy / sell under Trade Log instead. "
                           "Trade history stays after deletion, and re-adding restores the original cost.")
            else:
                st.caption("Edit Quantity and Target % directly in the table; tick Delete for rows to remove; "
                           "save once with the button below. Quantity and target must exceed 0; other rows are unaffected.")
            edit_src_rows = [{
                "Ticker": h["code"],
                "Name": get_stock_name(h["code"]),
                **({"Quantity": float(h["quantity"])} if not has_trades else {}),
                "Target %": float(h["target_weight"]),
                "Delete": False,
            } for h in st.session_state.portfolio]
            edit_src = pd.DataFrame(edit_src_rows)
            # 同一套做法：表格 + 保存按钮装进 st.form，点保存时整张表当前值一次性提交，
            # 避免「刚输入的数字还没失焦、这一轮读到旧值」导致要点两次才保存
            col_cfg = {
                "Target %": st.column_config.NumberColumn(
                    "Target %", min_value=0.0, max_value=100.0, step=0.5, format="%.2f"),
                "Delete": st.column_config.CheckboxColumn(
                    "Delete", help="Tick this row and save to remove the stock from the portfolio"),
            }
            if not has_trades:
                col_cfg["Quantity"] = st.column_config.NumberColumn(
                    "Quantity", min_value=0.0, step=1.0, format="%.2f",
                    help="Fractional shares are supported (e.g. 17.94)")
            with st.form(f"holdings_form_{st.session_state.edit_epoch}",
                         clear_on_submit=False, border=False):
                edit_out = st.data_editor(
                    edit_src,
                    width="stretch",
                    hide_index=True,
                    num_rows="fixed",
                    disabled=["Ticker", "Name"],
                    key=f"holdings_editor_{st.session_state.edit_epoch}",
                    column_config=col_cfg,
                )
                submitted_holdings = st.form_submit_button("💾 Save changes")
            if submitted_holdings:
                # 校验与合并逻辑在 portfolio_ops.apply_holdings_edit（纯函数，可单测）
                rows_edit = pops.holdings_edit_rows(edit_out)
                if has_trades:
                    # 数量列不展示：按成交推导后的当前数量补回，只让占比/删除生效
                    qty_map = {h["code"]: float(h["quantity"]) for h in st.session_state.portfolio}
                    for r in rows_edit:
                        if r["quantity"] is None:
                            r["quantity"] = qty_map.get(r["code"], 0.0)
                new_list, errors = pops.apply_holdings_edit(
                    st.session_state.portfolio, rows_edit
                )
                if errors:
                    # 校验不过就整表不写：避免「改对的行已生效、改错的行没生效」的半截状态
                    st.error("These values must be greater than 0; nothing was saved: " + "; ".join(errors))
                else:
                    st.session_state.portfolio = new_list
                    autosave_portfolio(f"save after editing holdings ({len(new_list)} holdings)")   # 一次保存写一次盘
                    fetch_quotes.clear()   # 持仓变了，市值/占比需按新组合重算
                    st.session_state.edit_epoch += 1  # 换新 key，清掉「删除」勾选态
                    st.toast(f"✅ Saved changes to {len(new_list)} holdings")
                    st.rerun()
            total_t = sum(float(h.get("target_weight", 0) or 0)
                          for h in st.session_state.portfolio)
            if st.session_state.portfolio and abs(total_t - 100) > 0.05:
                st.warning(f"Target total {total_t:.1f}%, not 100%: the gaps shift and rebalancing advice uses this total.")
                if st.button("⚖️ Normalise to 100% at current proportions", key="btn_norm_targets"):
                    st.session_state.portfolio = pops.normalize_targets(st.session_state.portfolio)
                    autosave_portfolio("normalise target weights to 100%")
                    fetch_quotes.clear()
                    st.toast("Target weights normalised to 100% at the original proportions")
                    st.rerun()


def _current_costs(profile: str) -> dict:
    """Current cost basis per holding (replayed from the trade log), used to
    include a cost column on export.

    Tickers without a trade log are absent, so their cost cell stays empty and
    is re-estimated from the latest price when the file is imported back.
    """
    try:
        positions, _ = apply_trades(load_trades(profile).get("trades") or [])
    except Exception:
        return {}
    return {code: float((p or {}).get("avg_cost") or 0)
            for code, p in (positions or {}).items()
            if float((p or {}).get("avg_cost") or 0) > 0}


def _render_import_tab(quotes: dict) -> None:
    # ==================== 批量导入（CSV / Excel） ====================
    if load_trades(st.session_state.active_profile)["trades"]:
        st.caption("⚠️ This portfolio already has a trade log; a bulk import would overwrite quantities without adding cost, so it is disabled. "
                   "To import, clear the trade log or create an empty portfolio first; to add one holding use Add Holding or Trade Log.")
    else:
        render_csv_import()

    # 导出当前组合：与批量导入同一套列，可在 Excel 改完再导回
    exp_c1, exp_c2 = st.columns([1, 3])
    with exp_c1:
        safe_name = re.sub(r'[\\/:*?"<>|]', "_", str(st.session_state.active_profile))
        st.download_button(
            "⬆️ Export current portfolio",
            data=cim.build_export_bytes(
                st.session_state.portfolio,
                names={code: get_stock_name(code) for code in quotes},
                costs=_current_costs(st.session_state.active_profile),
            ),
            file_name=f"holdings_{safe_name}.csv",
            mime="text/csv",
            key="btn_export_csv",
        )
    with exp_c2:
        st.caption("The export is CSV; edit quantity / target in Excel and import it back with "
                   "📥 Import holdings (identical column names; Chinese headers are also accepted).")


def _readable_table(headers: list, rows: list, widths: list = None,
                    max_height: str = None, raw: bool = False) -> str:
    """可换行的深色表格：避免长说明被列宽截断，所有列在一屏内换行显示。

    st.dataframe 不换行，列一多就横向截断，用户看不到右边的价格/备注；
    时间线与版本表都是只读，改用 HTML 表格更合适。
    raw=True 表示单元格已是转义过的 HTML（用于时间与类型上下叠放）。
    max_height=None 时不加内层滚动条：滚动容器会把首行压在表头下，看起来像被吞了一行。
    """
    esc = (lambda x: str(x)) if raw else html.escape
    cols = "".join(f'<col style="width:{w}">' for w in (widths or []))
    th = "".join(
        f'<th style="position:static">{html.escape(str(h))}</th>' for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{esc(c)}</td>" for c in row) + "</tr>"
        for row in rows
    )
    box = ("max-height:%s;overflow:auto;" % max_height) if max_height else ""
    return (
        f'<div style="{box}border:1px solid #223047;border-radius:10px">'
        '<table class="rpt-table" style="white-space:normal;table-layout:fixed;width:100%">'
        f'<colgroup>{cols}</colgroup><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'
    )


def _render_timeline_tab(quotes: dict) -> None:
    tl = build_timeline(st.session_state.active_profile)
    counts = tl["counts"]
    st.caption(
        f"{len(tl['rows'])} events: trades {counts['trade']} · splits {counts['split']} · "
        f"configuration snapshots {counts['version']} · advice {counts['advice']}; newest first. "
        "Snapshots triggered by a trade are merged into the trade row and not counted twice (full versions remain in the rollback table below). "
        "Each advice run on My Analysis is recorded here, so no separate history table is maintained."
    )
    if tl["rows"]:
        st.markdown(_readable_table(
            ["Time / Type", "Content", "Detail"],
            [[f"{html.escape(r['time'])}<br><span class=\"sub\">{html.escape(r['type'])}</span>",
              r["content"], r["detail"]] for r in tl["rows"]],
            widths=["135px", "34%", "auto"],
            raw=True,
        ), unsafe_allow_html=True)
    else:
        st.info("No activity yet. Save a portfolio, record a trade or generate advice to populate the timeline.")

    with st.expander("🧹 Clear advice records"):
        st.caption("Only advice records are cleared; trades, splits and configuration snapshots are unaffected. "
                   "A record is added each time My Analysis runs with changed quotes; clear them here if they accumulate.")
        ck_adv = st.checkbox("Confirm clearing all advice records for this portfolio", key="ck_clear_advice")
        if st.button("Clear advice records", key="btn_clear_advice", disabled=not ck_adv):
            clear_advice_history(st.session_state.active_profile)
            st.toast("Advice records cleared for this portfolio")
            st.rerun()


    # ==================== 配置版本历史（借鉴 SharePoint 文档库的版本历史 / 回滚） ====================
    st.markdown("---")
    sec_title("🕘 Configuration Snapshot Rollback")
    st.caption(
        "The timeline above covers all actions; below you can roll back by version. Every save (adding or deleting holdings, bulk import, "
        f"per-stock rule save) keeps a snapshot, up to the latest {MAX_PROFILE_VERSIONS}."
    )
    if load_trades(st.session_state.active_profile)["trades"]:
        st.caption("With a trade log, rollback only restores target weights / per-stock thresholds / composition; "
                   "quantity follows the trade log and is reconciled during rollback, so a fully sold holding does not come back.")

    ver_profile = st.session_state.active_profile
    versions = list_versions(ver_profile)
    if not versions:
        st.info("This portfolio has no version yet. Click 💾 Save portfolio above, or record it as baseline v001.")
        if st.button("📌 Record the current configuration as v001", key="btn_version_baseline"):
            baseline = create_baseline_version(ver_profile)
            st.toast(f"Baseline version v{baseline:03d} created" if baseline else "The current configuration matches an existing version; no new record needed")
            st.rerun()
    else:
        ver_rows = [{
            "Version": f"v{v['version']:03d}",
            "Saved": v["saved_at"],
            "Content": f"{v['kind_label']} · {v['n_holdings']} holdings · target {v['target_sum']:g}%",
            "Note": localize_text(v["message"]) or "Auto-saved (no note at the time)",
        } for v in versions]
        st.markdown(_readable_table(
            ["Version / Time", "Content", "Note"],
            [[f"{html.escape(r['Version'])}<br><span class=\"sub\">{html.escape(r['Saved'])}</span>",
              r["Content"], r["Note"]] for r in ver_rows],
            widths=["135px", "34%", "auto"],
            raw=True,
        ), unsafe_allow_html=True)

        labels = [f"v{v['version']:03d} · {v['saved_at']} · {v['kind_label']}"
                  + (f" · {localize_text(v['message'])}" if v["message"] else "")
                  for v in versions]
        pick = st.selectbox("Version to view", options=labels, key="version_pick")
        picked = versions[labels.index(pick)]
        ver_no = int(picked["version"])
        snap = load_version(ver_profile, ver_no)

        if snap:
            with st.expander(f"Holdings in v{ver_no:03d}", expanded=False):
                snap_df = pd.DataFrame([{
                    "Ticker": h["code"],
                    "Name": get_stock_name(h["code"]),
                    "Quantity": float(h.get("quantity", 0) or 0),
                    "Target %": float(h.get("target_weight", 0) or 0),
                } for h in snap])
                st.dataframe(snap_df, width="stretch", hide_index=True,
                             key=f"version_detail_{st.session_state.nav_epoch}_{ver_no}")

        # 差异方向：版本 → 当前。「该版本有 / 当前没有」即被删掉的，「当前新增」即后来加的
        diff = version_diff(snap, st.session_state.portfolio)
        diff_rows = []
        for code in diff["removed"]:
            diff_rows.append({"Ticker": code, "Change": "In this version · now deleted",
                               "Quantity": "—", "Target": "—"})
        for code in diff["added"]:
            diff_rows.append({"Ticker": code, "Change": "Now added · absent in this version",
                               "Quantity": "—", "Target": "—"})
        for item in diff["changed"]:
            q, w = item["quantity"], item["target_weight"]
            diff_rows.append({
                "Ticker": item["code"],
                "Change": "Quantity + weight" if (q and w) else ("Quantity" if q else "Weight"),
                "Quantity": f"{q[0]:g} → {q[1]:g}" if q else "—",
                "Target": f"{w[0]:g}% → {w[1]:g}%" if w else "—",
            })

        st.caption(f"This version: {diff['n_old']} holdings / target total {diff['sum_old']:.1f}%; "
                   f"current: {diff['n_new']} holdings / target total {diff['sum_new']:.1f}%. "
                   "In the diff table the left side is the version and the right side is the current configuration.")
        if diff_rows:
            st.dataframe(pd.DataFrame(diff_rows), width="stretch", hide_index=True,
                         key=f"version_diff_{st.session_state.nav_epoch}_{ver_no}")
        else:
            st.success("This version matches the current configuration exactly.")

        r1, r2 = st.columns([2, 3])
        with r1:
            confirm_restore = st.checkbox(f"Confirm rollback to v{ver_no:03d} (overwrites the current configuration)",
                                          key=f"ck_restore_{ver_no}")
        with r2:
            restore_btn = st.button(f"↩️ Roll back to v{ver_no:03d}", key=f"btn_restore_{ver_no}",
                                    disabled=not confirm_restore)
        if restore_btn and confirm_restore:
            tdata_now = load_trades(ver_profile)
            restored = restore_version(
                ver_profile, ver_no,
                transform=(lambda hs: reconcile_with_trades(hs, tdata_now["trades"]))
                if tdata_now["trades"] else None,
            )
            if restored is None:
                st.error("This version snapshot no longer exists; nothing changed")
            else:
                st.toast(f"✅ Rolled back to v{ver_no:03d} ({len(restored)} holdings); "
                         "quantities were reconciled with the trade log. The rollback itself is saved as a new version, so you can revert again")
                switch_profile(ver_profile)


def _render_split_watch(quotes: dict) -> None:
    """Split health check: warn about suspected splits the stats page did not report (warn only, never book).

    It sits above the four tabs rather than inside Trades because it changes the cost basis:
    whoever reads P&L in Holdings should see that caveat there, not discover it after switching tab.
    """
    today = date.today().isoformat()
    try:
        obs = swatch.load_obs()
        suspects = swatch.detect(quotes, {}, obs, today)
        swatch.save_obs(swatch.record(quotes, obs, today))
    except Exception:
        return          # a failed check must never block the page: it is advice, not a data path
    if not suspects:
        return
    detail = "; ".join(f"**{x['code']}** ({x['note']})" for x in suspects)
    st.warning(
        f"Possible stock split that the statistics page does not report: {detail}. "
        "The app will not adjust cost basis by itself - check it on the 🧾 Trades tab and use "
        "Apply split adjustment, otherwise historical cost and unrealized P&L stay on an unadjusted basis."
    )


def render_manage_page(quotes: dict, total_value: float, total_target: float,
                       n_holdings: int) -> None:
    """💼 股票管理：组合管理常驻顶部，下面四个 Tab 分开管持仓、交易、导入导出、历史。"""
    page_banner("💼 Portfolio",
                "Choose the portfolio first; holdings, trades, import/export and history each have their own tab")

    _render_portfolio_bar()
    if is_empty_portfolio():
        st.info("This portfolio is empty: add tickers in the Holdings tab, or bulk import "
                "from Import / Export. To see the full layout first, load the demo "
                "portfolio (sample data, never written automatically).")
        if demo_button("manage_demo"):
            st.rerun()
    _render_metrics(total_value, total_target, n_holdings)
    missing = [h["code"] for h in st.session_state.portfolio if h["code"] not in quotes]
    if missing:
        if not quotes:
            st.error("No price is available from the quote endpoint, so market value, weights and unrealized P&L cannot be computed reliably. "
                     "Click Refresh quotes in the sidebar to retry.")
        else:
            st.warning(f"{len(missing)} holdings have no latest quote ({', '.join(missing)}); "
                       "market value, actual weights and unrealized P&L only cover priced holdings, so values will be low.")

    _render_split_watch(quotes)

    st.markdown("---")
    tab_hold, tab_trade, tab_io, tab_hist = st.tabs(
        ["📋 Holdings", "🧾 Trades", "📥 Import / Export", "🕘 Activity Timeline"])
    with tab_hold:
        _render_holdings_tab(quotes, total_value)
    with tab_trade:
        render_trades_section(quotes)
    with tab_io:
        _render_import_tab(quotes)
    with tab_hist:
        _render_timeline_tab(quotes)
