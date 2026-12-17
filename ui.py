# -*- coding: utf-8 -*-
"""
界面层 ui.py —— 视觉组件与 HTML 模板

职责：全局深色 CSS、背景图、Hero 横幅、指标卡/区块标题等 HTML 生成，
走势图（plotly）与持仓表的样式渲染。所有界面元素与单文件版本完全一致。

页面布局与交互（侧边栏、Tabs 结构、控件摆放）在入口雏形1.py 中组装。
"""
import base64
import os

import pandas as pd
import plotly.graph_objects as go
import streamlit as st


# ===================== 背景图 base64 =====================
def image_to_base64(rel_path: str) -> str:
    base = os.path.dirname(os.path.abspath(__file__))
    full = os.path.join(base, rel_path)
    with open(full, "rb") as f:
        return base64.b64encode(f.read()).decode()


bg_b64 = image_to_base64("assets/finance-bg.png")

# ===================== 全局深色专业 CSS =====================
CSS = """
<style>
/* ---------- 全局 ---------- */
html, body, [class*="css"] {
    font-family: 'Segoe UI', 'Helvetica Neue', Arial, sans-serif;
    color: #E8EAED;
}
.stApp {
    background: linear-gradient(160deg, #0B0E14 0%, #0F1522 55%, #0B0E14 100%);
    background-attachment: fixed;
}
.block-container { padding-top: 1.2rem; padding-bottom: 3rem; }

/* ---------- 隐藏 Streamlit 顶部工具栏 ----------
   header 一条（右上角 Deploy / ⋮ / 左侧 ☰）会占据页面顶部一行，全屏/最大化时
   在部分屏幕上显得顶部被遮。毕设演示不需要这些按钮，隐藏后页面直接从顶部开始。
   如需恢复：删掉下面两行 CSS 即可。 */
header[data-testid="stHeader"] { display: none; }
[data-testid="stAppViewContainer"] { padding-top: 0; }

/* ---------- 侧边栏 ---------- */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #0D1119 0%, #10151F 100%);
    border-right: 1px solid #1E2836;
}
[data-testid="stSidebar"] * { color: #D5DBE4; }
[data-testid="stSidebar"] hr { border-color: #1E2836; }

/* 侧边栏分组标题 */
.sb-header {
    font-size: 0.78rem; font-weight: 700; letter-spacing: 1.5px;
    color: #F0B90B; text-transform: uppercase; margin: 0.6rem 0 0.3rem 0;
}

/* ---------- Hero 横幅 ---------- */
.hero {
    position: relative;
    border-radius: 14px;
    overflow: hidden;
    margin-bottom: 1.4rem;
    border: 1px solid #223047;
    box-shadow: 0 12px 32px rgba(0,0,0,0.45);
    background-image: url("data:image/png;base64,__BG__");
    background-size: cover;
    background-position: center 40%;
}
.hero-overlay {
    background: linear-gradient(90deg,
        rgba(11,14,20,0.94) 0%,
        rgba(11,14,20,0.78) 38%,
        rgba(11,14,20,0.35) 100%);
    padding: 2.2rem 2.4rem 1.9rem 2.4rem;
}
.hero-badge {
    display: inline-block;
    font-size: 0.72rem; font-weight: 700; letter-spacing: 2px;
    color: #F0B90B;
    border: 1px solid rgba(240,185,11,0.45);
    border-radius: 20px;
    padding: 3px 14px;
    margin-bottom: 0.7rem;
    background: rgba(240,185,11,0.08);
}
.hero h1 {
    font-size: 2.0rem; font-weight: 800; letter-spacing: 0.5px;
    color: #FFFFFF; margin: 0 0 0.35rem 0; line-height: 1.25;
}
.hero p.sub {
    font-size: 0.95rem; color: #AEB9C9; margin: 0; letter-spacing: 0.3px;
}
.hero-metrics {
    display: flex; gap: 2.6rem; margin-top: 1.2rem; flex-wrap: wrap;
}
.hero-metrics .hm-item .hm-label {
    font-size: 0.72rem; color: #7E8CA3; text-transform: uppercase; letter-spacing: 1px;
}
.hero-metrics .hm-item .hm-value {
    font-size: 1.45rem; font-weight: 800; color: #FFFFFF; margin-top: 2px;
}
.hero-metrics .hm-item .hm-value.gold { color: #F0B90B; }
.hero-metrics .hm-item .hm-value.green { color: #2EE6A8; }
.hero-metrics .hm-item .hm-value.red { color: #FF5C5C; }

/* ---------- 指标卡 ---------- */
.metric-card {
    background: linear-gradient(160deg, #141B28 0%, #101623 100%);
    border: 1px solid #223047;
    border-radius: 12px;
    padding: 1.05rem 1.2rem;
    min-height: 96px;
}
.metric-card .mc-label {
    font-size: 0.75rem; color: #7E8CA3; text-transform: uppercase;
    letter-spacing: 1.2px; margin-bottom: 6px;
}
.metric-card .mc-value {
    /* 三列布局下卡片宽度有限：字体随视口收缩，且数字绝不换行，
       否则 $39,061.94 会被拆成两行、看起来像两个数。 */
    font-size: clamp(1.05rem, 2.2vw, 1.55rem); font-weight: 800; color: #FFFFFF;
    letter-spacing: 0.3px; white-space: nowrap;
}
.metric-card .mc-value.gold { color: #F0B90B; }
.metric-card .mc-value.green { color: #2EE6A8; }
.metric-card .mc-value.red { color: #FF5C5C; }
.metric-card .mc-note { font-size: 0.78rem; color: #5E6C84; margin-top: 4px; }

/* ---------- 区块标题 ---------- */
.sec-title {
    font-size: 1.05rem; font-weight: 700; color: #FFFFFF;
    margin: 0.4rem 0 0.8rem 0;
    border-left: 3px solid #F0B90B; padding-left: 10px;
}

/* ---------- 表单控件 ---------- */
.stTextInput input, .stNumberInput input, .stSelectbox [data-baseweb="select"] > div {
    background-color: #0D1119 !important;
    border: 1px solid #26324A !important;
    color: #E8EAED !important;
    border-radius: 8px !important;
}
.stTextInput input:focus, .stNumberInput input:focus {
    border-color: #F0B90B !important;
    box-shadow: 0 0 0 1px rgba(240,185,11,0.35) !important;
}
label { color: #AEB9C9 !important; font-weight: 500 !important; }

/* 按钮 */
.stButton > button {
    width: 100%;
    background: linear-gradient(135deg, #F0B90B 0%, #D9A50A 100%) !important;
    color: #0B0E14 !important;
    font-weight: 700 !important;
    border: none !important;
    border-radius: 8px !important;
    padding: 0.55rem 1rem !important;
    transition: all .18s ease;
}
.stButton > button:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 18px rgba(240,185,11,0.30);
}
.stButton > button:active { transform: translateY(0); }

/* 滑块 */
[data-testid="stSlider"] { padding-top: 8px; }
[data-testid="stSlider"] [role="slider"] { background-color: #F0B90B !important; }

/* ---------- Tabs ---------- */
.stTabs [data-baseweb="tab-list"] {
    gap: 0.4rem;
    background: #101623;
    border: 1px solid #1E2836;
    border-radius: 10px;
    padding: 4px;
}
.stTabs [data-baseweb="tab"] {
    background: transparent !important;
    color: #7E8CA3 !important;
    font-weight: 600 !important;
    border-radius: 8px !important;
    padding: 0.45rem 1.1rem !important;
    transition: all .15s ease;
}
.stTabs [aria-selected="true"] {
    background: linear-gradient(135deg, #F0B90B 0%, #D9A50A 100%) !important;
    color: #0B0E14 !important;
}
.stTabs [data-baseweb="tab-border"] { display: none; }
.stTabs [data-baseweb="tab-highlight"] { display: none; }
.stTabs [data-baseweb="tab-list"] { border-bottom: none !important; }

/* ---------- 表格 ---------- */
[data-testid="stDataFrame"] {
    border: 1px solid #1E2836 !important;
    border-radius: 10px !important;
    overflow: hidden;
}
.stTable { border: 1px solid #1E2836; border-radius: 10px; overflow: hidden; }

/* ---------- 提示框 ---------- */
[data-testid="stInfo"] { background: #0F1A2E !important; border: 1px solid #1F3A66 !important; color: #A8C6F0 !important; }
[data-testid="stWarning"] { background: #241D0F !important; border: 1px solid #4A3B10 !important; color: #E0C060 !important; }
[data-testid="stSuccess"] { background: #0E241C !important; border: 1px solid #1E5C44 !important; color: #7CE0B8 !important; }

/* ---------- 功能卡片（首页） ---------- */
.feature-card {
    background: linear-gradient(160deg, #141B28 0%, #101623 100%);
    border: 1px solid #223047;
    border-radius: 14px;
    padding: 1.3rem 1.5rem 1.1rem 1.5rem;
    min-height: 168px;
    margin-bottom: 0.55rem;
    transition: all .2s ease;
}
.feature-card:hover {
    border-color: rgba(240,185,11,0.55);
    transform: translateY(-2px);
    box-shadow: 0 10px 26px rgba(0,0,0,0.42);
}
.feature-card .fc-icon { font-size: 2.0rem; margin-bottom: 0.45rem; }
.feature-card .fc-title { font-size: 1.12rem; font-weight: 800; color: #FFFFFF; margin-bottom: 0.35rem; }
.feature-card .fc-desc { font-size: 0.84rem; color: #7E8CA3; line-height: 1.6; margin: 0; }
.feature-card .fc-tag {
    display: inline-block; font-size: 0.68rem; font-weight: 700;
    color: #F0B90B; border: 1px solid rgba(240,185,11,0.4);
    border-radius: 12px; padding: 1px 10px; margin-top: 0.5rem;
    background: rgba(240,185,11,0.07);
}
.feature-card .fc-tag.gray { color: #7E8CA3; border-color: #2A3550; background: rgba(255,255,255,0.03); }

/* ---------- 概览小卡（首页） ---------- */
.overview-card {
    background: #101623;
    border: 1px solid #1E2836;
    border-radius: 12px;
    padding: 0.9rem 1.15rem;
    min-height: 84px;
}
.overview-card .oc-label {
    font-size: 0.72rem; color: #7E8CA3; text-transform: uppercase;
    letter-spacing: 1.1px; margin-bottom: 5px;
}
.overview-card .oc-value {
    font-size: 1.22rem; font-weight: 800; color: #FFFFFF; letter-spacing: 0.3px;
}
.overview-card .oc-value.gold { color: #F0B90B; }
.overview-card .oc-value.green { color: #2EE6A8; }
.overview-card .oc-value.red { color: #FF5C5C; }
.overview-card .oc-note { font-size: 0.74rem; color: #5E6C84; margin-top: 3px; }

/* ---------- 持仓速览卡片（深色，与指标卡同族） ---------- */
.stock-card {
    background: linear-gradient(160deg, #141B28 0%, #101623 100%);
    border: 1px solid #223047;
    border-left: 4px solid #F0B90B;
    border-radius: 12px;
    padding: 1.05rem 1.25rem;
    margin-bottom: 0.8rem;
}
.stock-card .sc-head { font-size: 1.0rem; font-weight: 800; color: #FFFFFF; }
.stock-card .sc-code { letter-spacing: 0.6px; }
.stock-card .sc-name { font-weight: 500; font-size: 0.9rem; color: #AEB9C9; margin-left: 10px; }
.stock-card .sc-type {
    display: inline-block; margin-left: 10px; padding: 1px 9px;
    font-size: 0.7rem; font-weight: 600; border-radius: 10px;
    background: rgba(240,185,11,0.10); color: #F0B90B;
    border: 1px solid rgba(240,185,11,0.32);
}
.stock-card .sc-desc { font-size: 0.84rem; color: #8A97AC; line-height: 1.65; margin: 8px 0 10px 0; }
.stock-card .sc-metrics { display: flex; gap: 26px; flex-wrap: wrap; font-size: 0.82rem; color: #7E8CA3; }
.stock-card .sc-metrics b { font-weight: 700; color: #E8EAED; margin-left: 5px; font-size: 0.88rem; }
.stock-card .sc-metrics b.green { color: #2EE6A8; }
.stock-card .sc-metrics b.red { color: #FF5C5C; }
.stock-card .sc-metrics b.gold { color: #F0B90B; }

/* 卡片内的第二行：财报指标，用一条虚线与上面的行情行分开，视觉上仍属同一张卡 */
.stock-card .sc-funds {
    display: flex; gap: 20px; flex-wrap: wrap; align-items: baseline;
    margin-top: 10px; padding-top: 9px;
    border-top: 1px dashed rgba(240,185,11,0.20);
    font-size: 0.8rem; color: #7E8CA3;
}
.stock-card .sc-funds b { font-weight: 700; color: #E8EAED; margin-left: 5px; font-size: 0.86rem; }
.stock-card .sc-funds b.green { color: #2EE6A8; }
.stock-card .sc-funds b.red { color: #FF5C5C; }
.stock-card .sc-funds b.gray { color: #7E8CA3; }
.stock-card .sc-funds .sc-note { color: #68758A; font-size: 0.76rem; }

/* ---------- 基本面变化报告（表格 / 标签 / 结论框） ---------- */
.rpt-lead {
    background: linear-gradient(135deg, rgba(240,185,11,0.10) 0%, rgba(240,185,11,0.03) 100%);
    border: 1px solid rgba(240,185,11,0.30);
    border-left: 4px solid #F0B90B;
    border-radius: 10px;
    padding: 1rem 1.2rem;
    font-size: 0.92rem; line-height: 1.75; color: #E8EAED;
}
.rpt-lead strong { color: #F0B90B; }
.rpt-scroll { overflow-x: auto; border: 1px solid #223047; border-radius: 10px; }
.rpt-table { width: 100%; border-collapse: collapse; font-size: 0.82rem; white-space: nowrap; }
.rpt-table thead th {
    background: #101623; color: #7E8CA3; font-weight: 600; font-size: 0.75rem;
    text-align: left; padding: 9px 12px; letter-spacing: 0.5px;
    border-bottom: 1px solid #223047; position: sticky; top: 0;
}
.rpt-table td { padding: 8px 12px; border-bottom: 1px solid #1A2333; color: #C9D2DF; }
.rpt-table tbody tr:hover td { background: rgba(240,185,11,0.04); }
.rpt-table .num { text-align: right; font-variant-numeric: tabular-nums; }
.rpt-table .up { color: #2EE6A8; }
.rpt-table .down { color: #FF5C5C; }
.rpt-table .flat { color: #7E8CA3; }
.rpt-table .code { color: #FFFFFF; font-weight: 700; }
.rpt-table .sub { color: #7E8CA3; font-size: 0.76rem; }
.rpt-tag {
    display: inline-block; padding: 1px 9px; border-radius: 9px;
    font-size: 0.72rem; font-weight: 600; border: 1px solid transparent;
}
.rpt-tag.t-good { background: rgba(46,230,168,0.12); color: #2EE6A8; border-color: rgba(46,230,168,0.35); }
.rpt-tag.t-mid  { background: rgba(240,185,11,0.12); color: #F0B90B; border-color: rgba(240,185,11,0.32); }
.rpt-tag.t-bad  { background: rgba(255,92,92,0.12);  color: #FF6B6B; border-color: rgba(255,92,92,0.35); }
.rpt-tag.t-na   { background: rgba(126,140,163,0.12); color: #8A97AC; border-color: rgba(126,140,163,0.30); }
.rpt-box {
    background: #121926; border: 1px solid #223047; border-left: 4px solid #3A4A63;
    border-radius: 10px; padding: 0.85rem 1.1rem; margin-bottom: 0.7rem;
    font-size: 0.86rem; line-height: 1.7; color: #C9D2DF;
}
.rpt-box.warn { border-left-color: #FF5C5C; background: rgba(255,92,92,0.055); }
.rpt-box.info { border-left-color: #2EE6A8; background: rgba(46,230,168,0.045); }
.rpt-box .rb-title { display: block; color: #FFFFFF; font-weight: 700; margin-bottom: 4px; }

/* ---------- 子页面横幅 ---------- */
.page-banner {
    background: linear-gradient(135deg, #131A28 0%, #101623 100%);
    border: 1px solid #223047;
    border-left: 3px solid #F0B90B;
    border-radius: 10px;
    padding: 0.8rem 1.2rem;
    margin-bottom: 1.1rem;
}
.page-banner .pb-title { font-size: 1.15rem; font-weight: 800; color: #FFFFFF; }
.page-banner .pb-sub { font-size: 0.8rem; color: #7E8CA3; margin-top: 3px; }

/* ---------- 页脚 ---------- */
.footer-note {
    margin-top: 2rem; padding-top: 1rem;
    border-top: 1px solid #1E2836;
    color: #5E6C84; font-size: 0.8rem; text-align: center;
    letter-spacing: 0.5px;
}
</style>
"""

# ===================== 静态 HTML 片段 =====================
HERO_HTML = """
    <div class="hero">
        <div class="hero-overlay">
            <span class="hero-badge">SH-05 · GRADUATION PROJECT</span>
            <h1>Portfolio Monitoring and Rebalancing System</h1>
            <p class="sub">Automated portfolio monitoring · Rule-based rebalancing signals · No live trading</p>
            <div class="hero-metrics">
                <div class="hm-item"><div class="hm-label">Portfolio value</div><div class="hm-value" id="h-portfolio-value">--</div></div>
                <div class="hm-item"><div class="hm-label">Target allocation</div><div class="hm-value gold">100%</div></div>
                <div class="hm-item"><div class="hm-label">Holdings</div><div class="hm-value" id="h-holdings">0</div></div>
            </div>
        </div>
    </div>
"""

FOOTER_HTML = '<div class="footer-note">EE3657-D / SH-05 prototype · Portfolio Monitoring and Rebalancing System</div>'


# ===================== 渲染函数 =====================
def inject_global_css() -> None:
    """注入全局深色 CSS（含背景图 base64）。必须在页面最前调用。"""
    st.markdown(CSS.replace("__BG__", bg_b64), unsafe_allow_html=True)


def render_hero(total_value=None, n_holdings=None, total_target=None) -> None:
    """渲染 Hero 横幅。传入当前组合指标时动态显示真实值；未传则显示默认占位。

    参数：total_value 组合总市值、n_holdings 持仓数量、total_target 目标配置合计(%)。
    """
    v = f"${total_value:,.2f}" if total_value is not None else "--"
    h = str(int(n_holdings)) if n_holdings is not None else "0"
    t = f"{total_target:.1f}%" if total_target is not None else "100%"
    html = (HERO_HTML
            .replace('id="h-portfolio-value">--', f'id="h-portfolio-value">{v}')
            .replace('id="h-holdings">0', f'id="h-holdings">{h}')
            .replace('<div class="hm-value gold">100%</div>',
                     f'<div class="hm-value gold">{t}</div>'))
    st.markdown(html, unsafe_allow_html=True)


def render_footer() -> None:
    """渲染页脚。"""
    st.markdown(FOOTER_HTML, unsafe_allow_html=True)


def sb_header(text: str) -> None:
    """侧边栏分组标题（金色小号大写文字）。"""
    st.markdown(f'<div class="sb-header">{text}</div>', unsafe_allow_html=True)


def sec_title(text: str) -> None:
    """主区区块标题（左侧金色竖条）。"""
    st.markdown(f'<div class="sec-title">{text}</div>', unsafe_allow_html=True)


def metric_card(label: str, value: str, note: str, value_class: str = "") -> str:
    """指标卡 HTML 字符串。value_class 可选：gold / green / red / 空。

    用法：st.markdown(metric_card(...), unsafe_allow_html=True)
    """
    cls = f' {value_class}' if value_class else ""
    return (f'<div class="metric-card"><div class="mc-label">{label}</div>'
            f'<div class="mc-value{cls}">{value}</div>'
            f'<div class="mc-note">{note}</div></div>')


def feature_card(icon: str, title: str, desc: str, tag: str = "") -> str:
    """首页功能卡片 HTML 字符串。tag 可选：显示在卡片底部的金色/灰色小标签。

    用法：st.markdown(feature_card("💼", "股票管理", "一句话简介", "tag"), unsafe_allow_html=True)
    """
    tag_html = f'<span class="fc-tag">{tag}</span>' if tag else ""
    return (f'<div class="feature-card"><div class="fc-icon">{icon}</div>'
            f'<div class="fc-title">{title}</div>'
            f'<p class="fc-desc">{desc}</p>{tag_html}</div>')


def overview_card(label: str, value: str, note: str = "", value_class: str = "") -> str:
    """首页概览小卡 HTML 字符串。value_class 可选：gold / green / red / 空。

    用法：st.markdown(overview_card("当前配置", "股票分析1", "上次使用"), unsafe_allow_html=True)
    """
    cls = f' {value_class}' if value_class else ""
    note_html = f'<div class="oc-note">{note}</div>' if note else ""
    return (f'<div class="overview-card"><div class="oc-label">{label}</div>'
            f'<div class="oc-value{cls}">{value}</div>{note_html}</div>')


def page_banner(title: str, sub: str) -> None:
    """子页面顶部横幅（金色左竖条 + 标题 + 说明）。"""
    st.markdown(
        f'<div class="page-banner"><div class="pb-title">{title}</div>'
        f'<div class="pb-sub">{sub}</div></div>',
        unsafe_allow_html=True,
    )


def report_lead(text_html: str) -> str:
    """报告开头「一句话结论」框（金色左边条）。text_html 允许内嵌 <strong>。"""
    return f'<div class="rpt-lead">{text_html}</div>'


def report_tag(text: str, cls: str = "t-na") -> str:
    """方向/估值标签胶囊。cls：t-good / t-mid / t-bad / t-na。"""
    return f'<span class="rpt-tag {cls}">{text}</span>'


def report_box(level: str, title_html: str, body_html: str) -> str:
    """「需要重点关注」条目框。level：warn（红边）/ info（绿边）/ 空（灰边）。"""
    cls = f" {level}" if level else ""
    return (f'<div class="rpt-box{cls}"><span class="rb-title">{title_html}</span>'
            f'{body_html}</div>')


def report_table(headers: list, rows: list, num_cols: list = None) -> str:
    """深色报告表格 HTML。

    headers   : 表头文案列表
    rows      : 每行单元格 HTML 列表（已转义；数值格式由调用方决定）
    num_cols  : 需要右对齐的列下标（数值列）
    """
    num_cols = set(num_cols or [])
    th = "".join(
        f'<th class="num">{h}</th>' if i in num_cols else f"<th>{h}</th>"
        for i, h in enumerate(headers)
    )
    body = []
    for row in rows:
        cells = "".join(
            f'<td class="num">{c}</td>' if i in num_cols else f"<td>{c}</td>"
            for i, c in enumerate(row)
        )
        body.append(f"<tr>{cells}</tr>")
    return ('<div class="rpt-scroll"><table class="rpt-table">'
            f"<thead><tr>{th}</tr></thead><tbody>{''.join(body)}</tbody></table></div>")


# ===================== 图表与表格样式 =====================
def build_trend_figure(view: pd.DataFrame, stats: dict) -> "go.Figure":
    """深色主题价格走势图：收盘价曲线 + 区间最高点标记 + 高点虚线（供回撤检测参考）。

    参数：view 为切片后的日K DataFrame；stats 由 rebalance.analyze_trend 提供，
    其中 high_date / high_val 用于绘制高点标注，保证指标卡与图使用同一计算结果。
    """
    high_date, high_val = stats["high_date"], stats["high_val"]

    fig = go.Figure()
    # 收盘价曲线（金色，与主题一致）
    fig.add_trace(go.Scatter(
        x=view["date"], y=view["close"],
        mode="lines", name="Close",
        line=dict(color="#F0B90B", width=2),
        hovertemplate="%{x|%Y-%m-%d}<br>Close $%{y:,.2f}<extra></extra>",
    ))
    # Period-high marker
    fig.add_trace(go.Scatter(
        x=[high_date], y=[high_val],
        mode="markers", name="Period high",
        marker=dict(color="#FF5C5C", size=11, symbol="star",
                    line=dict(color="#FFFFFF", width=1.2)),
        hovertemplate="Period high $%{y:,.2f}<br>%{x|%Y-%m-%d}<extra></extra>",
    ))
    fig.add_hline(
        y=high_val,
        line=dict(color="#FF5C5C", width=1, dash="dot"),
        annotation_text=f"Period high ${high_val:,.2f}",
        annotation_position="top right",
        annotation_font=dict(color="#FF5C5C", size=11),
    )
    fig.update_layout(
        height=430,
        margin=dict(l=10, r=10, t=30, b=10),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#AEB9C9", size=12),
        xaxis=dict(showgrid=False, linecolor="#223047", zeroline=False),
        yaxis=dict(gridcolor="#1E2836", zeroline=False, tickprefix="$"),
        hoverlabel=dict(bgcolor="#141B28", bordercolor="#223047", font=dict(color="#E8EAED")),
        showlegend=False,
    )
    return fig


def build_backtest_figure(daily):
    """规则历史回测图：每日被关注持仓数折线（叠加建议加仓/减仓数），深色金色主题。"""
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=daily["date"], y=daily["Watch Count"],
        mode="lines", name="Holdings watched",
        line=dict(color="#F0B90B", width=2),
        fill="tozeroy", fillcolor="rgba(240,185,11,0.12)",
        hovertemplate="%{x|%Y-%m-%d}<br>Holdings watched: %{y}<extra></extra>",
    ))
    fig.add_trace(go.Bar(
        x=daily["date"], y=daily["Buys"],
        name="Buy signals", marker=dict(color="#2EE6A8", opacity=0.55),
        hovertemplate="%{x|%Y-%m-%d}<br>Buy signals: %{y}<extra></extra>",
    ))
    fig.add_trace(go.Bar(
        x=daily["date"], y=daily["Sells"],
        name="Sell signals", marker=dict(color="#FF5C5C", opacity=0.55),
        hovertemplate="%{x|%Y-%m-%d}<br>Sell signals: %{y}<extra></extra>",
    ))
    fig.update_layout(
        height=360,
        margin=dict(l=10, r=10, t=30, b=10),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#AEB9C9", size=12),
        xaxis=dict(showgrid=False, linecolor="#223047", zeroline=False),
        yaxis=dict(gridcolor="#1E2836", zeroline=False, dtick=1),
        hoverlabel=dict(bgcolor="#141B28", bordercolor="#223047", font=dict(color="#E8EAED")),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        barmode="overlay",
    )
    return fig


def style_holdings_df(df: pd.DataFrame):
    """持仓表样式：涨跌幅/缺口绿涨红跌（美股习惯）+ 数字格式。返回 pandas Styler。

    行情缺失的持仓在表里是 "--" 占位，格式化函数需同时兼容数字与字符串，
    否则 Styler.format 会对 "--" 报格式错误。
    """
    def color_change(val):
        if isinstance(val, str):
            return "color: #7E8CA3;"      # "--" 用灰字，避免被当成 0 参与红绿语义
        if val > 0:
            return "color: #2EE6A8;"
        if val < 0:
            return "color: #FF5C5C;"
        return "color: #E8EAED;"

    def _money(val):
        return val if isinstance(val, str) else f"${val:,.2f}"

    def _pct(val):
        return val if isinstance(val, str) else f"{val:+.2f}%"

    def color_position(val):
        """技术位置列：解析「92% 高位」里的数字，≥80 红、≤20 绿，其余常规色。"""
        if not isinstance(val, str) or not val.strip() or val.strip() == "--":
            return "color: #7E8CA3;"
        try:
            pct = float(val.split("%")[0])
        except ValueError:
            return ""
        if pct >= 80:
            return "color: #FF5C5C;"
        if pct <= 20:
            return "color: #2EE6A8;"
        return "color: #E8EAED;"

    styler = df.style.map(color_change, subset=["Day Change", "Gap %"])
    if "Technical Position" in df.columns:
        styler = styler.map(color_position, subset=["Technical Position"])
    return styler.format(
        {"Price": _money, "Market Value": _money, "Day Change": _pct, "Gap %": _pct}
    )
