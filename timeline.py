# -*- coding: utf-8 -*-
"""操作时间线：把交易流水、配置快照、建议记录、拆股调整合并成一条按时间倒序的顺序。

设计动机：这三套历史此前分散在三个地方（交易记录里的流水明细、股票管理页的
配置版本历史、我的分析页的建议记录），查「上周到底改了什么」要翻三处。
合并后同一屏按时间排一遍，类型用标签区分；回滚仍走配置快照的版本号。
"""
import re

from display_text import localize_text
from storage import list_versions, load_advice_history, load_trades
from transactions import KIND_LABEL, SIDE_LABEL


_SIDE_WORD = {"买入": "buy", "卖出": "sell", "Buy": "buy", "Sell": "sell"}


def _parse_record_message(msg: str) -> dict | None:
    """Parse trade information from an auto-save message so the duplicate snapshot row can be merged."""
    msg = str(msg or "").strip()
    m = re.search(r"(?:记录|record)\s*(买入|卖出|Buy|Sell)\s+([0-9.]+)\s*(?:股|shares)\s+([A-Za-z.]+)", msg, re.I)
    if m:
        side = _SIDE_WORD.get(m.group(1))
        qty, code = float(m.group(2)), m.group(3).upper()
    else:
        m = re.search(r"(?:添加股票|add holding)\s+([A-Za-z.]+)\s+([0-9.]+)\s*(?:股|shares)", msg, re.I)
        if not m:
            return None
        code, qty, side = m.group(1).upper(), float(m.group(2)), "buy"
    pm = re.search(r"@\s*\$?\s*([0-9,]+(?:\.[0-9]+)?)", msg)
    return {"code": code, "qty": qty, "side": side,
            "price": float(pm.group(1).replace(",", "")) if pm else None}


def _trade_row(t: dict) -> dict:
    qty = float(t.get("quantity") or 0)
    price = float(t.get("price") or 0)
    fee = float(t.get("fee") or 0)
    kind = t.get("kind") or "trade"
    side = SIDE_LABEL.get(t.get("side"), t.get("side") or "")
    label = KIND_LABEL.get(kind, "Trade")
    amount = qty * price
    content = f"{t.get('code') or ''} · price ${price:,.2f} · {side} {qty:g} shares".strip(" ·")
    note = localize_text(t.get("note") or "")
    detail = (f"Price ${price:,.2f} · amount ${amount:,.2f} · fee ${fee:,.2f}"
              + (f" · note: {note}" if note else ""))
    return {"sort": str(t.get("_at") or f"{t.get('date') or ''} 00:00:00"),
            "kind": "trade", "type": label, "code": str(t.get("code") or ""),
            "content": content, "detail": detail}


def build_timeline(profile: str) -> dict:
    """返回 {rows, counts}。rows 已按时间倒序（同一时刻按类型稳定排序）。

    自动保存的快照和触发它的成交是同一件事：快照文案带价格时能精确匹配到
    那笔成交，就只保留成交行（带手续费/备注），并把成交时间提到快照保存时间。
    否则会出现「记录买入 2 股 QQQ」的快照排在成交上方、看不到手续费的假象。
    """
    events = []

    data = load_trades(profile)
    trades = data.get("trades") or []
    for t in trades:
        t.pop("_at", None)

    unmerged_versions = []
    for v in sorted(list_versions(profile), key=lambda x: str(x.get("saved_at") or "")):
        msg = str(v.get("message") or "")
        info = _parse_record_message(msg)
        matched = None
        if info:
            for t in trades:
                if (str(t.get("code") or "").upper() != info["code"]
                        or (t.get("side") or "") != info["side"]
                        or abs(float(t.get("quantity") or 0) - info["qty"]) > 1e-9):
                    continue
                if (info.get("price") is not None
                        and abs(float(t.get("price") or 0) - info["price"]) > 0.005):
                    continue
                matched = t
                break
        if matched is not None:
            # 有价格才能确定就是这一笔，才把成交时间提到快照时间；旧文案没有价格时
            # 只把重复的「记录买入」快照行去掉，成交行仍按流水日期显示。
            if info.get("price") is not None and not matched.get("_at"):
                matched["_at"] = str(v.get("saved_at") or "")
        else:
            unmerged_versions.append(v)

    for t in trades:
        events.append(_trade_row(t))

    for s in data.get("splits") or []:
        ratio = float(s.get("ratio") or 0)
        applied = str(s.get("applied_at") or "")
        events.append({
            "sort": applied or f"{s.get('date') or ''} 00:00:00",
            "kind": "split", "type": "Split adjustment", "code": str(s.get("code") or ""),
            "content": f"{s.get('code')} ×{ratio:g} (effective {s.get('date')})",
            "detail": "Auto-detected" if s.get("auto") else "Manual adjustment",
        })

    for r in data.get("income") or []:
        shares = float(r.get("shares") or 0)
        per = float(r.get("per_share") or 0)
        gross = float(r.get("gross") or per * shares)
        tax = float(r.get("tax") or 0)
        net = gross - tax
        note = str(r.get("note") or "")
        events.append({
            "sort": f"{r.get('date') or ''} 00:00:00",
            "kind": "dividend", "type": "Cash dividend", "code": str(r.get("code") or ""),
            "content": f"{r.get('code')} · ${per:,.4f}/share × {shares:g} shares = net ${net:,.2f}",
            "detail": (f"Gross ${gross:,.2f} · withholding ${tax:,.2f}"
                      + (f" · note: {note}" if note else "")),
        })

    for v in unmerged_versions:
        events.append({
            "sort": str(v.get("saved_at") or ""),
            "kind": "version", "type": "Configuration snapshot", "code": "",
            "content": (f"v{int(v.get('version') or 0):03d} · {v.get('kind_label')} · "
                        f"{v.get('n_holdings')} holdings · target {v.get('target_sum'):g}%"),
            "detail": localize_text(v.get("message") or "Auto-saved (no note at the time)"),
        })

    for r in load_advice_history(profile):
        s = r.get("summary") or {}
        buy = s.get("Total Buy (USD)", s.get("加仓总额(USD)", 0))
        sell = s.get("Total Sell (USD)", s.get("减仓总额(USD)", 0))
        watch = s.get("Watch Count", s.get("关注数", 0))
        events.append({
            "sort": str(r.get("time") or ""),
            "kind": "advice", "type": "Advice record", "code": "",
            "content": (f"Buy ${float(buy or 0):,.0f} · "
                        f"Sell ${float(sell or 0):,.0f} · "
                        f"watch {int(watch or 0)}"),
            "detail": f"Portfolio value ${float(r.get('total_value') or 0):,.2f}",
        })

    events.sort(key=lambda e: (e["sort"], e["kind"]), reverse=True)
    rows = [{"time": e["sort"][:19], "type": e["type"],
             "content": e["content"], "detail": e.get("detail") or "—"}
            for e in events]
    counts = {
        "trade": sum(1 for e in events if e["kind"] == "trade"),
        "split": sum(1 for e in events if e["kind"] == "split"),
        "version": sum(1 for e in events if e["kind"] == "version"),
        "advice": sum(1 for e in events if e["kind"] == "advice"),
        "dividend": sum(1 for e in events if e["kind"] == "dividend"),
    }
    return {"rows": rows, "counts": counts}
