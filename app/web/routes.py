import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

import init
from app.web.auth import (
    clear_session_cookie,
    clear_login_failures,
    get_session_user,
    login_is_rate_limited,
    record_login_failure,
    require_session,
    set_session_cookie,
    validate_credentials,
)
from app.web.services.dashboard import (
    get_dashboard_summary,
    get_health,
    get_logs,
    get_subscriptions,
    get_tasks,
    get_task_detail,
)
from app.web.services.operations import (
    _record_audit,
    get_operation,
    get_recent_operations,
    get_audit_logs,
    start_subscription,
    update_tasks,
)
from app.web.services.config_center import (
    get_config_schema,
    preview_config_changes,
    save_config_changes,
)
from app.web.services.telegram_session import (
    TelegramSessionError,
    cancel_telegram_session,
    check_telegram_session,
    get_telegram_session_status,
    start_telegram_session,
    submit_telegram_code,
    submit_telegram_password,
)
from app.web.services.sehua_data import (
    build_sehua_export_filename,
    export_content_disposition,
    get_sehua_data,
    get_sehua_filter_options,
    iter_sehua_magnets,
    send_sehua_export_to_telegram,
)
from app.web.services.strm_sync import (
    cancel_sync_job,
    get_recent_sync_jobs,
    get_sync_directories,
    start_sync_job,
)

router = APIRouter()


class LoginRequest(BaseModel):
    username: str
    password: str


class TaskActionRequest(BaseModel):
    action: Literal["retry", "ignore", "archive"]
    magnets: list[str] | None = Field(default=None, min_length=1, max_length=1000)


class ConfigChangeRequest(BaseModel):
    changes: dict[str, object]


class TelegramSessionStartRequest(BaseModel):
    phone: str = Field(min_length=8, max_length=32)
    replace: bool = False


class TelegramSessionStepRequest(BaseModel):
    request_id: str = Field(min_length=32, max_length=64)
    secret: str = Field(min_length=1, max_length=256)


class TelegramSessionCancelRequest(BaseModel):
    request_id: str = Field(min_length=32, max_length=64)


class SehuaExportRequest(BaseModel):
    section_name: str = Field(default="", max_length=200)
    movie_type: str = Field(default="", max_length=100)
    title: str = Field(default="", max_length=200)
    date_from: str = Field(default="", pattern=r"^(?:\d{4}-\d{2}-\d{2})?$")
    date_to: str = Field(default="", pattern=r"^(?:\d{4}-\d{2}-\d{2})?$")


class StrmSyncStartRequest(BaseModel):
    directory: str = Field(min_length=1, max_length=1000)
    mode: Literal["incremental", "rebuild"] = "incremental"


@router.get("/auth/session")
def get_session(request: Request):
    from app.version import get_version

    username = get_session_user(request)
    return {
        "authenticated": username is not None,
        "username": username,
        "version": get_version(),
    }


@router.post("/auth/login")
def login(payload: LoginRequest, response: Response, request: Request):
    client_id = request.client.host if request.client else "unknown"
    if login_is_rate_limited(client_id):
        return JSONResponse(
            status_code=429,
            content={"detail": "登录失败次数过多，请稍后再试"},
        )
    if not validate_credentials(payload.username, payload.password):
        record_login_failure(client_id)
        return JSONResponse(
            status_code=401,
            content={"detail": "用户名或密码错误，也可能仍在使用示例密码"},
        )
    clear_login_failures(client_id)
    forwarded_scheme = request.headers.get("x-forwarded-proto", "")
    set_session_cookie(
        response,
        payload.username,
        secure=forwarded_scheme == "https" or request.url.scheme == "https",
    )
    return {"authenticated": True, "username": payload.username}


@router.post("/auth/logout")
def logout(response: Response, _: str = Depends(require_session)):
    clear_session_cookie(response)
    return {"authenticated": False}


@router.get("/strm-sync/directories")
def strm_sync_directories(_: str = Depends(require_session)):
    return {
        "items": get_sync_directories(),
        "strm_mode": str(init.bot_config.get("strm_mode", "disable")),
    }


@router.get("/strm-sync/jobs")
def strm_sync_jobs(_: str = Depends(require_session)):
    return {"items": get_recent_sync_jobs()}


@router.post("/strm-sync/jobs")
def start_strm_sync(
    payload: StrmSyncStartRequest,
    username: str = Depends(require_session),
):
    try:
        job = start_sync_job(
            username,
            payload.directory,
            payload.mode,
            source="web",
        )
    except (RuntimeError, ValueError) as error:
        return JSONResponse(status_code=409, content={"detail": str(error)})
    _record_audit(
        username,
        "strm_sync.start",
        payload.directory,
        "started",
        {"job_id": job["id"], "mode": payload.mode},
    )
    return job


@router.post("/strm-sync/jobs/{job_id}/cancel")
def cancel_strm_sync(
    job_id: str,
    username: str = Depends(require_session),
):
    try:
        job = cancel_sync_job(job_id)
    except ValueError as error:
        return JSONResponse(status_code=404, content={"detail": str(error)})
    _record_audit(
        username,
        "strm_sync.cancel",
        job["directory"],
        "requested",
        {"job_id": job_id},
    )
    return job


@router.get("/dashboard/summary")
def dashboard_summary(
    days: int = Query(30, ge=0, le=3650),
    bucket: Literal["day", "week", "month"] = "day",
    _: str = Depends(require_session),
):
    return get_dashboard_summary(days, bucket)


@router.get("/tasks")
def tasks(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Literal["all", "pending", "manual", "ignored", "archived"] = "all",
    keyword: str = Query("", max_length=200),
    _: str = Depends(require_session),
):
    return get_tasks(page, page_size, status, keyword)


@router.get("/tasks/detail")
def task_detail(
    magnet: str = Query(..., min_length=1, max_length=4096),
    _: str = Depends(require_session),
):
    result = get_task_detail(magnet)
    if not result:
        return JSONResponse(status_code=404, content={"detail": "任务不存在"})
    return result


@router.post("/tasks/actions")
def task_actions(
    payload: TaskActionRequest,
    username: str = Depends(require_session),
):
    return update_tasks(username, payload.action, payload.magnets)


@router.get("/sehua-data/filters")
def sehua_data_filters(_: str = Depends(require_session)):
    return get_sehua_filter_options()


@router.get("/sehua-data")
def sehua_data_list(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    cursor: int | None = Query(None, ge=1),
    section_name: str = Query("", max_length=200),
    movie_type: str = Query("", max_length=100),
    title: str = Query("", max_length=200),
    date_from: str = Query("", pattern=r"^(?:\d{4}-\d{2}-\d{2})?$"),
    date_to: str = Query("", pattern=r"^(?:\d{4}-\d{2}-\d{2})?$"),
    _: str = Depends(require_session),
):
    if date_from and date_to and date_from > date_to:
        return JSONResponse(status_code=422, content={"detail": "开始日期不能晚于结束日期"})
    return get_sehua_data(
        page_size=page_size,
        page=page,
        cursor=cursor,
        section_name=section_name,
        movie_type=movie_type,
        title=title,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/sehua-data/export")
def sehua_data_export(
    section_name: str = Query("", max_length=200),
    movie_type: str = Query("", max_length=100),
    title: str = Query("", max_length=200),
    date_from: str = Query("", pattern=r"^(?:\d{4}-\d{2}-\d{2})?$"),
    date_to: str = Query("", pattern=r"^(?:\d{4}-\d{2}-\d{2})?$"),
    _: str = Depends(require_session),
):
    if date_from and date_to and date_from > date_to:
        return JSONResponse(status_code=422, content={"detail": "开始日期不能晚于结束日期"})
    filename = build_sehua_export_filename(
        section_name=section_name,
        movie_type=movie_type,
        title=title,
        date_from=date_from,
        date_to=date_to,
    )
    return StreamingResponse(
        iter_sehua_magnets(
            section_name=section_name,
            movie_type=movie_type,
            title=title,
            date_from=date_from,
            date_to=date_to,
        ),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": export_content_disposition(filename)},
    )


@router.post("/sehua-data/export/telegram")
async def sehua_data_export_telegram(
    payload: SehuaExportRequest,
    username: str = Depends(require_session),
):
    if payload.date_from and payload.date_to and payload.date_from > payload.date_to:
        return JSONResponse(status_code=422, content={"detail": "开始日期不能晚于结束日期"})
    try:
        result = await send_sehua_export_to_telegram(**payload.model_dump())
        _record_audit(
            username,
            "sehua.export.telegram",
            result["filename"],
            "sent",
            {"size": result["size"], **payload.model_dump()},
        )
        return result
    except ValueError as error:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(error)) from error
    except RuntimeError as error:
        from fastapi import HTTPException

        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/subscriptions")
def subscriptions(_: str = Depends(require_session)):
    return {"items": get_subscriptions()}


@router.post("/subscriptions/{source_id}/run")
def run_subscription(
    source_id: Literal["av_daily", "sehua", "javbus", "t66y"],
    username: str = Depends(require_session),
):
    try:
        return start_subscription(username, source_id)
    except RuntimeError as error:
        from fastapi import HTTPException

        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/operations")
def operations(_: str = Depends(require_session)):
    return {"items": get_recent_operations()}


@router.get("/audit")
def audit(
    limit: int = Query(100, ge=1, le=500),
    _: str = Depends(require_session),
):
    return {"items": get_audit_logs(limit)}

@router.get("/operations/{operation_id}")
def operation(
    operation_id: str,
    _: str = Depends(require_session),
):
    result = get_operation(operation_id)
    if result is None:
        return JSONResponse(status_code=404, content={"detail": "操作不存在"})
    return result


@router.get("/health")
def health(_: str = Depends(require_session)):
    return get_health()


@router.get("/config")
def config(_: str = Depends(require_session)):
    return get_config_schema()


@router.post("/config/preview")
def config_preview(
    payload: ConfigChangeRequest,
    _: str = Depends(require_session),
):
    try:
        return preview_config_changes(payload.changes)
    except ValueError as error:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/config/save")
def config_save(
    payload: ConfigChangeRequest,
    username: str = Depends(require_session),
):
    try:
        return save_config_changes(username, payload.changes)
    except (ValueError, OSError) as error:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(error)) from error


def _telegram_session_error(error: TelegramSessionError):
    from fastapi import HTTPException

    raise HTTPException(status_code=error.status_code, detail=str(error)) from error


def _record_telegram_session_audit(
    username: str,
    action: str,
    result: str,
    detail: dict[str, object] | None = None,
) -> None:
    try:
        _record_audit(
            username,
            action,
            "user_session.session",
            result,
            detail,
        )
    except (sqlite3.Error, OSError) as error:
        if init.logger is not None:
            init.logger.warning(f"Telegram Session 审计写入失败: {error}")


@router.get("/telegram-session")
async def telegram_session_status(username: str = Depends(require_session)):
    return await get_telegram_session_status(username)


@router.post("/telegram-session/start")
async def telegram_session_start(
    payload: TelegramSessionStartRequest,
    username: str = Depends(require_session),
):
    try:
        result = await start_telegram_session(
            username, payload.phone, payload.replace
        )
        _record_telegram_session_audit(
            username,
            "telegram_session.start",
            "pending",
            {"phone_masked": result["phone_masked"]},
        )
        return result
    except TelegramSessionError as error:
        _telegram_session_error(error)


@router.post("/telegram-session/check")
async def telegram_session_check(username: str = Depends(require_session)):
    try:
        result = await check_telegram_session(force=True)
        _record_telegram_session_audit(
            username,
            "telegram_session.check",
            result["state"],
            {
                "detail": result.get("detail"),
                "account_username": (result.get("account") or {}).get("username"),
            },
        )
        return result
    except TelegramSessionError as error:
        _telegram_session_error(error)


@router.post("/telegram-session/code")
async def telegram_session_code(
    payload: TelegramSessionStepRequest,
    username: str = Depends(require_session),
):
    try:
        result = await submit_telegram_code(
            username, payload.request_id, payload.secret
        )
        if result["state"] == "completed":
            _record_telegram_session_audit(
                username,
                "telegram_session.complete",
                "completed",
                {"phone_masked": result["phone_masked"]},
            )
        return result
    except TelegramSessionError as error:
        _telegram_session_error(error)


@router.post("/telegram-session/password")
async def telegram_session_password(
    payload: TelegramSessionStepRequest,
    username: str = Depends(require_session),
):
    try:
        result = await submit_telegram_password(
            username, payload.request_id, payload.secret
        )
        _record_telegram_session_audit(
            username,
            "telegram_session.complete",
            "completed",
            {"phone_masked": result["phone_masked"]},
        )
        return result
    except TelegramSessionError as error:
        _telegram_session_error(error)


@router.post("/telegram-session/cancel")
async def telegram_session_cancel(
    payload: TelegramSessionCancelRequest,
    username: str = Depends(require_session),
):
    try:
        result = await cancel_telegram_session(username, payload.request_id)
        _record_telegram_session_audit(
            username,
            "telegram_session.cancel",
            "cancelled",
        )
        return result
    except TelegramSessionError as error:
        _telegram_session_error(error)


@router.get("/logs")
def logs(
    level: Literal["all", "debug", "info", "warning", "error", "critical"] = "all",
    limit: int = Query(300, ge=10, le=1000),
    _: str = Depends(require_session),
):
    return get_logs(level, limit)
