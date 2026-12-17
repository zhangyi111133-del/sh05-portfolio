# -*- coding: utf-8 -*-
"""
基本面 fundamentals.py —— 把「财报原始行 + 行情估值字段」拼成页面上要显示的口径

为什么单独一个模块：
- 财报接口返回的是「累计季报 / 单季报 / 年报」混在一起的原始行，页面不该关心怎么挑、怎么加；
- TTM（最近四个季度）口径要用单季报做加总，跨年同比要用前后两个 TTM 相加比较，这些是纯计算，
  放在这里可以单独测，不用启动 Streamlit。

本模块只依赖标准库，不读网络、不读写文件、不做渲染。
"""
from __future__ import annotations
import re

# 展示用的判定阈值（只影响颜色，不影响数值）
ROE_GOOD = 20.0          # ROE(TTM) ≥ 20% 视为盈利能力较强
GROSS_MARGIN_GOOD = 50.0  # 毛利率 ≥ 50% 视为高毛利商业模式
REV_GROWTH_GOOD = 10.0    # 营收同比 ≥ 10% 视为仍在较快增长


def _num(value):
    """把接口里的值转成 float；None / 空串 / 非数字返回 None（不要当 0，0 和缺失是两件事）。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text or text in ("-", "--", "null", "None"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _date_key(row: dict) -> str:
    """财报行的排序键：REPORT_DATE（报告期末），缺失时退回 NOTICE_DATE / STD_REPORT_DATE。"""
    for key in ("REPORT_DATE", "STD_REPORT_DATE", "NOTICE_DATE"):
        value = str(row.get(key) or "").strip()
        if value:
            return value
    return ""


def _by_type(rows: list, date_type: str) -> list:
    """取出某一类型的财报行，按报告期末倒序（最新在前）。"""
    picked = [r for r in (rows or []) if str(r.get("DATE_TYPE") or "") == date_type]
    return sorted(picked, key=_date_key, reverse=True)


def _latest_cumulative(rows: list) -> dict:
    """最新一期累计季报；没有累计季报就退到最新年报，再退到最新任意一行。"""
    for date_type in ("累计季报", "年报"):
        picked = _by_type(rows, date_type)
        if picked:
            return picked[0]
    dated = sorted(rows or [], key=_date_key, reverse=True)
    return dated[0] if dated else {}


def _sum_field(rows: list, field: str):
    """对若干行求和；任意一行缺该字段就返回 None（避免用 3 个季度冒充 TTM）。"""
    values = [_num(r.get(field)) for r in rows]
    if not values or any(v is None for v in values):
        return None
    return sum(values)


def _ratio(numerator, denominator):
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def report_label(row: dict) -> str:
    """Reporting-period label in English, e.g. '2026 Q3 (as of 2026-09-30)'. Empty when missing."""
    name = str(row.get("REPORT_DATA_TYPE") or "").strip()
    end = str(row.get("REPORT_DATE") or row.get("STD_REPORT_DATE") or "")[:10]
    for cn, en in (("累计季报", "Cumulative"), ("单季报", "Quarterly"),
                   ("第三季报", "Q3"), ("三季报", "Q3"),
                   ("第一季报", "Q1"), ("一季报", "Q1"),
                   ("中报", "H1"), ("年报", "FY")):
        name = name.replace(cn, en)
    name = re.sub(r"\s+", " ", name.replace("年", " ")).strip()
    if name and end:
        return f"{name} (as of {end})"
    return name or end


def compute_fundamentals(rows: list, market_cap: float = None, pb: float = None) -> dict:
    """把财报行与行情估值拼成展示口径。

    参数：
        rows       : 东财财报主要指标接口返回的原始行列表（累计季报 / 单季报 / 年报混排）
        market_cap : 总市值（美元），用于把 TTM 净利润换算成 ROE；缺失则退回接口给的 ROE_AVG
        pb         : 市净率，用于反推净资产 = 市值 / PB；缺失则同上

    返回字段（缺失一律为 None，页面显示 "--"，不要用 0 冒充）：
        pe_ttm / pe_static / pb / eps_ttm 由行情侧提供，这里不计算，只透传是否具备财报
        roe_ttm, gross_margin_ttm, net_margin_ttm, rev_yoy_ttm, profit_yoy_ttm,
        report_label, report_date, basis（"TTM" 或 "报告期"）, ttm_quarters
    """
    result = {
        "roe_ttm": None,
        "gross_margin_ttm": None,
        "net_margin_ttm": None,
        "rev_yoy_ttm": None,
        "profit_yoy_ttm": None,
        "report_label": "",
        "report_date": "",
        "basis": None,
        "ttm_quarters": 0,
        "rev_ttm": None,
        "net_profit_ttm": None,
    }
    if not rows:
        return result

    latest = _latest_cumulative(rows)
    result["report_label"] = report_label(latest)
    result["report_date"] = str(latest.get("REPORT_DATE") or latest.get("STD_REPORT_DATE") or "")[:10]

    quarterly = _by_type(rows, "单季报")
    recent4 = quarterly[:4]
    prior4 = quarterly[4:8]

    # ---- TTM：最近四个单季报加总（营收 / 毛利 / 净利润）----
    if len(recent4) == 4:
        rev_ttm = _sum_field(recent4, "OPERATE_INCOME")
        gp_ttm = _sum_field(recent4, "GROSS_PROFIT")
        np_ttm = _sum_field(recent4, "PARENT_HOLDER_NETPROFIT")
        result["ttm_quarters"] = 4
        result["rev_ttm"] = rev_ttm
        result["net_profit_ttm"] = np_ttm
        result["gross_margin_ttm"] = _ratio(gp_ttm, rev_ttm)
        if result["gross_margin_ttm"] is not None:
            result["gross_margin_ttm"] *= 100.0        # 统一成百分数，页面直接格式化
        result["net_margin_ttm"] = _ratio(np_ttm, rev_ttm)
        if result["net_margin_ttm"] is not None:
            result["net_margin_ttm"] *= 100.0

        # ROE(TTM) = 最近四季净利 / 净资产；净资产用 总市值 / PB 反推
        equity = None
        cap = _num(market_cap)
        pbv = _num(pb)
        if cap is not None and pbv not in (None, 0) and cap > 0 and pbv > 0:
            equity = cap / pbv
        if np_ttm is not None and equity not in (None, 0):
            result["roe_ttm"] = np_ttm / equity * 100.0

        # 营收同比(TTM) = 本 TTM / 上一年 TTM - 1；要 8 个单季才有上一年 TTM
        if len(prior4) == 4:
            rev_prior = _sum_field(prior4, "OPERATE_INCOME")
            np_prior = _sum_field(prior4, "PARENT_HOLDER_NETPROFIT")
            if rev_ttm and rev_prior and rev_prior > 0:
                result["rev_yoy_ttm"] = (rev_ttm / rev_prior - 1.0) * 100.0
            if np_ttm is not None and np_prior and np_prior > 0:
                result["profit_yoy_ttm"] = (np_ttm / np_prior - 1.0) * 100.0
        result["basis"] = "TTM"

    # ---- 兜底：按季度披露不全（半年报/年报制）时退回最近一期累计口径 ----
    if result["basis"] is None:
        result["basis"] = "Reporting period"
        result["gross_margin_ttm"] = _num(latest.get("GROSS_PROFIT_RATIO"))
        result["net_margin_ttm"] = _num(latest.get("NET_PROFIT_RATIO"))
        result["rev_yoy_ttm"] = _num(latest.get("OPERATE_INCOME_YOY"))
        result["profit_yoy_ttm"] = _num(latest.get("PARENT_HOLDER_NETPROFIT_YOY"))

    # ROE：TTM 算不出来（缺市值/PB）时，退回接口给的平均 ROE（注意口径是累计报告期）
    if result["roe_ttm"] is None:
        result["roe_ttm"] = _num(latest.get("ROE_AVG"))

    return result


# ===================== 第三方口径（stockanalysis 统计页） =====================
# 为什么需要这一层：
# - 东财 F10 给的是「累计/单季」原始报表，ROE 要靠「TTM 净利 ÷（市值 ÷ PB）反推」，
#   反推里有两层近似（市值与 PB 的时点不一致、权益用期末值而不是平均权益），
#   实测 NVDA 会得到 84.85%，而站点用平均权益算 117.36%，两者都没算错但口径不同；
# - 统计页已经把 PE / PB / ROE / 毛利率 / 净利率 / TTM 营收净利 EPS 都算好，
#   直接用它的值可以少一层推导、少一次口径争议，界面只需标注「TTM · 平均权益 · S&P Global」。

def metrics_from_provider(stats: dict) -> dict:
    """把统计页字段转成与 compute_fundamentals 同构的展示口径。

    参数 stats: data_feed.fetch_stats() 的返回（可能为空字典）
    返回空字典表示这只标的没有可用快照（ETF 页没有 statistics 页面，会走到这里）。
    """
    if not stats:
        return {}
    earnings_date = str(stats.get("earnings_date") or "").strip()
    label = f"TTM (earnings date {earnings_date})" if earnings_date else "TTM"
    return {
        "roe_ttm": _num(stats.get("roe_pct")),
        "gross_margin_ttm": _num(stats.get("gross_margin_pct")),
        "net_margin_ttm": _num(stats.get("net_margin_pct")),
        # 统计页不给营收同比，这一项仍由东财的 8 个单季报计算；这里显式留 None
        "rev_yoy_ttm": None,
        "profit_yoy_ttm": None,
        "report_label": label,
        "report_date": earnings_date,
        "basis": "TTM",
        "ttm_quarters": 4,
        "rev_ttm": _num(stats.get("rev_ttm")),
        "net_profit_ttm": _num(stats.get("net_income_ttm")),
        "eps_ttm": _num(stats.get("eps_ttm")),
        "equity": _num(stats.get("equity")),
        "provider": "S&P Global",
        "provider_as_of": stats.get("as_of") or "",
        "roe_basis": "Average equity",
    }


def merge_metrics(provider: dict, local: dict) -> dict:
    """以第三方快照为主、东财 TTM 计算为辅，合成一份展示口径。

    优先级：
      - 比率与规模（ROE / 毛利率 / 净利率 / 营收 / 净利 / EPS）取第三方；
      - 营收同比只有东财能算，保留东财值；
      - 报告期标签、来源、口径标注取第三方，缺失时保留东财文案。
    """
    out = dict(local or {})
    if not provider:
        return out
    for key in ("roe_ttm", "gross_margin_ttm", "net_margin_ttm",
                "rev_ttm", "net_profit_ttm", "eps_ttm", "equity"):
        value = provider.get(key)
        if value is not None:
            out[key] = value
    if out.get("rev_yoy_ttm") is None and provider.get("rev_yoy_ttm") is not None:
        out["rev_yoy_ttm"] = provider["rev_yoy_ttm"]
    for key in ("report_label", "report_date", "basis", "ttm_quarters",
                "provider", "provider_as_of", "roe_basis"):
        value = provider.get(key)
        if value not in (None, "", 0):
            out[key] = value
    return out


def has_fundamentals(metrics: dict, pe_ttm=None, pb=None) -> bool:
    """判断这只标的有没有可展示的基本面：ETF/指数基金三项全空，视为不适用。"""
    if _num(pe_ttm) is not None or _num(pb) is not None:
        return True
    if not metrics:
        return False
    return any(metrics.get(k) is not None
               for k in ("gross_margin_ttm", "roe_ttm", "rev_yoy_ttm"))


def judge_flags(metrics: dict) -> dict:
    """把指标翻成三个布尔判定，供页面决定红/绿/中性配色（数值本身不改）。"""
    roe = metrics.get("roe_ttm")
    gm = metrics.get("gross_margin_ttm")
    rev = metrics.get("rev_yoy_ttm")
    return {
        "roe_good": roe is not None and roe >= ROE_GOOD,
        "high_margin": gm is not None and gm >= GROSS_MARGIN_GOOD,
        "growing": rev is not None and rev >= REV_GROWTH_GOOD,
        "shrinking": rev is not None and rev < 0,
    }
