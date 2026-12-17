# -*- coding: utf-8 -*-
"""
数据层 data_feed.py —— 行情数据获取

职责：从外部数据源获取实时行情与历史K线，并做缓存防限流。
- fetch_quotes  : 腾讯财经实时行情（300 秒缓存，见下方 @st.cache_data(ttl=300)）
- fetch_history : 历史日K（主源 东方财富前复权 fqt=1 全历史；备用 腾讯前复权约 700 根；
                  兜底 新浪不复权），600 秒缓存，磁盘缓存 12 小时
- RANGE_DAYS    : 走势图「时间范围 -> 交易日数量」映射（「全部」= 该源可用的复权历史）

本模块不包含任何界面渲染与业务计算逻辑。
"""
import html
import json
import os
import pickle
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

import fetch_log


# ===================== Request coalescing (single flight) =====================
# Why: the warm-up thread and a page can ask for the same data at the same time (on a cold cache
# both miss and both go to the network), so one ticker is fetched twice - slower and more likely to
# trip the source rate limit (429). This guarantees one thread per key does the network call while
# the others wait for it and then read the cache file it has just written (or reuse its result).
_FLIGHT_LOCK = threading.Lock()
_FLIGHT = {}                    # key -> {"event": Event, "result": anything}


def _single_flight(key, fn, on_follower=None):
    """Run fn only once while several threads ask for the same key.

    - the first thread (owner) runs fn, stores the result and wakes the waiters;
    - the others (followers) wait, then return on_follower() when given (re-read the cache instead
      of sharing one DataFrame object) or the owner's result otherwise;
    - an exception in the owner still wakes the waiters (their on_follower simply misses the cache).

    The wait is capped at 120 s so a stuck network call cannot hang a follower forever.
    """
    with _FLIGHT_LOCK:
        holder = _FLIGHT.get(key)
        if holder is None:
            holder = {"event": threading.Event(), "result": None}
            _FLIGHT[key] = holder
            owner = True
        else:
            owner = False
    if owner:
        try:
            res = fn()
            holder["result"] = res
            return res
        finally:
            with _FLIGHT_LOCK:
                _FLIGHT.pop(key, None)
            holder["event"].set()
    holder["event"].wait(120)
    if on_follower is not None:
        return on_follower()
    return holder["result"]


# ===================== 行情获取模块（腾讯财经接口） =====================
# 接口说明：https://qt.gtimg.cn/q=usAAPL,usSPY  免费、无需Key、国内直连
# 返回格式：v_usAAPL="200~苹果~AAPL.OQ~最新价~昨收~今开~成交量~...~时间~涨跌额~涨跌幅~最高~最低~币种..."
# 关键字段（按 ~ 分割）：[1]名称 [3]最新价 [4]昨收 [30]行情时间 [31]涨跌额 [32]涨跌幅% [35]币种

@st.cache_data(ttl=300, show_spinner=False)
def fetch_quotes(tickers: list) -> dict:
    """批量获取美股/ETF 实时行情。300 秒缓存：页面切换/重跑基本命中缓存，
    减少切页时的网络等待（行情分钟级新鲜度足够）；手动刷新按钮会清缓存强制更新。"""
    clean = [t.strip().upper() for t in tickers if t and t.strip()]
    if not clean:
        return {}
    # One network call per ticker set, even when the warm-up thread and a page ask together
    return _single_flight(("quotes", tuple(clean)), lambda: _fetch_quotes_impl(clean))


def _fetch_quotes_impl(clean: list) -> dict:
    """The actual network call: one request returns the whole batch."""
    symbols = ",".join("us" + t for t in clean)  # 腾讯美股代码统一加 us 前缀
    url = "https://qt.gtimg.cn/q=" + urllib.parse.quote(symbols)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    started = time.perf_counter()
    try:
        raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk", errors="replace")
    except Exception as e:
        fetch_log.record("L3", "Tencent quotes", "quotes", False,
                         (time.perf_counter() - started) * 1000,
                         ticker=f"{len(clean)} tickers", detail=str(e))
        return {}
    fetch_log.record("L3", "Tencent quotes", "quotes", True,
                     (time.perf_counter() - started) * 1000, ticker=f"{len(clean)} tickers")
    quotes = {}
    for line in raw.split(";"):
        line = line.strip()
        if not line:
            continue
        m = re.match(r'v_us(\w+)="(.*)"', line)
        if not m:
            continue
        code = m.group(1)
        fields = m.group(2).split("~")
        # 无效代码时腾讯返回空串或字段不足
        if len(fields) < 36 or not fields[3]:
            continue
        try:
            price = float(fields[3])
        except ValueError:
            continue
        if price <= 0:
            continue
        cap_yi = _parse_cap(fields)          # 腾讯给的是「亿美元」
        quotes[code] = {
            "name": fields[1],
            "price": price,
            "prev_close": float(fields[4]),
            "change": float(fields[31]),
            "change_pct": float(fields[32]),
            "high": float(fields[33]),
            "low": float(fields[34]),
            "currency": fields[35],
            "time": fields[30],
            "market_cap": cap_yi,                       # 亿美元：沿用页面既有展示口径
            "market_cap_usd": cap_yi * 1e8 if cap_yi else 0.0,   # 美元：财报口径（ROE）计算用
            # 估值字段（个股有值，ETF 为 None）：39 PE(TTM) / 41 静态PE / 47 EPS(TTM) / 51 PB
            "pe_ttm": _fnum(fields, 39),
            "pe_static": _fnum(fields, 41),
            "eps_ttm": _fnum(fields, 47),
            "pb": _fnum(fields, 51),
        }
    return quotes


def _parse_cap(fields: list) -> float:
    """从腾讯美股行情字段解析总市值（单位：亿美元）。

    腾讯美股接口 fields[45] = 总市值、fields[44] = 流通市值；个股两者都有，
    此前只取 44 会把「流通市值」当总市值显示（如 NVDA 35007 vs 36452 亿），
    故优先用 45，缺失再退回 44。ETF / 指数基金两个字段均为空串。解析失败返回 0.0。
    """
    for idx in (45, 44):
        try:
            raw = fields[idx]
        except IndexError:
            continue
        if raw is None or str(raw).strip() == "":
            continue
        try:
            return float(raw)
        except (TypeError, ValueError):
            continue
    return 0.0


def _fnum(fields: list, idx: int):
    """取行情字段里的可选数值：空串 / 越界 / 非数字一律返回 None（ETF 的估值字段就是空串）。"""
    try:
        raw = fields[idx]
    except IndexError:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


# ===================== 历史K线模块（东方财富前复权日K，主源） =====================
# 接口：https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=105.NVDA ... &klt=101&fqt=1
#   secid 前缀按市场：105 纳斯达克 / 106 纽交所 / 107 美交所（由 suggest 接口按代码解析）
#   fqt=1 = 前复权：拆股、分红都已在历史价上抹平，长窗口的 52 周高低/分位不会被假断崖带偏
#   返回 klines 每行：日期,开盘,收盘,最高,最低,成交量,成交额,...（注意顺序是「开-收-高-低」，不是 OHLC）
# 备用源：新浪 US_MinKService.getDailyK（不复权，仅在东财失败时兜底，避免整页无数据）
#   接口：https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var%20t=/US_MinKService.getDailyK?symbol=AAPL
# 说明：Yahoo（yfinance）在实测中返回 YFRateLimitError 限流；腾讯美股 fqkline 单次只给约 700 根，不足以画「全部」区间。

# 时间范围 -> 交易日数量（按约 22 交易日/月、250/年估算；"全部"返回可用的复权历史）
RANGE_DAYS = {"1 month": 22, "3 months": 66, "6 months": 130, "1 year": 250, "All": None}

# 前复权的可用历史上限：约 10 年（2520 个交易日）
# 原因：复权价 = 原始价 ÷ 累计拆股分红因子，年代越早数值越小，东财原始数据只保留两位小数，
# 极早年会出现 0.01 这类失真值（实测 MSFT 2013 年有 close=0.04、low=-0.28 的脏行），
# 画在「全部」曲线上就是假的暴涨暴跌。指标只用 250/60 个交易日，不受影响。
MAX_HISTORY_BARS = 2520
# 精度下限：早于「最新价 2%」的行直接丢弃（同上，属复权精度问题，不是真实行情）
PRICE_FLOOR_RATIO = 0.02


# ===================== 历史日K磁盘缓存（重启/改代码后首次切页秒开） =====================
# 背景：st.cache_data 是进程内缓存，改代码重启即清空；走势页首次冷拉新浪全量日K
# （单只约 1~3 秒）会阻塞脚本，rerun 期间旧页面 DOM 残留形成「残影」。
# 日K是收盘价数据，一天才更新一次，故加一层磁盘缓存：重启后首次切走势页直接读盘，
# 零网络等待，从根源上消除首次切页残影。TTL 12 小时对收盘数据足够新鲜。
HISTORY_CACHE_DIR = Path(__file__).resolve().parent / "kline_cache"
HISTORY_CACHE_TTL = 12 * 3600  # 12 小时


def _kline_cache_path(ticker: str, adjusted: bool = True) -> Path:
    """磁盘缓存文件路径。

    - adjusted=True → kline_cache/{代码}_qfq.pkl（东财/腾讯前复权）
    - adjusted=False → kline_cache/{代码}_raw.pkl（新浪不复权兜底）
    两套分开存：复权与不复权价混在一个文件里，拆股窗口会算出假高低点。
    2026-11-19 引入 _qfq 前缀后，旧的 {代码}.pkl（不复权）自然失效，保留不删以便对照。
    """
    suffix = "_qfq" if adjusted else "_raw"
    return HISTORY_CACHE_DIR / f"{ticker.strip().upper()}{suffix}.pkl"


def _read_kline_cache(ticker: str) -> pd.DataFrame:
    """读磁盘缓存：优先复权缓存（_qfq），没有再看兜底缓存（_raw）。
    缺失或超期返回空 DataFrame（调用方将走网络）。异常一律静默。"""
    for adjusted in (True, False):
        try:
            p = _kline_cache_path(ticker, adjusted)
            if not p.exists():
                continue
            if time.time() - p.stat().st_mtime > HISTORY_CACHE_TTL:
                continue
            with p.open("rb") as f:
                df = pickle.load(f)
            if isinstance(df, pd.DataFrame) and not df.empty:
                return df
        except Exception:
            continue
    return pd.DataFrame()


def _write_kline_cache(ticker: str, df: pd.DataFrame) -> None:
    """写磁盘缓存：复权数据写 _qfq，不复权兜底写 _raw。
    先写临时文件再原子替换（os.replace），避免并发读到半截文件；失败静默。"""
    try:
        HISTORY_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        adjusted = df.attrs.get("source") in ("sa", "em", "tx")
        p = _kline_cache_path(ticker, adjusted)
        tmp = p.with_suffix(".tmp")
        df.attrs["fetched_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        with tmp.open("wb") as f:
            pickle.dump(df, f)
        os.replace(tmp, p)
    except Exception:
        pass


# --------------------- 主源：stockanalysis 日线 JSON ---------------------
# 接口：https://stockanalysis.com/api/symbol/s/{代码小写}/history?range=5Y&period=Daily
# 返回：{"status":200,"data":[{"t":"2026-11-18","o":..,"h":..,"l":..,"c":..,"v":..,"a":..}, ...]}
# 口径（2026-11 实测 NVDA / MSFT / VOO）：
#   c 已做拆股调整（2024-06 的 10:1 拆分前也显示 120.888 而不是 1208），
#   a 是在 c 之上再做红利调整的价格（2025-12-31：c=186.50 / a=186.06）。
#   本模块 close 取 c，另存 adj_close=a：技术指标需要同一套 OHLC 基数，
#   若把 a 当 close 而 high/low 仍是拆股价，会出现「最高价低于收盘」的假数据。
# 上限：站点最多回 5 年（range 传 10Y 仍是 1255 根），比东财 10 年短；
#      指标只用 250/60 根，不受影响，「全部」区间的长度会变成 5 年。
SA_HISTORY_URL = "https://stockanalysis.com/api/symbol/s/{ticker}/history?range=5Y&period=Daily"
SA_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
_SA_LOCK = threading.Lock()
_SA_LAST_CALL = [0.0]
_SA_MIN_GAP = 0.4        # 站点无公开限流说明；串行 + 间隔，避免连续请求被风控
_SA_MIN_BARS = 30        # 少于 30 根视为空壳（代码写错 / 页面改版），不算成功


def _sa_request(url: str, ticker: str = "") -> str:
    """stockanalysis 请求：串行 + 最小间隔；失败返回空串（不抛异常）。"""
    with _SA_LOCK:
        gap = _SA_MIN_GAP - (time.time() - _SA_LAST_CALL[0])
        if gap > 0:
            time.sleep(gap)
        started = time.perf_counter()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": SA_UA})
            raw = urllib.request.urlopen(req, timeout=15).read()
            _SA_LAST_CALL[0] = time.time()
            fetch_log.record("L3", "stockanalysis", "kline", True,
                             (time.perf_counter() - started) * 1000, ticker=ticker)
            return raw.decode("utf-8", errors="replace")
        except Exception as e:
            _SA_LAST_CALL[0] = time.time()
            fetch_log.record("L3", "stockanalysis", "kline", False,
                             (time.perf_counter() - started) * 1000,
                             ticker=ticker, detail=str(e))
            return ""


def _sa_fetch_kline(ticker: str) -> pd.DataFrame:
    """拉 stockanalysis 日线。返回空表表示该代码无数据；字段缺失的行跳过。"""
    raw = _sa_request(SA_HISTORY_URL.format(ticker=ticker.lower()), ticker=ticker)
    if not raw:
        return pd.DataFrame()
    try:
        payload = json.loads(raw)
    except Exception:
        return pd.DataFrame()
    data = payload.get("data") if isinstance(payload, dict) else None
    # 带 range 时 data 是数组；不带 range 时是 {"data":[...]}，两种都兜住
    rows_src = data.get("data") if isinstance(data, dict) else data
    if not isinstance(rows_src, list) or not rows_src:
        return pd.DataFrame()

    rows = []
    for b in rows_src:
        if not isinstance(b, dict):
            continue
        try:
            date = pd.Timestamp(str(b["t"])[:10])
            o = float(b["o"]); h = float(b["h"])
            lo = float(b["l"]); c = float(b["c"])
            v = float(b.get("v") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if min(o, h, lo, c) <= 0:
            continue
        if h < max(o, c) or lo > min(o, c):      # 脏数据校验：最高不低于开收、最低不高于开收
            continue
        try:
            adj = float(b["a"]) if b.get("a") is not None else c
        except (TypeError, ValueError):
            adj = c
        rows.append({"date": date, "open": o, "high": h, "low": lo,
                     "close": c, "volume": v, "adj_close": adj})

    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    df = df.drop_duplicates(subset="date", keep="last")
    df = df[(df["close"] > 0) & (df["high"] > 0) & (df["low"] > 0)]
    if len(df) < _SA_MIN_BARS:
        return pd.DataFrame()
    return df.tail(MAX_HISTORY_BARS).reset_index(drop=True)


def _fetch_history_network_sa(ticker: str) -> pd.DataFrame:
    """stockanalysis 日线（主源）：拆股已调整、一次给 5 年。"""
    return _sa_fetch_kline(ticker)


# --------------------- 备用源 B：东方财富前复权日K ---------------------
# secid 前缀：105 纳斯达克 / 106 纽交所 / 107 美交所
_EM_SECID_CACHE: dict = {}
_EM_LOCK = threading.Lock()          # 东财对短时并发敏感，请求串行化
_EM_LAST_CALL = [0.0]                # 上次请求结束时刻（秒），用于控制最小间隔
_EM_MIN_GAP = 0.8                    # 两次请求最小间隔，实测连发会被掐断（RemoteDisconnected）
_EM_PREFIXES = ("105", "106", "107")
_EM_KLINE_FIELDS = {
    "fields1": "f1,f2,f3,f4,f5,f6",
    "fields2": "f51,f52,f53,f54,f55,f56",   # 日期,开,收,高,低,量
}
# 熔断：东财在连发若干次后会直接断连（实测 RemoteDisconnected），失败后冷却一段时间，
# 期间直接走腾讯源，不再让每只持仓都白等三轮重试。
_EM_BLOCKED_UNTIL = [0.0]
_EM_COOL_DOWN = 120          # 冷却秒数


def _em_request(url: str, tries: int = 2, ticker: str = "", action: str = "kline") -> str:
    """东财 HTTP 请求：熔断检查 + 串行 + 最小间隔 + 退避重试；失败返回空串（不抛异常）。"""
    if time.time() < _EM_BLOCKED_UNTIL[0]:
        fetch_log.record("L3", "Eastmoney F10", action, False, 0, ticker=ticker,
                         detail="circuit breaker cooling down, request skipped")
        return ""
    with _EM_LOCK:
        started = time.perf_counter()
        for i in range(tries):
            gap = _EM_MIN_GAP - (time.time() - _EM_LAST_CALL[0])
            if gap > 0:
                time.sleep(gap)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                raw = urllib.request.urlopen(req, timeout=12).read().decode("utf-8", errors="replace")
                _EM_LAST_CALL[0] = time.time()
                fetch_log.record("L3", "Eastmoney", action, True,
                                 (time.perf_counter() - started) * 1000, ticker=ticker)
                return raw
            except Exception as e:
                _EM_LAST_CALL[0] = time.time()
                if i < tries - 1:
                    time.sleep(_EM_MIN_GAP * (i + 1))
                else:
                    fetch_log.record("L3", "Eastmoney", action, False,
                                     (time.perf_counter() - started) * 1000,
                                     ticker=ticker, detail=f"{tries} attempts failed: {e}")
        _EM_BLOCKED_UNTIL[0] = time.time() + _EM_COOL_DOWN
        return ""


def _em_resolve_secid(ticker: str) -> str:
    """用东财 suggest 接口把代码解析成 secid（如 NVDA -> 105.NVDA）。失败返回空串。"""
    if ticker in _EM_SECID_CACHE:
        return _EM_SECID_CACHE[ticker]
    url = ("https://searchapi.eastmoney.com/api/suggest/get?input="
           f"{urllib.parse.quote(ticker)}&type=14"
           "&token=D43BF722C8E33BDC906FB84D85E326E8&count=10")
    raw = _em_request(url, ticker=ticker, action="secid")
    if raw:
        try:
            items = (json.loads(raw).get("QuotationCodeTable") or {}).get("Data") or []
            for it in items:
                if str(it.get("Code", "")).upper() == ticker and it.get("QuoteID"):
                    _EM_SECID_CACHE[ticker] = it["QuoteID"]
                    return it["QuoteID"]
        except Exception:
            pass
    return ""


def _em_fetch_kline(secid: str, ticker: str) -> pd.DataFrame:
    """按 secid 拉前复权日K；若返回的 data.code 与代码不符（市场前缀猜错）返回空表。"""
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
           f"secid={secid}&klt=101&fqt=1&beg=0&end=20500101"
           f"&fields1={_EM_KLINE_FIELDS['fields1']}&fields2={_EM_KLINE_FIELDS['fields2']}")
    raw = _em_request(url, ticker=ticker, action="kline")
    if not raw:
        return pd.DataFrame()
    try:
        data = json.loads(raw).get("data") or {}
    except Exception:
        return pd.DataFrame()
    if not data or str(data.get("code", "")).upper() != ticker:
        return pd.DataFrame()          # 前缀猜错时东财可能回另一只票，必须校验代码
    rows = []
    for line in data.get("klines") or []:
        parts = str(line).split(",")
        if len(parts) < 6:
            continue
        try:
            o, c, h, lo, v = (float(parts[1]), float(parts[2]), float(parts[3]),
                              float(parts[4]), float(parts[5]))
        except ValueError:
            continue
        # 前复权会把极早期价格压到 0 附近甚至负数，这类行直接丢弃
        if c <= 0 or o <= 0:
            continue
        # 东财顺序是「开-收-高-低」，用这个校验脏数据：最高不低于开/收，最低不高于开/收
        if h < max(o, c) or lo > min(o, c):
            continue
        rows.append({"date": pd.Timestamp(parts[0]), "open": o, "high": h,
                     "low": lo, "close": c, "volume": v})
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    df = df.drop_duplicates(subset="date", keep="last")
    # 复权精度治理：先丢掉非正价格行，再按「最新价 2%」为下限剔除极早年失真段，
    # 最后只保留近 MAX_HISTORY_BARS（约 10 年）。这三步只影响「全部」区间的头部，
    # 近 1 年 / 250 日 / 60 日窗口的数据一条不动。
    df = df[(df["close"] > 0) & (df["high"] > 0) & (df["low"] > 0)]
    if df.empty:
        return df
    last_close = float(df["close"].iloc[-1])
    df = df[df["close"] >= last_close * PRICE_FLOOR_RATIO]
    df = df.tail(MAX_HISTORY_BARS).reset_index(drop=True)
    return df


def _fetch_history_network_em(ticker: str) -> pd.DataFrame:
    """东财前复权日K（主源）。先按 suggest 解析 secid，失败再按市场前缀逐个试。"""
    secid = _em_resolve_secid(ticker)
    if secid:
        df = _em_fetch_kline(secid, ticker)
        if not df.empty:
            return df
    for prefix in _EM_PREFIXES:
        df = _em_fetch_kline(f"{prefix}.{ticker}", ticker)
        if not df.empty:
            _EM_SECID_CACHE[ticker] = f"{prefix}.{ticker}"
            return df
    return pd.DataFrame()


# --------------------- 备用源 A：腾讯前复权日K ---------------------
# 接口：https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get?_var=k&param=usNVDA.OQ,day,,,700,qfq
# 上限：单次最多 700 根（约 2.8 年），够算 250/60 日指标与近 1 年区间；「全部」区间会比真实历史短。
# 后缀：纳斯达克 .OQ、纽交所 .N、美交所 .A（按顺序试，成功即记住）。
_TX_SUFFIX_CACHE: dict = {}
_TX_SUFFIXES = ("OQ", "N", "A")
_TX_LOCK = threading.Lock()
_TX_LAST_CALL = [0.0]
_TX_MIN_GAP = 0.5
_TX_MAX_BARS = 700
_TX_MIN_BARS = 30             # 少于 30 根视为接口回了个空壳（ETF/指数常见），不算成功


def _tx_request(param: str, ticker: str = "") -> str:
    """腾讯日K请求：串行 + 最小间隔；失败返回空串（不抛异常）。"""
    with _TX_LOCK:
        gap = _TX_MIN_GAP - (time.time() - _TX_LAST_CALL[0])
        if gap > 0:
            time.sleep(gap)
        url = ("https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get?_var=k&param="
               + urllib.parse.quote(param, safe=",.-"))
        started = time.perf_counter()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=12).read().decode("utf-8", errors="replace")
            _TX_LAST_CALL[0] = time.time()
            fetch_log.record("L3", "Tencent daily", "kline", True,
                             (time.perf_counter() - started) * 1000, ticker=ticker)
            return raw
        except Exception as e:
            _TX_LAST_CALL[0] = time.time()
            fetch_log.record("L3", "Tencent daily", "kline", False,
                             (time.perf_counter() - started) * 1000,
                             ticker=ticker, detail=str(e))
            return ""


def _tx_fetch_kline(ticker: str, suffix: str) -> pd.DataFrame:
    """按腾讯后缀拉前复权日K，返回空表表示该后缀无此代码。"""
    param = f"us{ticker}.{suffix},day,,,{_TX_MAX_BARS},qfq"
    raw = _tx_request(param, ticker=ticker)
    if not raw:
        return pd.DataFrame()
    m = re.search(r"=\s*(\{.*\})", raw, re.S)
    if not m:
        return pd.DataFrame()
    try:
        data = json.loads(m.group(1)).get("data") or {}
    except Exception:
        return pd.DataFrame()
    if not isinstance(data, dict):
        return pd.DataFrame()
    bars = []
    for value in data.values():
        if isinstance(value, dict):
            bars = value.get("qfqday") or value.get("day") or []
            if bars:
                break
    rows = []
    for b in bars:
        if len(b) < 6:
            continue
        try:
            o, c, h, lo, v = float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5])
        except ValueError:
            continue
        if c <= 0 or o <= 0 or h <= 0 or lo <= 0:
            continue
        if h < max(o, c) or lo > min(o, c):     # 同样是「开-收-高-低」顺序，做脏数据校验
            continue
        rows.append({"date": pd.Timestamp(b[0]), "open": o, "high": h,
                     "low": lo, "close": c, "volume": v})
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    df = df.drop_duplicates(subset="date", keep="last")
    # 腾讯对指数/ETF（如 VOO、SPY）的复权 K 只回一根当日行情（day 数组长度为 1），
    # 这种"假成功"必须挡掉，否则会以 1 根日K的残缺缓存覆盖正常数据、后续 12 小时都读它。
    if len(df) < _TX_MIN_BARS:
        return pd.DataFrame()
    return df


def _fetch_history_network_tx(ticker: str) -> pd.DataFrame:
    """腾讯前复权日K（备用源 A）：按后缀逐个试，成功即记住该后缀。"""
    suffix = _TX_SUFFIX_CACHE.get(ticker)
    if suffix:
        df = _tx_fetch_kline(ticker, suffix)
        if not df.empty:
            return df
    for s in _TX_SUFFIXES:
        df = _tx_fetch_kline(ticker, s)
        if not df.empty:
            _TX_SUFFIX_CACHE[ticker] = s
            return df
    return pd.DataFrame()


def _fetch_history_network_sina(ticker: str) -> pd.DataFrame:
    """备用源（新浪，不复权）：东财取不到时兜底，保证页面有数据可画。"""
    url = ("https://stock.finance.sina.com.cn/usstock/api/jsonp.php/"
           f"var%20t=/US_MinKService.getDailyK?symbol={ticker}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    started = time.perf_counter()
    try:
        raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="replace")
    except Exception as e:
        fetch_log.record("L3", "Sina daily", "kline", False,
                         (time.perf_counter() - started) * 1000,
                         ticker=ticker, detail=str(e))
        return pd.DataFrame()
    fetch_log.record("L3", "Sina daily", "kline", True,
                     (time.perf_counter() - started) * 1000, ticker=ticker)
    m = re.search(r"\((\[.*\])\)", raw, re.S)
    if not m:
        return pd.DataFrame()
    try:
        bars = json.loads(m.group(1))
    except Exception:
        return pd.DataFrame()
    rows = []
    for b in bars:
        try:
            rows.append({
                "date": pd.Timestamp(b["d"]),
                "open": float(b["o"]),
                "high": float(b["h"]),
                "low": float(b["l"]),
                "close": float(b["c"]),
                "volume": float(b["v"]),
            })
        except Exception:
            continue
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    df = df.drop_duplicates(subset="date", keep="last")
    return df


def _fetch_history_network(ticker: str) -> pd.DataFrame:
    """网络拉取单只美股日K，按可靠性排序：
    stockanalysis（拆股调整、5 年）→ 东财前复权（10 年）→ 腾讯前复权（700 根）→ 新浪（不复权兜底）。

    返回值挂在 df.attrs["source"]：sa / em / tx / sina。前三者都是复权价，才允许落盘复权缓存。
    """
    df = _fetch_history_network_sa(ticker)
    if not df.empty:
        df.attrs["source"] = "sa"
        return df
    df = _fetch_history_network_em(ticker)
    if not df.empty:
        df.attrs["source"] = "em"
        return df
    df = _fetch_history_network_tx(ticker)
    if not df.empty:
        df.attrs["source"] = "tx"
        return df
    df = _fetch_history_network_sina(ticker)
    if not df.empty:
        df.attrs["source"] = "sina"
    return df


def _fetch_history_impl(ticker: str) -> pd.DataFrame:
    """历史日K获取实现（磁盘缓存 → 网络回源 → 落盘）。st.cache_data 负责进程内缓存与并发合并。

    缓存按来源分级（2026-11-19 修）：只有主源 stockanalysis 的缓存可以直接命中；
    东财 / 腾讯 / 新浪的旧缓存不再当主源用，否则 12 小时 TTL 内旧口径会顶掉新主源
    （实测英伟达仍按腾讯 700 根算出 170.60 的阻力，而主源 1255 根给 171.01）。
    旧源缓存只在四源全部失败时兜底，保证页面不至于空白。
    """
    cached = _read_kline_cache(ticker)
    if not cached.empty and cached.attrs.get("source") == "sa":
        fetch_log.record("L3", "stockanalysis", "kline", True, 0, ticker=ticker,
                         detail="disk cache hit", cached=True)
        return cached
    df = _single_flight(("kline", ticker),
                        lambda: _fetch_history_network_and_store(ticker),
                        on_follower=lambda: _read_kline_cache(ticker))
    if not df.empty:
        return df
    return cached


def _fetch_history_network_and_store(ticker: str) -> pd.DataFrame:
    """Fetch and cache: adjusted sources (sa/Eastmoney/Tencent) go to _qfq, the unadjusted
    fallback (Sina) to _raw. The two are stored separately and _qfq wins on read.
    """
    df = _fetch_history_network(ticker)
    if not df.empty:
        _write_kline_cache(ticker, df)
    return df


fetch_history = st.cache_data(ttl=600, show_spinner=False)(_fetch_history_impl)


def close_on(code: str, date_str: str):
    """取某只股票在指定日期（或之前最近一个交易日）的收盘价。

    用于「期初成本」估算：系统没有真实成交价时，按首次留存快照日的收盘价建仓。
    返回 (收盘价, 实际取到的交易日)；取不到返回 (None, "")。
    """
    try:
        df = fetch_history(code)
    except Exception:
        return None, ""
    if df is None or len(df) == 0:
        return None, ""
    try:
        target = pd.Timestamp(str(date_str)[:10])
    except (TypeError, ValueError):
        return None, ""
    sub = df[df["date"] <= target]
    if len(sub) == 0:
        return None, ""
    row = sub.iloc[-1]
    try:
        return float(row["close"]), str(row["date"])[:10]
    except (KeyError, TypeError, ValueError):
        return None, ""


def fetch_histories(codes, max_workers: int = 6) -> dict:
    """并行拉取多只股票的历史日K，返回 {code: DataFrame}；单只失败返回空表、不抛错。

    优化（2026-11-11）：这段「ThreadPoolExecutor + 逐只异常兜底」原本在
    「我的分析」页与「智能顾问·再平衡解释」各写一份（还有一份在启动预热线程里），
    三处实现细节略有出入（有的异常返回 None、有的返回空表）。收敛到这里后
    所有调用方拿到的都是同一份语义：**取不到的代码给空表**，由调用方按空表
    判「数据不可用」。
    """
    clean = [str(c).strip().upper() for c in codes if str(c or "").strip()]
    if not clean:
        return {}

    def _safe(code: str):
        try:
            return code, fetch_history(code)
        except Exception:
            return code, pd.DataFrame()

    out = {}
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(clean)))) as ex:
        for code, df in ex.map(_safe, clean):
            out[code] = df
    return out


# ===================== 基本面：财报主要指标（东方财富美股 F10） =====================
# 接口：https://datacenter-web.eastmoney.com/api/data/v1/get
#       ?reportName=RPT_USF10_FN_GMAININDICATOR&columns=...&filter=(SECURITY_CODE="NVDA")
# 返回的是「累计季报 / 单季报 / 年报」混排的原始行，字段包括：
#   OPERATE_INCOME 营收、OPERATE_INCOME_YOY 营收同比、GROSS_PROFIT 毛利、GROSS_PROFIT_RATIO 毛利率、
#   PARENT_HOLDER_NETPROFIT 归母净利、NET_PROFIT_RATIO 净利率、ROE_AVG 平均ROE、BASIC_EPS 每股收益、
#   REPORT_DATE 报告期末、REPORT_DATA_TYPE 报告名（如「2027年 三季报」）、DATE_TYPE 报表类型
# 说明：ETF / 指数基金查不到公司财报，接口返回 result=null，这里按「空」处理，页面显示不适用。
# 财报一季度才更新一次，所以磁盘缓存给 12 小时，比日K缓存宽松得多。
FIN_CACHE_DIR = Path(__file__).resolve().parent / "fin_cache"
FIN_CACHE_TTL = 12 * 3600
_FIN_LAST_CALL = [0.0]
_FIN_MIN_GAP = 1.0            # 与日K共用同一家东财，请求之间留 1 秒，避免被误判成爬虫
_FIN_LOCK = threading.Lock()
_FIN_ROW_LIMIT = 16           # 取 16 行，保证能凑出 8 个单季报（本 TTM + 上一年 TTM）
_FIN_COLUMNS = ("SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_DATE,STD_REPORT_DATE,NOTICE_DATE,"
                "DATE_TYPE,REPORT_DATA_TYPE,OPERATE_INCOME,OPERATE_INCOME_YOY,GROSS_PROFIT,"
                "GROSS_PROFIT_RATIO,PARENT_HOLDER_NETPROFIT,PARENT_HOLDER_NETPROFIT_YOY,"
                "NET_PROFIT_RATIO,ROE_AVG,BASIC_EPS,CURRENCY_ABBR")


def _fin_cache_path(ticker: str) -> Path:
    return FIN_CACHE_DIR / f"{ticker.strip().upper()}_fin.json"


def _read_fin_cache(ticker: str) -> list:
    """读财报磁盘缓存；缺失/超期/损坏返回空列表（调用方走网络）。"""
    try:
        p = _fin_cache_path(ticker)
        if not p.exists() or time.time() - p.stat().st_mtime > FIN_CACHE_TTL:
            return []
        with p.open("rb") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write_fin_cache(ticker: str, rows: list) -> None:
    """写财报缓存（原子替换）；空列表不落盘，避免把「查不到」固化成 12 小时。"""
    if not rows:
        return
    try:
        FIN_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        p = _fin_cache_path(ticker)
        tmp = p.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
        os.replace(tmp, p)
    except Exception:
        pass


def _fetch_fin_rows_network(ticker: str) -> list:
    """从东财拉财报主要指标原始行；失败返回空列表（不抛异常）。"""
    with _FIN_LOCK:
        gap = _FIN_MIN_GAP - (time.time() - _FIN_LAST_CALL[0])
        if gap > 0:
            time.sleep(gap)
        # filter 必须带完整括号：东财要求形如 (SECURITY_CODE="NVDA")，少一个右括号会返回空
        flt = '(SECURITY_CODE="%s")' % ticker
        url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
               "reportName=RPT_USF10_FN_GMAININDICATOR"
               "&columns=" + _FIN_COLUMNS
               + "&filter=" + urllib.parse.quote(flt)
               + "&pageNumber=1&pageSize=%d&source=WEB&client=WEB" % _FIN_ROW_LIMIT
               + "&sortColumns=REPORT_DATE&sortTypes=-1")
        try:
            started = time.perf_counter()
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="replace")
            _FIN_LAST_CALL[0] = time.time()
            payload = json.loads(raw)
            fetch_log.record("L3", "Eastmoney F10", "financials", True,
                             (time.perf_counter() - started) * 1000, ticker=ticker)
        except Exception as e:
            _FIN_LAST_CALL[0] = time.time()
            fetch_log.record("L3", "Eastmoney F10", "financials", False,
                             (time.perf_counter() - started) * 1000,
                             ticker=ticker, detail=str(e))
            return []
    result = payload.get("result") if isinstance(payload, dict) else None
    rows = (result or {}).get("data") or []
    return rows if isinstance(rows, list) else []


def _fetch_financials_impl(ticker: str) -> list:
    """财报指标实现（磁盘缓存 → 网络回源 → 落盘）。"""
    cached = _read_fin_cache(ticker)
    if cached:
        fetch_log.record("L3", "Eastmoney F10", "financials", True, 0, ticker=ticker,
                         detail="disk cache hit", cached=True)
        return cached
    rows = _single_flight(("fin", ticker),
                          lambda: _fetch_fin_rows_and_store(ticker),
                          on_follower=lambda: _read_fin_cache(ticker))
    return rows


def _fetch_fin_rows_and_store(ticker: str) -> list:
    """Fetch and cache; keep only the rows that really belong to this ticker."""
    rows = _fetch_fin_rows_network(ticker)
    rows = [r for r in rows if str(r.get("SECURITY_CODE", "")).upper() == ticker.upper()]
    _write_fin_cache(ticker, rows)
    return rows


fetch_financials = st.cache_data(ttl=3600, show_spinner=False)(_fetch_financials_impl)


# ===================== 基本面快照：stockanalysis 统计页 =====================
# 页面：https://stockanalysis.com/stocks/{代码}/statistics/
# 用途：一次请求拿到 PE / PB / ROE / 毛利率 / 净利率 / TTM 营收净利 EPS / 市值 / 财报日 /
#       50-200 日均线 / RSI / Beta 等现成值，省掉「多站拼接 + 自己反推」的口径分歧。
# 口径说明（2026-11 实测 NVDA）：
#   - ROE 用「最近四季净利 ÷ 平均股东权益」（117.36%）；本项目早先用「期末权益」算出 84.85%，
#     两者都没算错，但教材 / CFA 的标准口径是平均权益，故主值改用站点值并在界面标注口径。
#   - 页面数值按日更新，盘中不变；缓存 15 分钟。
# 解析方式：去 HTML 注释后按 <tr><td>标签</td><td>数值</td></tr> 抽标签-值对，
#          标签名到字段名的映射写死在下表，页面改版时缺字段返回 None（页面显示 "--"）。
STATS_URL = "https://stockanalysis.com/stocks/{ticker}/statistics/"
STATS_CACHE_DIR = Path(__file__).resolve().parent / "fin_cache"
STATS_CACHE_TTL = 20 * 3600     # valuation/statistics move once a day: keep until the next day
STATS_STALE_MAX = 7 * 86400     # fall back to a snapshot up to 7 days old when the page fails
_STATS_LOCK = threading.Lock()
_STATS_LAST_CALL = [0.0]
_STATS_MIN_GAP = 0.6

_STATS_FIELDS = {
    "Market Cap": "market_cap",
    "PE Ratio": "pe_ttm",
    "Forward PE": "forward_pe",
    "PS Ratio": "ps",
    "PB Ratio": "pb",
    "PEG Ratio": "peg",
    "EV / EBITDA": "ev_ebitda",
    "Return on Equity (ROE)": "roe_pct",
    "Return on Assets (ROA)": "roa_pct",
    "Return on Invested Capital (ROIC)": "roic_pct",
    "Gross Margin": "gross_margin_pct",
    "Operating Margin": "op_margin_pct",
    "Profit Margin": "net_margin_pct",
    "Revenue": "rev_ttm",
    "Gross Profit": "gross_profit_ttm",
    "Net Income": "net_income_ttm",
    "Earnings Per Share (EPS)": "eps_ttm",
    "Equity (Book Value)": "equity",
    "52-Week Price Change": "chg_52w_pct",
    "50-Day Moving Average": "ma50",
    "200-Day Moving Average": "ma200",
    "Relative Strength Index (RSI)": "rsi14",
    "Average Volume (20 Days)": "avg_volume",
    "Beta (5Y)": "beta",
    "Dividend Yield": "div_yield_pct",
    "Earnings Date": "earnings_date",       # 值是日期文本，不做数值解析
}


def _stats_cache_path(ticker: str) -> Path:
    return STATS_CACHE_DIR / f"{ticker.strip().upper()}_stats.json"


def _read_stats_cache(ticker: str, allow_stale: bool = False) -> dict:
    """Read the statistics snapshot.

    Fresh (inside STATS_CACHE_TTL) is returned as is. With allow_stale=True and an age
    inside STATS_STALE_MAX, the old snapshot is returned with _stale/_cached_on so the
    page can keep showing valuation when the provider page is unreachable. Anything else
    returns an empty dict and the caller goes to the network.
    """
    try:
        p = _stats_cache_path(ticker)
        if not p.exists():
            return {}
        mtime = p.stat().st_mtime
        age = time.time() - mtime
        if age > STATS_CACHE_TTL and not (allow_stale and age <= STATS_STALE_MAX):
            return {}
        with p.open("rb") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        if age > STATS_CACHE_TTL:
            data = dict(data)
            data["_stale"] = True
            data["_cached_on"] = time.strftime("%Y-%m-%d", time.localtime(mtime))
        return data
    except Exception:
        return {}


def _write_stats_cache(ticker: str, stats: dict) -> None:
    """写统计页缓存（原子替换）；空字典不落盘，避免把「查不到」固化 15 分钟。"""
    if not stats:
        return
    try:
        STATS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        p = _stats_cache_path(ticker)
        tmp = p.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False)
        os.replace(tmp, p)
    except Exception:
        pass


def _sa_parse_number(text: str):
    """把页面上的展示值转成数字：'3.65T' → 3.65e12、'117.36%' → 117.36、'$9.31' → 9.31。
    百分数保持「百分数数值」口径（117.36 而不是 1.1736），与项目其余指标一致。
    无法解析（'n/a'、'-'、'Upgrade'）返回 None。"""
    if text is None:
        return None
    t = str(text).strip().replace("\u00a0", " ").replace(",", "").replace("$", "")
    if not t or t.lower() in ("n/a", "na", "-", "--"):
        return None
    t = t.rstrip("%").strip()
    mult = 1.0
    if t and t[-1] in "TBMK":
        mult = {"T": 1e12, "B": 1e9, "M": 1e6, "K": 1e3}[t[-1]]
        t = t[:-1]
    try:
        return float(t) * mult
    except ValueError:
        return None


def _stats_fetch_html(ticker: str, tries: int = 2) -> str:
    """统计页 HTML 请求：串行 + 最小间隔 + 一次退避重试；失败返回空串。"""
    with _STATS_LOCK:
        started = time.perf_counter()
        for i in range(tries):
            gap = _STATS_MIN_GAP - (time.time() - _STATS_LAST_CALL[0])
            if gap > 0:
                time.sleep(gap)
            try:
                req = urllib.request.Request(STATS_URL.format(ticker=ticker.lower()),
                                             headers={"User-Agent": SA_UA})
                raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", errors="replace")
                _STATS_LAST_CALL[0] = time.time()
                fetch_log.record("L3", "stockanalysis", "stats", True,
                                 (time.perf_counter() - started) * 1000, ticker=ticker)
                return raw
            except Exception as e:
                _STATS_LAST_CALL[0] = time.time()
                if i < tries - 1:
                    time.sleep(_STATS_MIN_GAP * (i + 1))
                else:
                    fetch_log.record("L3", "stockanalysis", "stats", False,
                                     (time.perf_counter() - started) * 1000,
                                     ticker=ticker, detail=f"{tries} attempts failed: {e}")
    return ""


def parse_stats_html(raw: str, ticker: str = "") -> dict:
    """纯函数：把统计页 HTML 解析成字段字典（无网络，可单测）。

    返回空字典代表「页面没解析出任何有用字段」，调用方据此回退东财。
    只认 _STATS_FIELDS 里的标签，其余行（分析师评级、Graham 等）忽略。
    """
    if not raw:
        return {}
    text = re.sub(r"<!--.*?-->", "", raw, flags=re.S)

    def _clean(cell: str) -> str:
        cell = re.sub(r"<[^>]+>", " ", cell)
        cell = html.unescape(cell).replace("\u00a0", " ")
        return re.sub(r"\s+", " ", cell).strip()

    stats: dict = {"ticker": str(ticker or "").upper(), "provider": "S&P Global", "_v": 2}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S):
        cells = [_clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        cells = [c for c in cells if c]
        if len(cells) < 2:
            continue
        label, value = cells[0], cells[1]
        key = _STATS_FIELDS.get(label)
        if not key:
            continue
        if key == "earnings_date":
            stats[key] = value
        else:
            num = _sa_parse_number(value)
            if num is not None:
                stats[key] = num

    # 页面更新日期（"Last updated: Nov 19, 2026"），作为口径日期展示；
    # 标签与日期之间隔着 </span><span>，所以先去掉标签再匹配
    plain = _clean(text)
    m = re.search(r"Last updated:\s*([A-Za-z]{3}\s+\d{1,2},\s+\d{4})", plain)
    if m:
        stats["as_of"] = m.group(1)

    # 最近一次拆股信息（页面 stockSplits 区块，例：
    # {id:"lastSplitDate",title:"Last Split Date",value:"Jun 10, 2024"} ... {value:"10:1"}）
    sp_date = re.search(r'lastSplitDate[^}]*value:"([^"]+)"', raw)
    sp_ratio = re.search(r'splitRatio[^}]*value:"([^"]+)"', raw)
    sp_type = re.search(r'lastSplitType[^}]*value:"([^"]+)"', raw)
    if sp_date and sp_ratio:
        iso = _parse_split_date(sp_date.group(1))
        ratio = _parse_split_ratio(sp_ratio.group(1))
        if iso and ratio and abs(ratio - 1) > 1e-9:
            stats["split_date"] = iso
            stats["split_ratio"] = ratio
            stats["split_type"] = (sp_type.group(1) if sp_type else "").strip()

    # 只有拿到估值或市值，才算这张页面可用；ETF 页会有市值但没有 PE，仍可用于市值展示
    if not any(stats.get(k) is not None for k in ("pe_ttm", "pb", "market_cap")):
        return {}
    return stats


def _parse_split_date(value: str) -> str:
    """把页面上的 'Jun 10, 2024' 转成 ISO；解析不了返回空串。"""
    s = re.sub(r"\s+", " ", str(value or "")).strip()
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _parse_split_ratio(value: str) -> float | None:
    """把 '10:1' / '1:10' 转成换算倍数：拆股 10，合股 0.1。"""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)\s*$", str(value or ""))
    if not m:
        return None
    a, b = float(m.group(1)), float(m.group(2))
    if a <= 0 or b <= 0:
        return None
    return a / b


def _fetch_stats_network_and_store(ticker: str) -> dict:
    """Fetch the statistics page and cache it; empty dict when parsing fails."""
    stats = parse_stats_html(_stats_fetch_html(ticker), ticker)
    if stats:
        _write_stats_cache(ticker, stats)
    return stats


def _fetch_stats_impl(ticker: str) -> dict:
    """Statistics snapshot: disk cache -> network -> write back -> stale snapshot fallback."""
    cached = _read_stats_cache(ticker)
    if cached and cached.get("_v") == 2:      # v2 added split fields, old cache refreshes once
        fetch_log.record("L3", "stockanalysis", "stats", True, 0, ticker=ticker,
                         detail="disk cache hit", cached=True)
        return cached
    stats = _single_flight(("stats", ticker),
                           lambda: _fetch_stats_network_and_store(ticker),
                           on_follower=lambda: _read_stats_cache(ticker) or {})
    if stats:
        return stats
    # Page unreachable or changed layout: serve the last good snapshot instead of losing
    # the whole valuation block.
    stale = _read_stats_cache(ticker, allow_stale=True)
    if stale and stale.get("_v") == 2:
        fetch_log.record("L3", "stockanalysis", "stats", True, 0, ticker=ticker,
                         detail=f"stale snapshot fallback (as of {stale.get('_cached_on') or '—'})",
                         cached=True)
        return stale
    return stats


fetch_stats = st.cache_data(ttl=900, show_spinner=False)(_fetch_stats_impl)



# ===================== 官方层：SEC EDGAR（XBRL company facts） =====================
# 为什么接这一层：
# - 导师定的数据使用优先级是「交易所 / 上市公司官方 → 券商 → 第三方」。此前财报全靠东财 F10
#   转引，严格说不算官方直连；SEC 的 companyfacts 是公司按 10-Q / 10-K 亲自申报的 XBRL 数据，
#   属于第一层，且免费、无需 Key。
# - 口径已实测可对齐：NVDA / MSFT 在 2025-10 至 2026-09 的重叠季度，SEC 单季营收与东财
#   差 0.00%（东财原来就是照抄申报数），所以 SEC 可以直接当主源，东财只在 SEC 尚未申报
#   最新一期时补位（SEC 财季结束后 10-Q 有 40 天申报期，通常比第三方晚约一个季度）。
# 实现要点：
# - companyfacts 每个 XBRL 事实带 start / end，既有 3 个月（单季）也有 6/9/12 个月（累计）。
#   还原单季：同一报告期末取「持续时间 70–110 天」的那条；没有 3 个月条目时（Q4 通常在年报里），
#   用「同一财年起点、12 个月值 − 9 个月值」倒算，而不是按行号硬减。
# - 同一期间可能因重述被申报多次：按 filed（申报日）取最新一条。
# - 财务标签各家不同：营收优先取数据更新的那个标签（Revenues / RevenueFromContract...）。
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
# SEC 要求请求头带可联系的 User-Agent，否则会被拒；这里写项目标识 + 学校邮箱占位
SEC_UA = "SH-05 portfolio prototype (Brunel EE3657-D student project) zhangyi@example.com"
SEC_CACHE_DIR = Path(__file__).resolve().parent / "fin_cache"
SEC_CACHE_TTL = 24 * 3600          # 财报事实一天最多变一次，24 小时足够
SEC_CIK_TTL = 30 * 86400           # ticker→CIK 映射一个月更新一次
_SEC_LAST_CALL = [0.0]
_SEC_MIN_GAP = 0.6
_SEC_LOCK = threading.Lock()
_SEC_QUARTER_MIN, _SEC_QUARTER_MAX = 70, 110     # 单季：约 3 个月
_SEC_NINE_MIN, _SEC_NINE_MAX = 250, 290          # 前三季累计
_SEC_YEAR_MIN, _SEC_YEAR_MAX = 350, 380          # 全年


def _sec_cik_path() -> Path:
    return SEC_CACHE_DIR / "_sec_cik.json"


def _sec_read_json(path: Path, ttl: int):
    """读磁盘 JSON 缓存；过期/损坏返回 None。"""
    try:
        if not path.exists() or time.time() - path.stat().st_mtime > ttl:
            return None
        with path.open("rb") as f:
            return json.load(f)
    except Exception:
        return None


def _sec_write_json(path: Path, payload) -> None:
    """原子写 JSON 缓存；失败静默（缓存不是功能前提）。"""
    try:
        SEC_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass


def _sec_http_get(url: str, action: str = "sec", ticker: str = "") -> dict:
    """带 UA 的 GET（SEC 强制要求 UA 里有联系方式），串行限速，失败返回空字典。"""
    with _SEC_LOCK:
        gap = _SEC_MIN_GAP - (time.time() - _SEC_LAST_CALL[0])
        if gap > 0:
            time.sleep(gap)
        started = time.perf_counter()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": SEC_UA})
            raw = urllib.request.urlopen(req, timeout=30).read()
            _SEC_LAST_CALL[0] = time.time()
            payload = json.loads(raw.decode("utf-8", errors="replace"))
            fetch_log.record("L1", "SEC EDGAR", action, True,
                             (time.perf_counter() - started) * 1000, ticker=ticker)
            return payload
        except Exception as e:
            _SEC_LAST_CALL[0] = time.time()
            fetch_log.record("L1", "SEC EDGAR", action, False,
                             (time.perf_counter() - started) * 1000,
                             ticker=ticker, detail=str(e))
            return {}


def sec_cik_map() -> dict:
    """ticker → CIK（10 位整数）。官方映射表缓存 30 天。"""
    cached = _sec_read_json(_sec_cik_path(), SEC_CIK_TTL)
    if cached and isinstance(cached, dict) and cached.get("map"):
        return cached["map"]
    mapping = _single_flight(("sec_cik", ""), _fetch_cik_map_and_store) or {}
    return mapping


def _fetch_cik_map_and_store() -> dict:
    """Fetch the official ticker -> CIK table and cache it."""
    payload = _sec_http_get(SEC_TICKERS_URL, action="cik_map")
    mapping = {}
    for item in (payload.values() if isinstance(payload, dict) else []):
        try:
            mapping[str(item["ticker"]).upper()] = int(item["cik_str"])
        except (KeyError, TypeError, ValueError):
            continue
    if mapping:
        _sec_write_json(_sec_cik_path(), {"fetched": time.time(), "map": mapping})
    return mapping


def _sec_days(entry: dict):
    """事实的持续时间（天）；缺 start 或日期非法返回 None。"""
    try:
        return (date.fromisoformat(entry["end"]) - date.fromisoformat(entry["start"])).days
    except (KeyError, TypeError, ValueError):
        return None


def _sec_single_quarters(units: dict) -> dict:
    """把一个 XBRL 标签下的所有事实还原成「报告期末 → 单季值」。

    步骤：
    1. 按报告期末分组，同组按 filed 取最新（重述以最新申报为准）；
    2. 组内优先取 70–110 天的条目（本身就是单季）；
    3. 没有单季条目时（Q4 在年报里），取同一财年起点的 12 个月值减去 9 个月值；
    4. 返回 {end: {"val", "mode", "form", "filed"}}。
    """
    entries = []
    for vals in (units or {}).values():
        for e in vals:
            dur = _sec_days(e)
            if dur is None or e.get("val") is None:
                continue
            entries.append({"start": e["start"], "end": e["end"], "val": float(e["val"]),
                            "dur": dur, "form": e.get("form") or "",
                            "filed": str(e.get("filed") or "")})
    by_end, by_start = {}, {}
    for e in entries:
        by_end.setdefault(e["end"], []).append(e)
        by_start.setdefault(e["start"], []).append(e)

    out = {}
    for end, group in by_end.items():
        group.sort(key=lambda x: x["filed"])
        single = [x for x in group if _SEC_QUARTER_MIN <= x["dur"] <= _SEC_QUARTER_MAX]
        if single:
            pick = single[-1]
            out[end] = {"val": pick["val"], "mode": "Q", "form": pick["form"], "filed": pick["filed"]}
            continue
        annual = [x for x in group if _SEC_YEAR_MIN <= x["dur"] <= _SEC_YEAR_MAX]
        if not annual:
            continue
        annual = annual[-1]
        nine = [x for x in by_start.get(annual["start"], [])
                if _SEC_NINE_MIN <= x["dur"] <= _SEC_NINE_MAX and x["end"] < annual["end"]]
        if not nine:
            continue
        nine = max(nine, key=lambda x: x["end"])
        out[end] = {"val": annual["val"] - nine["val"], "mode": "12M-9M",
                    "form": annual["form"], "filed": annual["filed"]}
    return out


def _sec_latest_end(units: dict) -> str:
    ends = [e.get("end") for vals in (units or {}).values() for e in vals if e.get("end")]
    return max(ends) if ends else ""


def parse_sec_quarters(facts: dict) -> dict:
    """纯函数：companyfacts JSON → 单季序列（无网络，可单测）。

    返回：
        {"ok": bool, "rev_tag": 标签名, "latest": 最新报告期末,
         "quarters": [{"end", "revenue", "net_income", "gross_profit", "form", "filed"}, ...]}
    缺哪个指标就留 None，不拿 0 冒充。
    """
    us = ((facts or {}).get("facts") or {}).get("us-gaap") or {}
    if not us:
        return {"ok": False, "rev_tag": "", "latest": "", "quarters": []}

    def pick_tag(candidates):
        """候选标签里取「最新报告期更晚」的那个（各家科目命名不同）。"""
        best, best_end = "", ""
        for tag in candidates:
            if tag not in us:
                continue
            end = ""
            for unit_vals in us[tag].get("units", {}).values():
                end = max(end, _sec_latest_end({"u": unit_vals}))
            if end > best_end:
                best, best_end = tag, end
        return best

    rev_tag = pick_tag(["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                        "SalesRevenueNet"])
    if not rev_tag:
        return {"ok": False, "rev_tag": "", "latest": "", "quarters": []}

    def series(tag):
        if tag not in us:
            return {}
        units = us[tag].get("units") or {}
        chosen = units.get("USD") or next(iter(units.values()), {})
        return _sec_single_quarters({"USD": chosen})

    rev = series(rev_tag)
    ni = series("NetIncomeLoss")
    gp = series("GrossProfit")

    quarters = []
    for end in sorted(rev.keys()):
        r = rev[end]
        quarters.append({
            "end": end,
            "revenue": r["val"],
            "net_income": (ni.get(end) or {}).get("val"),
            "gross_profit": (gp.get(end) or {}).get("val"),
            "form": r["form"],
            "filed": r["filed"],
        })
    return {"ok": bool(quarters), "rev_tag": rev_tag,
            "latest": quarters[-1]["end"] if quarters else "", "quarters": quarters}


def _fetch_sec_facts_and_store(ticker: str, cik: int) -> dict:
    """Fetch companyfacts and parse the quarters."""
    facts = _sec_http_get(SEC_FACTS_URL.format(cik=cik), action="facts", ticker=ticker)
    return parse_sec_quarters(facts)


def _fetch_sec_impl(ticker: str) -> dict:
    """SEC 官方季度实现：磁盘缓存 → CIK → companyfacts → 解析 → 落盘。"""
    """SEC 官方季度实现：磁盘缓存 → CIK → companyfacts → 解析 → 落盘。"""
    ticker = str(ticker or "").strip().upper()
    if not ticker:
        return {"ok": False, "reason": "empty ticker", "quarters": []}
    path = SEC_CACHE_DIR / f"{ticker}_sec.json"
    cached = _sec_read_json(path, SEC_CACHE_TTL)
    if cached:
        fetch_log.record("L1", "SEC EDGAR", "facts", True, 0, ticker=ticker,
                         detail="disk cache hit", cached=True)
        return cached
    cik = sec_cik_map().get(ticker)
    if not cik:
        # ETF / ADR 无 CIK 属正常情况，不落盘，下次仍会尝试（映射表本身有 30 天缓存）
        return {"ok": False, "reason": "no CIK", "quarters": []}
    result = _single_flight(("sec_facts", ticker), lambda: _fetch_sec_facts_and_store(ticker, cik))
    result["cik"] = cik
    result["source"] = "SEC EDGAR"
    result["as_of"] = time.strftime("%Y-%m-%d", time.localtime())
    if result.get("ok"):
        _sec_write_json(path, result)
    return result


fetch_sec_quarters = st.cache_data(ttl=SEC_CACHE_TTL, show_spinner=False)(_fetch_sec_impl)


# ===================== 缓存目录容量回收 =====================
# 背景：kline_cache / fin_cache 只增不删，持仓标的越加越多、磁盘缓存会一直长。
# 这里按「文件数 + 总容量」双上限回收最久未用的文件（按 mtime LRU）。
# 单个文件被删没有副作用：下次取数走网络重新落盘，只是慢一次。
CACHE_LIMITS = {
    "kline_cache": {"max_files": 200, "max_mb": 60},
    "fin_cache": {"max_files": 300, "max_mb": 40},
}


def _dir_usage(folder: Path, max_files: int, max_mb: float) -> dict:
    """统计一个缓存目录并按需淘汰，返回 {removed, freed_mb, files, mb}。"""
    out = {"removed": 0, "freed_mb": 0.0, "files": 0, "mb": 0.0}
    if not folder.exists():
        return out
    entries = []
    for p in folder.glob("*"):
        try:
            if not p.is_file():
                continue
            st_ = p.stat()
        except OSError:
            continue
        entries.append((st_.st_mtime, st_.st_size, p))
    total_files = len(entries)
    total_bytes = sum(e[1] for e in entries)
    over_files = total_files > max_files
    over_bytes = total_bytes > max_mb * 1024 * 1024
    removed = 0
    freed = 0
    if over_files or over_bytes:
        entries.sort(key=lambda x: x[0])           # 最久未用在前
        for _, size, p in entries:
            if not over_files and not over_bytes:
                break
            try:
                p.unlink()
            except OSError:
                continue
            removed += 1
            freed += size
            total_files -= 1
            total_bytes -= size
            over_files = total_files > max_files
            over_bytes = total_bytes > max_mb * 1024 * 1024
    out["removed"] = removed
    out["freed_mb"] = round(freed / 1024 / 1024, 2)
    out["files"] = total_files
    out["mb"] = round(total_bytes / 1024 / 1024, 2)
    return out


def cleanup_caches() -> dict:
    """按 CACHE_LIMITS 回收各缓存目录，返回 {目录名: 结果}。启动时调用一次。"""
    base = Path(__file__).resolve().parent
    report = {}
    for name, lim in CACHE_LIMITS.items():
        try:
            report[name] = _dir_usage(base / name, lim["max_files"], lim["max_mb"])
        except Exception:
            report[name] = {"removed": 0, "freed_mb": 0.0, "files": 0, "mb": 0.0}
    # 顺手清掉中断留下的 .tmp（写盘用 os.replace 原子替换，正常不会有残留）
    try:
        for name in CACHE_LIMITS:
            for p in (base / name).glob("*.tmp"):
                if time.time() - p.stat().st_mtime > 3600:
                    p.unlink(missing_ok=True)
    except Exception:
        pass
    removed = sum(v.get("removed", 0) for v in report.values())
    freed = round(sum(v.get("freed_mb", 0.0) for v in report.values()), 2)
    fetch_log.record("—", "local cache", "cleanup", True, 0,
                     detail=f"removed {removed} files, {freed} MB",
                     cached=True)
    return report
