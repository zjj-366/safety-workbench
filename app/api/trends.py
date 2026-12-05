"""趋势分析 API。"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Query

from app.analysis.trend import rebuild_trends
from app.db import query, query_one

router = APIRouter(prefix="/api/trends", tags=["trends"])


@router.get("")
def get_trends(period: str = Query("day", pattern="^(day|week)$"),
               key: str | None = None, days: int = Query(30, ge=1, le=365)):
    """趋势列表。key 缺省时返回最近一个有数据的周期。"""
    if not key:
        row = query_one(
            "SELECT period_key FROM trends WHERE period = ? AND theme != '__overall__' "
            "ORDER BY period_key DESC LIMIT 1", (period,))
        key = row["period_key"] if row else None
    if not key:
        return {"period": period, "period_key": None, "themes": [], "overall": None,
                "available_keys": []}

    rows = query(
        """SELECT * FROM trends WHERE period = ? AND period_key = ? AND theme != '__overall__'
           ORDER BY doc_count DESC""", (period, key))
    themes = []
    for r in rows:
        d = dict(r)
        try:
            d["top_docs"] = json.loads(d["top_docs"]) if d["top_docs"] else []
        except Exception:
            d["top_docs"] = []
        try:
            d["industry_dist"] = json.loads(d["industry_dist"]) if d["industry_dist"] else {}
        except Exception:
            d["industry_dist"] = {}
        themes.append(d)

    overall = query_one(
        "SELECT summary FROM trends WHERE period = ? AND period_key = ? AND theme = '__overall__'",
        (period, key))

    keys = [r["period_key"] for r in query(
        "SELECT DISTINCT period_key FROM trends WHERE period = ? ORDER BY period_key DESC LIMIT ?",
        (period, days))]

    return {
        "period": period,
        "period_key": key,
        "themes": themes,
        "overall": overall["summary"] if overall else None,
        "available_keys": keys,
        "total_docs": sum(t["doc_count"] for t in themes),
    }


@router.get("/themes")
def theme_ranking(days: int = Query(30, ge=1, le=365)):
    """主题排行（跨周期汇总）。"""
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = query(
        """SELECT theme, SUM(doc_count) c, AVG(delta_pct) d
           FROM trends WHERE period = 'day' AND period_key >= ? AND theme != '__overall__'
           GROUP BY theme ORDER BY c DESC""", (since,))
    return {"items": [{"theme": r["theme"], "count": r["c"],
                       "avg_delta": round(r["d"] or 0, 1)} for r in rows]}


@router.get("/series")
def theme_series(theme: str | None = None, days: int = Query(30, ge=1, le=365),
                 period: str = Query("day", pattern="^(day|week)$")):
    """时间序列（用于折线/柱状图）。"""
    since = (date.today() - timedelta(days=days)).isoformat()
    if theme:
        rows = query(
            """SELECT period_key, doc_count FROM trends
               WHERE period = ? AND theme = ? AND period_key >= ?
               ORDER BY period_key""", (period, theme, since))
        return {"theme": theme, "series": [{"key": r["period_key"], "count": r["doc_count"]}
                                           for r in rows]}
    rows = query(
        """SELECT period_key, SUM(doc_count) c FROM trends
           WHERE period = ? AND period_key >= ? AND theme != '__overall__'
           GROUP BY period_key ORDER BY period_key""", (period, since))
    return {"theme": None, "series": [{"key": r["period_key"], "count": r["c"]} for r in rows]}


@router.post("/rebuild")
def rebuild(days: int = Query(180, ge=7, le=1095)):
    """手动重建趋势汇总。"""
    res = rebuild_trends(days)
    return {"ok": True, **res}
