import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import init

SyncMode = Literal["incremental", "rebuild"]
_active_job_lock = threading.Lock()
_active_job_id: str | None = None
_cancel_events: dict[str, threading.Event] = {}


@contextmanager
def _connect():
    connection = sqlite3.connect(init.DB_FILE, timeout=30)
    try:
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.row_factory = sqlite3.Row
        with connection:
            yield connection
    finally:
        connection.close()


def _ensure_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS strm_sync_job (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            source TEXT NOT NULL,
            directory TEXT NOT NULL,
            mode TEXT NOT NULL,
            state TEXT NOT NULL,
            phase TEXT NOT NULL,
            message TEXT NOT NULL,
            total_files INTEGER NOT NULL DEFAULT 0,
            processed_files INTEGER NOT NULL DEFAULT 0,
            created_files INTEGER NOT NULL DEFAULT 0,
            updated_files INTEGER NOT NULL DEFAULT 0,
            deleted_files INTEGER NOT NULL DEFAULT 0,
            failed_files INTEGER NOT NULL DEFAULT 0,
            request_count INTEGER NOT NULL DEFAULT 0,
            detail TEXT,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            finished_at DATETIME
        )
        """
    )


def get_sync_directories() -> list[dict[str, str]]:
    directories: list[dict[str, str]] = []

    def add(directory: Any, category: str, name: str | None = None) -> None:
        path = str(directory or "").strip()
        if not path or not path.startswith("/"):
            return
        try:
            normalized = "/" + _relative_remote_path(path).as_posix().strip("/")
        except ValueError:
            return
        directories.append(
            {
                "category": category,
                "name": str(name or normalized.rsplit("/", 1)[-1] or normalized),
                "path": normalized,
            }
        )

    for category in init.bot_config.get("category_folder") or []:
        for item in category.get("path_map") or []:
            add(
                item.get("path"),
                str(category.get("display_name") or category.get("name") or "手动分类"),
                str(item.get("name") or ""),
            )

    av_config = init.bot_config.get("av_daily_update") or {}
    add(av_config.get("save_path"), "自动抓取", "AV 日更")
    sehua_config = init.bot_config.get("sehua_spider") or {}
    for item in sehua_config.get("sections") or []:
        add(item.get("save_path"), "自动抓取", str(item.get("name") or "涩花"))
    rsshub = init.bot_config.get("rsshub") or {}
    for source_id, display_name in (("javbus", "JavBus"), ("t66y", "草榴")):
        source = rsshub.get(source_id) or {}
        for item in source.get("category") or source.get("sections") or []:
            add(
                item.get("save_path"),
                "自动抓取",
                str(item.get("name") or display_name),
            )

    try:
        import yaml

        strategy_file = Path(init.STRATEGY_FILE)
        if strategy_file.is_file():
            strategy = yaml.safe_load(strategy_file.read_text(encoding="utf-8")) or {}
            for rules in strategy.values():
                if not isinstance(rules, list):
                    continue
                for rule in rules:
                    if not isinstance(rule, dict):
                        continue
                    add(
                        rule.get("specify_save_path"),
                        "抓取策略",
                        str(rule.get("strategy_name") or "策略目录"),
                    )
    except (OSError, yaml.YAMLError):
        if init.logger:
            init.logger.warning("读取抓取策略目录失败，STRM 同步目录将仅使用其他来源")

    with _connect() as connection:
        _ensure_schema(connection)
        tables = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        for table, column in (
            ("offline_submission", "save_path"),
            ("offline_submission_archive", "save_path"),
            ("offline_task", "save_path"),
            ("sehua_data", "save_path"),
            ("javbus", "save_path"),
            ("t66y", "save_path"),
            ("sub_movie", "category_folder"),
        ):
            if table not in tables:
                continue
            columns = {
                str(row["name"])
                for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            if column not in columns:
                continue
            for row in connection.execute(
                f"SELECT DISTINCT {column} AS path FROM {table} "
                f"WHERE {column} IS NOT NULL AND trim({column}) <> ''"
            ).fetchall():
                add(row["path"], "已使用目录")

    unique: dict[str, dict[str, str]] = {}
    for item in directories:
        unique.setdefault(item["path"], item)
    return sorted(unique.values(), key=lambda item: (item["category"], item["path"]))


def _validate_directory(directory: str) -> str:
    normalized = "/" + str(directory or "").strip().strip("/")
    allowed = {item["path"].rstrip("/") or "/" for item in get_sync_directories()}
    if normalized not in allowed:
        raise ValueError("同步目录不在配置的分类目录中")
    return normalized


def _public_job(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    job = dict(row)
    try:
        job["detail"] = json.loads(job.get("detail") or "[]")
    except (TypeError, json.JSONDecodeError):
        job["detail"] = []
    return job


def _update_job(
    job_id: str,
    *,
    state: str | None = None,
    phase: str | None = None,
    message: str | None = None,
    finished: bool = False,
    detail: list[dict[str, str]] | None = None,
    **counts: int,
) -> None:
    assignments = []
    values: list[Any] = []
    for column, value in (
        ("state", state),
        ("phase", phase),
        ("message", message),
    ):
        if value is not None:
            assignments.append(f"{column} = ?")
            values.append(value)
    for column, value in counts.items():
        assignments.append(f"{column} = ?")
        values.append(value)
    if detail is not None:
        assignments.append("detail = ?")
        values.append(json.dumps(detail[-100:], ensure_ascii=False))
    assignments.append("updated_at = datetime('now')")
    if finished:
        assignments.append("finished_at = datetime('now')")
    with _connect() as connection:
        _ensure_schema(connection)
        connection.execute(
            f"UPDATE strm_sync_job SET {', '.join(assignments)} WHERE id = ?",
            (*values, job_id),
        )


def _job_is_cancelled(job_id: str) -> bool:
    event = _cancel_events.get(job_id)
    return bool(event and event.is_set())


def _recover_stale_jobs() -> None:
    with _active_job_lock:
        if _active_job_id is not None:
            return
        with _connect() as connection:
            _ensure_schema(connection)
            connection.execute(
                """
                UPDATE strm_sync_job
                SET state = 'failed',
                    phase = 'finished',
                    message = '服务重启前未完成，任务已标记为失败',
                    updated_at = datetime('now'),
                    finished_at = datetime('now')
                WHERE state IN ('queued', 'running', 'cancellation_requested')
                """
            )


def _relative_remote_path(remote_path: str) -> Path:
    relative = Path(remote_path.lstrip("/"))
    if relative.is_absolute() or any(part == ".." for part in relative.parts):
        raise ValueError(f"不安全的远端路径: {remote_path}")
    return relative


def _local_target(
    directory: str,
    remote_relative: str,
    strm_root: Path,
) -> tuple[Path, Path]:
    directory_relative = _relative_remote_path(directory)
    remote_file = _relative_remote_path(f"{directory.rstrip('/')}/{remote_relative}")
    target_directory = (strm_root / remote_file.parent).resolve()
    if target_directory != strm_root and strm_root not in target_directory.parents:
        raise ValueError(f"同步目标越出 STRM 根目录: {target_directory}")
    if remote_file.parent.parts[: len(directory_relative.parts)] != directory_relative.parts:
        raise ValueError(f"远端文件不在同步目录中: {remote_relative}")
    target = target_directory / f"{remote_file.stem}.strm"
    return target, remote_file


def _strm_content(
    remote_file: Path,
    strm_mode: str,
    mount_root: Path,
    openlist_root: Path,
) -> str:
    relative = Path(*remote_file.parts)
    if strm_mode == "strm_local":
        return str(mount_root / relative)
    return str(openlist_root / relative)


def _write_atomically(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _notify_job(job: dict[str, Any]) -> bool:
    try:
        from telegram.helpers import escape_markdown

        from app.utils.message_queue import add_task_to_queue

        user_id = init.bot_config.get("allowed_user")
        if not user_id:
            return False
        state = job["state"]
        heading = "✅ STRM 同步完成" if state == "completed" else "⚠️ STRM 同步已结束"
        text = "\n".join(
            [
                heading,
                "",
                f"目录：{job['directory']}",
                f"来源：{'Web' if job['source'] == 'web' else 'Telegram'}",
                f"模式：{'增量同步' if job['mode'] == 'incremental' else '完整重建'}",
                f"新增：{job['created_files']}，更新：{job['updated_files']}，"
                f"删除：{job['deleted_files']}，失败：{job['failed_files']}",
                f"状态：{job['message']}",
            ]
        )
        return add_task_to_queue(user_id, None, escape_markdown(text, version=2))
    except Exception as error:
        if init.logger:
            init.logger.warning(f"STRM 同步通知发送失败: {error}")
        return False


def _run_job(job_id: str) -> None:
    failures: list[dict[str, str]] = []
    processed = created = updated = deleted = 0
    initial_request_count = 0
    try:
        with _connect() as connection:
            _ensure_schema(connection)
            row = connection.execute(
                "SELECT * FROM strm_sync_job WHERE id = ?", (job_id,)
            ).fetchone()
        if not row:
            raise RuntimeError("同步任务不存在")
        job = _public_job(row)
        strm_mode = str(init.bot_config.get("strm_mode", "disable"))
        if strm_mode == "disable":
            raise RuntimeError("STRM 功能当前已禁用")
        strm_root = Path(init.bot_config.get("strm_root") or "/media/115").resolve()
        mount_root = Path(init.bot_config.get("mount_root") or "/CloudNAS/115")
        openlist_root = Path(init.bot_config.get("openlist_root") or "/115")

        _update_job(job_id, state="running", phase="scanning", message="正在扫描115目录")
        initial_request_count = int(
            getattr(init.openapi_115, "request_count", 0) or 0
        )

        def scan_progress(scanned: int) -> None:
            if not _job_is_cancelled(job_id):
                _update_job(
                    job_id,
                    total_files=scanned,
                    message=f"已扫描 {scanned} 个视频",
                    request_count=max(
                        0,
                        int(getattr(init.openapi_115, "request_count", 0) or 0)
                        - initial_request_count,
                    ),
                )

        video_files = init.openapi_115.get_sync_dir(
            job["directory"],
            progress_callback=scan_progress,
            cancel_callback=lambda: _job_is_cancelled(job_id),
        )
        if _job_is_cancelled(job_id):
            raise InterruptedError("同步任务已取消")

        _update_job(
            job_id,
            phase="writing",
            total_files=len(video_files),
            message=f"扫描完成，开始处理 {len(video_files)} 个 STRM 文件",
        )
        desired: dict[Path, str] = {}
        collided_targets: set[Path] = set()
        for remote_relative in video_files:
            try:
                target, remote_file = _local_target(
                    job["directory"],
                    str(remote_relative),
                    strm_root,
                )
                content = _strm_content(
                    remote_file,
                    strm_mode,
                    mount_root,
                    openlist_root,
                )
                if target in desired:
                    collided_targets.add(target)
                    failures.append(
                        {"path": str(target), "error": "多个视频映射到同一个 STRM 文件"}
                    )
                else:
                    desired[target] = content
            except (OSError, ValueError) as error:
                failures.append({"path": str(remote_relative), "error": str(error)})

        for target in collided_targets:
            desired.pop(target, None)
        protected_existing = collided_targets
        mapping_failed = bool(failures)
        sync_root = (strm_root / _relative_remote_path(job["directory"])).resolve()
        if sync_root != strm_root and strm_root not in sync_root.parents:
            raise RuntimeError(f"同步目录越出 STRM 根目录: {sync_root}")
        existing = set(sync_root.rglob("*.strm")) if sync_root.exists() else set()
        if (
            not desired
            and existing
            and job["mode"] == "incremental"
        ):
            failures.append(
                {
                    "path": job["directory"],
                    "error": "115 未返回视频，增量同步为避免误删已保留现有 STRM；请核对目录或明确使用完整重建",
                }
            )
            mapping_failed = True
        stale_candidates = existing - desired.keys() - protected_existing
        if stale_candidates and not mapping_failed:
            _update_job(
                job_id,
                phase="verifying",
                message=f"已扫描完成，正在二次校验 {len(stale_candidates)} 个待删除项目",
            )
            verification_files = init.openapi_115.get_sync_dir(
                job["directory"],
                progress_callback=lambda scanned: None,
                cancel_callback=lambda: _job_is_cancelled(job_id),
            )
            if _job_is_cancelled(job_id):
                raise InterruptedError("同步任务已取消")
            if set(video_files) != set(verification_files):
                failures.append(
                    {
                        "path": job["directory"],
                        "error": "115 目录在两次扫描之间发生变化，为避免误删已保留旧 STRM",
                    }
                )
                mapping_failed = True
        write_failed = False
        for target, content in desired.items():
            if _job_is_cancelled(job_id):
                raise InterruptedError("同步任务已取消")
            try:
                old_content = (
                    target.read_text(encoding="utf-8") if target.exists() else None
                )
                if old_content != content or job["mode"] == "rebuild":
                    _write_atomically(target, content)
                    if old_content is None:
                        created += 1
                    else:
                        updated += 1
            except OSError as error:
                write_failed = True
                failures.append({"path": str(target), "error": str(error)})
            processed += 1
            if processed == 1 or processed % 10 == 0 or processed == len(desired):
                _update_job(
                    job_id,
                    processed_files=processed,
                    created_files=created,
                    updated_files=updated,
                    failed_files=len(failures),
                    detail=failures,
                    message=f"正在生成 STRM：{processed}/{len(desired)}",
                )

        stale = (
            []
            if mapping_failed or write_failed
            else sorted(existing - desired.keys() - protected_existing)
        )
        for target in stale:
            if _job_is_cancelled(job_id):
                raise InterruptedError("同步任务已取消")
            try:
                target.unlink()
                deleted += 1
            except OSError as error:
                failures.append({"path": str(target), "error": str(error)})

        failed_count = len(failures)
        state = "completed" if failed_count == 0 else "completed_with_errors"
        emby_notified = False
        if (
            state in ("completed", "completed_with_errors")
            and init.bot_config.get("emby_server")
            and init.bot_config.get("api_key")
        ):
            from app.handlers.download_handler import notice_emby_scan_library

            try:
                emby_notified = bool(notice_emby_scan_library(job["directory"]))
            except Exception as error:
                failures.append({"path": job["directory"], "error": f"Emby 扫库通知失败: {error}"})
                emby_notified = False
            if not emby_notified:
                if not failures or not str(failures[-1].get("error", "")).startswith(
                    "Emby 扫库通知失败"
                ):
                    failures.append({"path": job["directory"], "error": "Emby 扫库通知失败"})
                failed_count = len(failures)
                state = "completed_with_errors"
        notification_sent = False
        _update_job(
            job_id,
            state=state,
            phase="finished",
            message=(
                "同步完成"
                if failed_count == 0
                else f"同步完成，其中 {failed_count} 个文件失败"
            ),
            finished=True,
            processed_files=len(desired),
            created_files=created,
            updated_files=updated,
            deleted_files=deleted,
            failed_files=failed_count,
            request_count=max(
                0,
                int(getattr(init.openapi_115, "request_count", 0) or 0)
                - initial_request_count,
            ),
            detail=failures,
        )
        with _connect() as connection:
            row = connection.execute(
                "SELECT * FROM strm_sync_job WHERE id = ?", (job_id,)
            ).fetchone()
        if row:
            notification_sent = _notify_job(_public_job(row))
        if not notification_sent:
            _update_job(
                job_id,
                state="completed_with_errors",
                message=(
                    f"{'同步完成' if failed_count == 0 else f'同步完成，其中 {failed_count} 个文件失败'}"
                    "；Telegram 通知未送达"
                ),
                detail=[
                    *failures,
                    {"path": "", "error": "Telegram 通知未送达消息队列"},
                ],
                failed_files=failed_count + 1,
            )
    except InterruptedError as error:
        _update_job(
            job_id,
            state="cancelled",
            phase="finished",
            message=str(error),
            finished=True,
            detail=failures,
            processed_files=processed,
            created_files=created,
            updated_files=updated,
            deleted_files=deleted,
            failed_files=len(failures),
            request_count=max(
                0,
                int(getattr(init.openapi_115, "request_count", 0) or 0)
                - initial_request_count,
            ),
        )
    except Exception as error:
        if init.logger:
            init.logger.error(f"STRM 同步任务失败 [{job_id}]: {error}")
        _update_job(
            job_id,
            state="failed",
            phase="finished",
            message=str(error),
            finished=True,
            failed_files=max(1, len(failures)),
            processed_files=processed,
            created_files=created,
            updated_files=updated,
            deleted_files=deleted,
            request_count=max(
                0,
                int(getattr(init.openapi_115, "request_count", 0) or 0)
                - initial_request_count,
            ),
            detail=[*failures, {"path": "", "error": str(error)}],
        )
    finally:
        with _connect() as connection:
            _ensure_schema(connection)
            row = connection.execute(
                "SELECT * FROM strm_sync_job WHERE id = ?", (job_id,)
            ).fetchone()
        if row and row["state"] not in ("completed", "completed_with_errors"):
            _notify_job(_public_job(row))
        with _active_job_lock:
            global _active_job_id
            if _active_job_id == job_id:
                _active_job_id = None
            _cancel_events.pop(job_id, None)


def start_sync_job(
    username: str,
    directory: str,
    mode: SyncMode = "incremental",
    source: Literal["web", "telegram"] = "web",
) -> dict[str, Any]:
    if init.bot_config.get("strm_mode", "disable") == "disable":
        raise RuntimeError("STRM 功能当前已禁用")
    directory = _validate_directory(directory)
    if mode not in ("incremental", "rebuild"):
        raise ValueError("不支持的同步模式")
    job_id = uuid.uuid4().hex
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with _active_job_lock:
            global _active_job_id
            if _active_job_id:
                raise RuntimeError("已有 STRM 同步任务正在运行")
            _active_job_id = job_id
            _cancel_events[job_id] = threading.Event()
            with _connect() as connection:
                _ensure_schema(connection)
                active = connection.execute(
                    """
                    SELECT id FROM strm_sync_job
                    WHERE state IN ('queued', 'running', 'cancellation_requested')
                    """
                ).fetchone()
                if active:
                    connection.execute(
                        """
                        UPDATE strm_sync_job
                        SET state = 'failed',
                            phase = 'finished',
                            message = '服务重启前未完成，任务已标记为失败',
                            updated_at = datetime('now'),
                            finished_at = datetime('now')
                        WHERE state IN ('queued', 'running', 'cancellation_requested')
                        """
                    )
                connection.execute(
                    """
                    INSERT INTO strm_sync_job (
                        id, username, source, directory, mode, state, phase, message,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'queued', 'queued', '已加入后台执行队列', ?, ?)
                    """,
                    (job_id, username, source, directory, mode, now, now),
                )

        thread = threading.Thread(
            target=_run_job,
            args=(job_id,),
            daemon=True,
            name=f"strm-sync-{job_id[:8]}",
        )
        thread.start()
    except Exception:
        with _active_job_lock:
            if _active_job_id == job_id:
                _active_job_id = None
            _cancel_events.pop(job_id, None)
        try:
            with _connect() as connection:
                connection.execute(
                    """
                    UPDATE strm_sync_job
                    SET state = 'failed',
                        phase = 'finished',
                        message = '任务线程启动失败',
                        finished_at = datetime('now'),
                        updated_at = datetime('now')
                    WHERE id = ? AND state = 'queued'
                    """,
                    (job_id,),
                )
        except sqlite3.Error:
            pass
        raise
    return get_sync_job(job_id)


def cancel_sync_job(job_id: str) -> dict[str, Any]:
    job = get_sync_job(job_id)
    if not job:
        raise ValueError("同步任务不存在")
    if job["state"] not in ("queued", "running"):
        return job
    with _connect() as connection:
        _ensure_schema(connection)
        updated = connection.execute(
            """
            UPDATE strm_sync_job
            SET state = 'cancellation_requested',
                message = '正在停止当前步骤',
                updated_at = datetime('now')
            WHERE id = ? AND state IN ('queued', 'running')
            """,
            (job_id,),
        ).rowcount
    if updated:
        event = _cancel_events.get(job_id)
        if event:
            event.set()
    latest = get_sync_job(job_id)
    if not latest:
        raise ValueError("同步任务不存在")
    return latest


def get_sync_job(job_id: str) -> dict[str, Any] | None:
    _recover_stale_jobs()
    with _connect() as connection:
        _ensure_schema(connection)
        row = connection.execute(
            "SELECT * FROM strm_sync_job WHERE id = ?", (job_id,)
        ).fetchone()
    return _public_job(row) if row else None


def get_recent_sync_jobs(limit: int = 20) -> list[dict[str, Any]]:
    _recover_stale_jobs()
    with _connect() as connection:
        _ensure_schema(connection)
        rows = connection.execute(
            "SELECT * FROM strm_sync_job ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_public_job(row) for row in rows]
