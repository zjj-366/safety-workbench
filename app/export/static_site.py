"""抓取/分析完成后自动重建「单文件网页版」离线 HTML。

开关：config.yaml → static_build
  enabled         是否开启自动重建（默认 true）
  output          输出文件路径（相对项目根目录）
  rebuild_always  无新增/更新时是否也重建（默认 false，避免无意义的写盘）

设计要点：
  - tools/build_static.py 不属于 app 包，按文件路径动态加载，服务无需把 tools 变成包；
  - 任何异常都吞掉并返回状态，绝不影响抓取主流程；
  - 同一时刻只重建一次（锁），手动触发与调度触发并发时互不打架。
"""
from __future__ import annotations

import importlib.util
import sys
import threading
from datetime import datetime
from pathlib import Path

from app.config import settings

_TOOL = Path(__file__).resolve().parent.parent.parent / "tools" / "build_static.py"
_builder = None
_lock = threading.Lock()


def _load_builder():
    """按需加载 tools/build_static.py（tools 不是包，按文件路径加载）。"""
    global _builder
    if _builder is not None:
        return _builder
    with _lock:
        if _builder is not None:
            return _builder
        if not _TOOL.exists():
            raise RuntimeError(f"找不到打包脚本：{_TOOL}")
        spec = importlib.util.spec_from_file_location("safety_build_static", _TOOL)
        if spec is None or spec.loader is None:  # pragma: no cover
            raise RuntimeError(f"无法加载 {_TOOL}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["safety_build_static"] = mod
        spec.loader.exec_module(mod)
        _builder = mod
        return mod


def build_static_if_enabled(changed: int = 0, force: bool = False) -> dict:
    """按配置决定是否重建离线网页版。

    changed = 本轮新增+更新条数；force=True 表示手动强制重建（忽略开关与 no-change 判定）。
    """
    if not force and not settings.get("static_build.enabled", False):
        return {"status": "disabled"}
    if not force and changed <= 0 and not settings.get("static_build.rebuild_always", False):
        return {"status": "skipped", "reason": "no-change"}
    try:
        mod = _load_builder()
        out = settings.static_output_path
        mod.build(settings.db_path, out)
        return {
            "status": "ok",
            "output": str(out),
            "size_mb": round(out.stat().st_size / 1e6, 2),
            "built_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    except Exception as e:
        return {"status": "error", "error": f"{type(e).__name__}: {e}"}


def log_result(res: dict, reason: str = "") -> None:
    """把重建结果打到服务日志（调度/手动抓取的收尾提示）。"""
    tag = f"[static]{(' ' + reason) if reason else ''}"
    if res.get("status") == "ok":
        print(f"{tag} 网页版已自动更新 → {res['output']} "
              f"（{res['size_mb']} MB · {res['built_at']}）", flush=True)
    elif res.get("status") == "error":
        print(f"{tag} 网页版重建失败: {res['error']}", flush=True)
