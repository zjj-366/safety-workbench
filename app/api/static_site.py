"""单文件网页版（离线 HTML）的手动重建与状态查询。"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException

from app.config import settings
from app.export.static_site import build_static_if_enabled, log_result

router = APIRouter(prefix="/api/static", tags=["static"])


@router.get("/info")
def static_info():
    """离线网页版当前状态：开关、路径、文件时间、大小。"""
    p = settings.static_output_path
    return {
        "enabled": bool(settings.get("static_build.enabled", False)),
        "output": str(p),
        "exists": p.exists(),
        "size_mb": round(p.stat().st_size / 1e6, 2) if p.exists() else 0,
        "updated_at": (datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                       if p.exists() else ""),
    }


@router.post("/build")
def static_build():
    """立即重建一次（等价于每日抓取后自动执行的动作）。"""
    res = build_static_if_enabled(changed=1, force=True)  # 手动触发：忽略开关与 no-change
    log_result(res, reason="手动重建")
    if res.get("status") == "error":
        raise HTTPException(500, res.get("error", "重建失败"))
    return {"ok": True, "message": f"已重建：{res.get('output')}（{res.get('size_mb')} MB）", **res}
