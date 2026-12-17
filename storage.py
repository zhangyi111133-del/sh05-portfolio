# -*- coding: utf-8 -*-
"""
持久化层 storage.py —— 股票配置的本地文件存储

职责：把组合配置（持仓列表）保存到 portfolio_configs/ 文件夹下的 JSON 文件，
支持多套配置的读取/覆盖/删除，并记录「上次使用的配置」以便启动时自动恢复，
解决 Streamlit 会话刷新后持仓丢失的问题。

文件结构：
    portfolio_configs/
    ├── <配置名>.json     # 每个配置一个文件（default.json 为默认配置）
    └── _meta.json        # 记录 last_used（上次使用的配置名）

设计说明：
- 文件名即配置名，Windows 非法字符会被替换，防止路径穿越
- 所有读写都带异常兜底，文件损坏/缺失时返回空组合而不是抛错
- 本模块不依赖 Streamlit，可独立单元测试
"""
import json
import os
import re
import time

import storage_backend as _sb

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.join(BASE_DIR, "portfolio_configs")
META_FILE = os.path.join(CONFIG_DIR, "_meta.json")
DEFAULT_NAME = "default"


# ===================== 存储底座（本地文件 / SQLite / Postgres） =====================
# 上层所有业务逻辑都不直接碰 open/os.remove，统一走下面 6 个原子操作。
# 本地文件模式下它们就是原来的磁盘读写（行为逐字节不变，既有测试照旧）；
# 接上数据库后由 storage_backend 落到 app_files 表，并按登录用户隔离。

def _owner() -> str:
    """数据归属：云端为登录用户 id，本地单机为 "local"（文件后端会忽略它）。

    延迟 import streamlit，保证本模块在没有 Streamlit 的环境里也能单测。
    """
    try:
        import streamlit as st
        user = st.session_state.get("auth_user")
        if isinstance(user, dict) and user.get("id"):
            return str(user["id"])
    except Exception:
        pass
    return "local"


def _read_text(path: str):
    try:
        return _sb.read_text(_owner(), path)
    except Exception:
        return None


def _write_text(path: str, text: str) -> None:
    _sb.write_text(_owner(), path, text)


def _exists(path: str) -> bool:
    try:
        return bool(_sb.exists(_owner(), path))
    except Exception:
        return False


def _remove(path: str) -> bool:
    try:
        return bool(_sb.remove(_owner(), path))
    except Exception:
        return False


def _listdir(path: str) -> list:
    try:
        return list(_sb.listdir(_owner(), path))
    except Exception:
        return []


def _isdir(path: str) -> bool:
    try:
        return bool(_sb.isdir(_owner(), path))
    except Exception:
        return False


def _ensure_dir(path: str = None) -> None:
    try:
        _sb.ensure_dir(_owner(), path or CONFIG_DIR)
    except Exception:
        pass


def _write_json(path: str, payload, indent: int = 2) -> None:
    """写 JSON 文本（本地后端内部仍是「临时文件 + os.replace」的原子写）。

    直接覆盖写到一半崩溃、或两个浏览器会话同时保存，会留下半截 JSON
    （下次读取被异常兜底当空组合，看起来像"持仓全丢了"）。
    """
    _write_text(path, json.dumps(payload, ensure_ascii=False, indent=indent))


def _safe_name(name: str) -> str:
    """清洗配置名：去空白、替换文件名非法字符、限长；空名回退为 default。"""
    name = (name or "").strip()
    if not name:
        return DEFAULT_NAME
    name = re.sub(r'[\\/:*?"<>|\r\n]', "_", name)
    return name[:50] or DEFAULT_NAME


def list_profiles() -> list:
    """返回所有配置名（default 排在首位，其余按名称排序）。default 即使未落盘也会显示。"""
    _ensure_dir()
    names = []
    for fn in _listdir(CONFIG_DIR):
        if fn.endswith(".json") and not fn.startswith("_"):
            names.append(fn[:-5])
    if DEFAULT_NAME not in names:
        names.append(DEFAULT_NAME)
    names.sort(key=lambda n: (n != DEFAULT_NAME, n.lower()))
    return names


def load_profile(name: str) -> list:
    """读取指定配置的持仓列表；配置不存在或文件损坏返回空列表。

    返回格式：[{"code": str, "quantity": float, "target_weight": float}, ...]
    """
    path = os.path.join(CONFIG_DIR, _safe_name(name) + ".json")
    try:
        text = _read_text(path)
        if text is None:
            return []
        data = json.loads(text)
        holdings = data.get("holdings", [])
        out = []
        for h in holdings:
            if isinstance(h, dict) and h.get("code"):
                h = dict(h)
                h["code"] = str(h["code"]).strip().upper()
                out.append(h)
        return out
    except Exception:
        return []


def _clean_holding(h: dict) -> dict:
    """把一条持仓规整成落盘格式。

    `rules`（逐只回撤/缺口阈值）如果存在就一并保留：此前这里只写 code /
    quantity / target_weight，导致「逐只参数配置」在页面上生效、一存盘就丢，
    重启程序后阈值全部回落到默认 10% / 5%。字段非法时按未设置处理
    （rebalance.get_rules 会回退默认值）。
    """
    out = {
        "code": str(h.get("code", "")).strip().upper(),
        "quantity": float(h.get("quantity", 0) or 0),
        "target_weight": float(h.get("target_weight", 0) or 0),
    }
    rules = h.get("rules")
    if isinstance(rules, dict):
        try:
            out["rules"] = {
                "drop_threshold": int(rules["drop_threshold"]),
                "underweight_gap": int(rules["underweight_gap"]),
            }
        except (KeyError, TypeError, ValueError):
            pass
    return out


def save_profile(name: str, holdings: list, version_kind: str = "save",
                 version_message: str = "") -> str:
    """把持仓列表写入配置（覆盖同名配置），返回实际写入的配置名。

    落盘后自动留一版快照（见下方「配置版本历史」）。版本写入失败不影响主流程——
    配置能不能存是刚需，版本记录只是可追溯性增强。
    """
    _ensure_dir()
    safe = _safe_name(name)
    payload = {
        "name": safe,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "holdings": [
            _clean_holding(h)
            for h in holdings
            if h.get("code")
        ],
    }
    _write_json(os.path.join(CONFIG_DIR, safe + ".json"), payload)
    try:
        append_version(safe, payload["holdings"], kind=version_kind,
                       message=version_message)
    except Exception:
        pass
    return safe


def delete_profile(name: str) -> bool:
    """删除配置文件；文件不存在返回 False。default 删除后下次仍显示为空配置。

    同时删除该组合的交易流水，避免「删了组合、流水还留在磁盘上」的孤儿数据。
    """
    safe = _safe_name(name)
    path = os.path.join(CONFIG_DIR, safe + ".json")
    removed = False
    if _exists(path):
        _remove(path)
        removed = True
    trade_path = _trades_path(safe)
    if _exists(trade_path):
        try:
            _remove(trade_path)
            removed = True
        except Exception:
            pass
    return removed


def get_last_used() -> str:
    """读取上次使用的配置名；无记录或记录损坏返回 default。

    与 set_last_used 保持同源：动态基于 CONFIG_DIR 拼路径（META_FILE 仅为
    兼容旧引用保留，避免重定向 CONFIG_DIR 时读写路径脱节）。
    """
    try:
        text = _read_text(os.path.join(CONFIG_DIR, "_meta.json"))
        if text is None:
            return DEFAULT_NAME
        return _safe_name(json.loads(text).get("last_used", DEFAULT_NAME))
    except Exception:
        return DEFAULT_NAME


def set_last_used(name: str) -> None:
    """记录上次使用的配置名（动态基于 CONFIG_DIR 拼路径，与 get_last_used 保持同源）。"""
    _ensure_dir()
    _write_json(os.path.join(CONFIG_DIR, "_meta.json"), {"last_used": _safe_name(name)}, indent=None)


# ===================== 建议操作历史（我的分析页回看） =====================
# 每次「我的分析」生成再平衡建议时追加一条记录（时间/阈值/摘要/明细），
# 按组合分文件保存，供论文验证与用户回看；指纹去重避免 Streamlit rerun 重复记录。

ADVICE_DIR = os.path.join(BASE_DIR, "advice_history")
_MAX_ADVICE_RECORDS = 100


def _advice_path(profile: str) -> str:
    return os.path.join(ADVICE_DIR, _safe_name(profile) + ".json")


def load_advice_history(profile: str) -> list:
    """读取某配置的建议历史记录（旧的在前、新的在后）；无记录或文件损坏返回 []。"""
    path = _advice_path(profile)
    try:
        text = _read_text(path)
        if text is None:
            return []
        records = json.loads(text).get("records", [])
        return [r for r in records if isinstance(r, dict)]
    except Exception:
        return []


def append_advice_record(profile: str, record: dict) -> None:
    """追加一条建议记录：与最后一条指纹相同则跳过（防 rerun 重复）；最多保留 100 条。"""
    _ensure_dir(ADVICE_DIR)
    records = load_advice_history(profile)
    fp = record.get("fingerprint")
    if fp is not None and records and records[-1].get("fingerprint") == fp:
        return
    records.append(record)
    del records[:max(0, len(records) - _MAX_ADVICE_RECORDS)]
    _write_json(_advice_path(profile), {"profile": _safe_name(profile), "records": records})


def clear_advice_history(profile: str) -> None:
    """删除某配置的建议历史文件（不存在则静默）。"""
    path = _advice_path(profile)
    if _exists(path):
        _remove(path)


# ===================== 配置版本历史（借鉴 SharePoint 的版本历史与回滚） =====================
# SharePoint 文档库最核心的体验之一：每次改动自动生成带时间戳的版本，能看差异、能回滚。
# 组合配置同理——目标权重和逐只阈值是调仓的唯一依据，改过之后必须能回答
# 「上周的目标权重是多少」「这次动了哪几只」「改错了能不能退回去」。
# 因此每次落盘都额外存一份只读快照（不覆盖、不参与读取），只用于查看与回滚。
#
# 文件结构：
#     portfolio_configs/
#     └── _versions/
#         └── <配置名>/v00001.json, v00002.json ...
VERSIONS_DIR = os.path.join(CONFIG_DIR, "_versions")
MAX_PROFILE_VERSIONS = 30
_VERSION_KINDS = {"save": "Save", "restore": "Rollback", "baseline": "Baseline"}


def _versions_dir(profile: str) -> str:
    return os.path.join(VERSIONS_DIR, _safe_name(profile))


def _version_path(profile: str, version: int) -> str:
    return os.path.join(_versions_dir(profile), "v%05d.json" % int(version))


def _numeric_versions(profile: str) -> list:
    """列出某配置已有的版本号（升序）；目录不存在返回 []。"""
    folder = _versions_dir(profile)
    if not _isdir(folder):
        return []
    nums = []
    for fn in _listdir(folder):
        if fn.startswith("v") and fn.endswith(".json"):
            try:
                nums.append(int(fn[1:-5]))
            except ValueError:
                continue
    nums.sort()
    return nums


def _canonical(holdings: list) -> str:
    """把持仓归一成可比较字符串：代码大写、按代码排序、数值保留 6 位。

    用于判断「这次改动是否真有变化」——Streamlit 的 rerun 与自动保存会重复触发
    保存，若内容没变还留版本，历史会被同一条记录刷屏。
    """
    rows = []
    for h in holdings or []:
        if not isinstance(h, dict) or not h.get("code"):
            continue
        rules = h.get("rules") if isinstance(h.get("rules"), dict) else {}
        rows.append({
            "code": str(h.get("code", "")).strip().upper(),
            "quantity": round(float(h.get("quantity", 0) or 0), 6),
            "target_weight": round(float(h.get("target_weight", 0) or 0), 6),
            "rules": {k: rules.get(k) for k in ("drop_threshold", "underweight_gap") if k in rules},
        })
    rows.sort(key=lambda r: r["code"])
    return json.dumps(rows, ensure_ascii=False, sort_keys=True)


def _read_version_file(profile: str, version: int) -> dict:
    try:
        text = _read_text(_version_path(profile, version))
        if text is None:
            return {}
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def append_version(profile: str, holdings: list, kind: str = "save",
                   message: str = ""):
    """追加一份配置快照，返回版本号；与最新版本内容完全相同则跳过并返回 None。

    只保留最近 MAX_PROFILE_VERSIONS 个版本，更早的自动删除（避免文件无限增长）。
    """
    safe = _safe_name(profile)
    folder = _versions_dir(safe)
    _ensure_dir(folder)
    nums = _numeric_versions(safe)
    if nums:
        latest = _read_version_file(safe, nums[-1])
        if _canonical(latest.get("holdings") or []) == _canonical(holdings):
            return None
    version = (nums[-1] + 1) if nums else 1
    payload = {
        "version": version,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "kind": kind if kind in _VERSION_KINDS else "save",
        "message": str(message or ""),
        "holdings": [_clean_holding(h) for h in (holdings or []) if h.get("code")],
    }
    _write_json(_version_path(safe, version), payload)
    # 只保留最近 MAX_PROFILE_VERSIONS 个：删除早于「当前版本号 - 上限 + 1」的快照
    cutoff = version - MAX_PROFILE_VERSIONS + 1
    for old in [n for n in nums if n < cutoff]:
        try:
            _remove(_version_path(safe, old))
        except Exception:
            pass
    return version


def list_versions(profile: str) -> list:
    """返回该配置的版本列表（新→旧）。

    每项：version / saved_at / kind / kind_label / message / n_holdings / target_sum
    """
    safe = _safe_name(profile)
    out = []
    for num in _numeric_versions(safe):
        data = _read_version_file(safe, num)
        holdings = [h for h in (data.get("holdings") or []) if isinstance(h, dict)]
        kind = str(data.get("kind") or "save")
        out.append({
            "version": int(data.get("version") or num),
            "saved_at": str(data.get("saved_at") or ""),
            "kind": kind,
            "kind_label": _VERSION_KINDS.get(kind, "Save"),
            "message": str(data.get("message") or ""),
            "n_holdings": len(holdings),
            "target_sum": round(sum(float(h.get("target_weight", 0) or 0) for h in holdings), 2),
        })
    out.sort(key=lambda v: v["version"], reverse=True)
    return out


def load_version(profile: str, version: int) -> list:
    """读取某个版本的持仓列表；版本不存在或文件损坏返回 []。"""
    data = _read_version_file(_safe_name(profile), int(version))
    return [
        h for h in (data.get("holdings") or [])
        if isinstance(h, dict) and h.get("code")
    ]


def version_diff(old: list, new: list) -> dict:
    """比较两份持仓（old → new），返回差异（纯函数，不读写文件）。

    返回：
        added   新增的代码
        removed 删除的代码
        changed 同一代码里数量 / 目标占比 / 逐只阈值的变化
        n_old / n_new / sum_old / sum_new  持仓数与目标权重合计
    """
    def _index(holdings):
        return {str(h.get("code", "")).strip().upper(): h
                for h in (holdings or []) if isinstance(h, dict) and h.get("code")}

    o, n = _index(old), _index(new)
    added = sorted(set(n) - set(o))
    removed = sorted(set(o) - set(n))
    changed = []
    for code in sorted(set(o) & set(n)):
        a, b = o[code], n[code]
        q_old = float(a.get("quantity", 0) or 0)
        q_new = float(b.get("quantity", 0) or 0)
        w_old = float(a.get("target_weight", 0) or 0)
        w_new = float(b.get("target_weight", 0) or 0)
        r_old = a.get("rules") if isinstance(a.get("rules"), dict) else {}
        r_new = b.get("rules") if isinstance(b.get("rules"), dict) else {}
        key_old = (r_old.get("drop_threshold"), r_old.get("underweight_gap"))
        key_new = (r_new.get("drop_threshold"), r_new.get("underweight_gap"))
        if (round(q_old, 6) == round(q_new, 6) and round(w_old, 6) == round(w_new, 6)
                and key_old == key_new):
            continue
        changed.append({
            "code": code,
            "quantity": (q_old, q_new) if round(q_old, 6) != round(q_new, 6) else None,
            "target_weight": (w_old, w_new) if round(w_old, 6) != round(w_new, 6) else None,
            "rules": (r_old, r_new) if key_old != key_new else None,
        })
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "n_old": len(o),
        "n_new": len(n),
        "sum_old": round(sum(float(h.get("target_weight", 0) or 0) for h in o.values()), 2),
        "sum_new": round(sum(float(h.get("target_weight", 0) or 0) for h in n.values()), 2),
    }


def restore_version(profile: str, version: int, transform=None):
    """把某版本的内容写回当前配置，并记一条 kind="restore" 的新版本（回滚本身也可追溯）。

    transform: 可选，接受快照 holdings 列表、返回修正后的列表。页面用它在落盘前
    按交易流水校正数量（有流水后数量只有一个来源，快照里的数量不能直接生效）。

    返回恢复后的持仓列表（可能是空列表——回滚到「空组合」是合法操作）；
    版本文件不存在时返回 None，调用方据此提示失败，不要静默当成功。
    """
    safe = _safe_name(profile)
    data = _read_version_file(safe, int(version))
    if not data:
        return None
    holdings = [
        h for h in (data.get("holdings") or [])
        if isinstance(h, dict) and h.get("code")
    ]
    if transform is not None:
        holdings = transform(holdings)
    save_profile(safe, holdings, version_kind="restore",
                 version_message="Rollback to v%03d" % int(version))
    return holdings


def create_baseline_version(profile: str, message: str = "Current portfolio baseline"):
    """给没有版本记录的老配置补一个基线版本（首次使用版本历史时调用）。"""
    return append_version(profile, load_profile(profile), kind="baseline",
                          message=message)


# ===================== 交易流水（成本 / 盈亏） =====================
# 导师指出 Wind Alice「买卖后持仓不即时更新、买卖操作不友好」，解法不是让用户
# 自己改数字，而是记一笔成交、由流水推导持仓。流水与配置分开存：
#     portfolio_configs/
#     └── _trades/
#         └── <配置名>.json   # {"opening_date": "...", "trades": [...]}
# 每条：{id, kind(opening/trade), date, code, side, quantity, price, fee, note}
# 持仓数量由 transactions.apply_trades 重放得出，成本价用移动加权平均。
TRADES_DIR = os.path.join(CONFIG_DIR, "_trades")
MAX_TRADES = 500
MAX_INCOME = 500


def _trades_path(profile: str) -> str:
    return os.path.join(TRADES_DIR, _safe_name(profile) + ".json")


def load_trades(profile: str) -> dict:
    """读取某组合的交易流水；无文件或损坏返回空结构（不抛错）。"""
    try:
        text = _read_text(_trades_path(profile))
        if text is None:
            return {"opening_date": "", "trades": [], "splits": [], "income": [],
                    "dividend": {}}
        data = json.loads(text)
        trades = [t for t in (data.get("trades") or []) if isinstance(t, dict)]
        div = data.get("dividend") if isinstance(data.get("dividend"), dict) else {}
        return {"opening_date": str(data.get("opening_date") or ""), "trades": trades,
                "splits": [s for s in (data.get("splits") or []) if isinstance(s, dict)],
                "income": [r for r in (data.get("income") or []) if isinstance(r, dict)],
                # Auto-booking switch and estimated tax rate, stored per portfolio
                "dividend": div}
    except Exception:
        return {"opening_date": "", "trades": [], "splits": [], "income": [],
                "dividend": {}}


def save_trades(profile: str, data: dict) -> None:
    """整体覆盖写某组合的流水（用于期初重建、撤销或拆股调整）。"""
    _ensure_dir(TRADES_DIR)
    trades = [t for t in (data.get("trades") or []) if isinstance(t, dict)]
    del trades[:-MAX_TRADES]
    income = [r for r in (data.get("income") or []) if isinstance(r, dict)]
    del income[:-MAX_INCOME]
    # Persist only the two raw settings so no stray keys leak into the ledger file
    div_raw = data.get("dividend") if isinstance(data.get("dividend"), dict) else {}
    div = {}
    if "enabled" in div_raw:
        div["enabled"] = bool(div_raw.get("enabled"))
    try:
        if "tax_rate" in div_raw:
            div["tax_rate"] = float(div_raw.get("tax_rate"))
    except (TypeError, ValueError):
        pass
    payload = {
        "profile": _safe_name(profile),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "opening_date": str(data.get("opening_date") or ""),
        "trades": trades,
        # 已应用过的拆股/合股事件，防止同一事件被重复调整
        "splits": [s for s in (data.get("splits") or []) if isinstance(s, dict)],
        # Cash dividends / withholding tax: hits return only, never quantity or cost
        "income": income,
        # Auto-booking settings: enabled / tax_rate
        "dividend": div,
    }
    _write_json(_trades_path(profile), payload)


def append_trade(profile: str, trade: dict) -> dict:
    """追加一笔成交并落盘，返回更新后的流水结构。"""
    data = load_trades(profile)
    data["trades"].append(dict(trade))
    save_trades(profile, data)
    return data


def clear_trades(profile: str) -> None:
    """清空某组合的流水（文件不存在则静默）。"""
    path = _trades_path(profile)
    if _exists(path):
        _remove(path)


def first_version_date(profile: str) -> str:
    """该组合最早一份留存快照的日期（YYYY-MM-DD）；没有版本记录返回空串。

    「加入组合时的价格」在系统里没有逐只时间戳，能考的最早时点就是第一份快照；
    期初成本默认取这一天的收盘价，并在页面上标注为估算。
    """
    safe = _safe_name(profile)
    nums = _numeric_versions(safe)
    if not nums:
        return ""
    saved = str(_read_version_file(safe, nums[0]).get("saved_at") or "")
    return saved[:10]
