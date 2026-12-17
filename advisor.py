# -*- coding: utf-8 -*-
"""
AI 顾问层 advisor.py —— 智能顾问的大模型接入与配置管理

职责：
- 配置管理：base_url / api_key / model 全部来自环境变量（页面零配置，演示观感干净）
- LLM 调用：OpenAI 兼容接口调用火山方舟 chat/completions（urllib 实现，零新增依赖）
- 提示词模板：四个能力（新手模板配置推荐 / 持仓通俗解读 / 再平衡建议解释 / 自由问答）

设计说明：
- API Key 通过环境变量注入（ARK_API_KEY），不写死在代码中、不在界面展示；
  由启动环境（setx / 启动脚本 / PyCharm 运行配置）负责注入，页面不出现任何 Key 输入框
- 所有网络请求带超时与异常兜底，失败返回结构化错误信息供页面展示
- 本模块不依赖 Streamlit 会话状态（页面层负责），可独立单元测试
- 公共逻辑集中在内部辅助函数（_resolve / _http_request / _iter_sse_pieces），
  非流式、流式、工具调用三条链路共用同一套请求与解析实现
"""
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request

from stock_library import COMMON_US_STOCKS

# 火山方舟 OpenAI 兼容端点；模型名见火山引擎「模型列表」，可用环境变量覆盖
DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_MODEL = "deepseek-v4-1-flash-260910"
REQUEST_TIMEOUT = 90  # 秒
# 重试策略：只对「重试有可能好」的错误退避重试（超时 / 连接中断 / 429 / 5xx）；
# 401 / 403 / 400 这类参数或鉴权错误重试多少次都一样，直接返回，让用户改配置。
RETRY_TRIES = 3          # 总尝试次数（含首次）
RETRY_BASE_DELAY = 1.5   # 秒，指数退避 1.5 / 3.0
_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}

# 环境变量名（ARK_API_KEY 遵循火山方舟官方惯例）
ENV_API_KEY = "ARK_API_KEY"
ENV_MODEL = "ARK_MODEL"
ENV_BASE_URL = "ARK_BASE_URL"


def _read_env_or_secret(name: str) -> str:
    """Read one setting: environment variable first, then Streamlit Secrets.

    Local runs use environment variables (setx / bat launcher). Streamlit Community
    Cloud does not inject Secrets into os.environ, so it falls back to st.secrets
    and the page code stays environment-agnostic.
    """
    val = os.environ.get(name, "").strip()
    if val:
        return val
    try:
        import streamlit as st

        return str(st.secrets[name]).strip()
    except Exception:
        return ""


# ===================== 配置管理（环境变量方式） =====================
def load_config() -> dict:
    """读取配置：全部来自环境变量（未设置返回空串，调用层用 DEFAULT 补全）。

    - ARK_API_KEY  火山方舟 API Key（必填，否则顾问不可用）
    - ARK_MODEL    模型名（可选，默认 deepseek-v4-1-flash-260910）
    - ARK_BASE_URL 接口地址（可选，默认火山方舟 OpenAI 兼容端点）
    """
    return {
        "api_key": _read_env_or_secret(ENV_API_KEY),
        "model": _read_env_or_secret(ENV_MODEL),
        "base_url": _read_env_or_secret(ENV_BASE_URL),
    }


def is_configured(cfg: dict) -> bool:
    """是否已配置可用（api_key 非空即可，base_url/model 由默认值兜底）。"""
    return bool(cfg.get("api_key"))


# ===================== 内部辅助（请求构造 / 发送 / 流式解析） =====================
def _resolve(cfg: dict) -> tuple:
    """解析配置为 (endpoint, model, api_key)，缺省值自动补全（不校验）。"""
    base_url = (cfg.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
    model = cfg.get("model") or DEFAULT_MODEL
    api_key = cfg.get("api_key") or ""
    return base_url + "/chat/completions", model, api_key


def _describe_error(e: Exception) -> str:
    """Turn an exception into one readable reason (HTTP errors keep status and body snippet)."""
    if isinstance(e, urllib.error.HTTPError):
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            body = ""
        reason = f"HTTP {e.code} {getattr(e, 'reason', '')}".strip()
        return f"{reason} {body}".strip()
    return f"{type(e).__name__}: {e}"


def _retryable(e: Exception) -> bool:
    """Worth retrying: network errors, rate limiting, 5xx → True; auth/parameter errors → False."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code in _RETRY_STATUS
    if isinstance(e, (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError)):
        return True
    return isinstance(e, json.JSONDecodeError)   # empty / truncated JSON usually succeeds on a resend


def _http_request(endpoint: str, payload: dict, api_key: str):
    """POST chat/completions with backoff retry; returns (status_ok, data_dict_or_error_text)."""
    body = json.dumps(payload).encode("utf-8")
    last_err = ""
    for i in range(RETRY_TRIES):
        req = urllib.request.Request(endpoint, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {api_key}")
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            return True, json.loads(raw)
        except Exception as e:
            last_err = _describe_error(e)
            if i < RETRY_TRIES - 1 and _retryable(e):
                time.sleep(RETRY_BASE_DELAY * (2 ** i))
                continue
            if i > 0:
                last_err = f"{last_err} (all {i + 1}/{RETRY_TRIES} attempts failed)"
            break
    return False, last_err


def _open_stream(endpoint: str, payload: dict, api_key: str):
    """Open a streaming connection (retry only during connect); returns the urllib response.

    Only failures before any data is read are retried: once content has been yielded a
    restart would send the user a duplicated half sentence.
    """
    body = json.dumps(payload).encode("utf-8")
    last = None
    for i in range(RETRY_TRIES):
        req = urllib.request.Request(endpoint, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {api_key}")
        try:
            return urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT)
        except Exception as e:
            last = e
            if i < RETRY_TRIES - 1 and _retryable(e):
                time.sleep(RETRY_BASE_DELAY * (2 ** i))
                continue
            break
    raise RuntimeError(f"Request failed: {_describe_error(last)}") from last


def _iter_sse_pieces(resp):
    """从流式响应中逐段 yield 文本增量（跳过非 data 行与解析失败的块，遇 [DONE] 结束）。"""
    for raw_line in resp:
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[len("data:"):].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue
        piece = chunk.get("choices", [{}])[0].get("delta", {}).get("content", "")
        if piece:
            yield piece


# ===================== LLM 调用 =====================
def call_chat(messages: list, cfg: dict, temperature: float = 0.7,
              max_tokens: int | None = None, extra: dict | None = None) -> dict:
    """调用 OpenAI 兼容 chat/completions 接口。

    参数：
        messages: [{"role": "system"|"user"|"assistant", "content": str}, ...]
        cfg: 配置（base_url / api_key / model），缺省值自动补全
        temperature: 采样温度；结构性输出可传 0.1
        max_tokens: 可选输出上限；不传则由模型默认
        extra: 可选请求扩展字段（如 {"thinking": {"type": "disabled"}}）
    返回：
        {"ok": True, "content": str}  成功
        {"ok": False, "error": str}   失败（未配置 / 网络 / 接口错误）
    """
    endpoint, model, api_key = _resolve(cfg)
    if not api_key:
        return {"ok": False, "error": "API key is not configured. Set ARK_API_KEY and restart the app."}
    if not messages:
        return {"ok": False, "error": "Message list is empty."}

    payload = {"model": model, "messages": messages, "temperature": temperature}
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    if extra:
        payload.update(extra)
    ok, data = _http_request(endpoint, payload, api_key)
    if not ok:
        return {"ok": False, "error": f"Request failed: {data}"}
    content = data["choices"][0]["message"]["content"]
    if not content:
        return {"ok": False, "error": "The model returned no content."}
    return {"ok": True, "content": content}


def call_chat_stream(messages: list, cfg: dict):
    """流式调用 OpenAI 兼容 chat/completions 接口（SSE）。

    参数：
        messages: [{"role": "system"|"user"|"assistant", "content": str}, ...]
        cfg: 配置（base_url / api_key / model），缺省值自动补全
    返回：
        生成器，逐段 yield 文本增量；网络/配置错误抛 RuntimeError（供页面 catch）。
    """
    endpoint, model, api_key = _resolve(cfg)
    if not api_key:
        raise RuntimeError("API key is not configured. Set ARK_API_KEY and restart the app.")
    if not messages:
        raise RuntimeError("Message list is empty.")

    payload = {"model": model, "messages": messages, "temperature": 0.7, "stream": True}
    with _open_stream(endpoint, payload, api_key) as resp:
        try:
            yield from _iter_sse_pieces(resp)
        except Exception as e:
            raise RuntimeError(f"Request interrupted: {_describe_error(e)}") from e


def call_chat_tools_stream(messages: list, cfg: dict, tools: list,
                           executor, max_rounds: int = 3):
    """带工具调用的对话（生成器，全程流式）。

    流程（单轮一次流式请求）：
      1) 每次请求都带 tools 且 stream=True；
      2) 流式过程中把 delta.content 逐段 yield（打字机效果）；
         同时把 delta.tool_calls 按 index 聚合（OpenAI 标准分片格式）；
      3) 流结束若聚合到 tool_calls：把该条 assistant 消息（含聚合的 tool_calls）
         追加一次，逐条执行 executor(函数名, 参数)，结果以 role="tool" 消息回传，
         继续下一轮（最多 max_rounds 轮）；
      4) 全程无 tool_calls 即视为最终回答，已流式输出完毕。
    网络/配置/轮次错误抛 RuntimeError（供页面 catch）。
    """
    endpoint, model, api_key = _resolve(cfg)
    if not api_key:
        raise RuntimeError("API key is not configured. Set ARK_API_KEY and restart the app.")
    if not messages:
        raise RuntimeError("Message list is empty.")

    current = list(messages)
    for _ in range(max_rounds):
        payload = {
            "model": model,
            "messages": current,
            "temperature": 0.7,
            "stream": True,
            "tools": tools,
        }
        text_parts = []          # 本轮流式文本（用于工具轮次组装 assistant 消息）
        slots = {}               # index -> 聚合中的 tool_call
        try:
            with _open_stream(endpoint, payload, api_key) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[len("data:"):].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    delta = chunk.get("choices", [{}])[0].get("delta", {})
                    piece = delta.get("content") or ""
                    if piece:
                        text_parts.append(piece)
                        yield piece
                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        slot = slots.setdefault(idx, {
                            "id": "", "type": "function",
                            "function": {"name": "", "arguments": ""},
                        })
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function", {})
                        if fn.get("name"):
                            slot["function"]["name"] = fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]
        except Exception as e:
            if isinstance(e, RuntimeError):
                raise
            raise RuntimeError(f"Request failed: {_describe_error(e)}") from e

        if not slots:
            return  # 无工具调用：最终答案已在上面流式输出完
        # 有工具调用：组装 assistant 消息（content 与流式输出一致），逐条执行工具
        assistant_msg = {
            "role": "assistant",
            "content": "".join(text_parts) or None,
            "tool_calls": [slots[i] for i in sorted(slots)],
        }
        current.append(assistant_msg)
        for tc in assistant_msg["tool_calls"]:
            fn = tc.get("function", {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except Exception:
                args = {}
            result = executor(name, args)
            current.append({
                "role": "tool",
                "tool_call_id": tc.get("id", ""),
                "content": json.dumps(result, ensure_ascii=False),
            })

    raise RuntimeError("Too many tool-call rounds; please retry.")


# ===================== 提示词模板 =====================
SYSTEM_BASE = (
    "You are the built-in AI investment advisor of the Portfolio Monitoring and Rebalancing System, "
    "speaking to beginner investors. Requirements: 1) Always answer in English, in plain language, "
    "avoid jargon and give a reason for every conclusion; 2) Be concise, use short bullet points, "
    "and keep a normal answer under about 500 words unless the user asks for detail; "
    "3) End with: 'This is a reference based on rules and public information. It is not investment advice, "
    "and it is not an instruction to buy or sell.'; 4) Keep a professional, measured and responsible tone."
)


def build_template_messages(style: str, stock_library_desc: str) -> list:
    """新手模板配置推荐：给出符合风格的整套美股/ETF 配置方案。"""
    user = (
        f"The user is a beginner investor who chose the {style} style and wants a complete US stock/ETF allocation.\n\n"
        f"Available universe (ticker | name | type | sector):\n{stock_library_desc}\n\n"
        "Please provide:\n"
        "1) One sentence on the logic of this style (Conservative = low volatility first; Balanced = growth and defence; Growth = high growth first);\n"
        "2) A portfolio of 3-6 assets, explaining the role and approximate target weight of each;\n"
        "3) Risk notes (expected volatility and who this style suits).\n\n"
        "[Strict output format] After the main answer, add a separate block of machine-readable lines: "
        "one ticker per line in the form ticker|weight, for example:\nVOO|40\nAAPL|20\n...\n"
        "Rules for that block: 1) one ticker per line, never several tickers on one line; "
        "2) only ticker|number, with no other text, symbols or explanation; "
        "3) weights should total about 100%. Do not repeat this block in the main text."
    )
    return [
        {"role": "system", "content": SYSTEM_BASE},
        {"role": "user", "content": user},
    ]


def build_holdings_messages(holdings_desc: str) -> list:
    """持仓通俗解读：把当前持仓逐只翻译成大白话。"""
    user = (
        "Explain the user's current portfolio, one holding at a time:\n"
        "1) What the company/ETF does, in one plain sentence;\n"
        "2) Its sector and rough market-cap scale;\n"
        "3) The main thesis and main risks;\n"
        "4) Whether it makes sense for a beginner, given the portfolio's diversification.\n\n"
        f"Current holdings:\n{holdings_desc}\n\n"
        "Cover each holding, then give an overall portfolio assessment (is diversification reasonable, any obvious gaps?)."
    )
    return [
        {"role": "system", "content": SYSTEM_BASE},
        {"role": "user", "content": user},
    ]


def build_rebalance_messages(rebalance_desc: str, params_desc: str) -> list:
    """再平衡建议解释：把引擎检测结果用通俗语言解释原因与应对逻辑。"""
    user = (
        "The system has run a rebalancing check on the user's portfolio. Rules and results follow. "
        "Explain in plain language:\n"
        "1) What underweight / overweight means for each asset, why it matters, and the current gap;\n"
        "2) What a drawdown trigger means and where the risk lies;\n"
        "3) Give concrete responses (which to add, which to trim, rough size) and why;\n"
        "4) Note which situations need no action.\n\n"
        f"Rule parameters: {params_desc}\n"
        f"Results:\n{rebalance_desc}"
    )
    return [
        {"role": "system", "content": SYSTEM_BASE},
        {"role": "user", "content": user},
    ]


def build_rebalance_sim_messages(sim_desc: str, params_desc: str) -> list:
    """调仓推演解读（2026-11-11）：只解读「按建议执行后」的组合变化。

    与 build_rebalance_messages 的分工：后者是把原始检测结果念一遍（与「我的分析」
    页的建议表重复），这里改用规则引擎算不出来的那份信息——执行之后的组合形态，
    以及整股取整、不追加资金带来的残余偏差。
    """
    user = (
        "Below is not the raw detection result but a simulation of the portfolio after acting on the advice. "
        "Basis: whole-share quantities as suggested; all sale proceeds fund purchases, with no new cash. "
        "Answer only from the simulation; do not repeat each original gap or the numbers already in the detection table:\n"
        "1) What the portfolio looks like after execution: which gaps were fixed, to what level, and whether total value changed;\n"
        "2) What this rebalance actually solved and what remains (whole-share residual, target weights not adding to 100%);\n"
        "3) Whether the cash is enough: a positive net means extra cash needed; a negative net means leftover proceeds, and what to do with them;\n"
        "4) One-line conclusion: act now or watch; if only part is done, which trade first.\n"
        "Be direct, give numbers, and avoid filler such as 'in summary'.\n\n"
        f"Rule parameters: {params_desc}\n"
        f"Simulation:\n{sim_desc}"
    )
    return [
        {"role": "system", "content": SYSTEM_BASE},
        {"role": "user", "content": user},
    ]


def build_chat_messages(history: list, portfolio_desc: str,
                        live_quote: str = "") -> list:
    """自由问答：多轮对话，附当前组合上下文 + 可选实时行情快照供顾问参考。"""
    system = (
        SYSTEM_BASE
        + f"\n\nCurrent portfolio context (for your answer):\n{portfolio_desc}\n"
    )
    if live_quote:
        system += (
            "\n[Live quote snapshot] These are real quotes just fetched by the system. "
            "When answering about prices or moves for these tickers, use this live data and "
            "do not rely on potentially stale prices from training.\n"
            + live_quote
            + "\n"
        )
    system += "If the question is unrelated to this context, ignore it."
    messages = [{"role": "system", "content": system}]
    messages.extend(history[-20:])  # 只带最近 20 轮，控制 token
    return messages


# ===================== 股票代码提取（供「问答带实时行情」使用） =====================
# 常见英文单词，避免被误当成股票代码
_TICKER_STOP_WORDS = {
    "THE", "AND", "FOR", "WITH", "WHAT", "HOW", "WHY", "YOUR", "CURRENT",
    "MARKET", "PRICE", "STOCK", "ETF", "NEWS", "AI", "IS", "ARE", "DO",
    "DID", "CAN", "YOU", "MY", "I", "OF", "TO", "IN", "ON", "AT", "IT",
    "IF", "AS", "BY", "OR", "BE", "NOW", "LATEST", "LOOK", "APP", "US", "GOOD",
}


def extract_ticker(text: str) -> str:
    """从提问文本中提取美股代码。

    策略：1) 优先匹配内置股票库中的代码（最可靠，避免普通单词误判）；
         2) 正则兜底：独立的大写 2-5 位字母 token，过滤常见英文单词。
    返回大写的代码；提取不到返回空串。
    """
    if not text:
        return ""
    text_upper = text.upper()
    # 长代码优先匹配：避免短代码（如 V）先于长代码（如 VOO）被命中
    for s in sorted(COMMON_US_STOCKS, key=lambda x: -len(x["code"])):
        code = s["code"]
        # 单词边界匹配：避免短代码（如 V）误匹配长代码内部（如 VOO）
        if code and re.search(rf"\b{re.escape(code)}\b", text_upper):
            return code
    for m in re.findall(r"\b[A-Z]{2,5}\b", text_upper):
        if m not in _TICKER_STOP_WORDS:
            return m
    return ""


# ===================== 模板解析（供页面「一键应用」使用） =====================
def parse_template_rows(content: str) -> list:
    """从顾问回答中解析「代码|占比%」标记，返回 [{"code", "target_weight"}]。

    兼容两种排版：每行一个（VOO|35）或同一行多个（VOO|35 AAPL|20），
    全文 finditer 提取并保序去重。解析失败返回空列表（页面据此提示手动添加）。
    """
    rows, seen = [], set()
    for m in re.finditer(r"\b([A-Z]{1,6})\s*\|\s*(\d+(?:\.\d+)?)\s*%?\b", content or ""):
        code = m.group(1).upper()
        pct = float(m.group(2))
        if 0 < pct <= 100 and code not in seen:
            seen.add(code)
            rows.append({"code": code, "target_weight": pct})
    return rows


# ===================== 工具调用（Function Calling） =====================
# 实时行情查询工具：模型可自主决定调用（如用户问到某只股票的最新价格/走势）
REALTIME_QUOTE_TOOL = {
    "type": "function",
    "function": {
        "name": "get_realtime_quote",
        "description": "Get a live quote for a US stock/ETF ticker: latest price, change and change percent vs previous close, "
                       "today's high and low, and quote time. The ticker must be a US listing (e.g. AAPL, SPY, VOO, NVDA). "
                       "Call this tool whenever the user asks for the latest price or current move of a stock/ETF.",
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "US stock or ETF ticker, e.g. AAPL, SPY, VOO",
                }
            },
            "required": ["code"],
        },
    },
}
