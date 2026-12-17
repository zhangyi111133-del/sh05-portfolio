# -*- coding: utf-8 -*-
"""
业务层 rebalance.py —— 组合计算与再平衡规则

职责：组合市值/占比/缺口统计、走势区间分析（高点/回撤）。
设计原则：全部为纯函数，输入 portfolio + quotes + 参数，返回结构化结果，
不依赖 Streamlit 会话，便于单元测试与后续复用。

后续「②再平衡规则引擎」「③操作建议」的规则函数将集中在本模块。
"""
import pandas as pd

from stock_library import get_stock_name

# 默认规则参数（新股票自动继承，用户可在「我的分析」页逐只调整）
DEFAULT_DROP_THRESHOLD = 10   # 距近期高点回落触发阈值（%）
DEFAULT_UNDERWEIGHT_GAP = 5   # 低配/超配触发缺口（%）

# 回撤风险分档边界（导师建议的三段式，边界随每只股票自己的回撤阈值动态变化）：
# 设 T = 该股 rules.drop_threshold（默认 10%）：
#   ① 跌幅 ≤ T              → 正常关注档
#   ② 跌幅 T ~ 2T（含 2T）    → 中等风险档
#   ③ 跌幅 > 2T（含极端回撤）  → 高风险档
# 默认 T=10 时即导师原口径 ①≤10% / ②10%~20% / ③>20%；T 调小则档位边界同步收紧。
RISK_LEVEL_SCALE = 2      # 状态② 上界倍数：② = T ~ 2×T，③ = >2×T
RISK_LEVEL_SYMBOLS = {1: "①", 2: "②", 3: "③"}


def risk_level(drawdown, drop_threshold=DEFAULT_DROP_THRESHOLD):
    """回撤风险分档（纯函数，导师建议的三段式展示层，边界随各股阈值变化）。

    入参：drawdown 为距近期高点回撤百分比（负值，如 -12.3 表示回撤 12.3%），
          或 None（历史K数据缺失/不足）；
          drop_threshold 为该股自己的回撤阈值（%），默认 10。
    返回：
      - 1（①）：跌幅 ≤ T（drawdown ≥ -T）
      - 2（②）：跌幅 T~2T（-2T ≤ drawdown < -T）
      - 3（③）：跌幅 >2T（drawdown < -2T，含超过 45% 的极端回撤）
      - None：数据不可用
    """
    if drawdown is None:
        return None
    t = float(drop_threshold)
    if drawdown < -2 * t:
        return 3
    if drawdown < -t:
        return 2
    return 1


def risk_level_symbol(drawdown, drop_threshold=DEFAULT_DROP_THRESHOLD) -> str:
    """风险档位的展示符号：①/②/③；数据不可用时返回 '--'。

    drop_threshold 为该股自己的回撤阈值（%），边界随其变化。
    """
    lv = risk_level(drawdown, drop_threshold)
    return RISK_LEVEL_SYMBOLS.get(lv, "--")


def get_rules(h: dict) -> tuple:
    """从单只持仓字典里取规则参数，老数据无 rules 字段时回退到默认值。

    返回 (drop_threshold, underweight_gap)，均为 int（%）。
    """
    r = h.get("rules") or {}
    dt = r.get("drop_threshold", DEFAULT_DROP_THRESHOLD)
    ug = r.get("underweight_gap", DEFAULT_UNDERWEIGHT_GAP)
    return int(dt), int(ug)


def compute_summary(portfolio: list, quotes: dict) -> tuple:
    """组合总市值 / 目标配置合计 / 持仓数量。

    - 总市值 = Σ 最新价 × 数量（行情缺失的持仓不计入）
    - 目标合计 = Σ 目标权重（%）
    """
    total_value = 0.0
    for h in portfolio:
        q = quotes.get(h["code"])
        if q:
            total_value += q["price"] * h["quantity"]
    total_target = sum(h["target_weight"] for h in portfolio)
    n_holdings = len(portfolio)
    return total_value, total_target, n_holdings


def build_holding_rows(portfolio: list, quotes: dict, total_value: float,
                       history_map: dict = None) -> pd.DataFrame:
    """持仓明细表（含实际占比与缺口）。行情获取失败的持仓以占位行兜底，避免页面报错。

    列：代码 / 名称 / 数量 / 最新价 / 今日涨跌幅 / 市值 / 实际占比% / 目标占比% / 缺口% / 币种
    若传入 history_map，额外加一列「近3月最高」。
    缺口% = 实际占比 - 目标占比（正为超配，负为低配）。
    """
    rows = []
    for h in portfolio:
        q = quotes.get(h["code"])
        code = h["code"]
        row = {"Ticker": code}  # 先放首列，其余列按固定顺序 update 保持表头顺序不变
        # 近3月最高价（可选列）
        high_3m = None
        if history_map is not None:
            hist = history_map.get(code)
            if hist is not None and not hist.empty and len(hist) >= 2:
                high_3m = float(hist.tail(_RULE_WINDOW)["close"].max())
        if q:
            actual_pct = (q["price"] * h["quantity"] / total_value * 100) if total_value > 0 else 0.0
            row.update({
                "Name": get_stock_name(code),
                "Quantity": h["quantity"],
                "Price": q["price"],
                "Day Change": q["change_pct"],
                "Market Value": q["price"] * h["quantity"],
                "Actual %": round(actual_pct, 2),
                "Target %": h["target_weight"],
                "Gap %": round(actual_pct - h["target_weight"], 2),
                "Currency": q["currency"],
            })
        else:
            # 行情缺失：价格/市值/占比一律显示 "--"，不能填 0 ——
            # 填 0 会被格式化成 "$0.00 / 0.00%"，读起来像"这只股票一文不值"。
            row.update({
                "Name": "Quote unavailable",
                "Quantity": h["quantity"],
                "Price": "--",
                "Day Change": "--",
                "Market Value": "--",
                "Actual %": "--",
                "Target %": h["target_weight"],
                "Gap %": "--",
                "Currency": "--",
            })
        if history_map is not None:
            row["3M High"] = round(high_3m, 2) if high_3m else "--"
        rows.append(row)
    return pd.DataFrame(rows)


def analyze_trend(view: pd.DataFrame) -> dict:
    """走势区间统计（基于收盘价，供走势页指标卡与回撤检测复用）。

    返回：{last_val 最新收盘, high_val 区间最高收盘, high_date 高点日期, drawdown 距高点回撤%}
    drawdown = (最新 / 区间最高 - 1) × 100，负值表示低于区间高点。
    """
    last_val = view["close"].iloc[-1]
    high_idx = view["close"].idxmax()          # 高点所在行的索引标签（非位置）
    high_val = view["close"].max()             # 区间最高收盘价
    high_date = view.loc[high_idx, "date"]     # 高点日期
    drawdown = (last_val / high_val - 1) * 100
    return {
        "last_val": last_val,
        "high_val": high_val,
        "high_date": high_date,
        "drawdown": drawdown,
    }


# ===================== 再平衡规则引擎（路线图 ②③） =====================

_RULE_WINDOW = 66  # 回撤观察窗口（交易日数），约等于近 3 个月


def _drawdown_of(history_map: dict, code: str, window: int):
    """取单只持仓近 window 个交易日的回撤%；数据缺失或不足时返回 None。"""
    hist = history_map.get(code)
    if hist is None or hist.empty or len(hist) < 2:
        return None
    return analyze_trend(hist.tail(window))["drawdown"]


def build_rebalance_report(portfolio: list, quotes: dict, history_map: dict,
                           window: int = _RULE_WINDOW) -> dict:
    """再平衡规则引擎 ②③：缺口检测 + 回撤检测 + 操作建议（纯函数）。

    规则口径（与文档 2.3 概念定义一致）：
    - 缺口% = 实际占比 − 目标占比（负为低配，正为超配）
    - 低配/超配触发阈值：每只持仓各自的 rules.underweight_gap（默认 5%）
    - 回撤触发：近 window 个交易日 drawdown < −rules.drop_threshold（默认 10%）
    - 追加投资条件：低配 且 回撤触发 → 建议加仓

    入参：
      portfolio       持仓列表 [{code, quantity, target_weight, rules?}]
                      rules 可选：{drop_threshold: int, underweight_gap: int}，缺省用默认值
      quotes          行情 dict（与 build_holding_rows 同构）
      history_map     {code: 日K DataFrame}，缺失项回撤记「数据不可用」
      window          回撤观察窗口（交易日数，默认 66 ≈ 近 3 月）

    返回 dict：
      rows     每只持仓一条检测结果（表格展示用）
      advices  每只持仓一条操作建议（含动作与建议金额 USD）
      summary  加仓总额 / 减仓总额 / 关注数
    """
    total_value, _, _ = compute_summary(portfolio, quotes)
    rows, advices = [], []
    for h in portfolio:
        q = quotes.get(h["code"])
        code = h["code"]
        name = get_stock_name(code) if q else "Quote unavailable"
        drop_threshold, underweight_gap = get_rules(h)
        if q and total_value > 0:
            actual_pct = q["price"] * h["quantity"] / total_value * 100
            target_value = h["target_weight"] / 100.0 * total_value
            current_value = q["price"] * h["quantity"]
            gap_value = target_value - current_value   # 正=需加仓，负=需减仓
        else:
            actual_pct = 0.0
            gap_value = 0.0
        target_pct = h["target_weight"]
        gap = actual_pct - target_pct

        if gap < -underweight_gap:
            status = "Underweight"
        elif gap > underweight_gap:
            status = "Overweight"
        else:
            status = "Normal"

        d = _drawdown_of(history_map, code, window)
        dd_flag = "Drawdown Triggered" if (d is not None and d < -drop_threshold) else "Normal"
        dd_disp = f"{d:+.1f}%" if d is not None else "Data unavailable"
        dd_risk = risk_level_symbol(d, drop_threshold)   # 风险分档 ①/②/③（边界随该股阈值变化）

        # 最新价与近3月最高（用于价格位置对照）
        price_disp = f"${q['price']:,.2f}" if q else "--"
        hist = history_map.get(code)
        if hist is not None and not hist.empty and len(hist) >= 2:
            high_3m = float(hist.tail(window)["close"].max())
            high_disp = f"${high_3m:,.2f}"
        else:
            high_disp = "--"

        rows.append({
            "Ticker": code,
            "Name": name,
            "Price": price_disp,
            "3M High": high_disp,
            "Actual %": round(actual_pct, 2),
            "Target %": target_pct,
            "Gap %": round(gap, 2),
            "Status": status,
            "Drawdown %": dd_disp,
            "Risk Tier": dd_risk,
            "Trigger": dd_flag,
            "Drop Threshold %": drop_threshold,
            "Gap Threshold %": underweight_gap,
        })

        # —— 操作建议（③）——
        # 说明列用精简短语（实测表格列宽约容纳 9 个汉字，短语控制在 5~7 字，
        # 保证完整显示、无需双击单元格看全文）；
        # 完整口径见「我的分析」页检测区块 caption 与操作建议区块说明。
        if status == "Underweight" and dd_flag == "Drawdown Triggered":
            action, amount = "Buy", max(gap_value, 0.0)
            detail = "Add condition met"
        elif status == "Underweight":
            action, amount = "Consider Buying", max(gap_value, 0.0)
            detail = "Below target"
        elif status == "Overweight":
            action, amount = "Sell", min(gap_value, 0.0)
            detail = "Above target"
        elif dd_flag == "Drawdown Triggered":
            action, amount = "Hold and Watch", 0.0
            detail = "Drawdown beyond threshold"
        else:
            action, amount = "No Action", 0.0
            detail = "Weight and drawdown normal"

        # 参考股数：按最新价向下取整（美股整股交易，1 股起）；
        # 金额不足 1 股或行情缺失时显示 "--"，避免给出无法执行的零股建议。
        # 统一转成字符串再输出：同一列混 int 与 "--" 会让 pyarrow 序列化失败
        # （每次渲染报 ArrowTypeError，Streamlit 再自动兜底转换，列类型不稳）。
        if q and q["price"] > 0 and amount > 0:
            shares = int(amount // q["price"])
            shares_disp = str(shares) if shares > 0 else "--"
        elif q and q["price"] > 0 and amount < 0:
            shares = -int(-amount // q["price"])
            shares_disp = str(shares) if shares < 0 else "--"
        else:
            shares_disp = "--"

        advices.append({
            "Ticker": code,
            "Name": name,
            "Action": action,
            "Suggested Amount (USD)": round(amount, 2),
            "Reference Shares": shares_disp,
            "Note": detail,
        })

    buy_total = sum(a["Suggested Amount (USD)"] for a in advices if a["Suggested Amount (USD)"] > 0)
    sell_total = -sum(a["Suggested Amount (USD)"] for a in advices if a["Suggested Amount (USD)"] < 0)
    watch_n = sum(1 for r in rows if r["Status"] != "Normal" or r["Trigger"] == "Drawdown Triggered")
    summary = {"Total Buy (USD)": buy_total, "Total Sell (USD)": sell_total, "Watch Count": watch_n}
    return {"rows": rows, "advices": advices, "summary": summary}


def simulate_rebalance(portfolio: list, quotes: dict, report: dict) -> dict:
    """按操作建议执行后的组合推演（纯函数，2026-11-11 新增）。

    与规则引擎共用同一份 report，不重算规则，只回答「真按建议动手之后会怎样」：
    - 执行量以「参考股数」的整股为准（美股 1 股起，金额向下取整）；金额级建议
      本身不直接执行，避免给出买 0.3 股这类落不了地的方案；
    - 参考股数为「--」（建议金额不足 1 股，或该只行情缺失）的持仓本轮不动作，
      原数量保留，原因写进「说明」列；
    - 假设卖出所得全部用于买入、不追加外部资金：净额 = 买入 − 卖出。
      净额 > 0 表示按整股执行仍要额外投入这么多现金；净额 < 0 表示卖出后有结余；
    - 执行后总市值 = Σ 新数量 × 最新价，执行后的占比与缺口按新总市值重算，
      各只仍用自己 rules.underweight_gap 重判低配/超配/正常。

    入参：
      portfolio  持仓列表（与 build_rebalance_report 同一份）
      quotes     行情 dict
      report     build_rebalance_report 的返回值（取 advices 的动作与参考股数）

    返回 dict：
      rows     每只持仓一条推演结果（表格展示用）
      summary  原总市值 / 新总市值 / 买入 / 卖出 / 净额 /
               已执行只数 / 未执行只数 / 仍偏差只数 / 最大残余缺口
    """
    total_before, _, _ = compute_summary(portfolio, quotes)
    adv_map = {a.get("Ticker"): a for a in report.get("advices", [])}

    rows, values_after = [], {}
    buy_value = sell_value = 0.0
    executed_n = skipped_n = 0

    for h in portfolio:
        code = h["code"]
        q = quotes.get(code)
        name = get_stock_name(code) if q else "Quote unavailable"
        price = float(q["price"]) if q else 0.0
        qty_before = float(h["quantity"])

        adv = adv_map.get(code, {})
        action = adv.get("Action") or "No Action"
        shares_disp = str(adv.get("Reference Shares", "--")).strip()

        shares = 0
        skip_reason = ""
        if shares_disp in ("", "--", "None", "none"):
            skip_reason = "Quote unavailable" if not q else "Suggested amount below 1 share"
        else:
            shares = int(float(shares_disp))

        qty_after = qty_before + shares
        if qty_after < 0:                    # 防御：减仓不会卖成负数
            qty_after, shares = 0.0, -qty_before

        if shares > 0:
            buy_value += shares * price
            executed_n += 1
        elif shares < 0:
            sell_value += -shares * price
            executed_n += 1
        elif action != "No Action":
            skipped_n += 1

        value_after = qty_after * price
        values_after[code] = (qty_after, value_after)

        note = "Executed" if shares else ("Not executed: " + skip_reason if skip_reason else "No Action")
        rows.append({
            "Ticker": code,
            "Name": name,
            "Action": action,
            "Share Change": float(shares),
            "Old Quantity": qty_before,
            "New Quantity": qty_after,
            "Target %": float(h["target_weight"]),
            "Old %": 0.0,
            "New %": 0.0,
            "Post-trade Gap %": 0.0,
            "Post-trade Status": "Normal",
            "Note": note,
        })

    new_total = sum(v for _, v in values_after.values())

    off_target_n = 0
    worst_gap, worst_code = 0.0, ""
    for row, h in zip(rows, portfolio):
        code = row["Ticker"]
        q = quotes.get(code)
        price = float(q["price"]) if q else 0.0
        value_after = values_after[code][1]
        old_value = float(h["quantity"]) * price
        row["Old %"] = round(old_value / total_before * 100, 2) if total_before > 0 else 0.0
        row["New %"] = round(value_after / new_total * 100, 2) if new_total > 0 else 0.0
        gap_after = (value_after / new_total * 100 - float(h["target_weight"])) if new_total > 0 else 0.0
        row["Post-trade Gap %"] = round(gap_after, 2)
        underweight_gap = get_rules(h)[1]
        if gap_after < -underweight_gap:
            row["Post-trade Status"] = "Underweight"
        elif gap_after > underweight_gap:
            row["Post-trade Status"] = "Overweight"
        else:
            row["Post-trade Status"] = "Normal"
        if row["Post-trade Status"] != "Normal":
            off_target_n += 1
            if abs(gap_after) > abs(worst_gap):
                worst_gap, worst_code = gap_after, code

    summary = {
        "Old Market Value (USD)": round(total_before, 2),
        "New Market Value (USD)": round(new_total, 2),
        "Buy (USD)": round(buy_value, 2),
        "Sell (USD)": round(sell_value, 2),
        "Net (USD)": round(buy_value - sell_value, 2),
        "Executed Count": executed_n,
        "Skipped Count": skipped_n,
        "Still Off Target": off_target_n,
        "Max Residual Gap %": round(worst_gap, 2),
        "Max Residual Ticker": worst_code,
    }
    return {"rows": rows, "summary": summary}


def backtest_rules(portfolio: list, history_map: dict,
                   window: int = _RULE_WINDOW, lookback: int = 250,
                   names: dict = None) -> dict:
    """规则历史回测（纯函数）：假设持有股数与目标占比不变，按历史收盘价逐日
    模拟再平衡规则在过去的触发情况，验证低配/回撤规则在真实行情下的合理性。

    与线上规则完全同口径（每只持仓各自的 rules 阈值判定）：
    - 每日组合总市值 = Σ 各持仓收盘价 × 股数（取所有持仓共同交易日，日K缺失的持仓跳过）
    - 缺口 = 实际占比 − 目标占比；低配 < −h.rules.underweight_gap；超配 > +h.rules.underweight_gap
    - 回撤 = 收盘价相对过去 window 个交易日最高收盘的跌幅；< −h.rules.drop_threshold 判触发
    - 追加投资条件 = 低配 且 回撤触发

    入参：
      portfolio       持仓列表 [{code, quantity, target_weight, rules?}]
      history_map     {code: 日K DataFrame（含 date/close 列）}，与线上检测共用
      window          回撤观察窗口（交易日数，默认 66）
      lookback        回测取最近多少交易日（默认 250 ≈ 近1年）
      names           {code: 名称}，可选

    返回 dict（数据不足时返回 {"error": 原因}）：
      start / end / days      回测区间与交易日数
      trigger_days            有任一持仓被关注（非正常或回撤触发）的天数
      add_days / reduce_days  出现建议加仓 / 建议减仓的天数
      avg_watch               每日关注持仓数均值
      daily                   DataFrame：date / 关注数 / 加仓数 / 可加仓数 / 减仓数 / 观察数
      per_stock               DataFrame：代码 / 名称 / 回撤触发天数 / 低配天数 / 追加条件天数 / 首次触发 / 最近触发
    """
    codes = [h["code"] for h in portfolio]
    qty = {h["code"]: float(h["quantity"]) for h in portfolio}
    tgt = {h["code"]: float(h["target_weight"]) for h in portfolio}
    rules_map = {h["code"]: get_rules(h) for h in portfolio}  # {code: (dt, ug)}

    # 1) 构造「日期 × 收盘价」面板：取各持仓共同交易日，避免某只停牌/缺数据污染组合占比
    close_map = {}
    for c in codes:
        hist = history_map.get(c)
        if hist is None or hist.empty or "close" not in hist.columns or "date" not in hist.columns:
            continue
        sub = hist[["date", "close"]].copy()
        sub.columns = ["date", c]
        close_map[c] = sub.set_index("date")[c]
    if len(close_map) < 1:
        return {"error": "Not enough daily price history to backtest (retry later or check that holdings have history)."}
    panel = pd.concat(close_map.values(), axis=1, join="inner")
    panel = panel.dropna().tail(lookback)
    if len(panel) < max(window + 5, 30):
        return {"error": f"Only {len(panel)} common trading days; the backtest needs at least {max(window + 5, 30)} days of history."}

    panel = panel.reset_index().rename(columns={"index": "date"})
    dates = panel["date"]
    n_days = len(panel)

    # 2) 逐日组合市值与回撤（滚动最高收盘，与线上 analyze_trend 同口径）
    total = sum(panel[c] * qty[c] for c in close_map)
    roll_high = panel[list(close_map)].rolling(window, min_periods=window).max()
    dd = (panel[list(close_map)] / roll_high - 1) * 100

    daily_rows = []
    watch_list = []
    for i in range(n_days):
        day_total = float(total.iloc[i])
        if day_total <= 0:
            continue
        add_n = can_n = reduce_n = watch_n = obs_n = 0
        for c in close_map:
            close = float(panel[c].iloc[i])
            actual_pct = close * qty[c] / day_total * 100
            gap = actual_pct - tgt[c]
            d = float(dd[c].iloc[i]) if not pd.isna(dd[c].iloc[i]) else None
            _dt, _ug = rules_map[c]
            low = gap < -_ug
            over = gap > _ug
            dd_trig = d is not None and d < -_dt
            if low and dd_trig:
                add_n += 1
            elif low:
                can_n += 1
            elif over:
                reduce_n += 1
            elif dd_trig:
                obs_n += 1
            if (low or over or dd_trig):
                watch_n += 1
        daily_rows.append({"date": dates.iloc[i], "Watch Count": watch_n, "Buys": add_n,
                           "Can Add": can_n, "Sells": reduce_n, "Watch": obs_n})
        if watch_n > 0:
            watch_list.append(dates.iloc[i])
    daily = pd.DataFrame(daily_rows)

    # 3) 每只持仓回测统计
    per_rows = []
    for c in close_map:
        closes = panel[c]
        dd_s = dd[c]
        total_s = total
        low_days = dd_days = add_days_c = 0
        trig_dates = []
        _dt, _ug = rules_map[c]
        for i in range(n_days):
            if float(total_s.iloc[i]) <= 0:
                continue
            actual_pct = float(closes.iloc[i]) * qty[c] / float(total_s.iloc[i]) * 100
            gap = actual_pct - tgt[c]
            d = float(dd_s.iloc[i]) if not pd.isna(dd_s.iloc[i]) else None
            low = gap < -_ug
            dd_trig = d is not None and d < -_dt
            if low:
                low_days += 1
            if dd_trig:
                dd_days += 1
            if low and dd_trig:
                add_days_c += 1
            if low or dd_trig:
                trig_dates.append(dates.iloc[i])
        name = (names or {}).get(c) or "Quote unavailable"
        per_rows.append({
            "Ticker": c,
            "Name": name,
            "Drawdown Days": dd_days,
            "Underweight Days": low_days,
            "Add-condition Days": add_days_c,
            "First Trigger": (trig_dates[0].strftime("%Y-%m-%d") if trig_dates else "--"),
            "Latest Trigger": (trig_dates[-1].strftime("%Y-%m-%d") if trig_dates else "--"),
        })

    return {
        "start": dates.iloc[0].strftime("%Y-%m-%d"),
        "end": dates.iloc[-1].strftime("%Y-%m-%d"),
        "days": len(daily),
        "trigger_days": len(watch_list),
        "add_days": int((daily["Buys"] > 0).sum()),
        "reduce_days": int((daily["Sells"] > 0).sum()),
        "avg_watch": round(float(daily["Watch Count"].mean()), 2),
        "daily": daily,
        "per_stock": pd.DataFrame(per_rows),
    }
