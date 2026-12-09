"""配置加载：config.yaml + 环境变量覆盖。"""
from __future__ import annotations

import os
import copy
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

ROOT = Path(__file__).resolve().parent.parent

_DEFAULTS: dict[str, Any] = {
    "app": {"name": "安全生产法律法规标准工作台", "host": "0.0.0.0", "port": 8000, "access_token": ""},
    "database": {"path": "data/app.db"},
    "storage": {"snapshot_dir": "data/snapshots", "export_dir": "data/exports"},
    "fetch": {
        "max_pages": 3, "page_size": 25, "retries": 3, "timeout": 30,
        "detail_limit": 40, "save_snapshot": True, "fail_threshold": 3,
    },
    "scheduler": {
        "enabled": True, "daily_at": "07:30", "run_on_startup": True,
        "startup_delay": 20, "poll_interval": 60,
        # 打开页面时：距上次抓取超过 refresh_stale_hours 小时 → 后台静默补抓一次
        "refresh_on_visit": True, "refresh_stale_hours": 6,
    },
    "analysis": {"relevance_threshold": 2, "auto_analyze": True, "trend_keep_days": 180},
    "static_build": {
        # 每次抓取/分析完成后，自动重建「单文件网页版」离线 HTML
        "enabled": True,
        "output": "安全生产法规标准工作台_网页版.html",
        # 无新增/更新时是否也重建（true = 每天刷新一次快照时间）
        "rebuild_always": False,
    },
    "ai": {
        "enabled": True, "base_url": "", "api_key": "", "model": "",
        "timeout": 60, "max_items_per_run": 20,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Settings:
    def __init__(self, config_path: Path | None = None):
        self.root = ROOT
        self.config_path = config_path or (ROOT / "config.yaml")
        raw: dict = {}
        if self.config_path.exists() and yaml is not None:
            try:
                raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
            except Exception:
                raw = {}
        self.data = _deep_merge(_DEFAULTS, raw)
        self._apply_env()
        self._ensure_dirs()

    # ---------- 环境变量覆盖：AI__API_KEY / DATABASE__PATH ----------
    def _apply_env(self) -> None:
        for section, values in list(self.data.items()):
            if not isinstance(values, dict):
                continue
            for key in list(values.keys()):
                env_name = f"{section.upper()}__{key.upper()}"
                if env_name in os.environ:
                    val: Any = os.environ[env_name]
                    cur = values[key]
                    if isinstance(cur, bool):
                        val = str(val).lower() in ("1", "true", "yes", "on")
                    elif isinstance(cur, int):
                        try:
                            val = int(val)
                        except ValueError:
                            continue
                    values[key] = val

    def _ensure_dirs(self) -> None:
        for d in (self.db_path.parent, self.snapshot_dir, self.export_dir):
            d.mkdir(parents=True, exist_ok=True)

    # ---------- 访问器 ----------
    def get(self, path: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def _resolve(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else (self.root / p)

    @property
    def db_path(self) -> Path:
        return self._resolve(self.get("database.path", "data/app.db"))

    @property
    def snapshot_dir(self) -> Path:
        return self._resolve(self.get("storage.snapshot_dir", "data/snapshots"))

    @property
    def export_dir(self) -> Path:
        return self._resolve(self.get("storage.export_dir", "data/exports"))

    @property
    def static_output_path(self) -> Path:
        """单文件网页版（离线 HTML）的输出路径。"""
        return self._resolve(self.get("static_build.output", "安全生产法规标准工作台_网页版.html"))

    @property
    def ai_configured(self) -> bool:
        """AI 是否真正可用（需同时具备 base_url / api_key / model）。"""
        return bool(
            self.get("ai.enabled", True)
            and self.get("ai.base_url")
            and self.get("ai.api_key")
            and self.get("ai.model")
        )


settings = Settings()
