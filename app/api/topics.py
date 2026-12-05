"""主题专题提取 API。"""
from __future__ import annotations

from fastapi import APIRouter, Query

from app.analysis.topic import TOPIC_PRESETS, topic_digest
from app.db import query

router = APIRouter(prefix="/api/topics", tags=["topics"])


@router.get("/presets")
def presets():
    """可用专题：内置预设 + 库内实际主题标签 Top。"""
    rows = query("""SELECT themes, COUNT(*) c FROM documents
                    WHERE themes IS NOT NULL AND themes != '[]'
                    GROUP BY themes""") if True else []
    counter: dict[str, int] = {}
    import json
    for r in rows:
        try:
            for t in json.loads(r["themes"]):
                counter[t] = counter.get(t, 0) + r["c"]
        except Exception:
            continue
    top = [t for t, _ in sorted(counter.items(), key=lambda x: -x[1])[:16]]
    return {"presets": TOPIC_PRESETS, "db_themes": top}


@router.get("/digest")
def digest(kw: str = Query(..., min_length=1, max_length=50),
           days: int | None = Query(None, ge=1, le=3650),
           limit: int = Query(300, ge=1, le=1000)):
    """按主题关键词提取相关更新资料，聚合为专题档案。"""
    return topic_digest(kw, days=days, limit=limit)
