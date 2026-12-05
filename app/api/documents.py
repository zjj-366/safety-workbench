"""文档相关 API：列表、详情、检索、收藏、重分析、变更历史。"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.db import (build_match_query, query, query_one)
from app.analysis.engine import analyze_document
from app.pipeline.category import category_predicate

router = APIRouter(prefix="/api/documents", tags=["documents"])

DETAIL_SQL = """
SELECT d.*, a.summary, a.reason, a.reason_evidence, a.key_points, a.impact_industries,
       a.impact_roles, a.impact_scope, a.actions, a.risk_basis, a.tags AS analysis_tags,
       a.engine, a.ai_model, a.confidence, a.degraded, a.analyzed_at,
       s.name AS source_name
FROM documents d
LEFT JOIN analyses a ON a.document_id = d.id
LEFT JOIN sources s ON s.id = d.source_id
"""


def _parse_json_fields(doc: dict) -> dict:
    for f in ("reason_evidence", "key_points", "impact_industries", "impact_roles",
              "actions", "analysis_tags", "themes"):
        v = doc.get(f)
        if isinstance(v, str) and v:
            try:
                doc[f] = json.loads(v)
            except Exception:
                doc[f] = []
        elif v is None:
            doc[f] = []
    return doc


def _brief(doc: dict) -> dict:
    """列表用精简结构，减小传输体积。"""
    return {
        "id": doc["id"],
        "title": doc["title"],
        "doc_no": doc["doc_no"],
        "doc_type": doc["doc_type"],
        "status": doc["status"],
        "issuer": doc["issuer"],
        "region": doc["region"],
        "pub_date": doc["pub_date"],
        "effect_date": doc["effect_date"],
        "risk_level": doc["risk_level"],
        "is_favorite": doc["is_favorite"],
        "is_tracked": doc["is_tracked"],
        "source_key": doc.get("source_key"),
        "source_url": doc.get("source_url"),
        "summary": doc.get("summary"),
        "themes": _safe_list(doc.get("themes")),
        "confidence": doc.get("confidence"),
        "engine": doc.get("engine"),
    }


def _safe_list(v) -> list:
    if not v:
        return []
    if isinstance(v, list):
        return v
    try:
        return json.loads(v)
    except Exception:
        return []


@router.get("")
def list_documents(
    date: str | None = Query(None, description="指定发布日期 YYYY-MM-DD"),
    days: int | None = Query(None, description="最近 N 天"),
    doc_type: str | None = None,
    status: str | None = None,
    region: str | None = None,
    risk: str | None = None,
    source_key: str | None = None,
    theme: str | None = None,
    favorite: bool | None = None,
    tracked: bool | None = None,
    category: str | None = Query(None, pattern="^(law|standard)$",
                                 description="库別：law=法律库，standard=标准库"),
    sort: str = Query("pub_date", pattern="^(pub_date|risk|fetched_at)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    where = ["1=1"]
    params: list[Any] = []
    if category:
        # 与 app.pipeline.category.is_standard 同一口径：标准 prefix / 标准号 / 《…规范》
        where.append(category_predicate(category, "d"))
    if date:
        where.append("d.pub_date = ?")
        params.append(date)
    if days is not None:
        where.append("d.pub_date >= date('now', ?)")
        params.append(f"-{int(days)} days")
    if doc_type:
        tlist=[t.strip() for t in doc_type.split(",") if t.strip()]
        where.append("d.doc_type IN (%s)" % ",".join("?" * len(tlist)))
        params.extend(tlist)
    if status:
        where.append("d.status = ?")
        params.append(status)
    if region:
        where.append("d.region = ?")
        params.append(region)
    if risk:
        where.append("d.risk_level = ?")
        params.append(risk)
    if source_key:
        where.append("d.source_key = ?")
        params.append(source_key)
    if theme:
        where.append("d.themes LIKE ?")
        params.append(f"%{theme}%")
    if favorite:
        where.append("d.is_favorite = 1")
    if tracked:
        where.append("d.is_tracked = 1")

    where_sql = " AND ".join(where)
    order = {
        "pub_date": "d.pub_date DESC, d.id DESC",
        "risk": "CASE d.risk_level WHEN '高' THEN 0 WHEN '中' THEN 1 ELSE 2 END, d.pub_date DESC",
        "fetched_at": "d.fetched_at DESC, d.id DESC",
    }[sort]

    total = query_one(f"SELECT COUNT(*) c FROM documents d WHERE {where_sql}", params)["c"]
    rows = query(
        f"""SELECT d.*, a.summary, a.confidence, a.engine FROM documents d
            LEFT JOIN analyses a ON a.document_id = d.id
            WHERE {where_sql} ORDER BY {order} LIMIT ? OFFSET ?""",
        params + [page_size, (page - 1) * page_size],
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
        "items": [_brief(dict(r)) for r in rows],
    }


@router.get("/search")
def search_documents(
    q: str = Query(..., min_length=1),
    doc_type: str | None = None,
    risk: str | None = None,
    status: str | None = None,
    category: str | None = Query(None, pattern="^(law|standard)$",
                                 description="库別：law=法律库，standard=标准库"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    """FTS5 全文检索（jieba 分词 + BM25 排序）。"""
    match = build_match_query(q)
    if not match:
        return {"total": 0, "page": page, "page_size": page_size, "pages": 1, "items": []}

    where = ["d.id IN (SELECT rowid FROM documents_fts WHERE documents_fts MATCH ?)"]
    params: list[Any] = [match]
    if doc_type:
        tlist=[t.strip() for t in doc_type.split(",") if t.strip()]
        where.append("d.doc_type IN (%s)" % ",".join("?" * len(tlist)))
        params.extend(tlist)
    if risk:
        where.append("d.risk_level = ?")
        params.append(risk)
    if status:
        where.append("d.status = ?")
        params.append(status)
    if category:
        where.append(category_predicate(category, "d"))
    where_sql = " AND ".join(where)

    total = query_one(f"SELECT COUNT(*) c FROM documents d WHERE {where_sql}", params)["c"]
    rows = query(
        f"""SELECT d.*, a.summary, a.confidence, a.engine
            FROM documents d LEFT JOIN analyses a ON a.document_id = d.id
            WHERE {where_sql}
            ORDER BY (SELECT bm25(documents_fts) FROM documents_fts
                      WHERE documents_fts MATCH ? AND rowid = d.id) ASC,
                     d.pub_date DESC
            LIMIT ? OFFSET ?""",
        params + [match, page_size, (page - 1) * page_size],
    )
    items = []
    for r in rows:
        d = _brief(dict(r))
        d["snippet"] = _make_snippet(dict(r), q)
        items.append(d)
    return {"total": total, "page": page, "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size), "items": items}


def _make_snippet(doc: dict, keyword: str, width: int = 130) -> str:
    """从正文生成命中片段。"""
    text = doc.get("raw_excerpt") or doc.get("full_text") or doc.get("title") or ""
    text = " ".join(str(text).split())
    terms = [t for t in _split_kw(keyword) if len(t) >= 2]
    low = text.lower()
    pos = -1
    for t in terms:
        pos = low.find(t.lower())
        if pos >= 0:
            break
    if pos < 0:
        return text[:width] + ("…" if len(text) > width else "")
    start = max(0, pos - width // 3)
    end = min(len(text), start + width)
    return ("…" if start > 0 else "") + text[start:end] + ("…" if end < len(text) else "")


def _split_kw(kw: str) -> list[str]:
    import re
    out = re.findall(r"[A-Za-z0-9]+", kw)
    cn = re.sub(r"[A-Za-z0-9]+", " ", kw).strip()
    if cn:
        try:
            import jieba
            out += [w for w in jieba.cut_for_search(cn) if w.strip()]
        except Exception:
            out.append(cn)
    return out


@router.get("/filters")
def filter_options():
    """可用筛选项（供前端下拉/标签）。"""
    def col(sql):
        return [r[0] for r in query(sql) if r[0]]
    return {
        "doc_types": col("SELECT DISTINCT doc_type FROM documents ORDER BY 1"),
        "statuses": col("SELECT DISTINCT status FROM documents ORDER BY 1"),
        "regions": col("SELECT DISTINCT region FROM documents ORDER BY 1"),
        "risks": ["高", "中", "低"],
        "sources": [
            {"key": r["key"], "name": r["name"]}
            for r in query("SELECT DISTINCT d.source_key key, s.name name FROM documents d "
                           "LEFT JOIN sources s ON s.key = d.source_key WHERE d.source_key IS NOT NULL")
        ],
    }


@router.get("/{doc_id}")
def get_document(doc_id: int):
    row = query_one(DETAIL_SQL + " WHERE d.id = ?", (doc_id,))
    if row is None:
        raise HTTPException(404, "文档不存在")
    doc = _parse_json_fields(dict(row))
    doc["changes"] = [dict(r) for r in query(
        "SELECT change_type, field, old_value, new_value, detected_at "
        "FROM doc_changes WHERE document_id = ? ORDER BY detected_at DESC LIMIT 50", (doc_id,))]
    ledger = query_one("SELECT * FROM ledger WHERE document_id = ?", (doc_id,))
    doc["ledger"] = dict(ledger) if ledger else None
    return doc


@router.post("/{doc_id}/favorite")
def toggle_favorite(doc_id: int):
    row = query_one("SELECT is_favorite FROM documents WHERE id = ?", (doc_id,))
    if row is None:
        raise HTTPException(404, "文档不存在")
    new = 0 if row["is_favorite"] else 1
    from app.db import execute
    execute("UPDATE documents SET is_favorite = ? WHERE id = ?", (new, doc_id))
    return {"is_favorite": new}


@router.post("/{doc_id}/reanalyze")
def reanalyze(doc_id: int, force_ai: bool = False):
    row = query_one("SELECT id FROM documents WHERE id = ?", (doc_id,))
    if row is None:
        raise HTTPException(404, "文档不存在")
    result = analyze_document(doc_id, force_ai=force_ai)
    return {"ok": True, "engine": result.get("engine") if result else None}
