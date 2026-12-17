# -*- coding: utf-8 -*-
"""交易流水与成本 / 盈亏的纯函数层（不依赖 Streamlit，可单测）。

设计要点（2026-11-26）：
- 一笔成交只记「日期 / 代码 / 买卖 / 数量 / 成交价 / 手续费」，持仓数量由流水推导，
  不再让用户自己心算改数字——这是导师说的「买卖后持仓不即时更新」的解法。
- 成本价用**移动加权平均**：买入把手续费计入成本，卖出不改成本价、只减数量，
  卖光后成本清零，再买重新起算。
- 盈亏分两层：**价差**（已实现 = Σ(卖价 − 成本价) × 卖出量 − 卖出手续费；
  未实现 = (现价 − 成本价) × 持有量）与**现金分红**（每股股息 × 股数 − 预扣税）。
  总收益 = 已实现 + 未实现 + 分红净额；分红不改成本价，避免卖出时把同一笔钱算两遍。
- 分红单独存 `income` 列表，与成交流水分开：它不影响股数与成本，只影响现金收益。
- 期初成本是一笔 `kind="opening"` 的买入记录：没有真实成交价时，用「首次留存快照日
  的收盘价」估算，页面上明确标注为估算，之后可整批重建或逐笔修正。
"""

from __future__ import annotations

import math
from datetime import date as _date
from datetime import datetime
from zoneinfo import ZoneInfo

from stock_library import get_stock_name

SIDE_BUY = "buy"
SIDE_SELL = "sell"
KIND_OPENING = "opening"
KIND_TRADE = "trade"
KIND_DIVIDEND = "dividend"

SIDE_LABEL = {SIDE_BUY: "Buy", SIDE_SELL: "Sell"}
KIND_LABEL = {KIND_OPENING: "Opening", KIND_TRADE: "Trade"}
EPS = 1e-9

ET_TZ = "America/New_York"


def et_today() -> str:
    """Today's date in US Eastern time (YYYY-MM-DD).

    A US trading day is dated on the East Coast: 08:00 Beijing is 19:00 the
    previous day in New York, so a Beijing date would file a fill one day
    late. Falls back to the local date if the time zone is unavailable.
    """
    try:
        return datetime.now(ZoneInfo(ET_TZ)).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def _num(v):
    """转成有限浮点数；空值 / 非数字 / NaN / inf 返回 None。"""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _date_str(v) -> str:
    """把日期统一成 YYYY-MM-DD；非法的返回空串。"""
    if isinstance(v, _date):
        return v.isoformat()
    s = str(v or "").strip()
    if not s:
        return ""
    try:
        return _date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        return ""


def validate_split(trades: list, code: str, ratio, split_date: str) -> list:
    """校验一次拆股/合股调整，返回错误清单（空 = 可以应用）。

    ratio 语义：1 拆 10 填 10；10 合 1 填 0.1。必须 > 0 且 ≠ 1。
    生效日之前必须有该代码的流水，否则没有可换算的对象。
    """
    errs = []
    r = _num(ratio)
    if r is None or r <= 0:
        errs.append("Split ratio must be greater than 0")
    elif abs(r - 1) < EPS:
        errs.append("Split ratio cannot be 1 (1 means no change)")
    if not _date_str(split_date):
        errs.append("Effective date must be YYYY-MM-DD")
        return errs
    c = str(code or "").strip().upper()
    before = [t for t in trades if str(t.get("code") or "").upper() == c
              and str(t.get("date") or "") < _date_str(split_date)]
    if not before:
        errs.append(f"{c} has no trade before {split_date}; nothing to adjust")
    return errs


def detect_splits(trades: list, stats_by_code: dict, applied_splits: list = None):
    """按统计页的「最近一次拆股」自动识别并应用到流水。

    stats_by_code: {code: fetch_stats(code) 的返回值}，其中含 split_date / split_ratio。
    返回 (new_trades, events, notes)：
      events 为本次应用的事件（调用方追加到 data["splits"] 并落盘）；
      notes  为跳过的原因（信息展示用）。

    只处理「最近一次」拆股——数据源只给最近一次；更早的拆股需要手动补。
    生效日之前没有该代码流水时跳过（说明拆股发生在建仓之前，已体现在当前价格里）。
    """
    applied = {(str(s.get("code") or "").upper(), str(s.get("date") or ""))
               for s in (applied_splits or [])}
    out, events, notes = list(trades), [], []
    for code, info in (stats_by_code or {}).items():
        if not isinstance(info, dict):
            continue
        c = str(code or "").strip().upper()
        sd = str(info.get("split_date") or "")
        ratio = _num(info.get("split_ratio"))
        if not sd or ratio is None or abs(ratio - 1) < EPS:
            continue
        if (c, sd) in applied:
            continue
        errs = validate_split(out, c, ratio, sd)
        if errs:
            # "No trade before the effective date" is the common case: the split
            # happened before the position was opened, so do not bother the user.
            if "has no trade before" not in "; ".join(errs):
                notes.append(f"{c} {sd}: {'; '.join(errs)}")
            continue
        out = apply_split(out, c, ratio, sd)
        events.append({"code": c, "date": sd, "ratio": float(ratio),
                       "type": str(info.get("split_type") or ""), "auto": True})
    return out, events, notes


def apply_split(trades: list, code: str, ratio, split_date: str) -> list:
    """按拆股/合股比例换算该代码在生效日之前的全部流水。

    拆股前买入 10 股 @1200 → 1 拆 10 后变成 100 股 @120（总成本不变）；
    合股方向相反（ratio=0.1）。生效日及之后的成交本来就是新股本，不动。
    手续费是现金支出，不随股数缩放。

    返回新列表（原列表不改），数量保留 6 位、价格 4 位小数。
    """
    r = float(ratio)
    day = _date_str(split_date)
    c = str(code or "").strip().upper()
    out = []
    for t in trades:
        t = dict(t)
        if (str(t.get("code") or "").upper() == c
                and str(t.get("date") or "") < day):
            t["quantity"] = round(float(t.get("quantity") or 0) * r, 6)
            t["price"] = round(float(t.get("price") or 0) / r, 4)
            note = str(t.get("note") or "").strip()
            tag = f"Split adjustment ×{r:g} (effective {day})"
            t["note"] = (note + "；" + tag) if note else tag
        out.append(t)
    return out


def normalize_trade(t: dict) -> dict:
    """把一条流水规整成落盘格式；缺字段给默认值，不做业务校验。"""
    return {
        "id": str(t.get("id") or ""),
        "kind": KIND_OPENING if t.get("kind") == KIND_OPENING else KIND_TRADE,
        "date": _date_str(t.get("date")),
        "code": str(t.get("code") or "").strip().upper(),
        "side": SIDE_SELL if t.get("side") == SIDE_SELL else SIDE_BUY,
        "quantity": _num(t.get("quantity")) or 0.0,
        "price": _num(t.get("price")) or 0.0,
        "fee": max(0.0, _num(t.get("fee")) or 0.0),
        "note": str(t.get("note") or ""),
    }


def next_id(trades: list) -> str:
    """生成下一个流水号 t0001 / t0002 …… 取「已用最大号 + 1」。

    不能取最小空缺号：删掉中间一笔后再新增，会复用旧号，而同日多笔是按 id
    排序的，复用号可能把新成交排到已有成交之前，改变成本重放顺序。
    """
    used = set()
    for t in trades or []:
        s = str(t.get("id") or "")
        if s.startswith("t") and s[1:].isdigit():
            used.add(int(s[1:]))
    n = max(used) + 1 if used else 1
    return f"t{n:04d}"


def build_opening_trades(holdings: list, trades: list, price_by_code: dict,
                         on_date: str, stamp_by_code: dict = None,
                         prefix: str = "Opening") -> tuple:
    """Create opening buys for tickers that have no trade log at all.

    Cost price is replayed from the trade log (moving weighted average), not a
    stored field — writing holdings without a trade means there is no cost, and
    every page then shows a dash. Loading the demo portfolio and CSV import both
    need this step, so they share this single function instead of each inventing
    its own price convention.

    Returns (new_trades, added_codes, missing_codes):
        new_trades    opening records ready to append (ids continue the sequence)
        added_codes   tickers that got a cost
        missing_codes tickers without a usable price; never written at 0
    """
    stamps = {str(k or "").strip().upper(): v for k, v in (stamp_by_code or {}).items()}
    existing = {str(t.get("code") or "").strip().upper() for t in (trades or [])}
    seq = list(trades or [])
    new, added, missing = [], [], []
    for h in holdings or []:
        code = str(h.get("code") or "").strip().upper()
        if not code or code in existing:
            continue
        qty = _num(h.get("quantity")) or 0.0
        if qty <= EPS:
            continue
        px = _num((price_by_code or {}).get(code))
        if px is None or px <= 0:
            missing.append(code)
            continue
        stamp = str(stamps.get(code) or "").strip()
        rec = normalize_trade({
            "id": next_id(seq),
            "kind": KIND_OPENING,
            "date": on_date,
            "code": code,
            "side": SIDE_BUY,
            "quantity": qty,
            "price": px,
            "fee": 0.0,
            "note": f"{prefix} ({stamp or on_date} estimate)",
        })
        seq.append(rec)
        new.append(rec)
        added.append(code)
        existing.add(code)
    return new, added, missing


def position_asof(trades: list, code: str, on_date: str) -> float:
    """按成交日期回放，返回某代码在 on_date 收盘时的持股数。

    页面校验卖出数量时不能只看「当前持有」：用户可以把卖出日期改到建仓之前，
    当前数量够、但那一天并没有股票；apply_trades 重放时会跳过这笔卖出，
    结果流水里有卖出、持仓却没减少。这里只回放日期 <= on_date 的流水，
    同日流水按 id 排序（新流水号是最大号 + 1，排在已有同日流水之后）。
    """
    code = str(code or "").strip().upper()
    cutoff = str(on_date or "")
    subset = [t for t in (trades or [])
              if str(t.get("date") or "") and str(t.get("date")) <= cutoff]
    positions, _ = apply_trades(subset)
    return float((positions.get(code) or {}).get("quantity", 0.0) or 0.0)


def validate_trade(trade: dict, holding_qty: float | None = None) -> list:
    """校验一笔成交，返回错误清单（空 = 通过）。

    `holding_qty` 是**这笔成交之前**的持有数量；卖出时用它拦「卖超」。
    """
    errors = []
    side = trade.get("side")
    if side not in (SIDE_BUY, SIDE_SELL):
        errors.append("Side must be Buy or Sell")
    if not trade.get("date"):
        errors.append("Date must be YYYY-MM-DD")
    elif str(trade.get("date")) > _date.today().isoformat():
        # The trade log records executed fills only: a future date would be replayed
        # straight away, inflating quantity / market value / weights and feeding the
        # rebalance advice with shares that are not held yet.
        errors.append(f"Trade date {trade.get('date')} is in the future; "
                      "the log only records executed trades")
    if not trade.get("code"):
        errors.append("Ticker cannot be empty")
    qty = _num(trade.get("quantity"))
    price = _num(trade.get("price"))
    fee = _num(trade.get("fee", 0)) or 0.0
    if qty is None or qty <= 0:
        errors.append("Quantity must be greater than 0")
    if price is None or price <= 0:
        errors.append("Trade price must be greater than 0")
    if fee < 0:
        errors.append("Fee cannot be negative")
    if side == SIDE_SELL and qty is not None:
        held = _num(holding_qty) or 0.0
        if qty > held + EPS:
            errors.append(f"Sell quantity {qty:g} exceeds the {held:g} shares held at that date")
    return errors


def normalize_income(rec: dict) -> dict:
    """Normalise one dividend record: gross = per-share × shares, net = gross − withholding tax.

    The amount is derived from the quantities instead of being typed twice: a broker
    statement gives per-share dividend, shares and tax as the raw facts, so a separate
    gross input would only create chances to disagree. An explicitly supplied gross
    (e.g. back-solved from the cash actually received) still wins.
    """
    per = max(0.0, _num(rec.get("per_share")) or 0.0)
    shares = max(0.0, _num(rec.get("shares")) or 0.0)
    gross = _num(rec.get("gross"))
    if gross is None or gross < 0:
        gross = per * shares
    tax = max(0.0, _num(rec.get("tax")) or 0.0)
    tax = min(tax, gross)
    return {
        "id": str(rec.get("id") or ""),
        "date": _date_str(rec.get("date")),
        "code": str(rec.get("code") or "").strip().upper(),
        "per_share": per,
        "shares": shares,
        "gross": gross,
        "tax": tax,
        "net": gross - tax,
        "note": str(rec.get("note") or ""),
        # Auto-sync only: ex_date drives de-duplication, source separates auto from manual
        "ex_date": _date_str(rec.get("ex_date")),
        "source": "auto" if str(rec.get("source") or "") == "auto" else "manual",
    }


def next_income_id(incomes: list) -> str:
    """Next dividend id i0001 / i0002 ... same rule as next_id: highest used + 1."""
    used = set()
    for r in incomes or []:
        s = str(r.get("id") or "")
        if s.startswith("i") and s[1:].isdigit():
            used.add(int(s[1:]))
    n = max(used) + 1 if used else 1
    return f"i{n:04d}"


def validate_income(rec: dict, trades: list = None) -> list:
    """Validate one dividend record, returning a list of errors (empty = OK).

    Deliberately does not require "shares ≤ position on that date": dividends are paid
    on the record-date holding, while users often book the cash on the payment date,
    by which time the shares may already be sold. The broker statement is the source
    of truth; we only block clearly impossible input.
    """
    errs = []
    if not rec.get("date"):
        errs.append("Date must be YYYY-MM-DD")
    elif str(rec.get("date")) > _date.today().isoformat():
        errs.append(f"Payment date {rec.get('date')} is in the future; "
                    "dividends not yet paid are excluded from returns")
    code = str(rec.get("code") or "").strip().upper()
    if not code:
        errs.append("Ticker cannot be empty")
    elif trades is not None:
        traded = {str(t.get("code") or "").upper() for t in trades}
        if code not in traded:
            errs.append(f"{code} has no trade record and cannot be matched to a holding")
    per = _num(rec.get("per_share")) or 0.0
    shares = _num(rec.get("shares")) or 0.0
    tax = _num(rec.get("tax")) or 0.0
    if per <= 0:
        errs.append("Dividend per share must be greater than 0")
    if shares <= 0:
        errs.append("Shares must be greater than 0")
    if tax < 0:
        errs.append("Withholding tax cannot be negative")
    if tax > per * shares + EPS:
        errs.append("Withholding tax exceeds the gross dividend")
    return errs


def income_totals(incomes: list) -> dict:
    """Aggregate dividends by ticker: gross / withholding tax / net, plus portfolio total."""
    by_code: dict = {}
    total = {"gross": 0.0, "tax": 0.0, "net": 0.0, "n": 0}
    for rec in (incomes or []):
        r = normalize_income(rec)
        if not r["code"]:
            continue
        d = by_code.setdefault(r["code"], {"gross": 0.0, "tax": 0.0, "net": 0.0, "n": 0})
        for key in ("gross", "tax", "net"):
            d[key] += r[key]
            total[key] += r[key]
        d["n"] += 1
        total["n"] += 1
    return {"by_code": by_code,
            "gross": total["gross"], "tax": total["tax"],
            "net": total["net"], "n": total["n"]}


def apply_trades(trades: list):
    """按时间顺序重放全部流水，返回 (positions, errors)。

    positions: {code: {"quantity", "avg_cost", "realized", "cost_value",
                       "buy_qty", "sell_qty", "invested"}}
    errors: oversell and other business errors; the offending record is skipped and
    the rest are replayed so the bad row can be located.
    """
    positions: dict = {}
    errors: list = []
    ordered = sorted(
        [normalize_trade(t) for t in (trades or [])],
        key=lambda t: (t["date"], t["id"]),
    )
    for t in ordered:
        code = t["code"]
        if not code:
            continue
        pos = positions.setdefault(code, {
            "quantity": 0.0, "avg_cost": 0.0, "realized": 0.0,
            "cost_value": 0.0, "buy_qty": 0.0, "sell_qty": 0.0, "invested": 0.0,
        })
        q, p, f = t["quantity"], t["price"], t["fee"]
        if t["side"] == SIDE_BUY:
            new_qty = pos["quantity"] + q
            if new_qty <= EPS:
                continue
            pos["cost_value"] = pos["cost_value"] + q * p + f
            pos["invested"] += q * p + f
            pos["quantity"] = new_qty
            pos["avg_cost"] = pos["cost_value"] / new_qty
            pos["buy_qty"] += q
        else:
            if q > pos["quantity"] + EPS:
                errors.append(f"{t['date']} {code} sell {q:g} shares exceeds the {pos['quantity']:g} held at that time")
                continue
            # 已实现盈亏按卖出前的移动加权成本算；同时把卖掉的这部分成本从
            # cost_value 里扣掉，否则「先卖一半再买」会把已卖出部分的成本
            # 继续留在池子里，下一次买入的均价被虚高。
            cost_out = pos["avg_cost"] * q
            pos["realized"] += (p - pos["avg_cost"]) * q - f
            pos["cost_value"] = max(0.0, pos["cost_value"] - cost_out)
            pos["quantity"] -= q
            pos["sell_qty"] += q
            # 成本价不变；卖光则清零，避免残留一个没有数量支撑的成本
            if pos["quantity"] <= EPS:
                pos["quantity"] = 0.0
                pos["cost_value"] = 0.0
                pos["avg_cost"] = 0.0
    return positions, errors


def reconcile_with_trades(holdings: list, trades: list) -> list:
    """版本回滚后用流水校正数量：数量以流水为准，占比/组合保留快照。

    - 快照里有的代码：数量改成流水推导的数量；流水说已卖光（0 股）的不复活；
    - 流水中持有、快照里没有的代码：补回来，目标占比置 0（快照没给目标，不臆造）；
    - 没有任何流水的代码：数量沿用快照（那是 CSV 导入或手工录入的持仓）。
    """
    positions, _ = apply_trades(trades)
    traded = {str(t.get("code") or "").upper() for t in trades}
    out, seen = [], set()
    for h in holdings:
        code = str(h.get("code") or "").upper()
        if code in traded:
            qty = float((positions.get(code) or {}).get("quantity", 0) or 0)
            if qty <= EPS:
                continue
            h = dict(h)
            h["quantity"] = qty
        out.append(h)
        seen.add(code)
    for code, pos in positions.items():
        if code not in seen and float(pos["quantity"]) > EPS:
            out.append({"code": code, "quantity": float(pos["quantity"]),
                        "target_weight": 0.0})
    return out


def sync_holdings(portfolio: list, positions: dict) -> list:
    """用流水的数量覆盖持仓数量；卖光的代码从组合移除，没流水的持仓原样保留。

    目标占比、逐只阈值不在这里改——只改数量，避免把「多少股」和「想配多少」混在一起。
    """
    out = []
    for h in portfolio:
        code = str(h.get("code") or "").upper()
        pos = positions.get(code)
        qty = float(pos["quantity"]) if pos else float(h.get("quantity", 0) or 0)
        if qty <= EPS:
            continue
        h = dict(h)
        h["quantity"] = qty
        out.append(h)
    return out


def position_rows(holdings: list, positions: dict, quotes: dict,
                  incomes: list = None) -> list:
    """Build the cost & P&L table: qty / cost / price / unrealised / return / realised / dividends.

    Each row also carries `dividend_net` (net cash received for that ticker) and
    `total_return` (unrealised + realised + net dividends), so "how much did this
    position actually make me" is visible at a glance.
    """
    div = income_totals(incomes).get("by_code", {}) if incomes else {}
    rows = []
    for h in holdings:
        code = h["code"]
        pos = positions.get(code) or {}
        qty = float(pos.get("quantity", h.get("quantity", 0)) or 0)
        cost = float(pos.get("avg_cost", 0) or 0)
        last = None
        q = quotes.get(code) or {}
        if q.get("price") is not None:
            last = float(q["price"])
        unreal = (last - cost) * qty if (last is not None and cost > 0) else None
        pct = (unreal / (cost * qty) * 100) if (unreal is not None and cost * qty > 0) else None
        realized = float(pos.get("realized", 0) or 0)
        dividend = float((div.get(code) or {}).get("net", 0) or 0)
        rows.append({
            "code": code,
            "name": get_stock_name(code),
            "quantity": qty,
            "avg_cost": cost if cost > 0 else None,
            "last": last,
            "unrealized": unreal,
            "unrealized_pct": pct,
            "realized": realized,
            "dividend_net": dividend,
            "total_return": (unreal or 0.0) + realized + dividend,
            "has_trades": bool(pos),
        })
    return rows


def totals(rows: list, positions: dict = None, incomes: list = None) -> dict:
    """Aggregate unrealised / realised / dividend income and the total return.

    `rows` only covers positions still held; sold-out tickers leave the holdings table
    but their realised P&L and dividends received remain part of historical
    performance, so passing positions / incomes rolls those codes into the totals
    instead of letting the numbers collapse to zero after a full exit.

    The total-return denominator is **cumulative buy cost** (including shares already
    sold), not the cost of what is currently held: after a full exit the current cost
    is 0, which both divides by zero and fails to answer "how much did this make".
    """
    unreal = [r["unrealized"] for r in rows if r.get("unrealized") is not None]
    realized_rows = sum(float(r.get("realized") or 0) for r in rows)
    realized_closed = 0.0
    if positions:
        held_codes = {str(r.get("code") or "").upper() for r in rows}
        realized_closed = sum(
            float((p or {}).get("realized") or 0)
            for code, p in positions.items()
            if str(code or "").upper() not in held_codes
        )
    inc = income_totals(incomes or [])
    cost = sum((r["avg_cost"] or 0) * r["quantity"] for r in rows if r.get("avg_cost"))
    n_with_cost = sum(1 for r in rows if r.get("avg_cost"))
    realized = realized_rows + realized_closed
    unreal_sum = sum(unreal) if unreal else None
    total_return = (unreal_sum or 0.0) + realized + inc["net"]
    invested = sum(float((p or {}).get("invested") or 0) for p in (positions or {}).values())
    return {
        "unrealized": unreal_sum,
        "realized": realized,
        "dividend_gross": inc["gross"],
        "dividend_tax": inc["tax"],
        "dividend_net": inc["net"],
        "dividend_n": inc["n"],
        "total_return": total_return,
        "invested": invested,
        "total_return_pct": (total_return / invested * 100.0) if invested > 0 else None,
        "cost": cost,
        "n_with_cost": n_with_cost,
        "n_with_quote": len(unreal),
        "n_total": len(rows),
    }


def _today_flow(trades: list, day: str) -> dict:
    """Aggregate one trading day of fills: {code: {buy_qty, buy_amt, sell_qty, sell_amt}}.

    Today's P&L must separate "bought today" from "held overnight": the first
    is measured from the purchase price, the second from the previous close.
    Otherwise a position opened today would be credited with the whole day's
    move that happened before the buy. Amount convention matches cost: the buy
    fee is part of cost, the sell fee reduces proceeds.
    """
    out = {}
    if not day:
        return out
    for raw in trades or []:
        t = normalize_trade(raw)
        if str(t.get("date") or "")[:10] != day:
            continue
        code = t["code"]
        if not code:
            continue
        slot = out.setdefault(code, {"buy_qty": 0.0, "buy_amt": 0.0,
                                    "sell_qty": 0.0, "sell_amt": 0.0})
        q, p, f = t["quantity"], t["price"], t["fee"]
        if t["side"] == SIDE_BUY:
            slot["buy_qty"] += q
            slot["buy_amt"] += q * p + f
        else:
            slot["sell_qty"] += q
            slot["sell_amt"] += q * p - f
    return out


def pnl_snapshot(portfolio: list, quotes: dict, trades: list,
                 incomes: list = None, today: str = None) -> dict:
    """One-shot snapshot for the home page: market value, today's P&L, total return.

    Today's P&L is a **cash-flow** figure, not "change_pct × current holdings":

        today = price×qty − prev_close×qty_yesterday − bought_today + sold_today

    So a position opened today only earns what happened after the buy (its
    unrealized P&L), an overnight position degrades to (price − prev) × qty,
    and a position closed out today keeps what it made that day (the old
    version walked the current holdings, so a full exit vanished from the
    number). The previous close is back-solved from change_pct (quotes carry
    no separate field, so two decimals cost roughly 0.01%); codes without a
    change_pct are skipped rather than poisoning the total.

    Quantities and market value follow the replayed trade log; the holdings
    table is only a fallback for codes that have no fills at all.
    """
    positions, _errors = apply_trades(trades)
    rows = position_rows(portfolio, positions, quotes, incomes)
    tot = totals(rows, positions, incomes)
    day = str(today or et_today())[:10]
    flow = _today_flow(trades, day)

    books = {}
    for h in portfolio or []:
        code = str(h.get("code") or "").strip().upper()
        if code:
            books[code] = float(h.get("quantity") or 0)
    for code, pos in positions.items():
        books[code] = float((pos or {}).get("quantity") or 0)

    market_value = 0.0
    today_pnl = 0.0
    for code, book_qty in books.items():
        q = quotes.get(code) or {}
        price = _num(q.get("price"))
        if price is None:
            continue
        qty = float((positions.get(code) or {}).get("quantity", book_qty) or 0)
        market_value += price * qty
        chg = _num(q.get("change_pct"))
        if chg is None or abs(chg + 100.0) < EPS:
            continue
        prev = price / (1.0 + chg / 100.0)
        f = flow.get(code) or {}
        prev_qty = qty - float(f.get("buy_qty") or 0) + float(f.get("sell_qty") or 0)
        if prev_qty < 0:
            # the log and the holdings table disagree; never book a negative
            # previous-day position
            prev_qty = 0.0
        today_pnl += (price * qty - prev * prev_qty
                      - float(f.get("buy_amt") or 0) + float(f.get("sell_amt") or 0))
    prev_value = market_value - today_pnl
    out = dict(tot)
    out.update({
        "market_value": market_value,
        "today_pnl": today_pnl,
        "today_codes": len(flow),
        "today_pct": (today_pnl / prev_value * 100.0) if prev_value > 0 else None,
        "rows": rows,
        "positions": positions,
    })
    return out
