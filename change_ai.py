# -*- coding: utf-8 -*-
"""基本面变化页的可选 AI 解读层。

原则：规则层负责「选谁、算什么」，本模块只把已算好的事实改写成更自然的文字。
- 不允许新增/删除关注项；
- 不允许输出输入里没有的数字；
- 不允许给出买卖建议、目标价或涨跌预测；
- 结果按「数据指纹 + Prompt 版本 + 模型」缓存，数据没变就不重复调用。
"""
import hashlib
import json
import os
import re
import time

import streamlit as st

from advisor import (DEFAULT_MODEL, ENV_API_KEY, call_chat, is_configured,
                     load_config)

PROMPT_VERSION = "change-ai-en-v4"
MAX_CONCLUSION = 700
MAX_COMMENT = 400
CACHE_TTL = 6 * 3600

SYSTEM_PROMPT = """You are a copy editor for a portfolio monitoring system, not an investment adviser.
Use only the facts in the JSON user message. Do not use outside knowledge, training memory, or infer causes.
Your job is to rewrite the rule-selected conclusion and watch items into clearer English without changing facts or selection.

Hard constraints:
1. Do not add stocks, metrics or watch items, and do not remove any signal_id from the focus array.
2. Do not output any number not present in the JSON. Do not invent YoY, weights, PE, percentiles, dates or causes.
   Use only the counts and totals in rule_conclusion; do not recompute from rows.
3. Do not recommend buying, selling, adding, trimming, exiting or holding; no target price, no price forecast.
4. Avoid filler such as "in conclusion", "it is worth noting", "clearly"; no exclamation marks; 1-2 sentences per item.
5. If data is missing, write "data unavailable" rather than 0 or a guess.
   When actual_weight_available is false, do not mention total_value_usd, actual weights or weight gaps.
6. A price percentile is not a PE percentile. Any "cheap/expensive" wording must name the PE/PB basis.
7. When the conclusion mentions watch items, follow the input focus order; do not invent a priority.
8. Each comment: sentence one explains why the rule fired, sentence two names the specific field or basis to verify
   (e.g. PE/PB, target vs actual weight, reporting period). Do not restate the title and do not suggest a trade.
9. When citing pctile, say "price percentile" (e.g. "price at the 1st percentile"), never "valuation percentile",
   and never write a bare "95.2 percentile" that could be mistaken for PE.

Return one JSON object only, with no Markdown fence and no extra explanation:
{
  "conclusion": "180–400 character English conclusion, at most 4 sentences, ordered by coverage, growth, valuation/price percentile, weight gap, then what to check first; use JSON facts only",
  "focus": [
    {"signal_id": "must come from the input focus array", "comment": "1-2 sentences, at most 300 characters, on why it matters and what to verify next; add no facts"}
  ]
}
"""


def _round(value, digits=2):
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _row_fact(row: dict) -> dict:
    """只保留可公开、可复核的字段，避免把整个 DataFrame 塞给模型。"""
    keys_2 = ("pe", "pb", "rev_yoy", "np_yoy", "gross_margin", "gm_delta",
              "dist_high_pct")
    keys_1 = ("target_weight", "actual_weight", "gap", "pctile")
    fact = {}
    for key in ("code", "name", "type", "report_label", "src", "gm_source",
                "tag", "val_tag"):
        value = row.get(key)
        if value not in (None, ""):
            fact[key] = str(value)
    fact["is_etf"] = bool(row.get("is_etf"))
    for key in keys_2:
        value = _round(row.get(key), 2)
        if value is not None:
            fact[key] = value
    for key in keys_1:
        value = _round(row.get(key), 1)
        if value is not None:
            fact[key] = value
    return fact


def build_payload(profile: str, rows: list, focus: list, total_value: float,
                  as_of: str, rule_conclusion: str, model: str = "",
                  overall_ok: bool = True, missing_quotes: list | None = None) -> tuple:
    """生成 AI 输入与数据指纹。返回 (payload, fingerprint)。"""
    payload = {
        "profile": str(profile),
        "as_of": str(as_of or "—"),
        "total_value_usd": _round(total_value, 2) if overall_ok else None,
        "actual_weight_available": bool(overall_ok),
        "missing_quotes": sorted(missing_quotes or []),
        "rule_conclusion": str(rule_conclusion or ""),
        "stocks": [_row_fact(r) for r in rows or []],
        "focus": [{
            "signal_id": str(f.get("signal_id") or ""),
            "code": str(f.get("code") or ""),
            "level": str(f.get("level") or ""),
            "title": str(f.get("title") or ""),
            "rule_body": str(f.get("body") or ""),
        } for f in focus or [] if f.get("signal_id")],
        "thresholds": {
            "net_profit_drop_pct": -20,
            "price_low_pctile": 10,
            "gross_margin_drop_pp": 3,
            "position_gap_pp": 5,
            "price_high_pctile": 75,
        },
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"))
    seed = canonical + "|" + PROMPT_VERSION + "|" + str(model or "")
    fingerprint = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
    return payload, fingerprint


def _extract_json(text: str) -> dict:
    """从模型输出中抽取 JSON，兼容 ```json 围栏与前后说明文字。"""
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
    raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("The model did not return a JSON object")
    obj = json.loads(raw[start:end + 1])
    if not isinstance(obj, dict):
        raise ValueError("The model returned a non-object JSON value")
    return obj


def _allowed_numbers(payload: dict) -> set:
    """输入里出现过的数字（含常见取整形式），用于拦截模型自造数字。"""
    allowed = set()

    def add_number(value):
        try:
            f = abs(float(value))
        except (TypeError, ValueError):
            return
        for digits in (0, 1, 2, 3):
            allowed.add(str(round(f, digits)))
            allowed.add(str(int(f)) if digits == 0 else str(round(f, digits)))
        allowed.add(str(int(f)))
        allowed.add(str(round(f, 1)))
        allowed.add(str(round(f, 2)))

    def walk(obj):
        if isinstance(obj, bool) or obj is None:
            return
        if isinstance(obj, (int, float)):
            add_number(obj)
        elif isinstance(obj, str):
            for token in re.findall(r"-?\d+(?:\.\d+)?", obj):
                add_number(token)
        elif isinstance(obj, dict):
            for value in obj.values():
                walk(value)
        elif isinstance(obj, (list, tuple)):
            for value in obj:
                walk(value)

    walk(payload)
    # 规则阈值/常见周期，允许模型用阈值本身解释，不等于允许编数据
    for value in (1, 2, 3, 5, 8, 10, 12, 15, 20, 25, 52, 75, 250):
        add_number(value)
    return allowed


_BANNED = re.compile(
    r"(建议\s*(买入|卖出|加仓|减仓|清仓|持有)|目标价|必涨|必跌|抄底|梭哈|稳赚|保证收益|"
    r"recommend\s+(buying|selling|adding|trimming|exiting|holding)|target\s+price|"
    r"guaranteed\s+(return|profit)|risk-free\s+profit)",
    re.I,
)


def validate_result(obj: dict, payload: dict) -> dict:
    """校验并清洗 AI 输出；不合规直接抛 ValueError，由页面回退规则版。"""
    conclusion = str(obj.get("conclusion") or "").strip()
    if not conclusion:
        raise ValueError("AI conclusion is empty")
    if not (30 <= len(conclusion) <= MAX_CONCLUSION):
        raise ValueError(f"AI conclusion length invalid ({len(conclusion)} characters)")

    focus_rows = obj.get("focus")
    if not isinstance(focus_rows, list):
        raise ValueError("AI focus is not an array")
    allowed_ids = {f["signal_id"] for f in payload.get("focus") or []}
    comments, seen = {}, set()
    for item in focus_rows:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("signal_id") or "").strip()
        comment = str(item.get("comment") or "").strip()
        if not sid or sid not in allowed_ids:
            raise ValueError(f"AI returned an unknown signal_id: {sid or 'empty'}")
        if sid in seen:
            raise ValueError(f"AI repeated signal_id: {sid}")
        if not comment:
            continue
        if len(comment) > MAX_COMMENT:
            raise ValueError(f"{sid} comment too long ({len(comment)} characters)")
        seen.add(sid)
        comments[sid] = comment

    if payload.get("focus") and not comments:
        raise ValueError("AI produced no comment for any watch item")

    all_text = conclusion + "\n" + "\n".join(comments.values())
    if _BANNED.search(all_text):
        raise ValueError("AI text contains trading advice, a target price or a return promise")
    allowed = _allowed_numbers(payload)
    for token in re.findall(r"-?\d+(?:\.\d+)?", all_text):
        value = abs(float(token))
        if str(round(value, 1)) in allowed or str(round(value, 2)) in allowed:
            continue
        # 整数写法允许来自输入的取整（如输入 18.1、文字写 18%），
        # 但带小数的新数字不能借整数位混过去（12.5 不能因为 12 在白名单里就放行）。
        if "." not in token and str(int(value)) in allowed:
            continue
        raise ValueError(f"AI text contains a number absent from the input: {token}")

    return {"conclusion": conclusion, "comments": comments,
            "missing": sorted(allowed_ids - set(comments))}


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def _generate_cached(payload_json: str, model: str, base_url: str,
                     key_tag: str, cache_bust: str) -> dict:
    """真正的网络调用。key_tag 只保存 API Key 的短哈希，不落明文。

    Network failures are retried inside advisor; this layer additionally handles
    "content not compliant": the model occasionally writes a number that is not in the
    input or gives buy/sell advice. One more sample is usually compliant, so a
    validation failure (ValueError) is retried once before the error reaches the page.
    """
    cfg = {"api_key": load_config()["api_key"],
           "model": model, "base_url": base_url}
    started = time.perf_counter()
    payload = json.loads(payload_json)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": payload_json},
    ]
    last_error = None
    for attempt in range(2):
        try:
            resp = call_chat(messages, cfg, temperature=0.1, max_tokens=3500,
                             extra={"thinking": {"type": "disabled"}})
            if not resp.get("ok"):
                raise RuntimeError(resp.get("error") or "AI call failed")
            result = validate_result(_extract_json(resp["content"]), payload)
            result.update({"ok": True, "model": model,
                           "elapsed": round(time.perf_counter() - started, 1)})
            if attempt:
                result["retried"] = True
            return result
        except ValueError as e:
            # Content not compliant (out-of-range number / buy-sell advice): resample once
            last_error = e
            if attempt == 0:
                continue
            break
        except Exception as e:
            # 抛异常而不是返回 {"ok": False}，避免 st.cache_data 把一次网络/解析
            # 失败缓存 6 小时，导致用户点第二次仍然直接看到同一条错误。
            raise RuntimeError(str(e)) from e
    raise RuntimeError(f"{last_error} (retried once)")


def generate_ai(payload: dict, fingerprint: str, cache_bust: str = "") -> dict:
    """页面入口：检查配置后调用带缓存的生成函数。

    返回：
      {"ok": True, "conclusion": str, "comments": dict, "missing": list, ...}
      {"ok": False, "error": str}
    """
    cfg = load_config()
    if not is_configured(cfg):
        return {"ok": False, "error": "ARK_API_KEY is not configured; AI interpretation is unavailable. The rule-based content is unaffected."}
    model = cfg.get("model") or DEFAULT_MODEL
    base_url = cfg.get("base_url") or ""
    api_key = cfg.get("api_key") or ""
    key_tag = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:8]
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                              separators=(",", ":"))
    try:
        result = _generate_cached(payload_json, model, base_url, key_tag, cache_bust)
    except Exception as e:
        return {"ok": False, "error": str(e), "fingerprint": fingerprint,
                "at": time.strftime("%H:%M:%S"), "model": model}
    result["fingerprint"] = fingerprint
    result["at"] = time.strftime("%H:%M:%S")
    return result
