"""法律库 / 标准库 的归类引擎（前后端统一口径）。

归类规则（优先级从高到低）：
  1. 文档类型本身是标准：gb / gb_t / hb（行业标准）/ db 等；
  2. 标题或文号以标准号前缀开头（GB、GB/T、AQ、KA、YJ、XF、TSG、HG、JG…）；
  3. 标题含「标准」「规范」「规程」且带标准号样式（如 XX/T 1234-2026）；
  → 命中任一即为「标准」，否则归入「法律法规」。

第 2、3 条很关键：官方常把「标准的征求意见稿」混在通知公告里发布，
只看 doc_type 会把它错分进法律库。
"""
from __future__ import annotations

import re

# 标准类型（doc_type）
STD_TYPES = ("gb", "gb_t", "hb", "db", "standard", "gbz", "jjg", "jjf")

# 常见标准代号前缀（国家标准全文公开系统 / 全国标准信息平台）
STD_PREFIX = (
    "GB/T", "GB", "GBZ", "AQ", "KA", "YJ", "XF", "TSG", "HG", "HG/T", "JG", "JGJ", "JG/T",
    "JB", "JB/T", "MT", "MT/T", "LD", "DL", "DL/T", "SY", "SY/T", "CJJ", "CJ", "CJ/T",
    "NY", "NY/T", "JT", "JT/T", "TB", "TB/T", "SH", "SH/T", "QB", "QB/T", "YY", "YY/T",
    "YC", "YC/T", "YD", "YD/T", "WB", "WB/T", "BB", "CB", "FZ", "GD", "GM", "GY", "HJ",
    "JJG", "JJF", "JR", "JR/T", "LS", "LY", "LY/T", "MH", "NB", "NB/T", "QJ", "SB", "SC",
    "SJ", "SL", "SN", "SYJ", "TD", "TY", "WS", "XB", "YB",
)

_PREFIX_RE = re.compile(r"^\s*(GB/T|GB|GJB|" + "|".join(p for p in STD_PREFIX if p not in ("GB/T", "GB")) + r")\s*[\d/]", re.I)
# 标准号样式：字母代号 + 可选 /T + 空格 + 数字-年份，如 GB/T 48027-2026、AQ 1010-2005
_STDNO_RE = re.compile(r"\b(GB/T|GB|GJB|[A-Z]{2,4})(?:/[A-Z])?\s*\d{3,6}(?:\.\d+)?[-—]\d{4}\b")
_STDWORD_RE = re.compile(r"(标准|规范|规程|技术要求|限量|限值)")
# 《…规范/规程/技术要求》书名号内的标准名（如《森林草原火灾数据统计规范》）
_STDBOOK_RE = re.compile(r"《[^》]{2,60}?(标准|规范|规程|技术要求|限值|限量)》")


def is_standard(title: str = "", doc_no: str = "", doc_type: str = "") -> bool:
    """命中任一标准特征即为 True。"""
    t = (title or "").strip()
    n = (doc_no or "").strip()
    if (doc_type or "").lower() in STD_TYPES:
        return True
    if t and _PREFIX_RE.match(t):
        return True
    if n and _PREFIX_RE.match(n):
        return True
    # 带年份的标准号 + 标准类词汇（覆盖「标准的征求意见稿」）
    if _STDNO_RE.search(t) and _STDWORD_RE.search(t):
        return True
    # 《…规范 / 规程 / 技术要求》——书名号内的标准名称
    if _STDBOOK_RE.search(t):
        return True
    return False


def category_of(title: str = "", doc_no: str = "", doc_type: str = "") -> str:
    return "standard" if is_standard(title, doc_no, doc_type) else "law"


# ---------------- SQLite 侧同一口径（用于 SQL 过滤/统计） ----------------
def category_sql(alias: str = "d") -> str:
    """返回 SQL 谓词：`= 1` 表示命中「标准」。与 is_standard 口径一致。"""
    types = ",".join(f"'{t}'" for t in STD_TYPES)
    likes = " OR ".join(
        f"{alias}.title LIKE '{p}%'" for p in ("GB", "GJB", "AQ", "KA", "YJ", "XF", "TSG",
                                              "HG", "JG", "JB", "MT", "LD", "DL", "SY",
                                              "CJJ", "NY", "JT", "TB", "SH", "QB", "YY",
                                              "YC", "YD", "WB", "BB", "CB", "FZ", "HJ",
                                              "JJG", "JJF", "JR", "LS", "LY", "MH", "NB",
                                              "QJ", "SB", "SC", "SJ", "SL", "SN", "TD",
                                              "TY", "WS", "XB", "YB")
    )
    # 兜底：标题/文号含 "-20xx" 且含标准类词汇；或书名号内为标准名（《…规范》）
    word_like = " OR ".join(
        f"{alias}.title LIKE '%{w}%'" for w in ("标准", "规范", "规程"))
    num_like = f"({alias}.title LIKE '%-20%' OR {alias}.doc_no LIKE '%-20%')"
    book_like = " OR ".join(
        f"{alias}.title LIKE '%《%{w}》%'" for w in ("标准", "规范", "规程", "技术要求", "限值", "限量"))
    # 用 COALESCE 兜底：字段为 NULL 时该表达式会返回 NULL（既不是 1 也不是 0），
    # 若直接用 NOT (...) 判非标准，NULL 行会被静默丢弃，导致法律库条目少于实际。
    return (f"COALESCE(((({alias}.doc_type IN ({types})) OR {likes} "
            f"OR (({word_like}) AND {num_like}) OR {book_like})), 0) = 1")


def category_predicate(category: str, alias: str = "d") -> str:
    """category='standard' → 命中标准；'law' → 其余（含 NULL 安全处理）。"""
    return category_sql(alias) if category == "standard" else f"NOT ({category_sql(alias)})"
