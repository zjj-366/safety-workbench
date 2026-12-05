"""每日抓取任务编排。"""
from __future__ import annotations

from datetime import datetime

from app.analysis.engine import analyze_pending
from app.analysis.trend import rebuild_trends
from app.db import get_setting, set_setting
from app.export.static_site import build_static_if_enabled, log_result
from app.pipeline.runner import run_all


def daily_job(analyze: bool = True) -> dict:
    """每日任务：抓取 → 分析 → 趋势汇总。"""
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[scheduler] 每日任务开始 {started}", flush=True)

    result = run_all(analyze=analyze)
    if result.get("status") == "busy":
        print("[scheduler] 已有抓取任务在运行，跳过本次", flush=True)
        return result

    # 补分析（历史未分析文档）
    try:
        pend = analyze_pending(limit=200)
        if pend["ok"]:
            print(f"[scheduler] 补充分析 {pend['ok']} 条", flush=True)
    except Exception as e:
        print(f"[scheduler] 补充分析失败: {e}", flush=True)

    # 趋势汇总
    try:
        tr = rebuild_trends()
        print(f"[scheduler] 趋势汇总完成 {tr}", flush=True)
    except Exception as e:
        print(f"[scheduler] 趋势汇总失败: {e}", flush=True)

    # 自动重建「单文件网页版」离线 HTML，让离线版跟着一起更新
    try:
        changed = int(result.get("new", 0) or 0) + int(result.get("updated", 0) or 0)
        log_result(build_static_if_enabled(changed), reason="每日任务")
    except Exception as e:
        print(f"[scheduler] 网页版重建失败: {e}", flush=True)

    set_setting("last_fetch_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print(f"[scheduler] 每日任务结束，新增 {result.get('new', 0)} 条", flush=True)
    return result
