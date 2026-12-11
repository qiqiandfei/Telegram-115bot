import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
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

router = APIRouter()


class LoginRequest(BaseModel):
    username: str
    password: str


class TaskActionRequest(BaseModel):
    action: Literal["retry", "ignore"]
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
    status: Literal["all", "pending", "manual", "ignored"] = "all",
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
