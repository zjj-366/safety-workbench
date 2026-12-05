"""去重键计算与内容变更检测。

doc_uid 优先级：
  1) std:{规范化标准号}      —— 标准类最稳
  2) docno:{规范化文号}       —— 法规/规章
  3) url:{规范化URL}          —— 兜底（去 query / index_N / 协议 / 尾斜杠）
  4) hash:{sha256(issuer|title|pub_date)[:16]}
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

_INDEX_PAGE = re.compile(r"index_\d+\.shtml$", re.I)

# URL 中无意义/易变的查询参数
_DROP_PARAMS = {"r", "_", "t", "timestamp", "rand", "v"}


def normalize_url(url: str | None) -> str:
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
    except Exception:
        return url.strip()
    path = parts.path
    if _INDEX_PAGE.search(path):
        path = _INDEX_PAGE.sub("", path) or "/"
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False)
             if k.lower() not in _DROP_PARAMS]
    scheme = "https" if parts.scheme in ("http", "https") else parts.scheme
    return urlunsplit((scheme, parts.netloc.lower(), path.rstrip("/") or "/",
                       urlencode(query), ""))


def _norm_code(code: str) -> str:
    return re.sub(r"[\s]+", "", str(code)).replace("—", "-").replace("–", "-").lower()


def _norm_docno(doc_no: str) -> str:
    s = re.sub(r"\s+", "", str(doc_no))
    s = s.replace("（", "(").replace("）", ")")
    s = re.sub(r"[()]", "-", s)
    return s.lower()


def compute_uid(doc: dict) -> str:
    doc_no = (doc.get("doc_no") or "").strip()
    doc_type = doc.get("doc_type") or ""
    # 1) 标准类
    if doc_no and re.match(r"^[A-Za-z]", doc_no) and re.search(r"\d", doc_no):
        return f"std:{_norm_code(doc_no)}"
    # 2) 文号类
    if doc_no and ("令" in doc_no or "号" in doc_no):
        return f"docno:{_norm_docno(doc_no)}"
    # 3) URL
    u = normalize_url(doc.get("source_url"))
    if u and not u.endswith("/"):
        return f"url:{u}"
    # 4) 兜底哈希
    base = "|".join([str(doc.get("issuer") or ""), str(doc.get("title") or ""),
                     str(doc.get("pub_date") or ""), doc_type])
    return f"hash:{hashlib.sha256(base.encode('utf-8')).hexdigest()[:16]}"


def content_hash(full_text: str | None, title: str | None) -> str:
    payload = (title or "") + "\n" + (full_text or "")
    return hashlib.sha256(payload.encode("utf-8", "ignore")).hexdigest()


def diff_fields(old: dict, new: dict, fields: list[str]) -> list[dict]:
    """比较指定字段，返回变更列表。"""
    changes: list[dict] = []
    for f in fields:
        ov, nv = old.get(f), new.get(f)
        if (ov or "") == (nv or ""):
            continue
        changes.append({"field": f, "old": ov, "new": nv})
    return changes
