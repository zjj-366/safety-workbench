"""FastAPI 应用工厂：路由注册、静态资源、快照访问、启动钩子。"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from app.api import documents, exports, ledger, lookup, sources, static_site, stats, topics, trends
from app.config import settings
from app.db import init_db

WEB_DIR = Path(__file__).resolve().parent / "web"


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.get("app.name", "安全生产法规标准工作台"),
        version="1.0.0",
        description="安全生产法律法规、国家标准、行业标准的每日更新跟踪与动因分析工作台",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ---------- 路由 ----------
    app.include_router(stats.router)
    app.include_router(documents.router)
    app.include_router(topics.router)
    app.include_router(trends.router)
    app.include_router(ledger.router)
    app.include_router(sources.router)
    app.include_router(exports.router)
    app.include_router(static_site.router)
    app.include_router(lookup.router)

    # ---------- 访问令牌（可选）----------
    token = settings.get("app.access_token", "")
    if token:
        from fastapi import Request

        @app.middleware("http")
        async def check_token(request: Request, call_next):
            path = request.url.path
            if path.startswith(("/api", "/snapshot")) and not path.endswith("/health"):
                supplied = (request.headers.get("X-Access-Token")
                            or request.query_params.get("token"))
                if supplied != token:
                    return JSONResponse({"detail": "访问令牌无效"}, status_code=401)
            return await call_next(request)

    # ---------- 首页 ----------
    @app.get("/", response_class=HTMLResponse)
    def index():
        f = WEB_DIR / "index.html"
        if not f.exists():
            return HTMLResponse("<h1>前端文件缺失</h1>", status_code=500)
        return HTMLResponse(f.read_text(encoding="utf-8"))

    @app.get("/favicon.ico")
    def favicon():
        f = WEB_DIR / "favicon.ico"
        if f.exists():
            return FileResponse(str(f))
        return JSONResponse({}, status_code=204)

    # ---------- 原文快照（只读、防目录穿越）----------
    @app.get("/snapshot/{rel_path:path}")
    def get_snapshot(rel_path: str):
        base = settings.snapshot_dir.resolve()
        target = (base / rel_path).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            raise HTTPException(403, "非法路径")
        if not target.exists() or not target.is_file():
            raise HTTPException(404, "快照不存在")
        media = "text/plain; charset=utf-8" if target.suffix != ".html" else "text/html; charset=utf-8"
        return FileResponse(str(target), media_type=media)

    @app.get("/api/health")
    def health():
        return {"ok": True, "app": settings.get("app.name")}

    # ---------- 启动钩子 ----------
    @app.on_event("startup")
    def _startup():
        init_db()
        if settings.get("scheduler.enabled", True):
            from app.scheduler.lightweight import start_scheduler
            start_scheduler()

    @app.on_event("shutdown")
    def _shutdown():
        from app.scheduler.lightweight import stop_scheduler
        stop_scheduler()

    return app


app = create_app()
