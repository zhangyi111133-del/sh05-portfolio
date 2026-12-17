# -*- coding: utf-8 -*-
"""
取数链路日志 fetch_log.py —— 记录「每一次外部取数实际发生了什么」

解决的问题：
data_feed.py 里的请求函数都遵循「失败返回空、不抛异常」的约定，页面只会安静地
回退到下一层数据源。好处是页面不崩，坏处是「今天为什么用了东财而不是 stockanalysis」
「哪个接口在被限流」这类问题事后完全无法追查。本模块把每次请求写成一行事件：

    {"ts": "2026-12-05 14:03:21", "layer": "L3", "source": "stockanalysis",
     "action": "kline", "ticker": "NVDA", "ok": true, "ms": 412, "detail": ""}

两个出口：
1. 内存环形缓冲（最近 300 条）—— 侧边栏「本次取数记录」直接读，不碰磁盘；
2. 按天分文件落盘 logs/fetch_YYYY-MM-DD.jsonl —— 只保留 14 天，启动时清理。

本模块不依赖 Streamlit，也不发起任何网络请求，异常一律吞掉：
日志写失败绝不能反过来影响取数本身。
"""
from __future__ import annotations

import json
import threading
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent / "logs"
KEEP_DAYS = 14          # 日志保留天数
MAX_EVENTS = 300        # 内存里保留的最近事件条数（侧边栏只展示最近几十条）
_RECENT_SHOW = 40

_LOCK = threading.Lock()
_EVENTS: deque = deque(maxlen=MAX_EVENTS)


def _now() -> datetime:
    return datetime.now()


def record(layer: str, source: str, action: str, ok: bool, ms: float,
           ticker: str = "", detail: str = "", cached: bool = False) -> dict:
    """写一条取数事件。返回事件字典（调用方一般不用）。

    参数：
        layer  : 数据层级 L1/L2/L3/L4（与 sources.py 同一套）
        source : 来源短名，如 stockanalysis / 东财F10 / 腾讯行情 / SEC
        action : 取什么，如 kline / stats / financials / sec / quotes
        ok     : 是否成功
        ms     : 耗时毫秒
        ticker : 标的代码；批量请求可写「6只」
        detail : 失败原因或回退说明（截断到 120 字）
        cached : 是否命中本地缓存（不产生网络请求时用）
    """
    ev = {
        "ts": _now().strftime("%Y-%m-%d %H:%M:%S"),
        "layer": layer,
        "source": source,
        "action": action,
        "ticker": str(ticker or ""),
        "ok": bool(ok),
        "ms": int(ms) if ms is not None else 0,
        "cached": bool(cached),
        "detail": str(detail or "")[:120],
    }
    with _LOCK:
        _EVENTS.append(ev)
        _append_file(ev)   # 写盘必须在锁内：基本面页并行取数时多线程同时 append 会把行撕裂
    return ev


def _append_file(ev: dict) -> None:
    """按天追加到 jsonl。任何异常都静默：日志不能影响取数。"""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        p = LOG_DIR / f"fetch_{date.today():%Y-%m-%d}.jsonl"
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except Exception:
        pass


def recent(n: int = _RECENT_SHOW, errors_only: bool = False) -> list:
    """最近 n 条事件（时间倒序，最新在前）。"""
    with _LOCK:
        items = list(_EVENTS)
    if errors_only:
        items = [e for e in items if not e.get("ok")]
    return list(reversed(items))[:max(1, n)]


def stats() -> dict:
    """本次进程启动以来的汇总：总请求数、失败数、缓存命中数、各来源成功数。"""
    with _LOCK:
        items = list(_EVENTS)
    by_source: dict = {}
    fails = 0
    cached = 0
    slow = 0
    for e in items:
        if e.get("cached"):
            cached += 1
        if not e.get("ok") and not e.get("cached"):
            fails += 1
        if e.get("ms", 0) >= 3000:
            slow += 1
        if e.get("ok"):
            key = e.get("source") or "?"
            by_source[key] = by_source.get(key, 0) + 1
    return {"total": len(items), "fail": fails, "cached": cached,
            "slow": slow, "by_source": by_source}


def prune(days: int = KEEP_DAYS) -> int:
    """删除超过保留期的日志文件，返回删除个数。启动时调用一次即可。"""
    if not LOG_DIR.exists():
        return 0
    cutoff = date.today() - timedelta(days=days)
    removed = 0
    try:
        for p in LOG_DIR.glob("fetch_*.jsonl"):
            try:
                stamp = datetime.strptime(p.stem[len("fetch_"):], "%Y-%m-%d").date()
            except ValueError:
                continue
            if stamp < cutoff:
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    continue
    except Exception:
        return removed
    return removed


def tail_file(n: int = 20) -> list:
    """读当天日志文件的最后 n 行（进程重启后仍能看历史，侧边栏备用）。"""
    p = LOG_DIR / f"fetch_{date.today():%Y-%m-%d}.jsonl"
    if not p.exists():
        return []
    try:
        with p.open("r", encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    except Exception:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out