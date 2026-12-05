"""抓取源管理与手动触发 API。"""
from __future__ import annotations

import json
import threading
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.config import settings
from app.db import execute, query, query_one
from app.export.static_site import build_static_if_enabled, log_result
from app.fetchers import REGISTRY
from app.pipeline.runner import RUN_STATE, fetch_source, run_all

router = APIRouter(prefix="/api", tags=["sources"])


class SourceIn(BaseModel):
    key: str
    name: str
    url: str
    channel: str
    type_default: str = "notice"
    region: str = "国家级"
    max_pages: int = 3
    extra_json: str = "{}"


class SourcePatch(BaseModel):
    name: str | None = None
    url: str | None = None
    channel: str | None = None
    type_default: str | None = None
    region: str | None = None
    enabled: int | None = None
    max_pages: int | None = None
    extra_json: str | None = None


@router.get("/sources")
def list_sources():
    rows = query("SELECT * FROM sources ORDER BY id")
    health = {r["source_key"]: r for r in query(
        """SELECT source_key, MAX(started_at) last_run,
                  SUM(items_new) total_new, COUNT(*) runs
           FROM fetch_runs GROUP BY source_key""")}
    items = []
    for r in rows:
        d = dict(r)
        # 最近一次抓取统计
        last = query_one(
            """SELECT status, items_found, items_new, items_filtered, message, finished_at
               FROM fetch_runs WHERE source_key = ? ORDER BY id DESC LIMIT 1""", (d["key"],))
        d["last_run_detail"] = dict(last) if last else None
        h = health.get(d["key"])
        d["success_runs"] = (h["runs"] if h else 0)
        d["total_new"] = (h["total_new"] if h else 0)
        try:
            d["extra"] = json.loads(d["extra_json"] or "{}")
        except Exception:
            d["extra"] = {}
        items.append(d)
    return {"items": items, "channels": sorted(REGISTRY.keys())}


@router.post("/sources")
def create_source(payload: SourceIn):
    if payload.channel not in REGISTRY:
        raise HTTPException(400, f"未知通道 {payload.channel}，可用：{sorted(REGISTRY)}")
    if query_one("SELECT 1 FROM sources WHERE key = ?", (payload.key,)):
        raise HTTPException(400, f"源标识 {payload.key} 已存在")
    sid = execute(
        """INSERT INTO sources(key, name, url, channel, type_default, region, max_pages, extra_json)
           VALUES (?,?,?,?,?,?,?,?)""",
        (payload.key, payload.name, payload.url, payload.channel, payload.type_default,
         payload.region, payload.max_pages, payload.extra_json),
    )
    return {"id": sid, "ok": True}


@router.patch("/sources/{sid}")
def update_source(sid: int, payload: SourcePatch):
    if query_one("SELECT 1 FROM sources WHERE id = ?", (sid,)) is None:
        raise HTTPException(404, "源不存在")
    data = payload.model_dump(exclude_none=True)
    if "channel" in data and data["channel"] not in REGISTRY:
        raise HTTPException(400, f"未知通道 {data['channel']}")
    if not data:
        return {"ok": True, "updated": 0}
    # 重新启用时重置失败计数
    if data.get("enabled") == 1:
        data["fail_count"] = 0
        data["last_error"] = ""
    sets = ", ".join(f"{k} = ?" for k in data)
    execute(f"UPDATE sources SET {sets} WHERE id = ?", list(data.values()) + [sid])
    return {"ok": True, "updated": len(data)}


@router.delete("/sources/{sid}")
def delete_source(sid: int):
    if query_one("SELECT 1 FROM sources WHERE id = ?", (sid,)) is None:
        raise HTTPException(404, "源不存在")
    execute("DELETE FROM sources WHERE id = ?", (sid,))
    return {"ok": True}


@router.post("/sources/{sid}/run")
def run_source(sid: int):
    """手动触发单个源抓取（后台执行）。"""
    row = query_one("SELECT * FROM sources WHERE id = ?", (sid,))
    if row is None:
        raise HTTPException(404, "源不存在")
    source = dict(row)

    def _job():
        try:
            st = fetch_source(source)
            log_result(build_static_if_enabled(int(st.get("new", 0)) + int(st.get("updated", 0))),
                       reason=f"手动抓取 {source['key']}")
        except Exception as e:
            print(f"[api] 手动抓取失败 {source['key']}: {e}", flush=True)

    threading.Thread(target=_job, name=f"fetch-{source['key']}", daemon=True).start()
    return {"ok": True, "message": f"已开始抓取：{source['name']}", "source": source["key"]}


@router.post("/fetch/run")
def run_fetch_all(analyze: bool = True):
    """手动触发全量抓取（后台执行）。"""
    if RUN_STATE.get("running"):
        return {"ok": False, "message": "已有抓取任务在运行中",
                "progress": RUN_STATE.get("progress")}

    def _job():
        try:
            r = run_all(analyze=analyze)
            log_result(build_static_if_enabled(int(r.get("new", 0)) + int(r.get("updated", 0))),
                       reason="手动全量抓取")
        except Exception as e:
            print(f"[api] 全量抓取失败: {e}", flush=True)

    threading.Thread(target=_job, name="fetch-all", daemon=True).start()
    return {"ok": True, "message": "已开始全量抓取"}


@router.post("/fetch/refresh-if-stale")
def refresh_if_stale(hours: float | None = None):
    """打开页面时的"过期补抓"入口：距上次抓取超过 N 小时才后台补抓一次。

    保护性设计：
      - 未过 N 小时 → 直接返回 fresh，不产生任何抓取请求（反复刷新页面也不会刷官网）；
      - 已有抓取在跑 → 返回 running，不重复启动（run_all 内部还有互斥锁兜底）；
      - config.yaml → scheduler.refresh_on_visit=false 可整体关闭。
    """
    if not settings.get("scheduler.refresh_on_visit", False):
        return {"started": False, "reason": "disabled"}
    if RUN_STATE.get("running"):
        return {"started": False, "reason": "running", "progress": RUN_STATE.get("progress")}
    try:
        h = float(hours) if hours is not None else \
            float(settings.get("scheduler.refresh_stale_hours", 6))
    except (TypeError, ValueError):
        h = 6.0
    h = max(h, 0.5)  # 至少 30 分钟，防止误传 0 导致每次打开都抓
    row = query_one("SELECT value FROM app_settings WHERE key = 'last_fetch_at'")
    last = (row["value"] if row else "") or ""
    try:
        last_dt = datetime.strptime(last, "%Y-%m-%d %H:%M:%S")
        stale = (datetime.now() - last_dt).total_seconds() >= h * 3600
    except ValueError:
        stale = True  # 从未抓取过 → 视为过期
    if not stale:
        return {"started": False, "reason": "fresh", "last_fetch_at": last,
                "stale_hours": h}
    threading.Thread(target=_refresh_job, name="refresh-on-visit", daemon=True).start()
    return {"started": True, "reason": "stale", "last_fetch_at": last, "stale_hours": h}


def _refresh_job():
    try:
        r = run_all(analyze=True)
        log_result(build_static_if_enabled(int(r.get("new", 0)) + int(r.get("updated", 0))),
                   reason="打开补抓")
    except Exception as e:
        print(f"[api] 打开补抓失败: {e}", flush=True)


@router.get("/fetch/status")
def fetch_status():
    row = query_one("SELECT value FROM app_settings WHERE key = 'last_fetch_at'")
    status = query_one("SELECT value FROM app_settings WHERE key = 'last_fetch_status'")
    return {
        "running": RUN_STATE.get("running", False),
        "current": RUN_STATE.get("current", ""),
        "progress": RUN_STATE.get("progress", ""),
        "started_at": RUN_STATE.get("started_at", ""),
        "last_fetch_at": row["value"] if row else "",
        "last_fetch_status": status["value"] if status else "",
    }


@router.get("/fetch/runs")
def fetch_runs(limit: int = 50, source_key: str | None = None):
    sql = "SELECT * FROM fetch_runs"
    params: list = []
    if source_key:
        sql += " WHERE source_key = ?"
        params.append(source_key)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(min(limit, 500))
    return {"items": [dict(r) for r in query(sql, params)]}
