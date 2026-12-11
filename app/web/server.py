import os
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import init
from app.web.auth import get_web_config, require_session


def _add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: https:; "
        "style-src 'self' 'unsafe-inline'; script-src 'self'; "
        "connect-src 'self'; object-src 'none'; frame-ancestors 'none'"
    )
    return response


def create_app() -> FastAPI:
    from app.web.routes import router

    app = FastAPI(
        title="Telegram-115Bot Web Console",
        docs_url="/docs",
        redoc_url=None,
    )
    app.include_router(router, prefix="/api")

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        from app.web.services.dashboard import get_health

        health_data = get_health()
        unhealthy = [
            item["name"]
            for item in health_data["checks"]
            if item["status"] == "unavailable"
        ]
        return {
            "status": "degraded" if unhealthy else "ok",
            "unavailable": unhealthy,
            "checked_at": health_data["checked_at"],
        }

    @app.get("/api/brand.png", include_in_schema=False)
    async def brand_image():
        return FileResponse(Path(init.APP) / "images" / "neuter010.png")

    @app.get("/api/task-image", include_in_schema=False)
    async def task_image(request: Request):
        require_session(request)
        raw_path = request.query_params.get("path", "")
        if not raw_path:
            raise HTTPException(status_code=400, detail="缺少图片路径")

        allowed_roots = [
            Path(getattr(init, "POSTER_CACHE", init.TEMP)).resolve(),
            Path(init.TEMP).resolve(),
        ]
        image_path = Path(raw_path).resolve()
        if not any(
            image_path == root or root in image_path.parents
            for root in allowed_roots
        ):
            raise HTTPException(status_code=403, detail="图片路径不在本地封面目录中")
        if not image_path.is_file():
            filename = image_path.name
            for root in allowed_roots:
                candidates = list(root.glob(f"**/{filename}")) if root.is_dir() else []
                if candidates:
                    image_path = candidates[0].resolve()
                    break
            if not image_path.is_file():
                raise HTTPException(status_code=404, detail="本地封面不存在")
        if image_path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
            raise HTTPException(status_code=415, detail="不支持的图片类型")
        return FileResponse(image_path)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            host = request.headers.get("host")
            if origin:
                from urllib.parse import urlparse

                origin_host = urlparse(origin).netloc
                forwarded_host = request.headers.get("x-forwarded-host")
                if origin_host not in {host, forwarded_host}:
                    from fastapi.responses import JSONResponse

                    return _add_security_headers(
                        JSONResponse(
                            status_code=403,
                            content={"detail": "拒绝跨站修改请求"},
                        )
                    )
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return _add_security_headers(response)

    frontend_dir = Path(
        os.getenv(
            "WEB_DIST_DIR",
            str(Path(init.APP) / "web" / "dist"),
        )
    )
    if not frontend_dir.is_absolute():
        frontend_dir = Path.cwd() / frontend_dir

    if frontend_dir.exists():
        assets_dir = frontend_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_frontend(full_path: str):
            requested_file = frontend_dir / full_path
            if requested_file.is_file():
                return FileResponse(requested_file)
            return FileResponse(frontend_dir / "index.html")
    else:
        @app.get("/{full_path:path}", include_in_schema=False)
        async def frontend_not_built(full_path: str):
            from fastapi.responses import JSONResponse

            _ = full_path
            return JSONResponse(
                status_code=503,
                content={
                    "detail": (
                        "Web 前端尚未构建。开发时请运行 npm run dev；"
                        "生产镜像会自动构建静态资源。"
                    )
                },
            )

    return app


def _run_web_console() -> None:
    import uvicorn

    config = get_web_config()
    host = str(config.get("host", "0.0.0.0"))
    port = int(config.get("port", 8000))
    password = str(config.get("password", ""))
    if password == "change_this_password":
        init.logger.error(
            "Web 控制台未启用：请先修改 web_console.password，避免使用示例密码"
        )
        return

    init.logger.info(f"Web 控制台启动中: http://{host}:{port}")
    uvicorn.run(
        create_app(),
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
    )


def start_web_console_in_thread() -> None:
    config = get_web_config()
    if not bool(config.get("enable", False)):
        if init.logger:
            init.logger.info("Web 控制台未启用")
        return

    thread = threading.Thread(target=_run_web_console, daemon=True, name="web-console")
    thread.start()
