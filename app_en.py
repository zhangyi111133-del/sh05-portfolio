# -*- coding: utf-8 -*-
"""
投资组合监控与再平衡系统 —— 入口（只做页面配置、会话状态、导航与路由）

页面实现已拆到 views/ 包，本文件不再包含任何页面内容：
- views/common.py  : 页面常量、组合切换 / 跳转 / 自动保存 / 金额格式
- views/home.py    : 🏠 首页
- views/manage.py  : 💼 股票管理（持仓 / 交易 / 导入导出 / 操作时间线 四个 Tab）
- views/library.py : 🔎 常见股票代码
- views/analysis.py: 📊 我的分析
- views/snapshot.py: 📘 持仓速览
- views/trend.py   : 📈 当日走势
- views/change.py  : 📄 基本面变化
- views/advisor.py : 🤖 智能顾问

数据与业务模块：
- data_feed.py / technical.py / fundamentals.py / change_report.py / rebalance.py
- transactions.py（交易流水与成本盈亏）/ timeline.py（操作时间线）/ portfolio_ops.py
- storage.py（配置、版本、流水、建议的持久化）/ csv_import.py / stock_library.py / warm.py（启动预热）
- ui.py（CSS 与组件）/ sources.py（数据来源面板）

启动：streamlit run 雏形1.py
"""
import streamlit as st

import auth
import fetch_log
import warm
from data_feed import cleanup_caches, fetch_quotes
from views.common import (PAGES, PAGE_ADVISOR, PAGE_ANALYSIS, PAGE_CHANGE,
                          PAGE_HOME, PAGE_LIB, PAGE_MANAGE, PAGE_SNAPSHOT,
                          PAGE_TREND, auto_result_text, auto_sync_dividends,
                          last_refresh_text, note_refresh)
from views.advisor import render_advisor_page
from views.analysis import render_analysis_page
from views.change import render_change_page
from views.home import render_home_page
from views.library import render_library_page
from views.manage import render_manage_page
from views.snapshot import render_snapshot_page
from views.trend import render_trend_page
from rebalance import compute_summary
from sources import render_fetch_log_panel, render_sidebar_panel
from storage import get_last_used, load_profile
from ui import inject_global_css, render_footer, sb_header

# ===================== 页面配置 =====================
st.set_page_config(page_title="Portfolio Monitoring and Rebalancing System",
                   layout="wide",
                   page_icon="📈")

# ===================== 全局样式（CSS + 背景图） =====================
inject_global_css()

# ===================== account gate =====================
# Local file mode (no database) passes straight through: single-user development and the
# existing test suite are untouched. With Neon attached, sign-in is enforced and every
# account's data is isolated by user_id.
# This must run before session-state initialisation, because get_last_used / load_profile
# below already read data for the current account.
auth.require_login()

# ===================== 会话状态初始化 =====================
if "page" not in st.session_state:
    st.session_state.page = PAGE_HOME
if "nav_epoch" not in st.session_state:
    # 每次切页递增，让侧边栏导航 radio 以新 key 重建，前端高亮强制跟随当前页
    st.session_state.nav_epoch = 0
if "edit_epoch" not in st.session_state:
    # 持仓编辑表保存成功后递增，让 data_editor 换新 key，避免「删除」勾选态残留
    st.session_state.edit_epoch = 0
if "active_profile" not in st.session_state:
    # 启动时自动恢复「上次使用的配置」，刷新页面无需重新添加股票
    st.session_state.active_profile = get_last_used()
if "portfolio" not in st.session_state:
    st.session_state.portfolio = load_profile(st.session_state.active_profile)
if "last_refresh_ts" not in st.session_state:
    st.session_state.last_refresh_ts = None
if "last_refresh_note" not in st.session_state:
    st.session_state.last_refresh_note = ""   # 触发来源（手动刷新 / CSV 导入后 / 添加股票后）

# ===================== 启动维护（每次会话一次） =====================
# 1) 清掉超期取数日志（保留 14 天）；2) 按文件数 / 总容量回收 K 线与财报缓存。
# 两件事都只做本地文件操作，不产生网络请求，失败静默。
if not st.session_state.get("_startup_maintenance"):
    st.session_state._startup_maintenance = True
    try:
        fetch_log.prune()
    except Exception:
        pass
    try:
        st.session_state.cache_report = cleanup_caches()
    except Exception:
        st.session_state.cache_report = {}

# ===================== 分红自动入账（每个会话、每天一次） =====================
# 已到账的分红不再需要用户点确认：入口先跑一遍，只有「已到账且未入账」的才写入账本，
# 判重靠账本本身（同一笔重复跑不会写第二条）。失败只影响这一条提示，不挡页面。
# DIVIDEND_AUTO_DISABLE=1 可整体关掉（测试与演示用）。
_dv_auto_result = {}
if st.session_state.portfolio:
    try:
        _dv_auto_result = auto_sync_dividends(st.session_state.active_profile)
    except Exception:
        _dv_auto_result = {"status": "error"}

# ===================== 数据预热（后台线程） =====================
# 打开程序就在后台把八页要用的数据读进磁盘缓存：行情 → 日线 → 财报 → 估值，
# 页面再进来时读本地文件，不用每个页面第一次都自己等一轮网络。
# 线程内不碰 st.session_state，进度写在 warm.status()，由侧边栏显示；
# 预热全程吞异常，失败不影响任何页面（页面自己的回源逻辑不变）。
if st.session_state.portfolio:
    warm.start(list(st.session_state.portfolio))

# ===================== 侧边栏（功能导航 + 全局控制） =====================
with st.sidebar:
    sb_header("🧭 Navigation")
    nav_sel = st.radio(
        "Navigation", PAGES,
        index=PAGES.index(st.session_state.page),
        key=f"page_nav_{st.session_state.nav_epoch}",
        label_visibility="collapsed",
    )
    if nav_sel != st.session_state.page:
        st.session_state.page = nav_sel
        st.session_state.nav_epoch += 1
        st.rerun()

    st.divider()

    refresh_btn = st.button("🔄 Refresh Quotes")
    if refresh_btn:
        fetch_quotes.clear()  # 手动刷新时清空缓存强制重新拉取
        note_refresh("manual refresh")
        st.rerun()  # 本次脚本已用旧缓存渲染，rerun 后用新行情重绘

    st.caption(f"Last refresh: {last_refresh_text()}")
    _dv_text = auto_result_text(_dv_auto_result)
    if _dv_text:
        _up = (_dv_auto_result or {}).get("upcoming") or []
        if _up:
            _dv_text += f"; {len(_up)} pending (next {_up[0]['pay_date']})"
        st.caption("💵 Dividends: " + _dv_text)
    _ws = warm.status()
    if _ws.get("running"):
        st.caption(f"⏳ Preloading data {_ws['done']}/{_ws['total']}: {_ws['phase']}")
    elif _ws.get("finished_at"):
        st.caption(f"✅ Data ready ({_ws['finished_at']}"
                   + (f", {_ws['failed']} items failed" if _ws.get("failed") else "") + ")")

    st.divider()
    # 数据来源与优先级：任何页面都能展开核对「这个数是谁给的、第几层」
    render_sidebar_panel()
    # 本次运行实际取数记录：哪个接口成功/失败/走了缓存，失败原因是什么
    render_fetch_log_panel()
    # account block: current email + sign out (hidden in local single-user mode)
    auth.account_panel()

# ===================== 拉取持仓行情（按页面按需拉取） =====================
# 只有需要行情概览的页面才拉取全量行情，避免轻量页面因网络阻塞造成旧页面残留。
codes = [h["code"] for h in st.session_state.portfolio]
_QUOTE_PAGES = (PAGE_HOME, PAGE_MANAGE, PAGE_TREND, PAGE_ANALYSIS)
if st.session_state.page in _QUOTE_PAGES:
    if codes:
        # Cold-start hint: while the background preload is still running the first
        # screen waits on a network round (about 20–30 s). Show an explicit loading
        # state so the user does not read an empty page as a frozen app; the
        # placeholder is cleared as soon as the data arrives.
        if warm.status().get("running"):
            _hint = st.empty()
            _hint.info("⏳ First launch is loading quotes and history (about 20–30 s); "
                       "figures may stay empty until it finishes, then the page refreshes automatically.")
            quotes = fetch_quotes(codes)
            _hint.empty()
        else:
            quotes = fetch_quotes(codes)
    else:
        quotes = {}
    total_value, total_target, n_holdings = compute_summary(st.session_state.portfolio, quotes)
    n_with_quote = sum(1 for h in st.session_state.portfolio if h["code"] in quotes)
else:
    quotes = {}
    total_value, total_target, n_holdings = 0.0, 0.0, len(st.session_state.portfolio)
    n_with_quote = 0

# ===================== 页面路由 =====================
if st.session_state.page == PAGE_MANAGE:
    render_manage_page(quotes, total_value, total_target, n_holdings)
elif st.session_state.page == PAGE_TREND:
    render_trend_page(quotes)
elif st.session_state.page == PAGE_LIB:
    render_library_page()
elif st.session_state.page == PAGE_ANALYSIS:
    render_analysis_page()
elif st.session_state.page == PAGE_SNAPSHOT:
    render_snapshot_page()
elif st.session_state.page == PAGE_CHANGE:
    render_change_page()
elif st.session_state.page == PAGE_ADVISOR:
    render_advisor_page()
else:
    render_home_page(total_value, total_target, n_holdings, n_with_quote, quotes)

# ===================== 页脚 =====================
render_footer()
