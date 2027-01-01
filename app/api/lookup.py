"""按标准号精确查询并入库：供前端「标准号速查」使用。

流程：查询官方平台 → 命中结果直接入库（复用 dedup/normalize 口径）→ 返回结果。
入库后的标准会出现在「标准库」和检索结果中，静态版重建后也能看到。
"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query

from app.db import execute, index_document, query_one
from app.fetchers.std_lookup import lookup
from app.pipeline.dedup import compute_uid, content_hash
from app.pipeline.normalize import to_document_dict

router = APIRouter(prefix="/api/lookup", tags=["lookup"])


def _ensure_source(key: str, name: str, channel: str, region: str) -> int:
    """确保查询来源在 sources 表存在，返回 source_id。"""
    row = query_one("SELECT id FROM sources WHERE key = ?", (key,))
    if row:
        return row["id"]
    return execute(
        """INSERT INTO sources(key, name, url, channel, type_default, region, enabled)
           VALUES (?,?,?,?,?,?,1)""",
        (key, name, "", channel, "", region),
    )


def _save(result: dict) -> tuple[str, int | None]:
    """把一条查询结果入库（新规则条目走 documents 表），返回 (动作, id)。"""
    uid = compute_uid(result)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    c_hash = content_hash(result.get("raw_excerpt") or "", result.get("title"))
    existing = query_one("SELECT * FROM documents WHERE doc_uid = ?", (uid,))

    # 归一化成 documents 需要的字段
    doc = {
        "doc_no": result.get("doc_no") or "",
        "title": result.get("title") or "",
        "doc_type": result.get("doc_type") or "hb",
        "status": result.get("status") or "现行",
        "standard_kind": result.get("standard_kind") or "",
        "ics": result.get("ics") or "",
        "issuer": result.get("issuer") or "",
        "region": result.get("region") or "",
        "pub_date": result.get("published_at") or "",
        "effect_date": result.get("effect_date") or "",
        "supersedes": result.get("supersedes") or "",
        "source_url": result.get("url") or "",
        "raw_excerpt": result.get("name") or "",
        "full_text": "",
        "fetched_at": now,
        "published_at": result.get("published_at") or "",
    }

    if existing is None:
        key = result.get("source_key") or "openstd_gb"
        src_name = result.get("source") or "标准查询"
        src_channel = "openstd_gb" if key == "openstd_gb" else "hbba_json"
        source_id = _ensure_source(key, src_name, src_channel, doc["region"] or "国家级")
        doc_id = execute(
            """INSERT INTO documents(
                 doc_uid, doc_type, title, doc_no, issuer, region, status, standard_kind,
                 ics, pub_date, effect_date, supersedes, source_id, source_key, source_url,
                 content_hash, raw_excerpt, fetched_at, published_at, relevance, themes, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (uid, doc["doc_type"], doc["title"], doc["doc_no"], doc["issuer"], doc["region"],
             doc["status"], doc["standard_kind"], doc["ics"], doc["pub_date"], doc["effect_date"],
             doc["supersedes"], source_id, key, doc["source_url"], c_hash, doc["raw_excerpt"],
             doc["fetched_at"], doc["published_at"], 1.0, json.dumps([], ensure_ascii=False), now),
        )
        index_document(doc_id, doc["title"], doc["doc_no"], doc["issuer"])
        execute("INSERT INTO doc_changes(document_id, change_type, new_hash) VALUES (?,?,?)",
                (doc_id, "new", c_hash))
        return "new", doc_id

    # 已存在：刷新状态/日期，不重复计数
    execute(
        """UPDATE documents SET status=?, effect_date=?, pub_date=?, fetched_at=?, updated_at=?
           WHERE id=?""",
        (doc["status"], doc["effect_date"], doc["pub_date"], now, now, existing["id"]),
    )
    index_document(existing["id"], doc["title"], doc["doc_no"], doc["issuer"])
    return "existing", existing["id"]


@router.get("")
def lookup_std(no: str = Query(..., description="标准号，如 AQ 2083-2025 / GB 46995-2025"),
               save: int = Query(1, description="1=命中后入库(默认)；0=只查询不入库")):
    """按标准号查询官方平台；命中后默认入库，使其出现在标准库。"""
    res = lookup(no)
    saved = []
    if save and res["results"]:
        for r in res["results"]:
            action, doc_id = _save(r)
            saved.append({"doc_no": r["doc_no"], "action": action, "id": doc_id})
    return {
        "query": res["query"],
        "platform": res["platform"],
        "count": len(res["results"]),
        "results": res["results"],
        "saved": saved,
        "error": res["error"],
    }
