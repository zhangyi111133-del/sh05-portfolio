"""技术面位置指标（纯函数，供「当日走势」页与后续持仓表复用）。

设计口径（与项目既有规则保持独立）：
- 所有窗口都按交易日数计，与 data_feed.RANGE_DAYS 的语义一致；
- 指标只做「位置提示」，不参与再平衡权重、不影响调仓推演的整股执行逻辑；
- 数据不足时返回 None，不抛异常、不给假数值。

窗口与口径（2026-11 修订）：
- LONG_WINDOW = 250        ≈ 52 周，用于历史分位与 52 周高低点
- LEVEL_WINDOW = 60        ≈ 近 3 月，只用于「区间上沿 / 下沿」参考
- RSI_PERIOD = 14          RSI 用 Wilder 平滑（TradingView / stockanalysis 同口径）
- 支撑阻力不再取「60 日单点极值」，而是 k=3 分形摆动点 + 容差聚类得到的「有效水平」：
  同一个价位被反复触碰才算水平；只出现一次的尖峰不配叫阻力位（实测 NVDA 60 日最高价
  出现在 31 根之前、±1% 内只有 1 根触碰，现价距它 +61%，参考价值接近 0）。
"""

import numpy as np
import pandas as pd

LONG_WINDOW = 250        # 历史分位 / 52 周高低点窗口
LEVEL_WINDOW = 250       # 摆动点取样窗口（约 1 年价格结构；60 天在急跌行情里几乎没有可聚类的高点）
RANGE_WINDOW = 60        # 区间上沿 / 下沿窗口（原「60 日极值」口径）
RSI_PERIOD = 14

SWING_K = 3              # 分形摆动点：左右各 3 根都没超过它，才算一个局部极值
ATR_PERIOD = 14
ATR_TOL_MULT = 0.5       # 聚类容差 = 0.5 × ATR14
MIN_TOL_PCT = 0.5        # 容差下限：价格的 0.5%，防止低波动股把两个价位并成一个
MAX_LEVEL_GAP_PCT = 20.0 # 只在现价上下 20% 内找有效水平；更远的价位对短线没有意义
RECENCY_WEIGHT = 0.3     # 打分里「最近一次触碰」的权重，其余给「触碰次数」


# ===================== RSI =====================
def rsi_wilder(closes, period: int = RSI_PERIOD) -> float:
    """标准 Wilder RSI（0~100）。

    与「简单滚动均值」版本的区别：Wilder 用递推平滑
        avg_gain_t = (avg_gain_{t-1} × (period-1) + gain_t) / period
    首值取前 period 个涨跌幅的算术平均。TradingView、stockanalysis 统计页都按这个口径，
    实测同一段 NVDA 日线：简单均值 15.82 / Wilder 21.10 / 站点 21.10，差 5 个点足够改变结论
    （15.8 会被读成「极度超卖」，21.1 只是「超卖」）。
    """
    s = pd.to_numeric(pd.Series(closes), errors="coerce").astype(float).dropna()
    if len(s) < period + 1:
        return float("nan")
    delta = s.diff().iloc[1:]
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = float(gain.iloc[:period].mean())
    avg_loss = float(loss.iloc[:period].mean())
    for g, l in zip(gain.iloc[period:], loss.iloc[period:]):
        avg_gain = (avg_gain * (period - 1) + float(g)) / period
        avg_loss = (avg_loss * (period - 1) + float(l)) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def rsi_simple(closes, period: int = RSI_PERIOD) -> float:
    """旧口径（简单滚动均值）。保留只用于对照与解释历史读数，不再作为展示主值。"""
    s = pd.to_numeric(pd.Series(closes), errors="coerce").astype(float).dropna()
    if len(s) < period + 1:
        return float("nan")
    delta = s.diff()
    gain = delta.clip(lower=0).rolling(period).mean().iloc[-1]
    loss = (-delta.clip(upper=0)).rolling(period).mean().iloc[-1]
    if pd.isna(gain) or pd.isna(loss):
        return float("nan")
    if loss == 0:
        return 100.0 if gain > 0 else 50.0
    rs = gain / loss
    return 100.0 - 100.0 / (1.0 + rs)


# 兼容旧调用：模块内 / 外部若引用了 _rsi，得到的是 Wilder 版本
_rsi = rsi_wilder


def rsi_label(value: float) -> str:
    """RSI 读数 → 中文状态。阈值 70 / 30 是通用超买超卖线，50 以上算强势区。"""
    if value is None or pd.isna(value):
        return "—"
    if value >= 70:
        return "Overbought"
    if value <= 30:
        return "Oversold"
    return "Neutral"


def atr(hist: pd.DataFrame, period: int = ATR_PERIOD) -> float:
    """ATR(14)：真实波幅的简单均值，用作价位聚类容差（不参与涨跌判断）。"""
    if hist is None or hist.empty or len(hist) < period + 1:
        return float("nan")
    h = hist["high"].astype(float).to_numpy()
    l = hist["low"].astype(float).to_numpy()
    c = hist["close"].astype(float).to_numpy()
    prev_c = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum.reduce([h - l, np.abs(h - prev_c), np.abs(l - prev_c)])
    return float(np.mean(tr[-period:]))


# ===================== 摆动点与有效水平 =====================
def swing_points(hist: pd.DataFrame, k: int = SWING_K) -> list:
    """k=3 分形摆动点：左右各 k 根都没超过它，才算一个局部高/低点。

    返回 [(idx, price, 'high'|'low'), ...]，按 idx 升序。
    判定用「窗口最大值 + 严格高于左右相邻」：只有窗口最大值不够——整段横盘时
    每个点都是窗口最大值，会凭空造出一堆假水平；要求它确实高过左右两侧才算拐点。
    """
    if hist is None or hist.empty:
        return []
    n = len(hist)
    if n < 2 * k + 1:
        return []
    highs = hist["high"].astype(float).to_numpy()
    lows = hist["low"].astype(float).to_numpy()
    points = []
    for i in range(k, n - k):
        win_h = highs[i - k:i + k + 1]
        win_l = lows[i - k:i + k + 1]
        if highs[i] >= win_h.max() and highs[i] > highs[i - 1] and highs[i] > highs[i + 1]:
            points.append((i, float(highs[i]), "high"))
        if lows[i] <= win_l.min() and lows[i] < lows[i - 1] and lows[i] < lows[i + 1]:
            points.append((i, float(lows[i]), "low"))
    return points


def cluster_levels(points: list, tol: float, n_bars: int) -> list:
    """把摆动点按价格接近程度聚成「水平」，并给每个水平打有效性分。

    - 容差 tol 内的点归为同一水平（取均值作为水平价）；
    - touches   = 命中次数（真正被反复验证的次数）；
    - last_idx  = 最近一次触碰所在位置，用于判断这个水平是否还有效；
    - score     = 触碰次数为主 + 最近程度为辅（RECENCY_WEIGHT）。
    只出现一次的点也会保留，但分数低，排在后面。
    """
    if not points:
        return []
    levels = []
    for idx, price, kind in sorted(points, key=lambda p: p[1]):
        if levels and abs(price - levels[-1]["price"]) <= tol:
            lv = levels[-1]
            lv["price"] = (lv["price"] * lv["touches"] + price) / (lv["touches"] + 1)
            lv["touches"] += 1
            lv["last_idx"] = max(lv["last_idx"], idx)
            lv["kinds"].add(kind)
        else:
            levels.append({"price": price, "touches": 1, "first_idx": idx,
                           "last_idx": idx, "kinds": {kind}})
    max_touch = max(lv["touches"] for lv in levels)
    for lv in levels:
        recency = (lv["last_idx"] / max(n_bars - 1, 1))
        lv["score"] = lv["touches"] / max_touch + RECENCY_WEIGHT * recency
    return levels


def support_resistance(hist: pd.DataFrame,
                       window: int = LEVEL_WINDOW,
                       k: int = SWING_K,
                       max_gap_pct: float = MAX_LEVEL_GAP_PCT) -> dict | None:
    """在近 window 根日线里找现价最近的有效支撑 / 阻力。

    做法（论文里可写「分形摆动点 + ATR 容差聚类 + 命中次数筛选」）：
    1. 取近 window 根的 k=3 分形高低点（含高点与低点，不区分角色）；
    2. 容差 = max(0.5×ATR14, 现价 0.5%)，把 ±容差内的点聚成一个水平；
    3. 优先取「触碰 ≥ 2 次」的水平，再按距现价最近排序（同一容差带内触碰多的优先）——
       阻力要回答的是「上方最近的一堵墙在哪」，不是「历史上最响的一堵墙在哪」；
    4. 只认 max_gap_pct 以内的水平：更远的价位对短线判断没有意义，直说「附近无有效水平」；
    5. 不按「原来是高点 / 低点」贴标签，改按现价上下侧归类——价格站上去的原阻力自动变成支撑
       （role flip），这是技术分析的标准约定，也避免维护一套「改判」状态。

    窗口用 250 根（约 1 年）而不是 60 根：实测 NVDA 急跌段的 60 根里只有 5 个聚类水平，
    现价上方最近的有效水平在 +40% 之外，等于没有参考；放到 1 年窗口才有 171（触碰 7 次）
    这种真正压制过价格的水平。

    返回 None 表示样本太少（不足 20 根）。
    """
    if hist is None or hist.empty or len(hist) < 20:
        return None
    win = hist.tail(window).reset_index(drop=True)
    last = float(win["close"].iloc[-1])
    if last <= 0:
        return None

    a = atr(hist)
    tol = max((a * ATR_TOL_MULT) if not pd.isna(a) else 0.0, last * MIN_TOL_PCT / 100.0)

    pts = swing_points(win, k=k)
    levels = cluster_levels(pts, tol, len(win))
    if not levels:
        return {"resistance": None, "support": None,
                "resistance_touches": 0, "support_touches": 0,
                "no_resistance": True, "no_support": True,
                "tol": tol, "n_levels": 0}

    above = [lv for lv in levels if lv["price"] > last and
             (lv["price"] / last - 1) * 100 <= max_gap_pct]
    below = [lv for lv in levels if lv["price"] < last and
             (last / lv["price"] - 1) * 100 <= max_gap_pct]

    def _pick(cands):
        if not cands:
            return None
        strong = [lv for lv in cands if lv["touches"] >= 2]
        pool = strong or cands
        # 先按「差几个容差带」排，同带内触碰多的优先
        return min(pool, key=lambda lv: (round(abs(lv["price"] - last) / tol if tol else 0),
                                         -lv["touches"]))

    res = _pick(above)
    sup = _pick(below)
    return {
        "resistance": res["price"] if res else None,
        "support": sup["price"] if sup else None,
        "resistance_touches": int(res["touches"]) if res else 0,
        "support_touches": int(sup["touches"]) if sup else 0,
        "no_resistance": res is None,
        "no_support": sup is None,
        "tol": tol,
        "n_levels": len(levels),
    }


def position_label(pctile: float) -> str:
    """历史分位 → 中文位置标签。阈值 80 / 20 与「高分位=偏贵区」的直觉一致。"""
    if pctile is None or pd.isna(pctile):
        return "—"
    if pctile >= 80:
        return "High"
    if pctile <= 20:
        return "Low"
    return "Mid"


def technical_position(hist: pd.DataFrame,
                       long_window: int = LONG_WINDOW,
                       range_window: int = RANGE_WINDOW,
                       level_window: int = LEVEL_WINDOW,
                       rsi_external: float = None,
                       rsi_external_src: str = "") -> dict | None:
    """计算技术位置。

    参数：
        hist            至少含 date/close/high/low 的日K表（升序）
        rsi_external    第三方现成 RSI（如 stockanalysis 统计页）；None 表示没有
        rsi_external_src 该值的来源名，用于界面标注

    返回 dict：
      last              最新收盘
      pctile            现价在近 long_window 个交易日收盘区间中的分位（0~100）
      n_long            分位实际取样天数
      high_52w/low_52w  近 long_window 的最高 / 最低价（用 high/low 列，非收盘）
      dist_high_pct     现价距 52 周高点（负值=低于高点）
      dist_low_pct      现价距 52 周低点（正值=高于低点）
      level             高位 / 中位 / 低位
      ma20/ma60         20 / 60 日均线（收盘价均线）
      dev20_pct/dev60_pct 现价相对 MA20 / MA60 的偏离%
      rsi14             展示用 RSI：有第三方值就取第三方，否则自算 Wilder
      rsi14_self        自算 Wilder 值（始终给出，便于对照）
      rsi14_src         取值来源（"stockanalysis" 或 "self"）
      resistance/support            有效阻力 / 支撑（摆动点聚类；无则 None）
      resistance_touches/support_touches 该水平被触碰的次数
      no_resistance/no_support      附近是否没有有效水平
      dist_res_pct/dist_sup_pct     现价距有效阻力 / 支撑%（无水平时为 nan）
      range_high/range_low          近 range_window 的最高 / 最低价（区间上沿/下沿，原极值口径）
      dist_range_high_pct/dist_range_low_pct 现价距区间上沿 / 下沿%
    """
    if hist is None or hist.empty or len(hist) < 20:
        return None
    for col in ("close", "high", "low"):
        if col not in hist.columns:
            return None

    last = float(hist["close"].iloc[-1])
    if last <= 0:
        return None

    long_win = hist.tail(long_window) if long_window else hist
    range_win = hist.tail(range_window) if range_window else hist

    closes = long_win["close"]
    pctile = float((closes < last).sum()) / max(len(closes) - 1, 1) * 100.0
    high_52w = float(long_win["high"].max())
    low_52w = float(long_win["low"].min())

    ma20 = float(hist["close"].tail(20).mean())
    ma60 = float(hist["close"].tail(60).mean()) if len(hist) >= 60 else float("nan")

    range_high = float(range_win["high"].max())
    range_low = float(range_win["low"].min())

    rsi_self = rsi_wilder(hist["close"])
    ext = pd.to_numeric(pd.Series([rsi_external]), errors="coerce").iloc[0]
    if pd.notna(ext) and 0 <= float(ext) <= 100:
        rsi_value = float(ext)
        rsi_src = rsi_external_src or "external"
    else:
        rsi_value = rsi_self
        rsi_src = "self"

    sr = support_resistance(hist, window=level_window) or {}

    def _dist(level):
        return (last / level - 1) * 100.0 if level and level > 0 else float("nan")

    return {
        "last": last,
        "pctile": pctile,
        "n_long": int(len(long_win)),
        "high_52w": high_52w,
        "low_52w": low_52w,
        "dist_high_pct": (last / high_52w - 1) * 100.0 if high_52w > 0 else float("nan"),
        "dist_low_pct": (last / low_52w - 1) * 100.0 if low_52w > 0 else float("nan"),
        "level": position_label(pctile),
        "ma20": ma20,
        "ma60": ma60,
        "dev20_pct": (last / ma20 - 1) * 100.0 if ma20 > 0 else float("nan"),
        "dev60_pct": (last / ma60 - 1) * 100.0 if ma60 and ma60 > 0 else float("nan"),
        "rsi14": rsi_value,
        "rsi14_self": rsi_self,
        "rsi14_src": rsi_src,
        "resistance": sr.get("resistance"),
        "support": sr.get("support"),
        "resistance_touches": sr.get("resistance_touches", 0),
        "support_touches": sr.get("support_touches", 0),
        "no_resistance": sr.get("no_resistance", True),
        "no_support": sr.get("no_support", True),
        "dist_res_pct": _dist(sr.get("resistance")),
        "dist_sup_pct": _dist(sr.get("support")),
        "range_high": range_high,
        "range_low": range_low,
        "dist_range_high_pct": (last / range_high - 1) * 100.0 if range_high > 0 else float("nan"),
        "dist_range_low_pct": (last / range_low - 1) * 100.0 if range_low > 0 else float("nan"),
    }
