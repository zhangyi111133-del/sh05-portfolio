# -*- coding: utf-8 -*-
"""页面共用件：页面常量、配置切换、跳转、保存、金额格式。

这些函数原先写在 雏形1.py 顶部，被多个页面调用；拆包后集中放这里，
页面模块只依赖本模块与各自的数据/计算模块，不再互相 import。
"""
import os
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import streamlit as st

from data_feed import fetch_quotes
from storage import (DEFAULT_NAME, list_profiles, load_profile, load_trades,
                     save_profile, save_trades, set_last_used)

# ===================== 页面常量 =====================
# Order follows the user task flow: build (Portfolio / Library) -> decide (Analysis)
# -> evidence (Snapshot / Trends / Fundamental Changes) -> ask (Advisor)
PAGES = ["🏠 Home", "💼 Portfolio", "🔎 Ticker Library", "📊 Analysis",
         "📘 Snapshot", "📈 Trends", "📄 Fundamental Changes", "🤖 AI Advisor"]
(PAGE_HOME, PAGE_MANAGE, PAGE_LIB, PAGE_ANALYSIS,
 PAGE_SNAPSHOT, PAGE_TREND, PAGE_CHANGE, PAGE_ADVISOR) = PAGES


def autosave_portfolio(message: str = "") -> None:
    """持仓变更后立即落盘到当前配置，并给这一版快照留下可读说明。

    说明会显示在「🕘 操作时间线」的配置快照行与版本历史的「说明」列；
    不传时写入空串，界面回退为「—」。
    """
    save_profile(st.session_state.active_profile, st.session_state.portfolio,
                 version_message=message)


def goto(page_name: str) -> None:
    """跳转到指定页面：更新 page 并递增 nav_epoch（导航 radio 换新 key 重建）。"""
    st.session_state.page = page_name
    st.session_state.nav_epoch += 1
    st.rerun()


def note_refresh(note: str = "") -> None:
    """记录「刚刚刷新过行情」：写时间戳 + 触发来源，展示文案由 last_refresh_text 拼。"""
    st.session_state.last_refresh_ts = time.time()
    st.session_state.last_refresh_note = note


def last_refresh_text() -> str:
    """把刷新时间戳格式化成侧边栏文案；从未刷新时返回「尚未刷新」。"""
    ts = st.session_state.get("last_refresh_ts")
    if not ts:
        return "not refreshed yet"
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    note = st.session_state.get("last_refresh_note") or ""
    return f"{stamp} ({note})" if note else stamp


ET_TZ = "America/New_York"


def quote_stamp(quotes: dict) -> str:
    """Stamp the quote time in US Eastern time: Data as of 2026-12-09 16:00 (ET).

    Tencent's US feed already reports field[30] in Eastern time (close 16:00:0x), so
    it is shown as-is. When that date is not today's date in New York, the label adds
    "not today" so a previous close is never mistaken for a live price. Returns an
    empty string when no time field exists, and callers then skip the line.
    """
    times = [str((q or {}).get("time") or "") for q in (quotes or {}).values()]
    times = [t for t in times if t]
    if not times:
        return ""
    latest = max(times)[:16]                      # 'YYYY-MM-DD HH:MM'
    try:
        et_today = datetime.now(ZoneInfo(ET_TZ)).strftime("%Y-%m-%d")
    except Exception:
        et_today = ""
    stale = bool(et_today) and not latest.startswith(et_today)
    return f"Data as of {latest} (ET{', not today' if stale else ''})"


def profile_selector(key: str, label: str, follow_active: bool = True) -> str:
    """组合下拉框（股票管理 / 持仓速览 / 我的分析 三处共用）。

    统一了三件事，避免每页各写一遍还写得不一样：
    1. 失效 key 清理：组合被删除或改名后，控件里存的值已不在 options 里，先删掉；
    2. index 定位：首次渲染（或刚被删除重置）时，默认跳到当前 active_profile，
       而不是落到列表第一个空组合上；
    3. 控件 key 由调用方指定，三页各自独立记忆，互不干扰。

    follow_active=False 表示「只读浏览」页（速览 / 分析 / 基本面变化等）：仍默认指向当前组合，
    但返回值仅供本页查看，不切换 active_profile。
    """
    profiles = list_profiles()
    if key in st.session_state and st.session_state[key] not in profiles:
        del st.session_state[key]

    default_idx = 0
    if follow_active:
        active = st.session_state.active_profile
        if active in profiles:
            default_idx = profiles.index(active)
    # 注意：控件状态已存在时 Streamlit 会忽略 index（状态优先），传 index 是安全的；
    # 它只在「第一次渲染 / key 刚被删掉」时生效，这正是我们要的默认定位。
    return st.selectbox(label, options=profiles, index=default_idx, key=key)


def switch_profile(name: str) -> None:
    """切换当前组合（股票管理页 / 删除组合后自动切换 共用）。

    顺序固定：写 active_profile → 载入持仓 → 记 last_used → 清行情缓存 →
    重建下拉框状态 → 重跑。任何一处漏掉都会留下「下拉框显示的组合 ≠ 实际操作的组合」
    或「行情还是上一个组合的」这类错位。
    """
    st.session_state.active_profile = name
    st.session_state.portfolio = load_profile(name)
    set_last_used(name)
    fetch_quotes.clear()                       # 持仓代码变了，行情/市值需重算
    if "profile_selector" in st.session_state:
        del st.session_state["profile_selector"]   # 下一轮 index 定位到新配置
    # 成交价预填是跟着组合里的代码走的，切组合后必须重新按新行情预填
    for _k in ("_tr_price_for", "_tr_price_dirty"):
        st.session_state.pop(_k, None)
    st.rerun()


# ===================== empty portfolio: guidance + demo data =====================
# A new account starts with no holdings: an account should only hold the user's
# own positions, never a pre-filled sample with a fictitious market value.
DEMO_LABEL = "📦 Load demo portfolio (6 US tickers, sample data)"


def is_empty_portfolio() -> bool:
    """True when the current portfolio has no holdings and no trade log.

    A trade log means real activity, so a demo portfolio must not be loaded there.
    """
    if st.session_state.get("portfolio"):
        return False
    try:
        trades = load_trades(st.session_state.active_profile)["trades"]
    except Exception:
        trades = []
    return not trades


def ensure_cost_after_import(profile: str = "", portfolio: list = None,
                            prices: dict = None) -> dict:
    """Create the cost basis after importing holdings (no trade log → opening buy).

    Demo load, CSV import and any future import entry point all go through here,
    so there is exactly one convention: cost = the purchase price the user gave
    (prices), otherwise the latest available price at import time. The notice is
    kept in session state so pages can show it after reruns.
    """
    import opening_cost

    name = profile or st.session_state.active_profile
    try:
        result = opening_cost.ensure_opening_cost(name, portfolio, prices=prices)
    except Exception as exc:                     # network/storage failure must not block the import
        result = {"added": [], "missing": [], "stamps": {}, "on_date": "", "error": str(exc)}
    notice = opening_cost.cost_notice(result)
    st.session_state["_import_cost_notice"] = notice
    return result


def load_demo_into_current(profile: str = "") -> bool:
    """Write the demo holdings into the current portfolio and refresh the session."""
    import auth

    name = profile or st.session_state.active_profile
    st.session_state.pop("_import_cost_notice", None)
    if not auth.load_demo_portfolio(name):
        return False
    st.session_state.portfolio = auth.demo_holdings()
    fetch_quotes.clear()                       # codes changed, quotes must be recomputed
    st.session_state.pop("_tr_price_for", None)
    st.session_state.pop("_tr_price_dirty", None)
    return True


def demo_button(key: str, label: str = "") -> bool:
    """Show the "Load demo portfolio" button only while the portfolio is empty."""
    if not is_empty_portfolio():
        return False
    if st.button(label or DEMO_LABEL, key=key):
        if load_demo_into_current():
            note_refresh("demo portfolio loaded")
            notice = st.session_state.get("_import_cost_notice") or ""
            if notice:
                st.toast(notice)
            return True
        st.warning("The bundled sample portfolio file is missing; nothing was loaded.")
    return False


def fmt_money(v, signed: bool = True) -> str:
    """美元金额展示；None → 破折号，避免把「没有成本」显示成 0。"""
    if v is None:
        return "—"
    if abs(v) < 0.005:
        return "$0.00"
    return f"${v:+,.2f}" if signed else f"${v:,.2f}"


# ===================== dividends: automatic booking =====================
# A pay date is a fact, so there is no reason to ask the user to click anything: the
# app checks once a day on entry, books only what has actually been paid (status
# "pending" inside the dividends module), and dedupes against the ledger so a second
# run writes nothing. DIVIDEND_AUTO_DISABLE=1 is the kill switch for tests and demos.
AUTO_OFF_ENV = "DIVIDEND_AUTO_DISABLE"


def auto_sync_dividends(profile: str, force: bool = False) -> dict:
    """Book paid-but-unbooked dividends for one portfolio (once per session per day).

    Only income records are written; holdings and trades are untouched. The pay-date
    gate, the pre-ex-date share count and the dedupe all live in dividends, so this
    function only does "read latest ledger -> fetch payouts -> write back". Any failure
    returns status=error so the caller can show a note and keep the page usable.

    Returns {"status": booked/none/off/error, "count", "gross", "notes", "upcoming"}.
    """
    import dividends as dv

    if os.environ.get(AUTO_OFF_ENV) == "1":
        return {"status": "off"}
    today = date.today().isoformat()
    key = f"_dv_auto_day::{profile}"
    cached = st.session_state.get("_dv_auto_result")
    if not force and cached is not None and st.session_state.get(key) == today:
        return cached
    try:
        data = load_trades(profile) or {}
    except Exception:
        return {"status": "error"}

    settings = dv.sync_settings(data)
    if not settings["enabled"]:
        result = {"status": "off"}
        st.session_state[key] = today
        st.session_state["_dv_auto_result"] = result
        return result

    codes = sorted({str(t.get("code") or "").strip().upper()
                    for t in data.get("trades") or [] if t.get("code")})
    histories, notes = dv.fetch_histories(codes) if codes else ({}, [])
    recs = dv.auto_book(data, codes, histories, settings["tax_rate"], today)
    if recs:
        data.setdefault("income", []).extend(recs)
        try:
            save_trades(profile, data)
        except Exception:
            return {"status": "error", "notes": notes}

    upcoming = [{"code": c["code"], "pay_date": c["pay_date"], "net": c["net"]}
                for c in dv.compute_candidates(data.get("trades") or [],
                                               data.get("income") or [], codes,
                                               histories, settings["tax_rate"], today)
                if c.get("status") == "upcoming"]
    result = {"status": "booked" if recs else "none",
              "count": len(recs),
              "gross": round(sum(float(r.get("gross") or 0) for r in recs), 2),
              "notes": notes,
              "upcoming": upcoming}
    st.session_state[key] = today
    st.session_state["_dv_auto_result"] = result
    return result


def auto_result_text(result: dict) -> str:
    """Compress the sync result into one displayable line ('' = nothing to say)."""
    status = (result or {}).get("status")
    if status == "booked":
        return (f"Auto-booked {(result or {}).get('count', 0)} dividend(s), "
                f"gross ${(result or {}).get('gross', 0):,.2f}")
    if status == "none":
        return "no paid dividends waiting to be booked"
    if status == "error":
        return "dividend sync failed; retry on the Portfolio page"
    return ""
