"""统一启动入口：启动 FastAPI（内置 uvicorn）+ 调度器（由 app 启动钩子拉起）。

使用方式：
    python run.py                      # 按 config.yaml 的 host/port 启动
    python run.py --host 0.0.0.0 --port 8080
    python run.py --no-scheduler       # 仅启动 Web，不启用定时抓取
    python run.py --once               # 只跑一次「抓取→分析→重建网页版」然后退出（配合 cron / 计划任务 / CI）
    python run.py --reload             # 开发热重载

也可直接用 uvicorn：
    uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import argparse
import os
import sys

# 必须在导入 app.config（settings 单例在导入时即加载）之前设置环境变量，
# 否则 --no-scheduler 这类开关不会生效。
if "--no-scheduler" in sys.argv or os.environ.get("SCHEDULER__ENABLED", "").lower() in (
    "0", "false", "no", "off"):
    os.environ["SCHEDULER__ENABLED"] = "false"

import uvicorn  # noqa: E402
from app.config import settings  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="安全生产法规标准每日更新工作台")
    parser.add_argument("--host", default=None, help="监听地址（覆盖 config.yaml）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（覆盖 config.yaml）")
    parser.add_argument("--reload", action="store_true", help="开发热重载")
    parser.add_argument("--no-scheduler", action="store_true", help="关闭内置定时调度器")
    parser.add_argument("--once", action="store_true",
                        help="一次性执行「抓取→分析→趋势→重建网页版」后立即退出，不启动 Web")
    parser.add_argument("--workers", type=int, default=1, help="工作进程数（reload 时忽略）")
    args = parser.parse_args()

    if args.no_scheduler:
        os.environ["SCHEDULER__ENABLED"] = "false"

    if args.once:
        # 无需常驻服务：适合 cron / Windows 计划任务 / GitHub Actions 每天定时调用
        from app.db import init_db
        from app.scheduler.jobs import daily_job
        init_db()
        r = daily_job()
        print(f"[run] 一次性任务完成：新增 {r.get('new', 0)} 条 · 更新 {r.get('updated', 0)} 条",
              flush=True)
        return

    host = args.host or settings.get("app.host", "0.0.0.0")
    port = args.port or int(settings.get("app.port", 8000))

    scheduler_on = settings.get("scheduler.enabled", True)
    print(f"[run] 启动工作台：http://{host}:{port}  (scheduler.enabled={scheduler_on})")
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=args.reload,
        workers=1 if (args.reload or args.workers < 1) else args.workers,
        log_level="info",
        access_log=not args.reload,
    )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
