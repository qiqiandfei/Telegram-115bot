import asyncio
import json
import sqlite3
from pathlib import Path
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
    _match_log_level,
    _match_log_module,
    get_115_overview,
    get_dashboard_summary,
    get_health,
    get_log_alerts,
    get_logs,
    get_subscriptions,
    get_tasks,
    get_task_detail,
    update_115_token,
)
from app.web.security import redact_text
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
    test_strategy_rules,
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
from app.web.services.media_vault import (
    build_share_text,
    delete_media_vault_entry,
    delete_media_vault_item,
    get_media_vault,
    get_media_vault_filters,
    record_media_vault_entry,
    refresh_media_vault_tmdb,
    send_media_share_to_telegram,
    update_media_vault_note,
)
from app.web.services.media_tools import (
    apply_series_organize,
    get_quick_submit_categories,
    list_pending_series_reviews,
    preview_series_organize,
    submit_quick_offline,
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


class StrategyTestRequest(BaseModel):
    section_name: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=500)
    has_heat: bool = False
    has_reward: bool = False
    rules: list[dict[str, object]] | None = None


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


class MediaVaultCreateRequest(BaseModel):
    media_type: Literal["movie", "series"] = "movie"
    title: str = Field(min_length=1, max_length=300)
    download_url: str = Field(min_length=5, max_length=4000)
    save_path: str = Field(default="", max_length=1000)
    category_name: str = Field(default="", max_length=100)
    year: str = Field(default="", max_length=10)
    season: int | None = Field(default=None, ge=1, le=99)
    episode_label: str = Field(default="", max_length=100)
    quality: str = Field(default="", max_length=100)
    size: str = Field(default="", max_length=60)


class MediaVaultNoteRequest(BaseModel):
    note: str = Field(default="", max_length=500)


class MediaVaultShareRequest(BaseModel):
    media_ids: list[int] = Field(min_length=1, max_length=200)


class QuickOfflineSubmitRequest(BaseModel):
    links: list[str] = Field(min_length=1, max_length=200)
    save_path: str = Field(min_length=1, max_length=1000)
    media_type: Literal["movie", "series"] = "movie"
    season: int | None = Field(default=None, ge=1, le=99)
    title: str = Field(default="", max_length=300)


class SeriesOrganizePreviewRequest(BaseModel):
    source_path: str = Field(min_length=1, max_length=1000)
    save_path: str = Field(min_length=1, max_length=1000)
    series_name: str = Field(default="", max_length=300)
    season: int = Field(default=1, ge=1, le=99)
    episode_overrides: list[str] | None = None
    filenames: list[str] | None = None


class SeriesOrganizeApplyRequest(BaseModel):
    source_path: str = Field(min_length=1, max_length=1000)
    save_path: str = Field(min_length=1, max_length=1000)
    series_name: str = Field(min_length=1, max_length=300)
    season: int = Field(default=1, ge=1, le=99)
    files: list[str] = Field(min_length=1, max_length=500)
    episodes: list[str] = Field(min_length=1, max_length=500)
    task_id: str | None = None
    download_url: str = Field(default="", max_length=4000)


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


class Update115TokenRequest(BaseModel):
    access_token: str = Field(..., min_length=1, max_length=4096)
    refresh_token: str = Field(..., min_length=1, max_length=4096)
    verify: bool = True


@router.get("/dashboard/115-overview")
def dashboard_115_overview(
    refresh: bool = Query(False),
    _: str = Depends(require_session),
):
    return get_115_overview(force_refresh=refresh)


@router.post("/dashboard/115-token")
def dashboard_update_115_token(
    payload: Update115TokenRequest,
    _: str = Depends(require_session),
):
    result = update_115_token(
        payload.access_token,
        payload.refresh_token,
        verify=payload.verify,
    )
    if not result.get("ok"):
        return JSONResponse(status_code=400, content={"detail": result.get("message", "更新失败"), **result})
    return result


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


@router.post("/config/strategy/test")
def config_strategy_test(
    payload: StrategyTestRequest,
    _: str = Depends(require_session),
):
    return test_strategy_rules(
        section_name=payload.section_name,
        title=payload.title,
        has_heat=payload.has_heat,
        has_reward=payload.has_reward,
        rules=payload.rules,
    )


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
    level: Literal["all", "warn_error", "debug", "info", "warning", "error", "critical"] = "all",
    limit: int = Query(300, ge=10, le=1000),
    keyword: str = Query("", max_length=200),
    module: Literal["all", "sehua", "strm", "offline", "115", "web"] = "all",
    _: str = Depends(require_session),
):
    return get_logs(level, limit, keyword=keyword, module=module)


@router.get("/logs/alerts")
def log_alerts(
    hours: int = Query(24, ge=1, le=168),
    limit: int = Query(12, ge=1, le=50),
    _: str = Depends(require_session),
):
    return get_log_alerts(hours=hours, limit=limit)


@router.get("/logs/stream")
async def logs_stream(
    request: Request,
    level: Literal["all", "warn_error", "debug", "info", "warning", "error", "critical"] = "all",
    keyword: str = Query("", max_length=200),
    module: Literal["all", "sehua", "strm", "offline", "115", "web"] = "all",
    _: str = Depends(require_session),
):
    log_path = Path(init.CONFIG) / "115bot.log"
    keyword_clean = keyword.strip().lower()

    async def event_generator():
        offset = log_path.stat().st_size if log_path.is_file() else 0
        yield f"event: ready\ndata: {json.dumps({'size': offset})}\n\n"
        while not await request.is_disconnected():
            await asyncio.sleep(1.0)
            if not log_path.is_file():
                continue
            stat = log_path.stat()
            if stat.st_size < offset:
                offset = 0
            if stat.st_size == offset:
                continue
            with log_path.open("rb") as file:
                file.seek(offset)
                chunk = file.read(min(stat.st_size - offset, 256 * 1024))
                offset = file.tell()
            new_lines = []
            for raw_line in chunk.decode("utf-8", errors="replace").splitlines():
                if not raw_line.strip():
                    continue
                redacted = redact_text(raw_line)
                if not _match_log_level(redacted, level):
                    continue
                if not _match_log_module(redacted, module):
                    continue
                if keyword_clean and keyword_clean not in redacted.lower():
                    continue
                new_lines.append(redacted)
            if new_lines:
                payload = {
                    "lines": new_lines,
                    "size": stat.st_size,
                }
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/media-vault/filters")
def media_vault_filters(_: str = Depends(require_session)):
    return get_media_vault_filters()


@router.get("/media-vault")
def media_vault_list(
    page: int = Query(1, ge=1, le=1000),
    page_size: int = Query(20, ge=1, le=100),
    media_type: Literal["all", "movie", "series"] = "all",
    category_name: str = Query("", max_length=100),
    year: str = Query("", max_length=10),
    keyword: str = Query("", max_length=200),
    _: str = Depends(require_session),
):
    return get_media_vault(
        page=page,
        page_size=page_size,
        media_type=media_type,
        category_name=category_name,
        year=year,
        keyword=keyword,
    )


@router.post("/media-vault/items")
def media_vault_create(
    payload: MediaVaultCreateRequest,
    username: str = Depends(require_session),
):
    from app.utils.cover_capture import fetch_tmdb_rich_metadata

    meta = fetch_tmdb_rich_metadata(
        payload.media_type,
        payload.title,
        year=payload.year or None,
    )
    media_id = record_media_vault_entry(
        media_type=payload.media_type,
        title=payload.title,
        original_title=meta["original_title"],
        tmdb_id=meta["tmdb_id"],
        year=payload.year or meta["year"],
        release_date=meta["release_date"],
        country=meta["country"],
        actors=meta["actors"],
        genres=meta["genres"],
        poster_url=meta["post_url"],
        rating=meta["rating"],
        overview=meta["overview"],
        download_url=payload.download_url,
        save_path=payload.save_path,
        category_name=payload.category_name,
        season=payload.season,
        episode_label=payload.episode_label,
        quality=payload.quality,
        size=payload.size,
        source="web",
    )
    _record_audit(username, "media_vault.create", payload.title, "completed", {"media_id": media_id})
    return {"media_id": media_id}


@router.post("/media-vault/{media_id}/refresh-tmdb")
def media_vault_refresh_tmdb(
    media_id: int,
    _: str = Depends(require_session),
):
    updated = refresh_media_vault_tmdb(media_id)
    if updated is None:
        return JSONResponse(status_code=404, content={"detail": "记录不存在"})
    return updated


@router.patch("/media-vault/{media_id}/note")
def media_vault_update_note(
    media_id: int,
    payload: MediaVaultNoteRequest,
    _: str = Depends(require_session),
):
    ok = update_media_vault_note(media_id, payload.note)
    if not ok:
        return JSONResponse(status_code=404, content={"detail": "记录不存在"})
    return {"updated": True}


@router.delete("/media-vault/{media_id}")
def media_vault_delete(
    media_id: int,
    username: str = Depends(require_session),
):
    ok = delete_media_vault_entry(media_id)
    if not ok:
        return JSONResponse(status_code=404, content={"detail": "记录不存在"})
    _record_audit(username, "media_vault.delete", str(media_id), "completed")
    return {"deleted": True}


@router.delete("/media-vault/items/{item_id}")
def media_vault_delete_item(
    item_id: int,
    username: str = Depends(require_session),
):
    ok = delete_media_vault_item(item_id)
    if not ok:
        return JSONResponse(status_code=404, content={"detail": "资源链接不存在"})
    _record_audit(username, "media_vault.delete_item", str(item_id), "completed")
    return {"deleted": True}


@router.post("/media-vault/share-text")
def media_vault_share_text(
    payload: MediaVaultShareRequest,
    _: str = Depends(require_session),
):
    return {"text": build_share_text(payload.media_ids)}


@router.post("/media-vault/share/telegram")
def media_vault_share_telegram(
    payload: MediaVaultShareRequest,
    username: str = Depends(require_session),
):
    try:
        result = send_media_share_to_telegram(payload.media_ids)
        _record_audit(username, "media_vault.share_telegram", f"{len(payload.media_ids)} items", "completed")
        return result
    except (ValueError, RuntimeError) as error:
        return JSONResponse(status_code=400, content={"detail": str(error)})


@router.get("/quick-offline/categories")
def quick_offline_categories(_: str = Depends(require_session)):
    return {"items": get_quick_submit_categories()}


@router.post("/quick-offline/submit")
def quick_offline_submit(
    payload: QuickOfflineSubmitRequest,
    username: str = Depends(require_session),
):
    try:
        return submit_quick_offline(
            username=username,
            links=payload.links,
            save_path=payload.save_path,
            media_type=payload.media_type,
            season=payload.season,
            title=payload.title,
        )
    except (ValueError, RuntimeError) as error:
        return JSONResponse(status_code=400, content={"detail": str(error)})


@router.get("/series-organizer/pending")
def series_organizer_pending(_: str = Depends(require_session)):
    return {"items": list_pending_series_reviews()}


@router.post("/series-organizer/preview")
def series_organizer_preview(
    payload: SeriesOrganizePreviewRequest,
    _: str = Depends(require_session),
):
    try:
        return preview_series_organize(
            source_path=payload.source_path,
            save_path=payload.save_path,
            series_name=payload.series_name,
            season=payload.season,
            episode_overrides=payload.episode_overrides,
            filenames=payload.filenames,
        )
    except (ValueError, RuntimeError) as error:
        return JSONResponse(status_code=400, content={"detail": str(error)})


@router.post("/series-organizer/apply")
def series_organizer_apply(
    payload: SeriesOrganizeApplyRequest,
    username: str = Depends(require_session),
):
    try:
        return apply_series_organize(
            username=username,
            source_path=payload.source_path,
            save_path=payload.save_path,
            series_name=payload.series_name,
            season=payload.season,
            files=payload.files,
            episodes=payload.episodes,
            task_id=payload.task_id,
            download_url=payload.download_url,
        )
    except (ValueError, RuntimeError) as error:
        return JSONResponse(status_code=400, content={"detail": str(error)})
