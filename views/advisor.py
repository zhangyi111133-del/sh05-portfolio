# -*- coding: utf-8 -*-
"""🤖 智能顾问：新手模板 / 持仓解读 / 调仓推演 / 自由问答。"""
import re
from collections import defaultdict

import pandas as pd
import streamlit as st

import advisor
from data_feed import fetch_histories, fetch_quotes
from views.common import autosave_portfolio
from rebalance import build_rebalance_report, compute_summary, simulate_rebalance
from stock_library import COMMON_US_STOCKS, get_stock_name
from ui import metric_card, page_banner, sec_title


def _advisor_lib_desc() -> str:
    """把内置代码库压缩成「板块 -> 代表代码」文本，供顾问生成配置方案参考。"""
    by_group = defaultdict(list)
    for s in COMMON_US_STOCKS:
        by_group[s["group"]].append(f"{s['code']}({s['name']})")
    lines = [f"[{g}] " + ", ".join(items[:8]) for g, items in by_group.items()]
    return "\n".join(lines)


def _advisor_holdings_desc() -> str:
    """当前组合持仓摘要文本（供顾问解读与问答参考）。"""
    codes = [h["code"] for h in st.session_state.portfolio]
    if not codes:
        return "(Portfolio is empty)"
    q = fetch_quotes(codes)
    total, _, _ = compute_summary(st.session_state.portfolio, q)
    lines = []
    for h in st.session_state.portfolio:
        info = q.get(h["code"], {})
        if info:
            pct = (info["price"] * h["quantity"] / total * 100) if total > 0 else 0.0
            lines.append(f"- {get_stock_name(h['code'])}({h['code']}) latest ${info['price']:.2f}, "
                         f"quantity {h['quantity']:g}, target {h['target_weight']}%, actual {pct:.1f}%")
        else:
            lines.append(f"- {h['code']} (quote unavailable), quantity {h['quantity']:g}, "
                         f"target {h['target_weight']}%")
    return "\n".join(lines)


def _apply_template(rows: list, budget: float) -> None:
    """把模板行应用到当前组合：按基准市值 × 占比 ÷ 最新价折算数量后替换持仓。"""
    codes = [r["code"] for r in rows]
    q = fetch_quotes(codes)
    new_portfolio = []
    missing = []
    for r in rows:
        info = q.get(r["code"])
        if info and info["price"] > 0:
            qty = round(budget * r["target_weight"] / 100 / info["price"], 2)
            if qty > 0:
                new_portfolio.append({"code": r["code"], "quantity": qty,
                                      "target_weight": r["target_weight"]})
        else:
            missing.append(r["code"])
    if not new_portfolio:
        st.error("No usable asset could be read from the template (quote failure or invalid weights). Add holdings manually on the Portfolio page.")
        return
    st.session_state.portfolio = new_portfolio
    autosave_portfolio("apply advisor allocation template")
    fetch_quotes.clear()
    st.toast(f"✅ Template applied: {len(new_portfolio)} assets"
             + (f" ({len(missing)} skipped because no quote was available)" if missing else ""))
    st.rerun()


# 机器识别行：整行只由「代码|占比」token 组成（模型按提示词输出的系统识别段）
_MACHINE_LINE_RE = re.compile(r"^\s*(?:[A-Z]{1,6}\s*\|\s*\d+(?:\.\d+)?\s*%?\s*)+$")


def _strip_template_machine_lines(content: str) -> str:
    """把正文中的「纯 代码|占比」机器识别行剥离，只留给人看的正文。"""
    lines = (content or "").splitlines()
    return "\n".join(ln for ln in lines if not _MACHINE_LINE_RE.match(ln))


def _template_apply_ui(rows: list) -> None:
    """Tab1 一键应用区：基准市值输入 + 确认勾选 + 应用按钮。

    独立成函数以便「刚生成完」与「历史结果展示」两种时机复用，
    保证流式生成完成的当轮就能直接一键应用。
    """
    st.markdown("---")
    budget = st.number_input("Base portfolio value for one-click apply (USD)",
                             min_value=100.0, max_value=1000000.0, value=10000.0,
                             step=1000.0, key="advisor_budget")
    apply_ok = st.checkbox("Confirm replacing the current portfolio with this template", key="ck_apply_template")
    st.caption(f"{len(rows)} assets recognised: {', '.join(r['code'] for r in rows)} · "
               "Quantity is based on base value × weight ÷ latest price and can be adjusted on the Portfolio page.")
    if st.button("✅ Apply to current portfolio", key="btn_apply_template") and apply_ok:
        _apply_template(rows, budget)


def render_advisor_template(cfg: dict) -> None:
    """Tab1：新手模板配置推荐 + 一键应用（流式输出，加载完成前逐字显示）。"""
    sec_title("🛠️ Beginner Allocation Template")
    style = st.radio("Investment style", ["Conservative", "Balanced", "Growth"], horizontal=True,
                     key="advisor_style")
    just_generated = False  # 本次 run 内刚流式生成过，正文已在气泡中显示，历史区不再重复
    if st.button(f"🤖 Generate a {style} allocation", key="btn_advisor_template"):
        msgs = advisor.build_template_messages(style, _advisor_lib_desc())
        try:
            with st.chat_message("assistant"):
                content = st.write_stream(advisor.call_chat_stream(msgs, cfg))
            st.session_state.advisor_template = content
            just_generated = True
            # 不 rerun：与其他 Tab 一致，流式内容直接保留在气泡中，
            # 下方立即渲染一键应用区（识别行随正文显示在气泡末尾）
        except Exception as e:
            st.error(str(e))
    if "advisor_template" in st.session_state:
        raw = st.session_state["advisor_template"]
        if not just_generated:
            display = _strip_template_machine_lines(raw)
            if display.strip():
                st.markdown(display)
        rows = advisor.parse_template_rows(raw)
        if rows:
            _template_apply_ui(rows)


def render_advisor_holdings(cfg: dict) -> None:
    """Tab2：持仓通俗解读（流式输出）。"""
    sec_title("🔍 Holdings Explained")
    if not st.session_state.portfolio:
        st.info("The portfolio is empty. Add holdings on the 💼 Portfolio page first.")
        return
    just_generated = False
    if st.button("🤖 Explain current holdings", key="btn_advisor_holdings"):
        msgs = advisor.build_holdings_messages(_advisor_holdings_desc())
        try:
            with st.chat_message("assistant"):
                content = st.write_stream(advisor.call_chat_stream(msgs, cfg))
            st.session_state.advisor_holdings = content
            just_generated = True
        except Exception as e:
            st.error(str(e))
    if "advisor_holdings" in st.session_state and not just_generated:
        st.markdown(st.session_state["advisor_holdings"])


def _advisor_sim_text(sim: dict) -> str:
    """把推演结果整理成给模型的纯文本（数字全部来自 rebalance.simulate_rebalance）。"""
    s = sim["summary"]
    if s["Net (USD)"] > 0:
        cash = f"Net +${s['Net (USD)']:,.2f} (this much extra cash is still needed for whole shares)"
    elif s["Net (USD)"] < 0:
        cash = f"Net -${-s['Net (USD)']:,.2f} (sale proceeds exceed purchases; the rest is cash left over)"
    else:
        cash = "Net $0.00 (buys and sells offset; no extra cash needed)"
    lines = [
        f"Portfolio value: before ${s['Old Market Value (USD)']:,.2f} → after ${s['New Market Value (USD)']:,.2f}",
        f"Buy ${s['Buy (USD)']:,.2f}, sell ${s['Sell (USD)']:,.2f}; {cash}",
        f"Execution: {s['Executed Count']} executed, {s['Skipped Count']} skipped because they were under 1 share; "
        f"{s['Still Off Target']} still off target"
        + (f"; largest residual gap {s['Max Residual Gap %']:+.2f}% ({s['Max Residual Ticker']})" if s["Max Residual Ticker"] else ""),
        "Per holding (target → post-trade weight → post-trade gap → status):",
    ]
    for r in sim["rows"]:
        lines.append(
            f"- {r['Name']}({r['Ticker']}): {r['Action']} {int(r['Share Change']):+d} shares, "
            f"target {r['Target %']:.1f}%, weight {r['Old %']:.2f}% → {r['New %']:.2f}%, "
            f"post-trade gap {r['Post-trade Gap %']:+.2f}% ({r['Post-trade Status']}) — {r['Note']}"
        )
    return "\n".join(lines)


def render_advisor_rebalance(cfg: dict) -> None:
    """Tab3：调仓推演（2026-11-11 改版）。

    改版动机：原版只是把规则引擎的检测结果交给模型用大白话复述一遍，信息量与
    「我的分析」页的建议表完全相同；自由问答里问一句「要不要调仓」也能得到同样的
    解释。改版后本页回答规则表回答不了的问题——真按建议动手之后组合变成什么样、
    钱够不够、还剩多少偏差（推演在 rebalance.simulate_rebalance 纯函数里算）。

    懒计算（2026-11-11 保留）：st.tabs 会让所有 Tab 内容每轮都执行，所以这里仍然
    点一次按钮才计算，结果存 session_state；持仓或行情变了会提示重新推演。
    """
    sec_title("📊 Rebalance Simulation")
    if not st.session_state.portfolio:
        st.info("The portfolio is empty. Add holdings on the 💼 Portfolio page first.")
        return

    params_desc = "Each stock has its own underweight gap and drawdown threshold (see Rule Parameters on the Analysis page)."
    st.caption("Simulates the portfolio after acting on the rule engine's advice: whole reference shares only, "
               "all sale proceeds fund purchases, no new cash, so whole-share rounding leaves a residual gap. "
               "It uses the same rebalance.simulate_rebalance as the Analysis page, so the numbers agree; the AI only explains them.")

    # 持仓指纹：结果只对当时的持仓有效，持仓变了提示重算（不自动失效）
    fp = "|".join(f"{h['code']}:{h['quantity']}:{h['target_weight']}"
                  for h in st.session_state.portfolio)
    sim = st.session_state.get("advisor_sim")
    detection_text = st.session_state.get("advisor_detection", "")
    stale = bool(sim) and st.session_state.get("advisor_detection_fp") != fp

    btn_label = "🔄 Re-run simulation" if sim else "🔍 Calculate and simulate"
    if st.button(btn_label, key="btn_advisor_detect",
                 help="Compute gaps and drawdowns live with the rule engine and simulate the post-trade portfolio; "
                      "the result stays on this page and is not recomputed when switching tabs"):
        codes = [h["code"] for h in st.session_state.portfolio]
        quotes = fetch_quotes(codes)
        hist_map = fetch_histories(codes)   # 与「我的分析」页同一份并行拉取实现
        report = build_rebalance_report(st.session_state.portfolio, quotes, hist_map)
        sim = simulate_rebalance(st.session_state.portfolio, quotes, report)
        # 原始检测结果保留一份（折叠展示，便于核对推演输入是否一致）
        lines = []
        for r in report["rows"]:
            lines.append(f"- {r['Name']}({r['Ticker']}): actual {r['Actual %']:.1f}%, "
                         f"target {r['Target %']}%, gap {r['Gap %']:+.1f}% ({r['Status']}); "
                         f"drawdown from the 3-month high {r['Drawdown %']} ({r['Trigger']})")
        st.session_state.advisor_detection = "\n".join(lines)
        st.session_state.advisor_sim = sim
        st.session_state.advisor_detection_fp = fp
        detection_text = st.session_state.advisor_detection
        stale = False

    if not sim:
        st.info("Click the button above. It does not run automatically, because loading all price history and the rule engine "
                "would make even a simple question wait several seconds.")
        return
    if stale:
        st.caption("⚠️ Holdings changed since the last simulation; the result shown is stale. Re-run the simulation.")

    s = sim["summary"]
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.markdown(metric_card("Post-trade value", f"${s['New Market Value (USD)']:,.0f}",
                                f"Before ${s['Old Market Value (USD)']:,.0f}"), unsafe_allow_html=True)
    with c2:
        if s["Net (USD)"] > 0:
            st.markdown(metric_card("Extra cash needed", f"${s['Net (USD)']:,.0f}",
                                    f"Buy ${s['Buy (USD)']:,.0f} · sell ${s['Sell (USD)']:,.0f}",
                                    "gold"), unsafe_allow_html=True)
        else:
            st.markdown(metric_card("Cash left over", f"${-s['Net (USD)']:,.0f}",
                                    f"Buy ${s['Buy (USD)']:,.0f} · sell ${s['Sell (USD)']:,.0f}",
                                    "green"), unsafe_allow_html=True)
    with c3:
        st.markdown(metric_card("Trades executed", f"{s['Executed Count']}",
                                f"{s['Skipped Count']} skipped (under 1 share)"), unsafe_allow_html=True)
    with c4:
        note = f"Largest residual {s['Max Residual Gap %']:+.2f}%"
        if s["Max Residual Ticker"]:
            note += f" ({s['Max Residual Ticker']})"
        st.markdown(metric_card("Still off target", f"{s['Still Off Target']}", note,
                                "green" if s["Still Off Target"] == 0 else "red"),
                    unsafe_allow_html=True)

    sim_df = pd.DataFrame(sim["rows"])
    st.dataframe(sim_df, width="stretch", hide_index=True, key="advisor_sim_table")

    with st.expander("📋 Raw detection result (simulation input, same rule engine)"):
        st.code(detection_text, language=None)

    just_generated = False
    if st.button("🤖 Explain this rebalance", key="btn_advisor_rebalance",
                 help="Have the advisor explain the post-trade shape, whether more cash is needed, and how to handle residual gaps"):
        msgs = advisor.build_rebalance_sim_messages(_advisor_sim_text(sim), params_desc)
        try:
            with st.chat_message("assistant"):
                content = st.write_stream(advisor.call_chat_stream(msgs, cfg))
            st.session_state.advisor_rebalance = content
            just_generated = True
        except Exception as e:
            st.error(str(e))
    if "advisor_rebalance" in st.session_state and not just_generated:
        st.markdown(st.session_state["advisor_rebalance"])


def _advisor_live_quote(text: str) -> str:
    """从提问中提取股票代码并抓取实时行情，组装成「实时行情快照」文本供顾问参考。

    提取不到代码或行情获取失败时返回空串（顾问按普通方式回答）。
    """
    code = advisor.extract_ticker(text)
    if not code:
        return ""
    q = fetch_quotes([code])
    info = q.get(code)
    if not info:
        return ""
    ts = info.get("time", "just fetched")
    chg = info["change"]
    pct = info["change_pct"]
    trend = "up" if chg > 0 else ("down" if chg < 0 else "flat")
    return (f"{get_stock_name(code)}({code}): latest ${info['price']:.2f}, "
            f"{trend} {chg:+.2f} ({pct:+.2f}%) vs previous close, "
            f"today's range ${info['low']:.2f} ~ ${info['high']:.2f}, "
            f"fetched at {ts}.\n")


def _advisor_quote_tool(name: str, args: dict) -> dict:
    """工具执行器：get_realtime_quote —— 抓取指定美股/ETF 实时行情。"""
    if name != "get_realtime_quote":
        return {"ok": False, "error": f"Unknown tool: {name}"}
    code = str(args.get("code", "")).strip().upper()
    if not code:
        return {"ok": False, "error": "Missing ticker argument"}
    q = fetch_quotes([code])
    info = q.get(code)
    if not info:
        return {"ok": False,
                "error": f"No live quote for {code} (invalid ticker or quote service unavailable); "
                         "tell the user honestly that live data is unavailable."}
    return {
        "ok": True,
        "code": code,
        "name": get_stock_name(code),
        "price": info["price"],
        "change": info["change"],
        "change_pct": info["change_pct"],
        "high": info["high"],
        "low": info["low"],
        "currency": info.get("currency", ""),
        "time": info.get("time", ""),
        "note": "These are live quotes from the system; price answers must use them.",
    }


def render_advisor_chat(cfg: dict) -> None:
    """Tab4：自由问答（多轮对话，模型可自主调用实时行情工具）。"""
    sec_title("💬 Open Q&A")
    if "advisor_history" not in st.session_state:
        st.session_state.advisor_history = []
    for msg in st.session_state.advisor_history:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
    prompt = st.chat_input("Ask the advisor, e.g. 'What suits a beginner?' or 'How is AAPL doing?'")
    if prompt:
        st.session_state.advisor_history.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        live = _advisor_live_quote(prompt)
        msgs = advisor.build_chat_messages(st.session_state.advisor_history,
                                           _advisor_holdings_desc(), live)
        with st.chat_message("assistant"):
            try:
                reply = st.write_stream(advisor.call_chat_tools_stream(
                    msgs, cfg, [advisor.REALTIME_QUOTE_TOOL], _advisor_quote_tool))
            except Exception as e:
                st.error(str(e))
                reply = ""
        if reply:
            st.session_state.advisor_history.append({"role": "assistant", "content": reply})
    if st.session_state.advisor_history and st.button("🗑️ Clear conversation", key="btn_advisor_clear"):
        st.session_state.advisor_history = []
        st.rerun()


def render_advisor_page() -> None:
    """🤖 智能顾问：AI 投资顾问（新手配置推荐 / 持仓解读 / 调仓推演 / 自由问答）。

    配置方式：环境变量注入（ARK_API_KEY），页面不显示任何 Key 输入框。
    """
    page_banner("🤖 AI Advisor",
                "AI investment advisor: beginner allocation, plain-English holdings review, rebalance simulation and open Q&A (Ark LLM)")

    cfg = advisor.load_config()
    if not advisor.is_configured(cfg):
        st.info("No advisor API key found. Set the **ARK_API_KEY** environment variable and restart the app "
                "(for example, run `setx ARK_API_KEY \"your-key\"` in PowerShell, then restart).")
        return

    st.caption(f"Advisor ready · model: **{cfg.get('model') or advisor.DEFAULT_MODEL}** "
               "(set ARK_MODEL to switch models)")

    tab1, tab2, tab3, tab4 = st.tabs(["🛠️ Beginner Template", "🔍 Holdings Review", "📊 Rebalance Simulation", "💬 Open Q&A"])
    with tab1:
        render_advisor_template(cfg)
    with tab2:
        render_advisor_holdings(cfg)
    with tab3:
        render_advisor_rebalance(cfg)
    with tab4:
        render_advisor_chat(cfg)
