# -*- coding: utf-8 -*-
"""
storage_backend.py —— 存储后端（本地文件 / SQLite / Postgres）

为什么单独抽一层：
storage.py 里的业务逻辑很重（版本编号、去重、流水上限、建议指纹），
重写成 SQL 容易引入回归。这里只把「6 个原子读写操作」抽出来，由后端决定
数据落到哪里，storage.py 的上层函数一行不用改。

三种后端：
    local     直接落本机磁盘 —— 单机默认，行为与改造前完全一致
    sqlite    单文件数据库 —— 本地联调、单元测试（不需要装 Postgres）
    postgres  Neon / Supabase 等托管 Postgres —— 云端部署

数据隔离：
所有路径统一转成相对 BASE_DIR 的 POSIX 键（如 "portfolio_configs/default.json"），
数据库按 (owner, path) 存一行，owner 即登录用户 id。两个人各自看不到对方的配置。

配置来源（优先级从高到低）：
    1. configure(dsn=...) 显式传入（测试用）
    2. 环境变量 STORAGE_DATABASE_URL 或 DATABASE_URL
    3. st.secrets["DATABASE_URL"]（Streamlit Cloud 的 Secrets 面板）
    4. 都没有 → local
环境变量 STORAGE_BACKEND=local 可强制关掉数据库（本地调试用）。
"""
import json
import os
import re
import sqlite3
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 三张表：app_files 放配置/版本/流水/建议（键值 + JSON 文本），app_users 放账号，
# app_reset_codes 放重置凭证（恢复码只存哈希，kind 预留 email 走邮件验证码）
_SCHEMA_SQL = [
    """CREATE TABLE IF NOT EXISTS app_files (
           owner       TEXT    NOT NULL,
           path        TEXT    NOT NULL,
           body        TEXT    NOT NULL,
           updated_at  TEXT    NOT NULL,
           ver         INTEGER NOT NULL DEFAULT 1,
           PRIMARY KEY (owner, path)
       )""",
    """CREATE TABLE IF NOT EXISTS app_users (
           id          TEXT PRIMARY KEY,
           email       TEXT NOT NULL UNIQUE,
           name        TEXT NOT NULL,
           pw_hash     TEXT NOT NULL,
           created_at  TEXT NOT NULL,
           last_login  TEXT
       )""",
    """CREATE TABLE IF NOT EXISTS app_reset_codes (
           email       TEXT    NOT NULL,
           kind        TEXT    NOT NULL,
           code_hash   TEXT    NOT NULL,
           created_at  TEXT    NOT NULL,
           expires_at  TEXT,
           attempts    INTEGER NOT NULL DEFAULT 0,
           consumed_at TEXT,
           PRIMARY KEY (email, kind)
       )""",
]

_backend = None
_setup_lock = threading.RLock()
_MISS = object()          # 缓存里表示「这一行确实不存在」，与「没缓存」区分


# ===================== 工具 =====================
def to_key(path: str) -> str:
    """把绝对/相对路径统一成 POSIX 键，保证同一文件键稳定、且不含盘符。

    BASE_DIR 内的路径转成相对键（"portfolio_configs/default.json"）；
    BASE_DIR 外的路径（测试沙箱）用相对路径表示，避免把本机盘符写进数据库。
    """
    p = os.path.abspath(path)
    base = os.path.abspath(BASE_DIR)
    if p == base:
        return ""
    if p.startswith(base + os.sep):
        p = p[len(base) + 1:]
    else:
        try:
            p = os.path.relpath(p, base)
        except ValueError:          # Windows 跨盘符时 relpath 会抛错，退回绝对路径
            pass
    return p.replace(os.sep, "/")


def _like_escape(text: str) -> str:
    """转义 LIKE 通配符，避免配置名里的 _ / % 被当通配。"""
    return re.sub(r"([\\%_])", r"\\\1", text)


# ===================== 本地文件后端 =====================
class LocalBackend:
    name = "local"
    supports_users = False

    def _abs(self, path: str) -> str:
        if os.path.isabs(path):
            return path
        return os.path.join(BASE_DIR, path.replace("/", os.sep))

    def read_text(self, owner, path):
        try:
            with open(self._abs(path), "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            return None

    def write_text(self, owner, path, text):
        """原子写：先写同目录临时文件，再 os.replace 覆盖。

        直接 open(path,"w") 写到一半崩溃、或两个会话同时保存，会留下半截 JSON
        （下次读取被异常兜底当空组合，看起来像"持仓全丢了"）。同分区 os.replace 原子。
        """
        target = self._abs(path)
        folder = os.path.dirname(target) or "."
        os.makedirs(folder, exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, target)

    def exists(self, owner, path):
        return os.path.exists(self._abs(path))

    def remove(self, owner, path):
        try:
            os.remove(self._abs(path))
            return True
        except FileNotFoundError:
            return False

    def listdir(self, owner, path):
        try:
            return sorted(os.listdir(self._abs(path)))
        except Exception:
            return []

    def isdir(self, owner, path):
        return os.path.isdir(self._abs(path))

    def ensure_dir(self, owner, path):
        try:
            os.makedirs(self._abs(path), exist_ok=True)
        except Exception:
            pass

    def execute(self, sql, params=()):
        raise NotImplementedError("本地文件后端不支持 SQL")

    def fetchall(self, sql, params=()):
        raise NotImplementedError("本地文件后端不支持 SQL")

    def fetchone(self, sql, params=()):
        raise NotImplementedError("本地文件后端不支持 SQL")

    def stats(self):
        return {"backend": "local", "base_dir": BASE_DIR}


# ===================== SQL 后端（SQLite / Postgres 共用） =====================
class SqlBackend:
    """SQLite 与 Postgres 的 SQL 语法在这里是同一套（都用 ON CONFLICT 与 ?/%s 占位符）。"""

    supports_users = True

    def __init__(self, name: str, ph: str):
        self.name = name
        self.ph = ph            # "?" 或 "%s"
        self._lock = threading.RLock()
        self._schema_ready = False
        self._in_schema = False  # 建表期间的递归保护
        # 进程内读缓存：一次页面渲染里 storage 会被调几十次，每次都走网络到 Neon
        # 会多出 1~2 秒。写入路径统一在下面失效对应键，所以同一进程内不会读到旧值。
        self._memo = {}

    # ---- 连接与执行（子类实现） ----
    # 云端 Postgres 的连接会被服务端/中间层断掉（Neon 计算节点 5 分钟无查询就挂起，
    # pooler 也会回收空闲连接）。断线后第一次查询会抛 OperationalError，若不复连，
    # 用户就看到一整页报错。所以：连接级错误 → 丢掉旧连接、重连、重试一次。
    retry_disconnects = False

    def _connect(self):
        raise NotImplementedError

    def _cursor(self):
        raise NotImplementedError

    def _reset(self):
        raise NotImplementedError

    def _q(self, sql: str) -> str:
        return sql.replace("?", self.ph)

    def _is_disconnect(self, exc) -> bool:
        """只认「连接断了」，语法错误/约束冲突必须原样抛出，不能重试。"""
        try:
            import psycopg
        except ImportError:
            return False
        return isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError))

    def _exec(self, sql, params=()):
        """真正执行（不建表），供 ensure_schema 内部使用，避免递归。"""
        with self._lock:
            try:
                cur = self._cursor()
                cur.execute(self._q(sql), params)
                return cur
            except Exception as exc:
                if not (self.retry_disconnects and self._is_disconnect(exc)):
                    raise
                self._reset()
                cur = self._cursor()
                cur.execute(self._q(sql), params)
                return cur

    def ensure_schema(self):
        """首次访问任何表之前建表（幂等）。所有对外接口都会先调到它。"""
        with self._lock:
            if self._schema_ready or self._in_schema:
                return
            self._in_schema = True
            try:
                for ddl in _SCHEMA_SQL:
                    self._exec(ddl)
                self._schema_ready = True
            finally:
                self._in_schema = False

    def execute(self, sql, params=()):
        self.ensure_schema()
        return self._exec(sql, params)

    def fetchall(self, sql, params=()):
        self.ensure_schema()
        cur = self._exec(sql, params)
        return cur.fetchall()

    def fetchone(self, sql, params=()):
        self.ensure_schema()
        cur = self._exec(sql, params)
        return cur.fetchone()

    # ---- 文件接口 ----
    # 一次页面渲染里 storage 会被调用几十次，跨洋查询一次 200 ms 左右，不缓存会明显卡。
    # 缓存键：(类型, owner, path)。任何写入/删除都按 owner 整体失效，最保守也最简单。
    MEMO_MAX = 1024

    def _memo_put(self, key, body):
        if len(self._memo) >= self.MEMO_MAX:
            try:
                self._memo.pop(next(iter(self._memo)))
            except StopIteration:
                pass
        self._memo[key] = body

    def invalidate(self, owner=None, path=None):
        """owner 为 None 清全部；给了 owner 就清该账号的所有缓存。"""
        with self._lock:
            if owner is None:
                self._memo.clear()
                return
            for k in [k for k in self._memo if k[1] == owner]:
                self._memo.pop(k, None)

    def read_text(self, owner, path):
        self.ensure_schema()
        key = ("R", owner, to_key(path))
        with self._lock:
            if key in self._memo:
                val = self._memo[key]
                return None if val is _MISS else val
        row = self.fetchone(
            "SELECT body FROM app_files WHERE owner = ? AND path = ?",
            (owner, to_key(path)))
        body = row[0] if row else None
        with self._lock:
            # 空结果也要缓存：没有建议历史 / 没有版本文件是常态，
            # 不缓存就会每次渲染都白跑一次跨洋查询。
            self._memo_put(key, _MISS if body is None else body)
        return body

    def write_text(self, owner, path, text):
        self.ensure_schema()
        self.execute(
            "INSERT INTO app_files (owner, path, body, updated_at, ver) "
            "VALUES (?, ?, ?, ?, 1) "
            "ON CONFLICT (owner, path) DO UPDATE SET "
            "body = excluded.body, updated_at = excluded.updated_at, "
            "ver = app_files.ver + 1",
            (owner, to_key(path), text, time.strftime("%Y-%m-%d %H:%M:%S")))
        self.invalidate(owner)

    def exists(self, owner, path):
        self.ensure_schema()
        key = ("E", owner, to_key(path))
        with self._lock:
            if key in self._memo:
                return self._memo[key]
        hit = self.fetchone(
            "SELECT 1 FROM app_files WHERE owner = ? AND path = ?",
            (owner, to_key(path))) is not None
        with self._lock:
            self._memo_put(key, hit)
        return hit

    def remove(self, owner, path):
        self.ensure_schema()
        cur = self.execute(
            "DELETE FROM app_files WHERE owner = ? AND path = ?",
            (owner, to_key(path)))
        self.invalidate(owner)
        return getattr(cur, "rowcount", 0) > 0

    def listdir(self, owner, path):
        """返回该"目录"下的直接子项名（文件与子目录混在一起，与 os.listdir 一致）。"""
        self.ensure_schema()
        key = ("D", owner, to_key(path))
        with self._lock:
            if key in self._memo:
                return list(self._memo[key])
        prefix = to_key(path).rstrip("/")
        pattern = _like_escape(prefix + "/") + "%"
        rows = self.fetchall(
            "SELECT path FROM app_files WHERE owner = ? AND path LIKE ? ESCAPE '\\'",
            (owner, pattern))
        names = set()
        for (full,) in rows:
            rest = full[len(prefix) + 1:]
            if rest:
                names.add(rest.split("/")[0])
        out = sorted(names)
        with self._lock:
            self._memo_put(key, out)
        return list(out)

    def isdir(self, owner, path):
        self.ensure_schema()
        key = ("I", owner, to_key(path))
        with self._lock:
            if key in self._memo:
                return self._memo[key]
        prefix = to_key(path).rstrip("/")
        pattern = _like_escape(prefix + "/") + "%"
        hit = self.fetchone(
            "SELECT 1 FROM app_files WHERE owner = ? AND path LIKE ? ESCAPE '\\' LIMIT 1",
            (owner, pattern)) is not None
        with self._lock:
            self._memo_put(key, hit)
        return hit

    def ensure_dir(self, owner, path):
        """数据库没有目录概念，空实现（供 storage 统一调用）。"""
        return None

    def stats(self):
        self.ensure_schema()
        files = self.fetchone("SELECT COUNT(*) FROM app_files")
        users = self.fetchone("SELECT COUNT(*) FROM app_users")
        return {"backend": self.name,
                "files": int(files[0]) if files else 0,
                "users": int(users[0]) if users else 0}

    def ping(self):
        self.ensure_schema()
        return self.fetchone("SELECT 1") is not None


class SqliteBackend(SqlBackend):
    """单文件数据库：测试与本地联调用，不依赖任何服务。"""

    def __init__(self, db_path: str):
        super().__init__("sqlite", "?")
        self.db_path = os.path.abspath(db_path)
        self._conn = None
        folder = os.path.dirname(self.db_path)
        if folder:
            os.makedirs(folder, exist_ok=True)

    def _connect(self):
        # isolation_level=None = 自动提交。默认的隐式事务会让写入停在未提交状态，
        # 换一条连接（重启 / 另一进程）就读不到，测试里表现为「重连后数据没了」。
        conn = sqlite3.connect(self.db_path, timeout=15, check_same_thread=False,
                               isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _cursor(self):
        if self._conn is None:
            self._conn = self._connect()
        return self._conn.cursor()

    def _reset(self):
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:
            pass
        self._conn = None


class PostgresBackend(SqlBackend):
    """Neon / Supabase。psycopg 延迟导入：没装依赖时本地模式完全不受影响。"""

    retry_disconnects = True

    def __init__(self, dsn: str):
        super().__init__("postgres", "%s")
        self.dsn = dsn
        self._conn = None

    def _connect(self):
        try:
            import psycopg  # psycopg 3
        except ImportError as exc:      # pragma: no cover - 依赖缺失时给出明确提示
            raise RuntimeError(
                "psycopg is not installed; the cloud database is unavailable. "
                "Please pip install 'psycopg[binary]'"
            ) from exc
        # prepare_threshold=None：Neon 的 pooler 是 PgBouncer 事务模式，
        # psycopg 默认第 5 次执行同一语句就转成 prepared statement，
        # 在事务池里会随机报「prepared statement already exists」。
        # keepalives：防止跨洋链路被中间设备静默掐断。
        return psycopg.connect(
            self.dsn, autocommit=True, connect_timeout=30,
            prepare_threshold=None,
            keepalives=1, keepalives_idle=30, keepalives_interval=10,
            keepalives_count=5,
        )

    def _cursor(self):
        conn = self._conn
        if conn is None or getattr(conn, "closed", False) or getattr(conn, "broken", False):
            self._reset()
            self._conn = self._connect()
        return self._conn.cursor()

    def _reset(self):
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:
            pass
        self._conn = None


# ===================== 装配 =====================
def _dsn_from_sources() -> str:
    dsn = (os.environ.get("STORAGE_DATABASE_URL")
           or os.environ.get("DATABASE_URL") or "").strip()
    if dsn:
        return dsn
    try:
        import streamlit as st
        for key in ("DATABASE_URL", "STORAGE_DATABASE_URL"):
            try:
                val = st.secrets.get(key, "")
            except Exception:
                val = ""
            if val:
                return str(val).strip()
    except Exception:
        pass
    return ""


def build(dsn: str = ""):
    """根据 DSN 造后端：sqlite:///path → SQLite，postgres:// → Postgres，空 → local。"""
    forced = (os.environ.get("STORAGE_BACKEND") or "").strip().lower()
    if forced == "local":
        return LocalBackend()
    dsn = (dsn or "").strip()
    if dsn.startswith("sqlite:///"):
        return SqliteBackend(dsn[len("sqlite:///"):])
    if dsn.startswith("sqlite://"):
        return SqliteBackend(dsn[len("sqlite://"):])
    if dsn.startswith(("postgres://", "postgresql://")):
        return PostgresBackend(dsn)
    return LocalBackend()


def configure(dsn=None):
    """重置后端（测试用）。dsn 为空则回到 local。"""
    global _backend
    with _setup_lock:
        _backend = build(dsn or "")
        _HEALTH["ok"] = False
        _HEALTH["ts"] = 0.0
        return _backend


def get_backend():
    global _backend
    with _setup_lock:
        if _backend is None:
            _backend = build(_dsn_from_sources())
        return _backend


def auth_available() -> bool:
    return bool(get_backend().supports_users)


# ===================== 可用性探测 =====================
# 每次页面渲染都真的连一次数据库没必要（跨洋一次 200 ms），但完全不做探测，
# 数据库挂起/密码失效时用户只会看到 Streamlit 的红字堆栈。折中：结果缓存 60 秒。
_HEALTH = {"ts": 0.0, "ok": False}
_HEALTH_TTL = 60.0


def healthcheck(force: bool = False) -> bool:
    """确认数据库当前真的可用；不可用时抛出原始异常，由调用方展示可重试的提示。"""
    backend = get_backend()
    if not backend.supports_users:
        return True
    now = time.time()
    if not force and _HEALTH["ok"] and now - _HEALTH["ts"] < _HEALTH_TTL:
        return True
    try:
        backend.fetchone("SELECT 1")
    except Exception:
        _HEALTH["ok"] = False
        _HEALTH["ts"] = 0.0
        raise
    _HEALTH["ts"] = now
    _HEALTH["ok"] = True
    return True


def read_text(owner, path):
    return get_backend().read_text(owner, path)


def write_text(owner, path, text):
    return get_backend().write_text(owner, path, text)


def exists(owner, path):
    return get_backend().exists(owner, path)


def remove(owner, path):
    return get_backend().remove(owner, path)


def listdir(owner, path):
    return get_backend().listdir(owner, path)


def isdir(owner, path):
    return get_backend().isdir(owner, path)


def ensure_dir(owner, path):
    return get_backend().ensure_dir(owner, path)
