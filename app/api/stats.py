"""统计概览与设置 API。"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter
from pydantic import BaseModel

from app.analysis.engine import analyze_pending, analysis_mode
from app.config import settings
from app.db import get_setting, query, query_one, set_setting
from app.pipeline.category import category_sql

router = APIRouter(prefix="/api", tags=["stats"])


@router.get("/stats/overview")
def overview():
    today = date.today().isoformat()
    week_ago = (date.today() - timedelta(days=7)).isoformat()
    today_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    total = query_one("SELECT COUNT(*) c FROM documents")["c"]
    today_new = query_one("SELECT COUNT(*) c FROM documents WHERE pub_date = ?", (today,))["c"]
    week_new = query_one("SELECT COUNT(*) c FROM documents WHERE pub_date >= ?", (week_ago,))["c"]
    high_risk = query_one("SELECT COUNT(*) c FROM documents WHERE risk_level = '高'")["c"]
    drafts = query_one("SELECT COUNT(*) c FROM documents WHERE status = '征求意见'")["c"]
    favorites = query_one("SELECT COUNT(*) c FROM documents WHERE is_favorite = 1")["c"]

    ledger_total = query_one("SELECT COUNT(*) c FROM ledger")["c"]
    pending_assess = query_one("SELECT COUNT(*) c FROM ledger WHERE assessment = '待判定'")["c"]
    overdue = query_one(
        """SELECT COUNT(*) c FROM ledger WHERE due_date IS NOT NULL AND due_date != ''
           AND due_date < ? AND progress != '已完成' AND progress != '已验证'""",
        (today,))["c"]

    by_type = {r["doc_type"]: r["c"] for r in query(
        "SELECT doc_type, COUNT(*) c FROM documents GROUP BY doc_type")}
    by_risk = {r["risk_level"]: r["c"] for r in query(
        "SELECT risk_level, COUNT(*) c FROM documents GROUP BY risk_level")}

    # 法律库 / 标准库 分类统计（口径见 app/pipeline/category.py）
    std_cnt = query_one(f"SELECT COUNT(*) c FROM documents d WHERE {category_sql('d')}")["c"]
    by_category = {"standard": std_cnt, "law": total - std_cnt}

    # 源健康度
    sources = []
    for r in query("SELECT key, name, enabled, last_status, last_error, fail_count, last_run_at FROM sources ORDER BY id"):
        sources.append(dict(r))
    unhealthy = [s for s in sources if not s["enabled"] or s["last_status"] == "fail"]

    # 近 14 天每日新增
    daily = []
    rows = query(
        """SELECT pub_date, COUNT(*) c FROM documents
           WHERE pub_date >= ? GROUP BY pub_date ORDER BY pub_date""",
        ((date.today() - timedelta(days=14)).isoformat(),))
    counts = {r["pub_date"]: r["c"] for r in rows}
    for i in range(13, -1, -1):
        d = (date.today() - timedelta(days=i)).isoformat()
        daily.append({"date": d, "count": counts.get(d, 0)})

    # 主题 Top
    theme_counter: dict[str, int] = {}
    import json
    for r in query("SELECT themes FROM documents WHERE themes IS NOT NULL"):
        try:
            for t in json.loads(r["themes"] or "[]"):
                theme_counter[t] = theme_counter.get(t, 0) + 1
        except Exception:
            continue
    top_themes = sorted(theme_counter.items(), key=lambda x: -x[1])[:8]

    date_range = query_one(
        "SELECT MIN(substr(pub_date,1,10)) d_from, MAX(substr(pub_date,1,10)) d_to "
        "FROM documents WHERE pub_date IS NOT NULL AND pub_date != ''")
    return {
        "documents": {
            "total": total, "today_new": today_new, "week_new": week_new,
            "high_risk": high_risk, "drafts": drafts, "favorites": favorites,
            "date_from": date_range["d_from"] or "",
            "date_to": date_range["d_to"] or "",
            "window_from": (date.today() - timedelta(days=365)).isoformat(),
            "window_days": 365,
        },
        "ledger": {"total": ledger_total, "pending_assess": pending_assess, "overdue": overdue},
        "by_type": by_type,
        "by_risk": by_risk,
        "by_category": by_category,
        "sources": sources,
        "unhealthy_sources": unhealthy,
        "daily_series": daily,
        "top_themes": [{"theme": t, "count": c} for t, c in top_themes],
        "fetch": {
            "last_fetch_at": get_setting("last_fetch_at"),
            "last_fetch_status": get_setting("last_fetch_status"),
            "server_time": today_str,
        },
        "analysis": analysis_mode(),
    }


@router.get("/settings")
def get_settings_api():
    mode = analysis_mode()
    return {
        "analysis": mode,
        "scheduler": {
            "enabled": settings.get("scheduler.enabled", True),
            "daily_at": settings.get("scheduler.daily_at", "07:30"),
            "run_on_startup": settings.get("scheduler.run_on_startup", True),
        },
        "fetch": {
            "max_pages": settings.get("fetch.max_pages", 3),
            "detail_limit": settings.get("fetch.detail_limit", 40),
            "save_snapshot": settings.get("fetch.save_snapshot", True),
            "fail_threshold": settings.get("fetch.fail_threshold", 3),
        },
        "analysis_cfg": {
            "relevance_threshold": settings.get("analysis.relevance_threshold", 2),
            "auto_analyze": settings.get("analysis.auto_analyze", True),
        },
        "ai": {
            "enabled": settings.get("ai.enabled", True),
            "configured": settings.ai_configured,
            "base_url": settings.get("ai.base_url", ""),
            # 出于安全考虑不回传 api_key 明文
            "has_api_key": bool(settings.get("ai.api_key", "")),
            "model": settings.get("ai.model", ""),
        },
        "app": {"name": settings.get("app.name")},
    }


class AnalyzeIn(BaseModel):
    limit: int = 500


@router.post("/analysis/run")
def run_analysis(payload: AnalyzeIn | None = None):
    """批量分析尚未分析的文档。"""
    limit = payload.limit if payload else 500
    res = analyze_pending(limit)
    return {"ok": True, **res}


@router.get("/analysis/mode")
def get_mode():
    return analysis_mode()
