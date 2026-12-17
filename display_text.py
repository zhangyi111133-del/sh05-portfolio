# -*- coding: utf-8 -*-
"""Display-only translation for legacy Chinese auto-generated notes and version messages.

The English edition may read portfolio data created by the Chinese edition. Those
files keep the original Chinese auto-save text. This module translates only the
known auto-generated patterns; notes typed by the user are left untouched.
"""
import re


_VERSION_TRADE = re.compile(
    r"^记录(买入|卖出)\s+([0-9.]+)\s*股\s+([A-Za-z.]+)"
    r"(?:\s*@\s*\$?\s*([0-9,.]+))?"
    r"(?:\s*·\s*手续费\s*\$?\s*([0-9,.]+))?"
    r"(?:\s*·\s*备注\s*[：:]\s*(.*))?$"
)
_VERSION_ADD = re.compile(r"^添加股票\s+([A-Za-z.]+)\s+([0-9.]+)\s*股$")
_VERSION_ROLLBACK = re.compile(r"^回滚到\s+v?([0-9]+)$", re.I)
_OPENING_COST = re.compile(r"^期初成本\s*[（(]\s*(.+?)\s*收盘价估算\s*[）)]$")

_SIDE = {"买入": "Buy", "卖出": "Sell"}
_FIXED = {
    "交易页记入的买入": "Buy recorded on the trade page",
    "交易页记入的卖出": "Sell recorded on the trade page",
    "自动保存": "Auto-saved",
}


def _shares(n: str) -> str:
    return f"{n} share" if n.strip() in {"1", "1.0"} else f"{n} shares"


def localize_text(text) -> str:
    """Translate a known Chinese auto-generated note/message; otherwise return it unchanged."""
    s = str(text or "").strip()
    if not s:
        return s
    if s in _FIXED:
        return _FIXED[s]

    m = _OPENING_COST.match(s)
    if m:
        return f"Opening cost (estimated at {m.group(1)} close)"

    m = _VERSION_ADD.match(s)
    if m:
        return f"Add holding {m.group(1)} {_shares(m.group(2))}"

    m = _VERSION_ROLLBACK.match(s)
    if m:
        return f"Rollback to v{int(m.group(1)):03d}"

    m = _VERSION_TRADE.match(s)
    if m:
        side, qty, code, price, fee, note = m.groups()
        out = f"Record {_SIDE[side]} {_shares(qty)} {code}"
        if price:
            out += f" @ ${price}"
        if fee:
            out += f" · fee ${fee}"
        if note:
            out += f" · note: {note}"
        return out

    return s
