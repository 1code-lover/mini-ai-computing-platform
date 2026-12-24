from __future__ import annotations

import logging
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import cluster, system, tasks
from .config import Settings
from .db import is_sqlite_lock_error
from .errors import AppError
from .executor import TaskExecutor
from .service import TaskService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, executor: TaskExecutor | None = None) -> FastAPI:
    resolved_settings = settings or Settings.from_env()
    service = TaskService(resolved_settings, executor)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        service.startup()
        yield
        service.shutdown()

    app = FastAPI(
        title="Mini AI Computing Platform API",
        description="GPU 任务管理、事务调度、模拟生命周期与集群资源账本 API",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.service = service
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.cors_origins),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"loc": list(err.get("loc", [])), "msg": err.get("msg"), "type": err.get("type")}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {"code": "VALIDATION_ERROR", "message": "请求参数校验失败。", "details": details}
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return JSONResponse(
            status_code=exc.status_code, content={"error": {"code": "HTTP_ERROR", "message": message}}
        )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    @app.exception_handler(sqlite3.OperationalError)
    async def sqlite_error_handler(_: Request, exc: sqlite3.OperationalError) -> JSONResponse:
        if is_sqlite_lock_error(exc):
            logger.warning("SQLite lock contention: %s", exc)
            return JSONResponse(
                status_code=503,
                content={
                    "error": {
                        "code": "DATABASE_BUSY",
                        "message": "数据库暂时繁忙，请稍后重试。",
                        "details": None,
                    }
                },
            )
        logger.exception("Unexpected SQLite operational error", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "DATABASE_ERROR", "message": "数据库操作失败。", "details": None}},
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled application error", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": "服务器内部错误。", "details": None}},
        )

    app.include_router(system.router)
    app.include_router(cluster.router)
    app.include_router(tasks.router)

    static_dir: Path = resolved_settings.static_dir.resolve()
    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        if static_dir.is_dir():
            candidate = (static_dir / full_path).resolve()
            if candidate.is_relative_to(static_dir) and candidate.is_file():
                return FileResponse(candidate)
            index_file = static_dir / "index.html"
            if index_file.is_file():
                return FileResponse(index_file)
        return JSONResponse(
            {
                "service": "mini-ai-computing-platform",
                "message": "后端运行正常；前端尚未构建。请构建 frontend/dist，或打开 /docs 调试 API。",
                "docs": "/docs",
            }
        )

    return app


app = create_app()
