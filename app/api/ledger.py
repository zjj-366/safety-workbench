"""合规台账 API：适用性判定、落实跟踪、证据留存。"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.db import execute, query, query_one

router = APIRouter(prefix="/api/ledger", tags=["ledger"])

ASSESS_CHOICES = ["适用", "不适用", "待判定"]
PROGRESS_CHOICES = ["未开始", "进行中", "已完成", "已验证"]


class LedgerIn(BaseModel):
    document_id: int
    assessment: str = "待判定"
    assess_reason: str = ""
    applicable_scope: str = ""
    requirement: str = ""
    action_plan: str = ""
    owner_dept: str = ""
    owner_person: str = ""
    due_date: str = ""
    progress: str = "未开始"
    evidence_note: str = ""


class LedgerPatch(BaseModel):
    assessment: str | None = None
    assess_reason: str | None = None
    applicable_scope: str | None = None
    requirement: str | None = None
    action_plan: str | None = None
    owner_dept: str | None = None
    owner_person: str | None = None
    due_date: str | None = None
    progress: str | None = None
    evidence_note: str | None = None


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


@router.get("")
def list_ledger(
    assessment: str | None = None,
    progress: str | None = None,
    risk: str | None = None,
    overdue: bool | None = None,
    owner_dept: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    where = ["1=1"]
    params: list = []
    if assessment:
        where.append("l.assessment = ?")
        params.append(assessment)
    if progress:
        where.append("l.progress = ?")
        params.append(progress)
    if risk:
        where.append("d.risk_level = ?")
        params.append(risk)
    if owner_dept:
        where.append("l.owner_dept LIKE ?")
        params.append(f"%{owner_dept}%")
    if overdue:
        where.append("l.due_date IS NOT NULL AND l.due_date != '' AND l.due_date < ? "
                     "AND l.progress != '已完成' AND l.progress != '已验证'")
        params.append(_today())

    where_sql = " AND ".join(where)
    total = query_one(
        f"SELECT COUNT(*) c FROM ledger l JOIN documents d ON d.id = l.document_id WHERE {where_sql}",
        params)["c"]
    rows = query(
        f"""SELECT l.*, d.title, d.doc_no, d.doc_type, d.risk_level, d.pub_date,
                   d.effect_date, d.source_url, d.fetched_at, d.content_hash, d.status AS doc_status,
                   a.summary, a.actions, a.key_points
            FROM ledger l JOIN documents d ON d.id = l.document_id
            LEFT JOIN analyses a ON a.document_id = d.id
            WHERE {where_sql}
            ORDER BY CASE d.risk_level WHEN '高' THEN 0 WHEN '中' THEN 1 ELSE 2 END,
                     l.due_date IS NULL, l.due_date ASC, d.pub_date DESC
            LIMIT ? OFFSET ?""",
        params + [page_size, (page - 1) * page_size],
    )
    today = _today()
    items = []
    for r in rows:
        d = dict(r)
        for f in ("actions", "key_points"):
            try:
                d[f] = json.loads(d[f]) if d.get(f) else []
            except Exception:
                d[f] = []
        d["is_overdue"] = bool(d.get("due_date") and d["due_date"][:10] < today
                               and d.get("progress") not in ("已完成", "已验证"))
        items.append(d)
    return {"total": total, "page": page, "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size), "items": items}


@router.post("")
def add_to_ledger(payload: LedgerIn):
    doc = query_one("SELECT * FROM documents WHERE id = ?", (payload.document_id,))
    if doc is None:
        raise HTTPException(404, "文档不存在")
    exists = query_one("SELECT id FROM ledger WHERE document_id = ?", (payload.document_id,))
    if exists:
        raise HTTPException(400, "该文档已在台账中")

    # 自动带出合规义务要点与建议动作
    a = query_one("SELECT key_points, actions, impact_scope FROM analyses WHERE document_id = ?",
                  (payload.document_id,))
    requirement = payload.requirement
    action_plan = payload.action_plan
    scope = payload.applicable_scope
    if a:
        if not requirement:
            try:
                kp = json.loads(a["key_points"]) if a["key_points"] else []
                requirement = "\n".join(
                    f"· {p.get('content')}" if isinstance(p, dict) else f"· {p}" for p in kp[:8])
            except Exception:
                requirement = ""
        if not action_plan:
            try:
                acts = json.loads(a["actions"]) if a["actions"] else []
                action_plan = "\n".join(f"· {x}" for x in acts[:8])
            except Exception:
                action_plan = ""
        if not scope:
            scope = a["impact_scope"] or ""

    lid = execute(
        """INSERT INTO ledger(document_id, assessment, assess_reason, applicable_scope,
               requirement, action_plan, owner_dept, owner_person, due_date, progress, evidence_note)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (payload.document_id, payload.assessment, payload.assess_reason, scope,
         requirement, action_plan, payload.owner_dept, payload.owner_person,
         payload.due_date, payload.progress, payload.evidence_note),
    )
    execute("UPDATE documents SET is_tracked = 1 WHERE id = ?", (payload.document_id,))

    # 自动登记原文快照为证据
    if doc["snapshot_path"]:
        execute(
            """INSERT INTO evidence(ledger_id, document_id, kind, path, sha256, note)
               VALUES (?,?,?,?,?,?)""",
            (lid, payload.document_id, "snapshot", doc["snapshot_path"],
             doc["content_hash"], "抓取时自动留存的原网页快照"),
        )
    return {"id": lid, "ok": True}


@router.patch("/{ledger_id}")
def update_ledger(ledger_id: int, payload: LedgerPatch):
    row = query_one("SELECT * FROM ledger WHERE id = ?", (ledger_id,))
    if row is None:
        raise HTTPException(404, "台账记录不存在")

    data = {k: v for k, v in payload.model_dump(exclude_none=True).items()}
    if not data:
        return {"ok": True, "updated": 0}
    if "assessment" in data and data["assessment"] not in ASSESS_CHOICES:
        raise HTTPException(400, f"适用性判定取值须为 {ASSESS_CHOICES}")
    if "progress" in data and data["progress"] not in PROGRESS_CHOICES:
        raise HTTPException(400, f"落实进度取值须为 {PROGRESS_CHOICES}")

    if data.get("progress") in ("已完成", "已验证") and not row["closed_at"]:
        data["closed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    sets = ", ".join(f"{k} = ?" for k in data)
    execute(f"UPDATE ledger SET {sets} WHERE id = ?", list(data.values()) + [ledger_id])
    return {"ok": True, "updated": len(data) - 1}


@router.delete("/{ledger_id}")
def delete_ledger(ledger_id: int):
    row = query_one("SELECT document_id FROM ledger WHERE id = ?", (ledger_id,))
    if row is None:
        raise HTTPException(404, "台账记录不存在")
    execute("DELETE FROM evidence WHERE ledger_id = ?", (ledger_id,))
    execute("DELETE FROM ledger WHERE id = ?", (ledger_id,))
    remain = query_one("SELECT COUNT(*) c FROM ledger WHERE document_id = ?", (row["document_id"],))["c"]
    if not remain:
        execute("UPDATE documents SET is_tracked = 0 WHERE id = ?", (row["document_id"],))
    return {"ok": True}


@router.post("/{ledger_id}/evidence")
def add_evidence(ledger_id: int, kind: str = "link", path: str = "", note: str = "",
                 sha256: str = ""):
    row = query_one("SELECT * FROM ledger WHERE id = ?", (ledger_id,))
    if row is None:
        raise HTTPException(404, "台账记录不存在")
    eid = execute(
        """INSERT INTO evidence(ledger_id, document_id, kind, path, sha256, note)
           VALUES (?,?,?,?,?,?)""",
        (ledger_id, row["document_id"], kind, path, sha256, note),
    )
    return {"id": eid, "ok": True}


@router.get("/{ledger_id}/evidence")
def list_evidence(ledger_id: int):
    rows = query("SELECT * FROM evidence WHERE ledger_id = ? ORDER BY created_at DESC", (ledger_id,))
    return {"items": [dict(r) for r in rows]}


@router.get("/stats/summary")
def ledger_stats():
    today = _today()
    total = query_one("SELECT COUNT(*) c FROM ledger")["c"]
    by_assess = {r["assessment"]: r["c"] for r in query(
        "SELECT assessment, COUNT(*) c FROM ledger GROUP BY assessment")}
    by_progress = {r["progress"]: r["c"] for r in query(
        "SELECT progress, COUNT(*) c FROM ledger GROUP BY progress")}
    overdue = query_one(
        """SELECT COUNT(*) c FROM ledger WHERE due_date IS NOT NULL AND due_date != ''
           AND due_date < ? AND progress != '已完成' AND progress != '已验证'""", (today,))["c"]
    return {"total": total, "by_assessment": by_assess, "by_progress": by_progress,
            "overdue": overdue}
