# -*- coding: utf-8 -*-
"""
基本面变化页的取数编排 change_data.py —— 把「一只股票要拉的四种数据」并行起来

为什么单独一个模块：
- 原先这一串取数写在 views/change.py 的 for 循环里，6 只持仓 ×（SEC → 东财财报 → 估值 → 日K）
  串行等待，首次进入页面要 13 秒以上；
- 取数本身与渲染无关，抽出来后可以单独测，也方便英文版复用同一份逻辑。

并行策略（重要）：
- 按「标的」并行，单只标的内部仍然串行（SEC → 东财 → 估值 → 日K）；
- 每个数据源自己带全局锁与最小请求间隔（stockanalysis 0.4s / 东财 0.8s / 腾讯 0.5s），
  所以并行不会突破限速，只是让不同来源的等待时间重叠起来；
- 默认 4 个 worker：再多对东财没有收益，反而更容易被风控。

本模块不渲染、不读写配置，只有取数与拼装。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from change_report import quarterly_change
from data_feed import (fetch_financials, fetch_history, fetch_sec_quarters,
                       fetch_stats)
from stock_library import get_stock_name
from stock_profiles import stock_type_or_fallback
from technical import technical_position
from valuation import resolve_valuation

DEFAULT_WORKERS = 4


def build_item(holding: dict, quotes: dict, total_value: float,
               overall_ok: bool) -> tuple:
    """单只标的：取财报（SEC 优先、东财兜底）、估值快照、日K，拼成页面行。

    返回 (item, meta)：
        item —— 页面表格用的一行（字段与原实现完全一致）
        meta —— 取数附带的信息：{"verify": 交叉校验文本, "as_of": 估值日期}
    """
    code = holding["code"]
    q = quotes.get(code) or {}
    stype = stock_type_or_fallback(code)
    name = q.get("name") or get_stock_name(code)
    actual_weight = ((q["price"] * holding["quantity"] / total_value * 100)
                     if q and overall_ok else None)
    item = {
        "code": code, "name": name, "type": stype,
        "target_weight": holding["target_weight"],
        "actual_weight": actual_weight,
        "is_etf": stype == "ETF",
    }
    meta = {"verify": "", "as_of": ""}
    if stype == "ETF":
        # ETF 没有公司财报，不做任何网络请求，直接按「不适用」出结果
        return item, meta

    # 官方层优先：SEC 的 10-Q/10-K 单季事实；SEC 尚未申报最新一期时
    # quarterly_change 会自动退回东财，并把重叠季度的差值一起带回来
    sec = fetch_sec_quarters(code)
    fin_rows = fetch_financials(code)
    qc = quarterly_change(fin_rows, sec)
    stats = fetch_stats(code) or {}
    hist = fetch_history(code)
    pos = technical_position(hist) if not hist.empty else {}
    # PE / PB in three steps: statistics page -> Tencent quote -> computed locally (cap / TTM profit)
    val = resolve_valuation(stats, q, fin_rows, market_cap_usd=q.get("market_cap_usd"))
    item.update({
        "report_label": qc["label"],
        "rev_yoy": qc["rev_yoy"],
        "np_yoy": qc["np_yoy"],
        "gross_margin": qc["gross_margin"],
        "gm_delta": qc["gm_delta"],
        "pe": val["pe"],
        "pb": val["pb"],
        "pe_src": val["pe_src"],
        "pb_src": val["pb_src"],
        "pctile": pos.get("pctile"),
        "dist_high_pct": pos.get("dist_high_pct"),
        "src": qc.get("source") or "",
        "gm_source": qc.get("gm_source") or "",
        # 运行时来源与抓取时间：表格下方那一行「本次取数」据此汇总
        "stats_src": "stockanalysis" if stats else "",
        "stats_at": str(stats.get("as_of") or stats.get("_cached_on") or "") if stats else "",
        "stats_stale": bool(stats.get("_stale")),
        "kline_src": str(hist.attrs.get("source") or "") if not hist.empty else "",
        "kline_at": str(hist.attrs.get("fetched_at") or "") if not hist.empty else "",
    })
    meta["verify"] = qc.get("verify") or ""
    meta["as_of"] = str(stats.get("as_of") or stats.get("_cached_on") or "") if stats else ""
    return item, meta


def iter_items(portfolio: list, quotes: dict, total_value: float,
               overall_ok: bool, max_workers: int = DEFAULT_WORKERS):
    """按完成顺序 yield (item, meta)，供页面边取边渲染。

    单只失败不会中断整页：异常在 worker 内被兜成一条只有代码与名称的空行，
    页面仍能把这只标的列出来并显示「--」。
    """
    pending = [h for h in (portfolio or []) if h.get("code")]
    if not pending:
        return
    workers = max(1, min(max_workers, len(pending)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {
            ex.submit(build_item, h, quotes, total_value, overall_ok): h
            for h in pending
        }
        for fut in as_completed(futures):
            h = futures[fut]
            try:
                yield fut.result()
            except Exception:
                code = h.get("code")
                q = quotes.get(code) or {}
                yield ({
                    "code": code,
                    "name": q.get("name") or get_stock_name(code),
                    "type": stock_type_or_fallback(code),
                    "target_weight": h.get("target_weight"),
                    "actual_weight": None,
                    "is_etf": stock_type_or_fallback(code) == "ETF",
                }, {"verify": "", "as_of": ""})