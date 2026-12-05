"""自研轻量调度线程（不依赖 apscheduler，Windows/Linux 通用）。

功能：
  - 启动后延迟执行一次抓取（run_on_startup）
  - 每日固定时刻执行（daily_at，本地时区）
  - 支持手动触发（由 API 层直接起线程）
  - 幂等：同一天不重复执行
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta

from app.config import settings
from app.db import get_setting, set_setting

_stop_event = threading.Event()
_thread: threading.Thread | None = None


def _parse_hhmm(s: str) -> tuple[int, int]:
    try:
        h, m = str(s).split(":")
        return int(h) % 24, int(m) % 60
    except Exception:
        return 7, 30


def _seconds_until_next(hour: int, minute: int) -> float:
    """距离下一个 hour:minute 的秒数。"""
    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def _loop() -> None:
    from app.scheduler.jobs import daily_job

    hour, minute = _parse_hhmm(settings.get("scheduler.daily_at", "07:30"))
    poll = int(settings.get("scheduler.poll_interval", 60))

    # ---- 启动即抓一次 ----
    if settings.get("scheduler.run_on_startup", True):
        delay = int(settings.get("scheduler.startup_delay", 20))
        if _stop_event.wait(delay):
            return
        last_run = get_setting("last_fetch_at", "")
        today = datetime.now().strftime("%Y-%m-%d")
        # 当天已抓过则不重复
        if not last_run.startswith(today):
            print("[scheduler] 启动抓取开始", flush=True)
            try:
                daily_job()
            except Exception as e:
                print(f"[scheduler] 启动抓取失败: {e}", flush=True)
        else:
            print(f"[scheduler] 今日已抓取过（{last_run}），跳过启动抓取", flush=True)

    # ---- 每日定时 ----
    while not _stop_event.is_set():
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        last_run = get_setting("last_fetch_at", "")

        due = (now.hour > hour) or (now.hour == hour and now.minute >= minute)
        if due and not last_run.startswith(today):
            print(f"[scheduler] 到达每日执行时间 {hour:02d}:{minute:02d}", flush=True)
            try:
                daily_job()
            except Exception as e:
                print(f"[scheduler] 每日任务失败: {e}", flush=True)
            # 失败也推进时间戳，避免每分钟重试刷屏
            if not get_setting("last_fetch_at", "").startswith(today):
                set_setting("last_fetch_at", now.strftime("%Y-%m-%d %H:%M:%S"))

        _stop_event.wait(poll)


def start_scheduler() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop_event.clear()
    _thread = threading.Thread(target=_loop, name="daily-scheduler", daemon=True)
    _thread.start()
    print(f"[scheduler] 已启动，每日 {settings.get('scheduler.daily_at')} 执行", flush=True)


def stop_scheduler() -> None:
    _stop_event.set()


def is_running() -> bool:
    return bool(_thread and _thread.is_alive())
