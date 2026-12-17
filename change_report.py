# -*- coding: utf-8 -*-
"""Build the fundamental-change report: quarterly YoY, valuation band and weight gap."""
from __future__ import annotations

from datetime import date, datetime
import re

# ===================== Thresholds (labels only; values unchanged) =====================
TAG_STRONG_REV = 20.0
TAG_STRONG_NP = 50.0
TAG_SOLID_REV = 10.0
TAG_SOLID_NP = 20.0
TAG_WEAK_NP = -5.0
TAG_BAD_NP = -20.0
TAG_BAD_REV = -10.0
ONEOFF_NP = -80.0

VAL_LOWEST = 2.0
VAL_LOW = 25.0
VAL_SLIGHT_LOW = 40.0
VAL_MID = 60.0
VAL_SLIGHT_HIGH = 75.0
VAL_HIGH = 90.0
VAL_NEAR_TOP = 98.0

FOCUS_DROP_PCT = -20.0
FOCUS_EXPENSIVE = 75.0
FOCUS_CHEAP = 10.0
FOCUS_GAP = 5.0


def _num(value):
    """Float conversion; None / empty / '-' becomes None (missing is not zero)."""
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


def _parse_date(row: dict):
    raw = str(row.get("REPORT_DATE") or row.get("STD_REPORT_DATE") or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw[:19], fmt).date()
        except ValueError:
            continue
    return None


def _yoy(current, prior):
    """YoY; a zero or negative base returns None because the sign would mislead."""
    if current is None or prior is None or prior <= 0:
        return None
    return (current / prior - 1.0) * 100.0


def _delta(current, prior):
    """Difference in percentage points; either side missing returns None."""
    if current is None or prior is None:
        return None
    return current - prior


_REPORT_TYPE_EN = {
    "累计季报": "Cumulative quarterly",
    "单季报": "Quarterly",
    "第三季报": "Q3 cumulative",
    "三季报": "Q3 cumulative",
    "第一季报": "Q1",
    "一季报": "Q1",
    "年报": "Annual",
    "中报": "Interim",
}


def _report_type_en(text: str) -> str:
    raw = str(text or "").strip()
    for cn, en in _REPORT_TYPE_EN.items():
        raw = raw.replace(cn, en)
    return re.sub(r"\s+", " ", raw.replace("年", " ")).strip()


def _series_local(rows: list) -> list:
    """Eastmoney F10 rows → quarterly series in descending order."""
    out = []
    for r in rows or []:
        if str(r.get("DATE_TYPE") or "") != "单季报":
            continue
        d = _parse_date(r)
        if not d:
            continue
        rev = _num(r.get("OPERATE_INCOME"))
        np_ = _num(r.get("PARENT_HOLDER_NETPROFIT"))
        report_type = str(r.get("REPORT_DATA_TYPE") or "").strip()
        type_en = _report_type_en(report_type)
        out.append({
            "end": d, "rev": rev, "np": np_,
            "gm": _num(r.get("GROSS_PROFIT_RATIO")),
            "nm": _num(r.get("NET_PROFIT_RATIO")),
            "label": (f"{type_en} · {d.isoformat()}" if type_en else d.isoformat()),
        })
    out.sort(key=lambda x: x["end"], reverse=True)
    return out


def _series_sec(sec: dict) -> list:
    """SEC facts → the same quarterly structure; margins computed from revenue."""
    out = []
    for q in (sec or {}).get("quarters") or []:
        try:
            d = date.fromisoformat(str(q.get("end"))[:10])
        except ValueError:
            continue
        rev = _num(q.get("revenue"))
        np_ = _num(q.get("net_income"))
        gp = _num(q.get("gross_profit"))
        out.append({
            "end": d, "rev": rev, "np": np_, "gp": gp,
            "gm": (gp / rev * 100.0) if (gp is not None and rev) else None,
            "nm": (np_ / rev * 100.0) if (np_ is not None and rev) else None,
            "label": f"{d.isoformat()} ({q.get('form') or 'SEC'})",
        })
    out.sort(key=lambda x: x["end"], reverse=True)
    return out


def _analyze(series: list) -> dict:
    """Take the latest quarter and the same quarter last year, then compute YoY and margins."""
    out = {"ok": False, "label": "", "report_date": "", "rev": None, "rev_yoy": None,
           "np": None, "np_yoy": None, "gross_margin": None, "gm_delta": None,
           "net_margin": None, "nm_delta": None, "quarters": 0}
    if not series:
        return out
    latest = series[0]
    out.update({"ok": True, "quarters": len(series), "report_date": latest["end"].isoformat(),
                "label": latest["label"] or latest["end"].isoformat(),
                "rev": latest["rev"], "np": latest["np"],
                "gross_margin": latest["gm"], "net_margin": latest["nm"]})

    target = date(latest["end"].year - 1, latest["end"].month, latest["end"].day)
    prior, best = None, None
    for row in series[1:]:
        gap = abs((row["end"] - target).days)
        if gap <= 70 and (best is None or gap < best):
            best, prior = gap, row
    if prior is None:
        for row in series[1:]:
            gap = abs((row["end"] - target).days)
            if gap <= 100 and (best is None or gap < best):
                best, prior = gap, row
    if prior is not None:
        out["rev_yoy"] = _yoy(out["rev"], prior["rev"])
        out["np_yoy"] = _yoy(out["np"], prior["np"])
        out["gm_delta"] = _delta(out["gross_margin"], prior["gm"])
        out["nm_delta"] = _delta(out["net_margin"], prior["nm"])
    return out


def quarterly_change(rows: list, sec: dict = None) -> dict:
    """Latest quarterly change: SEC first, Eastmoney as fallback, with a cross-check."""
    local = _series_local(rows)
    secs = _series_sec(sec)
    if not local and not secs:
        return {"ok": False, "label": "", "report_date": "", "rev": None, "rev_yoy": None,
                "np": None, "np_yoy": None, "gross_margin": None, "gm_delta": None,
                "net_margin": None, "nm_delta": None, "quarters": 0,
                "source": "", "sec_latest": "", "local_latest": "",
                "verify": "", "verify_ok": None}

    use_sec = bool(secs) and (not local or secs[0]["end"] >= local[0]["end"])
    out = _analyze(secs if use_sec else local)
    out["source"] = "SEC EDGAR (10-Q / 10-K)" if use_sec else "Eastmoney US F10 (third-party redistribution)"
    out["sec_latest"] = secs[0]["end"].isoformat() if secs else ""
    out["local_latest"] = local[0]["end"].isoformat() if local else ""
    out["gm_source"] = "SEC" if use_sec else "Eastmoney"

    if use_sec and out.get("gross_margin") is None:
        local_out = _analyze(local)
        if local_out.get("report_date") == out.get("report_date"):
            out["gross_margin"] = local_out.get("gross_margin")
            out["gm_delta"] = local_out.get("gm_delta")
            if out.get("net_margin") is None:
                out["net_margin"] = local_out.get("net_margin")
                out["nm_delta"] = local_out.get("nm_delta")
            out["gm_source"] = "Eastmoney (SEC did not report a gross-profit line)"

    local_by_end = {r["end"].isoformat(): r for r in local}
    sec_by_end = {r["end"].isoformat(): r for r in secs}
    shared = sorted(set(local_by_end) & set(sec_by_end), reverse=True)
    out["verify"], out["verify_ok"] = "", None
    if shared:
        end = shared[0]
        s = sec_by_end[end]["rev"]
        l = local_by_end[end]["rev"]
        if s and l:
            diff = (s / l - 1.0) * 100.0
            out["verify"] = (f"{end} quarterly cross-check: SEC {s / 1e9:,.2f}B / Eastmoney {l / 1e9:,.2f}B, "
                             f"diff {diff:+.2f}%")
            out["verify_ok"] = abs(diff) <= 0.5
    return out


def direction_tag(rev_yoy, np_yoy) -> tuple:
    """Quarterly direction label → (text, CSS class)."""
    if rev_yoy is None and np_yoy is None:
        return "Insufficient data", "t-na"
    if np_yoy is not None and np_yoy <= ONEOFF_NP and (rev_yoy or 0) > 0:
        return "One-off shock", "t-mid"
    if rev_yoy is not None and np_yoy is not None:
        if rev_yoy >= TAG_STRONG_REV and np_yoy >= TAG_STRONG_NP:
            return "Strong improvement", "t-good"
        if rev_yoy >= TAG_SOLID_REV and np_yoy >= TAG_SOLID_NP:
            return "Strong", "t-good"
        if rev_yoy > 0 and np_yoy > 0:
            return "Improving", "t-good"
        if rev_yoy > 0 and np_yoy >= TAG_WEAK_NP:
            return "Steady improvement", "t-mid"
        if rev_yoy > 0 and np_yoy >= TAG_BAD_NP:
            return "Margin pressure", "t-mid"
        if rev_yoy <= 0 and np_yoy < 0:
            if rev_yoy <= TAG_BAD_REV or np_yoy <= TAG_BAD_NP:
                return "Turning weak", "t-bad"
            return "Weakening", "t-bad"
        return "Diverging", "t-mid"
    if (rev_yoy or 0) > 0:
        return "Revenue growth", "t-good"
    if rev_yoy is not None:
        return "Revenue decline", "t-bad"
    if (np_yoy or 0) > 0:
        return "Net income growth", "t-good"
    return "Net income decline", "t-bad"


def valuation_tag(pctile) -> tuple:
    """Valuation/price-band label → (text, CSS class)."""
    if pctile is None:
        return "Insufficient data", "t-na"
    if pctile >= VAL_NEAR_TOP:
        return "Most expensive in 52 weeks", "t-bad"
    if pctile >= VAL_HIGH:
        return "Near the high", "t-bad"
    if pctile >= VAL_SLIGHT_HIGH:
        return "High", "t-bad"
    if pctile >= VAL_MID:
        return "Slightly high", "t-mid"
    if pctile >= VAL_SLIGHT_LOW:
        return "Mid", "t-mid"
    if pctile >= VAL_LOW:
        return "Slightly low", "t-mid"
    if pctile >= VAL_LOWEST:
        return "Historical low", "t-good"
    return "Historical bottom", "t-good"


def build_rows(items: list) -> list:
    """Turn per-stock raw data into table rows with labels, gaps and sort keys."""
    rows = []
    for it in items or []:
        cooked = dict(it)
        if it.get("is_etf"):
            cooked["tag"], cooked["tag_cls"] = "ETF · Not applicable", "t-na"
            cooked["val_tag"], cooked["val_tag_cls"] = "ETF · Not applicable", "t-na"
        else:
            cooked["tag"], cooked["tag_cls"] = direction_tag(it.get("rev_yoy"), it.get("np_yoy"))
            cooked["val_tag"], cooked["val_tag_cls"] = valuation_tag(it.get("pctile"))
        target = it.get("target_weight")
        actual = it.get("actual_weight")
        cooked["gap"] = (actual - target) if (target is not None and actual is not None) else None
        rows.append(cooked)
    return rows


def _sort_key(row: dict) -> tuple:
    """Stocks with data first, strongest net-income growth first; ETF/no data last."""
    np_yoy = row.get("np_yoy")
    return (1 if np_yoy is None else 0, -(np_yoy or 0.0))


def sorted_rows(rows: list) -> list:
    return sorted(rows or [], key=_sort_key)


def _ordinal(n: float) -> str:
    """Return an English ordinal such as 1st, 2nd, 3rd, 11th, 25th."""
    value = int(round(n))
    if 10 <= value % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"{value}{suffix}"


def summary_counts(rows: list) -> dict:
    """Counts used by the page KPIs (stocks with data only)."""
    stocks = [r for r in rows or [] if not r.get("is_etf")]
    return {
        "n_stock": len(stocks),
        "n_up_rev": sum(1 for r in stocks if (r.get("rev_yoy") or 0) > 0),
        "n_down_np": sum(1 for r in stocks if (r.get("np_yoy") or 0) < 0),
        "n_cheap": sum(1 for r in stocks if r.get("pctile") is not None and r["pctile"] < VAL_LOW),
        "n_dear": sum(1 for r in stocks if r.get("pctile") is not None and r["pctile"] >= FOCUS_EXPENSIVE),
    }


def conclusion(rows: list) -> str:
    """One-sentence rule-based conclusion, no model call."""
    counts = summary_counts(rows)
    if not counts["n_stock"]:
        return "No usable company financials in this portfolio yet; add holdings or wait for the data source."
    parts = [f"This period covers {counts['n_stock']} stocks"]
    parts.append(f"{counts['n_up_rev']} grew quarterly revenue")
    parts.append(f"{counts['n_down_np']} saw quarterly net income decline")
    if counts["n_cheap"] or counts["n_dear"]:
        parts.append(f"{counts['n_cheap']} below the 25th percentile and {counts['n_dear']} above the 75th")
    head = ", ".join(parts) + "."

    stocks = [r for r in rows if not r.get("is_etf")]
    with_np = [r for r in stocks if r.get("np_yoy") is not None]
    tail = ""
    if with_np:
        best = max(with_np, key=lambda r: r["np_yoy"])
        worst = min(with_np, key=lambda r: r["np_yoy"])
        if best is not worst:
            tail = (f" Strongest improvement: {best.get('code')} (net income YoY {best['np_yoy']:+.1f}%); "
                    f"weakest: {worst.get('code')} ({worst['np_yoy']:+.1f}%).")
        else:
            tail = f" Only {best.get('code')} has usable net-income YoY ({best['np_yoy']:+.1f}%)."
    return head + tail


def focus_items(rows: list, limit: int = 6) -> list:
    """Rule-triggered watch items, sorted by score."""
    items = []
    gap_candidates = []
    for r in rows or []:
        gap = r.get("gap")
        if gap is not None and abs(gap) >= FOCUS_GAP:
            gap_candidates.append({"row": r, "gap": gap, "score": 60 + abs(gap)})
        if r.get("is_etf"):
            continue
        code = r.get("code")
        name = r.get("name") or ""
        label = f"{name} {code}".strip()
        pct = r.get("pctile")
        np_yoy, rev_yoy = r.get("np_yoy"), r.get("rev_yoy")

        if np_yoy is not None and np_yoy <= FOCUS_DROP_PCT:
            detail = f"Latest quarterly net income YoY {np_yoy:+.1f}%"
            if rev_yoy is not None:
                detail += f", revenue YoY {rev_yoy:+.1f}%"
            if pct is not None and pct >= FOCUS_EXPENSIVE:
                detail += f", with price at the {_ordinal(pct)} percentile (high)"
            items.append({"level": "warn", "title": f"{label}: profit clearly weakening",
                          "code": code, "signal_id": f"profit_drop:{code}",
                          "body": detail + ". Check whether this is a one-off item or a core-business decline before changing the target weight.",
                          "score": 100 + abs(np_yoy)})

        if pct is not None and pct <= FOCUS_CHEAP and (rev_yoy or 0) > 0 and (np_yoy or 0) > 0:
            items.append({"level": "info",
                          "title": f"{label}: low price and still growing",
                          "code": code, "signal_id": f"price_low_growth:{code}",
                          "body": f"Price is at the {_ordinal(pct)} percentile (≤10% is the extreme low; this is a price percentile, not a PE percentile), "
                                  f"quarterly revenue {rev_yoy:+.1f}% and net income {np_yoy:+.1f}%. "
                                  "This only says the price is low in its own range while fundamentals are still growing; "
                                  "whether it is genuinely cheap still depends on the PE/PB above.",
                          "score": 80 + (FOCUS_CHEAP - pct)})

        gm = r.get("gm_delta")
        if gm is not None and gm <= -3.0:
            items.append({"level": "warn", "title": f"{label}: gross margin down {abs(gm):.1f} pp YoY",
                          "code": code, "signal_id": f"gm_drop:{code}",
                          "body": f"Quarterly gross margin {r.get('gross_margin'):.1f}%. Margin weakness usually precedes net income weakness, "
                                  "often from cost or price competition; read it together with revenue growth.",
                          "score": 50 + abs(gm)})

    for cand in sorted(gap_candidates, key=lambda c: -abs(c["gap"]))[:2]:
        r = cand["row"]
        side = "Overweight" if cand["gap"] > 0 else "Underweight"
        items.append({
            "level": "warn" if abs(cand["gap"]) >= 8 else "info",
            "title": f"{r.get('name')} {r.get('code')}: {side} by {abs(cand['gap']):.1f} pp",
            "code": r.get("code"), "signal_id": f"gap:{r.get('code')}",
            "body": f"Target {r['target_weight']:.0f}% vs actual {r['actual_weight']:.1f}%, "
                    f"a gap of {cand['gap']:+.1f} pp. A gap above 5 pp triggers the alert; handle it first when rebalancing.",
            "score": cand["score"],
        })

    items.sort(key=lambda x: x["score"], reverse=True)
    return items[:limit]
