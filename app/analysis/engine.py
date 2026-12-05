"""分析引擎入口：先跑本地规则，再可选 AI 增强。任何异常自动回退规则。"""
from __future__ import annotations

import json
from datetime import datetime

from app.analysis import extract as ex
from app.analysis import reason as rs
from app.analysis import rules as rl
from app.analysis.ai_provider import get_provider
from app.config import settings
from app.db import execute, query, query_one


def _loads(v, default):
    if v is None or v == "":
        return default
    if isinstance(v, (list, dict)):
        return v
    try:
        return json.loads(v)
    except Exception:
        return default


def analyze_document(doc_id: int, force_ai: bool = False) -> dict | None:
    """分析单篇文档并写入 analyses 表。返回分析结果字典。"""
    row = query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if row is None:
        return None
    doc = dict(row)
    doc["extra"] = {"revision_note": ""}

    # ---------- 1) 本地规则（永远执行，作为基线） ----------
    feats = ex.extract_all(doc)
    themes = _loads(doc.get("themes"), [])

    # 风险评分
    risk_level, risk_basis, risk_score = rl.score_risk(doc, feats, themes)
    # 影响面
    impact = rl.build_impact(themes, doc)
    # 摘要与动因
    summary = rs.build_summary(doc, feats, themes, impact)
    reason_pack = rs.build_reason(doc, feats, impact, risk_basis, themes)

    rule_result = {
        "engine": "rule",
        "ai_model": None,
        "summary": summary,
        "reason": reason_pack["reason"],
        "reason_evidence": json.dumps(reason_pack["evidence"], ensure_ascii=False),
        "key_points": json.dumps(feats.get("key_points") or [], ensure_ascii=False),
        "impact_industries": json.dumps(impact.get("industries") or [], ensure_ascii=False),
        "impact_roles": json.dumps(impact.get("roles") or [], ensure_ascii=False),
        "impact_scope": impact.get("scope") or "",
        "actions": json.dumps(impact.get("actions") or [], ensure_ascii=False),
        "risk_level": risk_level,
        "risk_basis": risk_basis,
        "tags": json.dumps(themes, ensure_ascii=False),
        "confidence": 0.9 if feats.get("has_text") else 0.45,
        "degraded": 1,
    }

    final = dict(rule_result)
    final["engine"] = "rule"
    final["ai_model"] = None

    # ---------- 2) AI 增强（可选，异常自动回退） ----------
    if settings.get("analysis.auto_analyze", True) or force_ai:
        provider = get_provider()
        if provider.available:
            try:
                ai = provider.analyze(doc, rule_result)
                if ai and isinstance(ai, dict):
                    final = _merge_ai(rule_result, ai)
                    final["engine"] = "ai"
                    final["ai_model"] = settings.get("ai.model", "")
                    final["degraded"] = 0
            except Exception as e:
                print(f"[analysis] AI 分析失败，回退规则引擎: {type(e).__name__}: {e}", flush=True)

    # ---------- 3) 持久化 ----------
    _save_analysis(doc_id, final)

    # 同步主表冗余字段
    execute(
        """UPDATE documents SET risk_level = ?, themes = COALESCE(NULLIF(?,''), themes),
               ai_analyzed = ?, updated_at = ? WHERE id = ?""",
        (final["risk_level"], final["tags"], 1 if final["engine"] == "ai" else 0,
         datetime.now().strftime("%Y-%m-%d %H:%M:%S"), doc_id),
    )
    return final


def _merge_ai(rule_result: dict, ai: dict) -> dict:
    """合并 AI 结果与规则结果：AI 优先，缺失字段回退规则。"""
    out = dict(rule_result)

    def take_str(key):
        v = ai.get(key)
        if isinstance(v, str) and v.strip():
            out[key] = v.strip()

    def take_list(key, as_json=True):
        v = ai.get(key)
        if isinstance(v, list) and v:
            items = [str(x).strip() for x in v if str(x).strip()]
            if items:
                out[key] = json.dumps(items, ensure_ascii=False) if as_json else items

    take_str("summary")
    take_str("reason")
    take_str("risk_basis")
    take_list("key_points")
    take_list("impact_industries")
    take_list("impact_roles")
    take_list("actions")

    lv = str(ai.get("risk_level") or "").strip()
    if lv in ("高", "中", "低"):
        out["risk_level"] = lv

    out["confidence"] = 0.95
    return out


def _save_analysis(doc_id: int, r: dict) -> None:
    execute(
        """INSERT INTO analyses(document_id, engine, ai_model, summary, reason, reason_evidence,
               key_points, impact_industries, impact_roles, impact_scope, actions,
               risk_level, risk_basis, tags, confidence, degraded, analyzed_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(document_id) DO UPDATE SET
               engine=excluded.engine, ai_model=excluded.ai_model, summary=excluded.summary,
               reason=excluded.reason, reason_evidence=excluded.reason_evidence,
               key_points=excluded.key_points, impact_industries=excluded.impact_industries,
               impact_roles=excluded.impact_roles, impact_scope=excluded.impact_scope,
               actions=excluded.actions, risk_level=excluded.risk_level,
               risk_basis=excluded.risk_basis, tags=excluded.tags,
               confidence=excluded.confidence, degraded=excluded.degraded,
               analyzed_at=excluded.analyzed_at""",
        (doc_id, r["engine"], r["ai_model"], r["summary"], r["reason"], r["reason_evidence"],
         r["key_points"], r["impact_industries"], r["impact_roles"], r["impact_scope"],
         r["actions"], r["risk_level"], r["risk_basis"], r["tags"], r["confidence"],
         r["degraded"], datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )


def analyze_pending(limit: int = 500) -> dict:
    """批量分析尚未分析的文档。"""
    rows = query(
        """SELECT d.id FROM documents d
           LEFT JOIN analyses a ON a.document_id = d.id
           WHERE a.id IS NULL ORDER BY d.pub_date DESC LIMIT ?""",
        (limit,),
    )
    ok, fail = 0, 0
    for r in rows:
        try:
            if analyze_document(r["id"]):
                ok += 1
        except Exception as e:
            fail += 1
            print(f"[analysis] 分析文档 {r['id']} 失败: {e}", flush=True)
    return {"total": len(rows), "ok": ok, "fail": fail}


def analysis_mode() -> dict:
    """当前分析模式（供前端展示）。"""
    provider = get_provider()
    from app.config import settings as st
    return {
        "engine": provider.name,
        "available": provider.available,
        "model": st.get("ai.model", "") if provider.available else "",
        "degraded": not provider.available,
        "label": ("AI 增强分析" if provider.available
                  else "本地规则分析（未配置 AI，功能完整可用）"),
    }
