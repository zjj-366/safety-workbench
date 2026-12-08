"""SQLite 连接管理与初始化。

要点：
- 每线程独立连接（check_same_thread=False + threading.local）
- 行工厂为 sqlite3.Row，便于按列名取值
- FTS5 虚拟表由应用层显式写入（见 db.index_document）
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from app.config import settings

_local = threading.local()
_write_lock = threading.Lock()

SCHEMA_PATH = Path(__file__).resolve().parent / "schemas.sql"


def get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        settings.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(settings.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        _local.conn = conn
    return conn


def init_db() -> None:
    conn = get_conn()
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with _write_lock:
        conn.executescript(sql)
        conn.commit()
    seed_sources(conn)
    seed_settings(conn)


def query(sql: str, params: Iterable = ()) -> list[sqlite3.Row]:
    return get_conn().execute(sql, tuple(params)).fetchall()


def query_one(sql: str, params: Iterable = ()) -> sqlite3.Row | None:
    return get_conn().execute(sql, tuple(params)).fetchone()


def execute(sql: str, params: Iterable = ()) -> int:
    conn = get_conn()
    with _write_lock:
        cur = conn.execute(sql, tuple(params))
        conn.commit()
        return cur.lastrowid


def executemany(sql: str, seq: Iterable[Iterable]) -> None:
    conn = get_conn()
    with _write_lock:
        conn.executemany(sql, [tuple(s) for s in seq])
        conn.commit()


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


# ============================ FTS5 ============================
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_FTS_SPECIAL = re.compile(r'["\'\(\)\*\:\^\-]')


def _segment(text: str) -> str:
    """jieba 分词，输出空格分隔串，供 FTS5 unicode61 建倒排。"""
    if not text:
        return ""
    try:
        import jieba
        # 标准词表 + 搜狗词库可能未加载，cut_for_search 更利于召回
        words = jieba.cut_for_search(text)
    except Exception:
        words = text.split()
    out: list[str] = []
    for w in words:
        w = w.strip().lower()
        if not w:
            continue
        w = _FTS_SPECIAL.sub(" ", w).strip()
        if w:
            out.append(w)
    return " ".join(out)


def index_document(doc_id: int, title: str, doc_no: str = "", issuer: str = "",
                   full_text: str = "", extra: str = "") -> None:
    """写入/更新 FTS 索引（应用层显式维护，避免触发器依赖 jieba）。"""
    seg_source = " ".join(x for x in (title, doc_no, issuer, extra, (full_text or "")[:8000]) if x)
    seg = _segment(seg_source)
    conn = get_conn()
    with _write_lock:
        conn.execute("DELETE FROM documents_fts WHERE rowid = ?", (doc_id,))
        conn.execute(
            "INSERT INTO documents_fts(rowid, title, doc_no, issuer, seg) VALUES (?,?,?,?,?)",
            (doc_id, title or "", doc_no or "", issuer or "", seg),
        )
        conn.commit()


def remove_index(doc_id: int) -> None:
    execute("DELETE FROM documents_fts WHERE rowid = ?", (doc_id,))


def build_match_query(keyword: str) -> str:
    """把用户关键词转成安全的 FTS5 MATCH 表达式。"""
    kw = (keyword or "").strip()
    if not kw:
        return ""
    terms: list[str] = []
    # 英文/数字整体作为词
    for w in _TOKEN_RE.findall(kw):
        terms.append(f'"{w.lower()}"')
    # 中文部分交给 jieba
    cn = re.sub(r"[A-Za-z0-9]+", " ", kw)
    if cn.strip():
        for w in _segment(cn).split():
            if len(w) >= 2:
                terms.append(f'"{w}"')
    if not terms:
        return ""
    seen: list[str] = []
    for t in terms:
        if t not in seen:
            seen.append(t)
    return " OR ".join(seen)


# ============================ 种子数据 ============================

DEFAULT_SOURCES: list[dict[str, Any]] = [
    {
        "key": "npc_law",
        "name": "中国人大网 · 法律公布/修改决定/草案征求意见",
        "url": "http://www.npc.gov.cn/c2/kgfb/",
        "channel": "npc_law",
        "type_default": "law",
        "region": "国家级",
        "max_pages": 2,
        "extra_json": json.dumps({
            "issuer": "全国人民代表大会常务委员会",
            "extra_entries": [
                "http://www.npc.gov.cn/npc/c2/c30834/",
                # 钉住：2026-11-06《安全生产法》等十五部法律修正决定（详情页）
                "http://www.npc.gov.cn/npc/c2/c30834/202611/t20261106_458549.html",
            ],
        }, ensure_ascii=False),
    },
    {
        "key": "mem_tzgg",
        "name": "应急管理部 · 通知公告",
        "url": "https://www.mem.gov.cn/gk/tzgg/",
        "channel": "mem_list",
        "type_default": "notice",
        "region": "国家级",
        "max_pages": 3,
        "extra_json": json.dumps({
            "issuer": "应急管理部",
            "detail_base": "https://www.mem.gov.cn/gk/tzgg/",
        }, ensure_ascii=False),
    },
    {
        "key": "mem_zcfg",
        "name": "应急管理部 · 政策法规（自动探测栏目）",
        "url": "https://www.mem.gov.cn/gk/",
        "channel": "mem_zcfg",
        "type_default": "law",
        "region": "国家级",
        "max_pages": 2,
        "extra_json": json.dumps({"issuer": "应急管理部"}, ensure_ascii=False),
    },
    {
        "key": "openstd_gb",
        "name": "国家标准全文公开系统 · 最新发布",
        "url": "https://openstd.samr.gov.cn/bzgk/gb/std_list_type",
        "channel": "openstd_gb",
        "type_default": "gb",
        "region": "国家级",
        "max_pages": 3,
        "extra_json": json.dumps({
            "referer": "https://openstd.samr.gov.cn/bzgk/gb/",
            "detail_base": "https://openstd.samr.gov.cn/bzgk/gb/newGbInfo?hcno=",
        }, ensure_ascii=False),
    },
    {
        "key": "hbba_std",
        "name": "全国标准信息公共服务平台 · 行业标准",
        "url": "https://hbba.sacinfo.org.cn/stdQueryList",
        "channel": "hbba_json",
        "type_default": "hb",
        "region": "行业级",
        "max_pages": 3,
        "extra_json": json.dumps({
            "referer": "https://hbba.sacinfo.org.cn/stdList",
            "detail_base": "https://hbba.sacinfo.org.cn/stdDetail/",
        }, ensure_ascii=False),
    },
]


def seed_sources(conn: sqlite3.Connection) -> None:
    for s in DEFAULT_SOURCES:
        exists = conn.execute("SELECT 1 FROM sources WHERE key = ?", (s["key"],)).fetchone()
        if exists:
            continue
        conn.execute(
            """INSERT INTO sources(key, name, url, channel, type_default, region, max_pages, extra_json)
               VALUES (?,?,?,?,?,?,?,?)""",
            (s["key"], s["name"], s["url"], s["channel"], s["type_default"],
             s["region"], s["max_pages"], s["extra_json"]),
        )
    conn.commit()


def seed_settings(conn: sqlite3.Connection) -> None:
    defaults = {
        "last_fetch_at": "",
        "last_fetch_status": "",
        "analysis_mode": "rule",
    }
    for k, v in defaults.items():
        conn.execute("INSERT OR IGNORE INTO app_settings(key, value) VALUES (?,?)", (k, v))
    conn.commit()


def get_setting(key: str, default: str = "") -> str:
    row = query_one("SELECT value FROM app_settings WHERE key = ?", (key,))
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    execute(
        "INSERT INTO app_settings(key, value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
