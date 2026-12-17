"""持仓编辑的纯函数层（不依赖 Streamlit，可单测）。

改这两处 UI 之前，「编辑持仓」「逐只改阈值」的逻辑都直接长在页面函数里：
- 校验条件散在 if/elif 里，靠手点才验证；
- 页面既渲染又改数据，改坏了也说不清是哪一步的问题。

现在页面只做两件事：DataFrame（表格）转成行字典、拿到结果后落盘；
校验与合并全在下面两个函数里，用 `Temp/test_batch2_ops.py` 直接断言。

约定：任一行的数据不合法 → **整表不生效**（返回原持仓 + 错误清单），
避免出现「改对的行已写入、改错的行没写入」的半截保存。
"""

from __future__ import annotations

import math

from rebalance import DEFAULT_DROP_THRESHOLD, DEFAULT_UNDERWEIGHT_GAP, get_rules

# 阈值允许范围（与页面 number 列的 min/max 保持一致，两处改动要同步）
DROP_MIN, DROP_MAX = 1, 50
GAP_MIN, GAP_MAX = 1, 20


def _to_float(v):
    """把表格单元格转成有限浮点数；空值 / 非数字 / NaN / inf 一律返回 None。"""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def allocate_targets(portfolio: list, code: str, target_weight: float,
                     total: float = 100.0, ndigits: int = 1) -> list:
    """给新股票分配目标占比，其他持仓按原比例压缩，保证合计 = total（默认 100）。

    为什么按比例而不是平均：原配置的 40/30/30 表达的是相对偏好，
    加一只 20% 的新股票应变成 32/24/24 + 20，而不是把偏好抹平成均分。

    其他持仓原本全是 0（历史脏数据）时退化为平均分配剩余空间。
    四舍五入的零头补到当前占比最大的那只，避免合计 99.9 / 100.1。

    返回新的列表（dict 均为副本，`rules` 等字段保留）；`code` 必须在输入列表里。
    """
    tw = max(0.0, min(float(target_weight), float(total)))
    new_list = [dict(h) for h in portfolio]
    others = [h for h in new_list if str(h.get("code") or "").upper() != code.upper()]
    old_sum = sum(float(h.get("target_weight", 0) or 0) for h in others)
    remain = max(0.0, float(total) - tw)

    if others:
        if old_sum > 0:
            for h in others:
                h["target_weight"] = float(h.get("target_weight", 0) or 0) * remain / old_sum
        else:
            for h in others:
                h["target_weight"] = remain / len(others)

    for h in new_list:
        h["target_weight"] = round(float(h.get("target_weight", 0) or 0), ndigits)
    for h in new_list:
        if str(h.get("code") or "").upper() == code.upper():
            h["target_weight"] = round(tw, ndigits)

    drift = round(float(total) - sum(float(h["target_weight"]) for h in new_list), ndigits)
    if abs(drift) >= 10 ** (-ndigits):
        # 零头记到占比最大的一只（占比为 0 的持仓不动，避免变成负数无法通过校验）
        pool = [h for h in new_list if h["target_weight"] > 0]
        if pool:
            biggest = max(pool, key=lambda h: h["target_weight"])
            biggest["target_weight"] = round(biggest["target_weight"] + drift, ndigits)
    return new_list


def normalize_targets(portfolio: list, total: float = 100.0, ndigits: int = 1) -> list:
    """把全部持仓的目标占比按原比例缩放到合计 = total（默认 100%）。

    用于手改占比后合计漂移（如 105%）的一键修正；原比例为 0（全 0）时不动。
    """
    old_sum = sum(float(h.get("target_weight", 0) or 0) for h in portfolio)
    new_list = [dict(h) for h in portfolio]
    if old_sum <= 0:
        return new_list
    for h in new_list:
        h["target_weight"] = round(float(h.get("target_weight", 0) or 0) * total / old_sum, ndigits)
    drift = round(float(total) - sum(float(h["target_weight"]) for h in new_list), ndigits)
    if abs(drift) >= 10 ** (-ndigits):
        pool = [h for h in new_list if h["target_weight"] > 0]
        if pool:
            biggest = max(pool, key=lambda h: h["target_weight"])
            biggest["target_weight"] = round(biggest["target_weight"] + drift, ndigits)
    return new_list


def apply_holdings_edit(portfolio: list, rows: list):
    """按表格行合并「数量 / 目标占比」的修改，并可删除行。

    rows: [{"code": str, "quantity": float, "target_weight": float, "delete": bool}]
    return: (new_portfolio, errors)
        errors 非空 → new_portfolio 为原组合（未做任何改动）

    只有 rows 里出现的股票会被保留（num_rows="fixed" 的表格下二者一致）；
    持仓 dict 原样复用，`rules` 等额外字段不会丢。
    """
    by_code = {h["code"]: h for h in portfolio}
    pending, errors = [], []
    for r in rows:
        code = str(r.get("code", "")).strip()
        if r.get("delete"):
            continue
        h = by_code.get(code)
        if h is None:
            continue  # 表格行与内存持仓对不上（理论上不会发生），忽略该行
        qty = _to_float(r.get("quantity"))
        tgt = _to_float(r.get("target_weight"))
        if qty is None or qty <= 0:
            errors.append(f"{code} quantity")
            continue
        if tgt is None or tgt <= 0:
            errors.append(f"{code} target weight")
            continue
        pending.append((h, qty, tgt))

    if errors:
        return list(portfolio), errors

    for h, qty, tgt in pending:
        h["quantity"] = qty
        h["target_weight"] = tgt
    return [h for h, _, _ in pending], []


def apply_rules_edit(portfolio: list, rows: list):
    """按表格行校验逐只阈值，通过后写入每只持仓的 ``rules`` 字段。

    rows: [{"code": str, "drop_threshold": int, "underweight_gap": int}]
    return: (new_portfolio, errors, changed_count)
        errors 非空 → new_portfolio 为原组合（未做任何改动）
        changed_count = 实际数值有变化的股票数（用来给用户一句明确反馈）
    """
    by_code = {h["code"]: h for h in portfolio}
    pending, errors = [], []
    for r in rows:
        code = str(r.get("code", "")).strip()
        h = by_code.get(code)
        if h is None:
            continue
        dt = _to_float(r.get("drop_threshold"))
        ug = _to_float(r.get("underweight_gap"))
        if dt is None or not (DROP_MIN <= int(dt) <= DROP_MAX):
            errors.append(f"{code} drop threshold (should be {DROP_MIN}-{DROP_MAX})")
            continue
        if ug is None or not (GAP_MIN <= int(ug) <= GAP_MAX):
            errors.append(f"{code} gap threshold (should be {GAP_MIN}-{GAP_MAX})")
            continue
        pending.append((h, int(dt), int(ug)))

    if errors:
        return list(portfolio), errors, 0

    changed = 0
    for h, dt, ug in pending:
        cur_dt, cur_ug = (int(get_rules(h)[0]), int(get_rules(h)[1]))
        if (cur_dt, cur_ug) != (dt, ug):
            changed += 1
        h["rules"] = {"drop_threshold": dt, "underweight_gap": ug}
    return [h for h, _, _ in pending], [], changed


def holdings_edit_rows(df) -> list:
    """把「编辑 / 删除持仓」表格 DataFrame 转成 apply_holdings_edit 需要的行字典。

    有交易流水的组合里表格不显示数量列（数量只能由成交推导），
    此时 quantity 返回 None，由调用方按当前持仓补上。
    """
    rows = []
    has_qty = "Quantity" in df.columns
    for _, r in df.iterrows():
        rows.append({
            "code": str(r["Ticker"]),
            "quantity": r["Quantity"] if has_qty else None,
            "target_weight": r["Target %"],
            "delete": bool(r.get("Delete", False)),
        })
    return rows


def rules_edit_rows(df) -> list:
    """Convert the per-stock rule table into rows for apply_rules_edit."""
    rows = []
    for _, r in df.iterrows():
        rows.append({
            "code": str(r["Ticker"]),
            "drop_threshold": r["Drop Threshold %"],
            "underweight_gap": r["Gap Threshold %"],
        })
    return rows


def default_rules_text() -> str:
    """Default-value sentence used in page captions."""
    return f"drawdown {DEFAULT_DROP_THRESHOLD}%, gap {DEFAULT_UNDERWEIGHT_GAP}%"
