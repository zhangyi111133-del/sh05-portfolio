# -*- coding: utf-8 -*-
"""Automatic dividend sync: pull per-share payouts and ex/record/pay dates from
stockanalysis.com and turn them into candidate income records locally.

Design boundaries (why candidates, not direct booking):
1. The external source knows the per-share amount, not your shares or withholding
   tax. Shares come from replaying the local ledger at the close before the
   ex-date; tax is an estimate at a user-supplied rate.
2. The source returns roughly the last 20 payouts (~5 years); older dividends must
   still be entered by hand.
3. Amounts are restated to the current share basis (a historical amount shrinks
   after a split). The local ledger is on that basis only after apply_split, and
   when both sides are restated "adjusted amount x adjusted shares" still equals
   the cash actually received. Ledgers with unapplied splits can differ; those
   gaps are left for the user to fix against the broker statement.

Endpoint (verified 2026-12): https://stockanalysis.com/api/symbol/s/aapl/dividend
  {"data": {"history": [{"dt": "2026-11-12", "amt": "$0.270",
                         "record": "2026-11-12", "pay": "2026-11-16"}, ...]}}
Stocks use s, ETFs use e; a code with no dividends returns 404.
"""
import json
import threading
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import fetch_log
from transactions import (next_income_id, normalize_income, position_asof,
                          validate_income)

DIVIDEND_CACHE_DIR = Path(__file__).resolve().parent / "dividend_cache"
DIVIDEND_CACHE_TTL = 7 * 24 * 3600      # payout records do not change within a week
DEFAULT_TAX_RATE = 0.10                 # common treaty rate, only an estimate

_API = "https://stockanalysis.com/api/symbol/{kind}/{ticker}/dividend"
_UA = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}
_LOCK = threading.Lock()
_LAST_CALL = [0.0]
_MIN_GAP = 0.35                         # serialise calls with a minimum gap
_KINDS = ("s", "e")                     # try stock first, then ETF


def _cache_path(code: str) -> Path:
    return DIVIDEND_CACHE_DIR / f"{str(code).strip().upper()}_div.json"


def _read_cache(code: str, ttl: float = DIVIDEND_CACHE_TTL):
    p = _cache_path(code)
    try:
        if not p.exists() or time.time() - p.stat().st_mtime > ttl:
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        rows = data.get("rows")
        return rows if isinstance(rows, list) else None
    except Exception:
        return None


def _write_cache(code: str, rows: list) -> None:
    try:
        DIVIDEND_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        payload = {"code": str(code).upper(),
                   "fetched": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "rows": rows}
        _cache_path(code).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    except Exception:
        pass                            # a failed cache write never fails the request


def parse_amount(value):
    """Parse "$0.270" / 0.27 into a float; return None when it cannot be parsed."""
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value or "").strip().replace("$", "").replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_payload(payload) -> list:
    """Extract payout history as [{ex_date, record_date, pay_date, per_share}].

    Rows with an unparsable date or amount are dropped; sorted by ex-date.
    """
    data = payload.get("data") if isinstance(payload, dict) else None
    history = (data or {}).get("history") or []
    out = []
    for item in history:
        if not isinstance(item, dict):
            continue
        ex = str(item.get("dt") or "")[:10]
        per = parse_amount(item.get("amt"))
        if len(ex) != 10 or per is None or per <= 0:
            continue
        rec = str(item.get("record") or "")[:10] or ex
        pay = str(item.get("pay") or "")[:10] or ex
        out.append({"ex_date": ex, "record_date": rec, "pay_date": pay,
                    "per_share": round(per, 6)})
    out.sort(key=lambda r: (r["ex_date"], r["per_share"]))
    return out


def _http_json(url: str, ticker: str = ""):
    """GET a JSON endpoint; returns (payload, error).

    404 is reported as error="404" so the caller tries the next URL variant;
    other failures come back as a description. Success returns (payload, "").
    """
    with _LOCK:
        gap = _MIN_GAP - (time.time() - _LAST_CALL[0])
        if gap > 0:
            time.sleep(gap)
        started = time.perf_counter()
        try:
            req = urllib.request.Request(url, headers=_UA)
            raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="replace")
            _LAST_CALL[0] = time.time()
            fetch_log.record("L4", "stockanalysis dividends", "dividend", True,
                             (time.perf_counter() - started) * 1000, ticker=ticker)
            return json.loads(raw), ""
        except urllib.error.HTTPError as e:
            _LAST_CALL[0] = time.time()
            fetch_log.record("L4", "stockanalysis dividends", "dividend", e.code == 404,
                             (time.perf_counter() - started) * 1000,
                             ticker=ticker, detail=f"HTTP {e.code}")
            return None, ("404" if e.code == 404 else f"HTTP {e.code}")
        except Exception as e:
            _LAST_CALL[0] = time.time()
            fetch_log.record("L4", "stockanalysis dividends", "dividend", False,
                             (time.perf_counter() - started) * 1000,
                             ticker=ticker, detail=str(e))
            return None, str(e)


def _url_variants(code: str) -> list:
    """Candidate paths: stock then ETF, plus a dotted ticker rewritten with a dash."""
    base = str(code or "").strip().upper()
    forms = [base.lower()]
    if "." in base:
        forms.append(base.replace(".", "-").lower())
    return [(kind, f) for kind in _KINDS for f in forms]


def fetch_dividend_history(code: str, ttl: float = DIVIDEND_CACHE_TTL):
    """Fetch payout history for one ticker; returns (rows, status).

    status: "cache" / "network" / "empty" (no dividends) / "error:...".
    Never raises; failures return an empty list.
    """
    cached = _read_cache(code, ttl)
    if cached is not None:
        return cached, "cache"

    errors = []
    for kind, ticker in _url_variants(code):
        payload, err = _http_json(_API.format(kind=kind, ticker=ticker), ticker=code)
        if err == "404":
            continue                    # try the next variant
        if err:
            errors.append(err)
            continue
        rows = parse_payload(payload)
        _write_cache(code, rows)
        return rows, ("network" if rows else "empty")
    if errors:
        return [], "error:" + errors[0]
    return [], "empty"                  # every variant 404: no dividend history


def _already_booked(incomes: list, code: str, ex: str, pay: str, per: float) -> bool:
    """Whether this payout is already booked.

    Auto records carry ex_date, so they dedupe on the ex-date; manual records do
    not, so they fall back to "same payment date + same per-share amount".
    """
    for r in incomes or []:
        if not isinstance(r, dict):
            continue
        if str(r.get("code") or "").strip().upper() != code:
            continue
        if str(r.get("ex_date") or "") == ex:
            return True
        rper = parse_amount(r.get("per_share")) or 0.0
        if per > 0 and abs(rper - per) < 1e-6 and str(r.get("date") or "") in (pay, ex):
            return True
    return False


def _day_before(iso: str) -> str:
    """The day before the ex-date.

    Buying on the ex-date does not earn the payout (the stock already trades
    ex-dividend), so entitlement is measured on the close of the previous day.
    Weekends carry no trades, so replaying calendar days equals "previous
    trading close". An unparsable date returns "" and the caller skips it.
    """
    try:
        return (date.fromisoformat(str(iso)[:10]) - timedelta(days=1)).isoformat()
    except Exception:
        return ""


def compute_candidates(trades: list, incomes: list, codes: list,
                       histories: dict, tax_rate: float = DEFAULT_TAX_RATE,
                       today: str = "") -> list:
    """Combine payout history with shares held before each ex-date.

    histories: {code: [{ex_date, record_date, pay_date, per_share}, ...]}
    Returns rows sorted by ex-date with:
      code / ex_date / pay_date / per_share / shares / gross / tax / net
      / booked / paid / status

    Only payouts with ex_date <= today and a positive position on the close
    before the ex-date are kept.
    status: "booked" already recorded / "upcoming" ex but cash not paid yet /
    "pending" ready to book.
    """
    today = today or date.today().isoformat()
    rate = min(max(float(tax_rate or 0.0), 0.0), 1.0)
    out = []
    for code in codes or []:
        c = str(code or "").strip().upper()
        for row in histories.get(c) or []:
            ex = str(row.get("ex_date") or "")
            per = float(row.get("per_share") or 0)
            if not ex or ex > today or per <= 0:
                continue
            rec = str(row.get("record_date") or ex)
            pay = str(row.get("pay_date") or ex)
            hold = _day_before(ex)
            if not hold:
                continue
            shares = position_asof(trades, c, hold)
            if shares <= 0:
                continue
            gross = round(per * shares, 2)
            tax = min(round(gross * rate, 2), gross)
            booked = _already_booked(incomes, c, ex, pay, per)
            paid = pay <= today
            out.append({
                "code": c,
                "ex_date": ex,
                "pay_date": pay,
                "record_date": rec,
                "hold_date": hold,
                "per_share": round(per, 6),
                "shares": shares,
                "gross": gross,
                "tax": tax,
                "net": round(gross - tax, 2),
                "booked": booked,
                "paid": paid,
                "status": "booked" if booked else ("pending" if paid else "upcoming"),
            })
    out.sort(key=lambda r: (r["ex_date"], r["code"]))
    return out


def to_income(candidate: dict, income_id: str) -> dict:
    """Turn one candidate into a storable income record (note records the source)."""
    c = candidate
    note = f"Auto-synced · ex-date {c['ex_date']} · tax estimated at " \
           f"{c['tax'] / c['gross'] * 100:.0f}%" if c.get("gross") else \
        f"Auto-synced · ex-date {c['ex_date']}"
    return normalize_income({
        "id": income_id,
        "date": c["pay_date"],
        "code": c["code"],
        "per_share": c["per_share"],
        "shares": c["shares"],
        "gross": c["gross"],
        "tax": c["tax"],
        "note": note,
        "ex_date": c["ex_date"],
        "source": "auto",
    })


AUTO_SYNC_ENABLED_DEFAULT = True        # new portfolios auto-book until the user opts out


def sync_settings(data: dict) -> dict:
    """Read the auto-booking settings: enabled (default on) and tax_rate (0-40%).

    Settings travel with the portfolio in the `dividend` key of the ledger file; older
    files without that key fall back to the defaults.
    """
    raw = (data or {}).get("dividend") or {}
    enabled = bool(raw.get("enabled", AUTO_SYNC_ENABLED_DEFAULT))
    try:
        rate = float(raw.get("tax_rate", DEFAULT_TAX_RATE))
    except (TypeError, ValueError):
        rate = DEFAULT_TAX_RATE
    return {"enabled": enabled, "tax_rate": min(max(rate, 0.0), 0.40)}


def set_sync_settings(data: dict, enabled=None, tax_rate=None) -> dict:
    """Write back the settings (only the fields passed) and return them."""
    cur = sync_settings(data)
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if tax_rate is not None:
        try:
            cur["tax_rate"] = min(max(float(tax_rate), 0.0), 0.40)
        except (TypeError, ValueError):
            pass
    if isinstance(data, dict):
        data["dividend"] = {"enabled": cur["enabled"],
                            "tax_rate": round(cur["tax_rate"], 4)}
    return cur


def fetch_histories(codes: list, ttl: float = DIVIDEND_CACHE_TTL):
    """Fetch payout history per ticker; returns (histories, notes).

    A failing ticker only lands in notes, never raises: a missed payout is better than
    a page that will not load.
    """
    histories, notes = {}, []
    for c in codes or []:
        code = str(c or "").strip().upper()
        if not code:
            continue
        rows, status = fetch_dividend_history(code, ttl)
        histories[code] = rows
        if str(status).startswith("error:"):
            notes.append(f"{code}: {status[6:]}")
    return histories, notes


def auto_book(data: dict, codes: list, histories: dict,
              tax_rate: float = DEFAULT_TAX_RATE, today: str = "") -> list:
    """Turn paid-but-unbooked dividends into income records (returned, not saved).

    Only status == pending qualifies: upcoming rows are skipped and already-booked
    ones are deduped. Each record also passes validate_income, so a ticker with no
    trades or an impossible amount never gets written. Dedupe reads the existing
    ledger only, which makes repeated calls idempotent.
    """
    data = data or {}
    trades = data.get("trades") or []
    incomes = data.get("income") or []
    cands = compute_candidates(trades, incomes, codes, histories,
                               tax_rate=tax_rate, today=today)
    recs = []
    for c in cands:
        if c.get("status") != "pending":
            continue
        rec = to_income(c, next_income_id(list(incomes) + recs))
        if validate_income(rec, trades):
            continue
        recs.append(rec)
    return recs
