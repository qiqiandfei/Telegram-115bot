import sqlite3
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import init
from app.web.security import redact_text

_PROCESS_STARTED_AT = datetime.now().isoformat(timespec="seconds")
_OFFLINE_RETRY_HOURS = (9, 18)
_DISPLAY_TIMEZONE = ZoneInfo("Asia/Shanghai")
_115_OVERVIEW_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_115_OVERVIEW_TTL_SECONDS = 60.0


def invalidate_115_overview_cache() -> None:
    _115_OVERVIEW_CACHE["ts"] = 0.0
    _115_OVERVIEW_CACHE["data"] = None


def update_115_token(access_token: str, refresh_token: str, verify: bool = True) -> dict[str, Any]:
    client = init.openapi_115
    if client is None:
        return {
            "ok": False,
            "verified": False,
            "user_name": "",
            "message": "115 客户端尚未初始化",
        }
    result = client.update_tokens_manually(
        access_token=access_token,
        refresh_token=refresh_token,
        verify=verify,
    )
    if result.get("ok"):
        invalidate_115_overview_cache()
    return result


def _next_offline_retry_at(now: datetime | None = None) -> str:
    utc_now = now or datetime.now(timezone.utc)
    if utc_now.tzinfo is None:
        utc_now = utc_now.replace(tzinfo=timezone.utc)
    local_now = utc_now.astimezone(_DISPLAY_TIMEZONE)
    candidates = [
        local_now.replace(hour=hour, minute=0, second=0, microsecond=0)
        for hour in _OFFLINE_RETRY_HOURS
    ]
    next_run = next((candidate for candidate in candidates if candidate > local_now), None)
    if next_run is None:
        next_run = (local_now + timedelta(days=1)).replace(
            hour=_OFFLINE_RETRY_HOURS[0],
            minute=0,
            second=0,
            microsecond=0,
        )
    return next_run.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _fill_retry_display(item: dict[str, Any]) -> dict[str, Any]:
    policy = init.bot_config.get("offline_protection", {})
    max_attempts = max(1, int(policy.get("max_submit_attempts", 2)))
    retry_count = int(item.get("retry_count") or 0)
    needs_manual = int(item.get("needs_manual") or 0)
    last_status = int(item.get("last_status") or 0)

    item["max_submit_attempts"] = max_attempts
    if item.get("archived_at"):
        item["retry_state"] = "archived"
    elif item.get("completed_at"):
        item["retry_state"] = "completed"
    elif needs_manual == 1:
        item["retry_state"] = "manual"
    elif needs_manual == -1:
        item["retry_state"] = "ignored"
    elif item.get("next_retry_at"):
        item["retry_state"] = "cooldown"
    elif last_status == -1 and retry_count >= max_attempts:
        item["retry_state"] = "retry_exhausted"
    elif last_status == -1:
        item["next_retry_at"] = _next_offline_retry_at()
        item["retry_state"] = "waiting_retry"
    else:
        item["retry_state"] = "processing"
    return item


def _display_schedule(config: dict[str, Any], fallback: str) -> str:
    cron = str(config.get("cron", "")).strip()
    if cron:
        return f"Cron：{cron}"
    legacy = str(config.get("sync_time", "")).strip()
    if legacy:
        try:
            hour, minute = legacy.split(":")
            return f"Cron：{int(minute)} {int(hour)} * * *"
        except ValueError:
            return f"定时配置无效：{legacy}"
    return f"Cron：{fallback}"


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(init.DB_FILE, timeout=30)
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.row_factory = sqlite3.Row
    return connection


def _existing_tables(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    return {str(row["name"]) for row in rows}


VALID_OFFLINE_TASK_SQL = """
(
    (
        title IS NOT NULL
        AND lower(trim(title)) NOT IN ('', 'null', '(null)', 'none', 'n/a', 'unknown', '未命名任务')
    )
    OR
    (
        save_path IS NOT NULL
        AND lower(trim(save_path)) NOT IN ('', 'null', '(null)', 'none', 'n/a', 'unknown', '未设置目录')
    )
)
"""


def prune_external_offline_submissions(connection: sqlite3.Connection) -> int:
    """Remove rows that contain no bot metadata and are absent from every source table."""
    tables = _existing_tables(connection)
    rows = connection.execute(
        """
        SELECT magnet
        FROM offline_submission
        WHERE NOT (
            (
                title IS NOT NULL
                AND lower(trim(title)) NOT IN ('', 'null', '(null)', 'none', 'n/a', 'unknown', '未命名任务')
            )
            OR
            (
                save_path IS NOT NULL
                AND lower(trim(save_path)) NOT IN ('', 'null', '(null)', 'none', 'n/a', 'unknown', '未设置目录')
            )
        )
        """
    ).fetchall()
    removable: list[str] = []
    for row in rows:
        magnet = str(row["magnet"] or "")
        match_sql, match_params = _source_match_clause(magnet)
        has_source = False
        for table in ("sehua_data", "javbus", "t66y", "av_daily_update", "sub_movie", "offline_task"):
            if table not in tables:
                continue
            columns = {
                column["name"]
                for column in connection.execute(
                    f"PRAGMA table_info({table})"
                ).fetchall()
            }
            column = (
                "download_url"
                if table == "sub_movie"
                else "magnet"
                if "magnet" in columns
                else None
            )
            if not column:
                continue
            sql = (
                f"SELECT 1 FROM {table} WHERE {column} LIKE ? LIMIT 1"
                if match_sql == "magnet LIKE ?"
                else f"SELECT 1 FROM {table} WHERE {column} = ? LIMIT 1"
            )
            if connection.execute(sql, match_params).fetchone():
                has_source = True
                break
        if not has_source:
            removable.append(magnet)

    if removable:
        connection.executemany(
            "DELETE FROM offline_submission WHERE magnet = ?",
            ((magnet,) for magnet in removable),
        )
    return len(removable)

def _resource_selects(connection: sqlite3.Connection) -> list[str]:
    tables = _existing_tables(connection)
    av_path = str(
        (init.bot_config.get("av_daily_update") or {}).get("save_path", "/AV/日更")
    ).replace("'", "''")
    selects = []

    if "offline_submission" in tables:
        prune_external_offline_submissions(connection)
        selects.append(
            f"""
            SELECT magnet AS resource_key, title, save_path, created_at,
                   CASE
                       WHEN completed_at IS NOT NULL THEN 'completed'
                       WHEN needs_manual = 1 THEN 'manual'
                       WHEN needs_manual = -1 THEN 'ignored'
                       ELSE 'pending'
                   END AS status,
                   'offline' AS source
            FROM offline_submission
            WHERE {VALID_OFFLINE_TASK_SQL}
            """
        )
    if "offline_submission_archive" in tables:
        selects.append(
            f"""
            SELECT magnet AS resource_key, title, save_path, created_at,
                   'ignored' AS status, 'offline_archive' AS source
            FROM offline_submission_archive
            WHERE {VALID_OFFLINE_TASK_SQL}
            """
        )
    if "offline_task" in tables:
        selects.append(
            """
            SELECT magnet AS resource_key, title, save_path, created_at,
                   CASE WHEN is_download = 1 THEN 'completed' ELSE 'unsubmitted' END AS status,
                   'offline_legacy' AS source
            FROM offline_task
            """
        )
    if "av_daily_update" in tables:
        selects.append(
            f"""
            SELECT magnet AS resource_key, title, '{av_path}' AS save_path, created_at,
                   CASE WHEN is_download = 1 THEN 'completed' ELSE 'unsubmitted' END AS status,
                   'av_daily' AS source
            FROM av_daily_update
            """
        )
    for table, resource_column, directory_column in (
        ("sehua_data", "magnet", "save_path"),
        ("javbus", "magnet", "save_path"),
        ("t66y", "magnet", "save_path"),
    ):
        if table in tables:
            selects.append(
                f"""
                SELECT {resource_column} AS resource_key, title, {directory_column} AS save_path,
                       created_at,
                       CASE WHEN is_download = 1 THEN 'completed' ELSE 'unsubmitted' END AS status,
                       '{table}' AS source
                FROM {table}
                """
            )
    if "sub_movie" in tables:
        selects.append(
            """
            SELECT download_url AS resource_key, movie_name AS title,
                   category_folder AS save_path, created_at,
                   CASE WHEN is_download = 1 THEN 'completed' ELSE 'unsubmitted' END AS status,
                   'movie' AS source
            FROM sub_movie
            WHERE is_delete = 0
            """
        )
    return selects


def _resource_rows(days: int) -> list[dict[str, Any]]:
    with _connect() as connection:
        selects = _resource_selects(connection)
        if not selects:
            return []

        query = f"""
        WITH resources AS (
            {' UNION ALL '.join(selects)}
        ),
        ranked AS (
            SELECT resources.*,
                   ROW_NUMBER() OVER (
                       PARTITION BY
                           CASE
                               WHEN resource_key IS NOT NULL AND resource_key <> ''
                               THEN resource_key
                               ELSE title || '|' || COALESCE(save_path, '')
                           END
                       ORDER BY
                           CASE status
                           WHEN 'completed' THEN 4
                           WHEN 'manual' THEN 3
                           WHEN 'pending' THEN 2
                           WHEN 'ignored' THEN 1
                           ELSE 0
                           END DESC,
                           created_at DESC
                   ) AS duplicate_rank
            FROM resources
        )
        SELECT resource_key, title, save_path, created_at, status, source
        FROM ranked
        WHERE duplicate_rank = 1
        """
        params: tuple[Any, ...] = ()
        if days > 0:
            cutoff = datetime.now() - timedelta(days=days)
            query += " AND created_at >= ?"
            params = (cutoff.strftime("%Y-%m-%d %H:%M:%S"),)
        query += " ORDER BY created_at DESC"
        rows = [dict(row) for row in connection.execute(query, params).fetchall()]
        return fill_task_source_names(connection, rows)


def _bucket_key(value: str, bucket: str) -> str:
    if not value:
        return "未知时间"
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value[:10] or "未知时间"
    if bucket == "month":
        return timestamp.strftime("%Y-%m")
    if bucket == "week":
        week_start = timestamp.date() - timedelta(days=timestamp.weekday())
        return week_start.isoformat()
    return timestamp.strftime("%Y-%m-%d")


def get_dashboard_summary(days: int = 30, bucket: str = "day") -> dict[str, Any]:
    rows = _resource_rows(days)
    by_status: dict[str, int] = defaultdict(int)
    by_directory: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "total": 0,
            "completed": 0,
            "pending": 0,
            "manual": 0,
            "ignored": 0,
            "unsubmitted": 0,
        }
    )
    time_series: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "total": 0,
            "completed": 0,
            "pending": 0,
            "manual": 0,
            "ignored": 0,
            "unsubmitted": 0,
        }
    )
    directory_time: dict[tuple[str, str], int] = defaultdict(int)

    for row in rows:
        status = str(row.get("status") or "pending")
        directory = str(row.get("save_path") or "未设置目录")
        time_key = _bucket_key(str(row.get("created_at") or ""), bucket)
        by_status[status] += 1
        by_directory[directory]["total"] += 1
        by_directory[directory][status] += 1
        time_series[time_key]["total"] += 1
        time_series[time_key][status] += 1
        directory_time[(directory, time_key)] += 1

    total = len(rows)
    completed = by_status["completed"]
    return {
        "range_days": days,
        "bucket": bucket,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "totals": {
            "resources": total,
            "completed": completed,
            "pending": by_status["pending"],
            "manual": by_status["manual"],
            "ignored": by_status["ignored"],
            "unsubmitted": by_status["unsubmitted"],
            "completion_rate": round(completed / total * 100, 1) if total else 0,
            "directories": len(by_directory),
        },
        "time_series": [
            {"time": key, **time_series[key]}
            for key in sorted(time_series)
        ],
        "directories": [
            {"path": path, **counts}
            for path, counts in sorted(
                by_directory.items(),
                key=lambda item: (-item[1]["total"], item[0]),
            )
        ],
        "directory_time_series": [
            {"path": path, "time": time_key, "total": count}
            for (path, time_key), count in sorted(
                directory_time.items(),
                key=lambda item: (item[0][1], item[0][0]),
            )
        ],
        "recent": [
            {
                "title": row.get("title") or row.get("resource_key") or "未命名资源",
                "path": row.get("save_path") or "未设置目录",
                "status": row.get("status"),
                "source": row.get("source"),
                "created_at": row.get("created_at"),
            }
            for row in rows[:10]
        ],
    }


def get_tasks(
    page: int = 1,
    page_size: int = 20,
    status: str = "all",
    keyword: str = "",
) -> dict[str, Any]:
    offset = (page - 1) * page_size
    where = f"WHERE completed_at IS NULL AND {VALID_OFFLINE_TASK_SQL}"
    params: tuple[Any, ...] = ()
    if status == "completed":
        raise ValueError("任务中心不展示已完成任务")
    elif status == "manual":
        where = (
            f"WHERE needs_manual = 1 AND completed_at IS NULL "
            f"AND {VALID_OFFLINE_TASK_SQL}"
        )
    elif status == "ignored":
        where = (
            f"WHERE needs_manual = -1 AND completed_at IS NULL "
            f"AND {VALID_OFFLINE_TASK_SQL}"
        )
    elif status == "archived":
        where = f"WHERE {VALID_OFFLINE_TASK_SQL}"
    elif status == "pending":
        where = (
            f"WHERE needs_manual = 0 AND completed_at IS NULL "
            f"AND {VALID_OFFLINE_TASK_SQL}"
        )
    keyword = keyword.strip()
    if keyword:
        where += " AND (title LIKE ? OR COALESCE(save_path, '') LIKE ?)"
        pattern = f"%{keyword}%"
        params = (*params, pattern, pattern)

    with _connect() as connection:
        table_name = (
            "offline_submission_archive"
            if status == "archived"
            else "offline_submission"
        )
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        if not exists:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}

        total = int(
            connection.execute(
                f"SELECT COUNT(*) FROM {table_name} {where}", params
            ).fetchone()[0]
        )
        items = []
        rows = connection.execute(
            f"""
            SELECT os.magnet, os.title, os.save_path, os.info_hash, os.first_seen_at,
                   os.last_seen_at,
                   CASE WHEN os.next_retry_at IS NOT NULL
                             AND os.next_retry_at > datetime('now')
                        THEN os.next_retry_at END AS next_retry_at,
                   os.retry_count, os.last_status,
                   os.needs_manual, os.notified_at, os.completed_at, os.created_at,
                   {"os.archived_at" if status == "archived" else "NULL AS archived_at"}
            FROM {table_name} AS os
            {where}
            ORDER BY
                CASE WHEN completed_at IS NULL THEN 0 ELSE 1 END,
                COALESCE(last_seen_at, created_at) DESC
            LIMIT ? OFFSET ?
            """,
            (*params, page_size, offset),
        ).fetchall()
        items = [
            _fill_retry_display(item)
            for item in fill_task_source_names(connection, [dict(row) for row in rows])
        ]
        existing_tables = _existing_tables(connection)
        for item in items:
            item["source_url"] = None
            magnet = item.get("magnet")
            for table in ("sehua_data", "javbus", "t66y", "av_daily_update"):
                if table not in existing_tables or not magnet:
                    continue
                columns = {
                    row["name"]
                    for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
                }
                if "magnet" not in columns or "pub_url" not in columns:
                    continue
                match_sql, match_params = _source_match_clause(magnet)
                source = connection.execute(
                    f"SELECT pub_url FROM {table} WHERE {match_sql} ORDER BY created_at DESC LIMIT 1",
                    match_params,
                ).fetchone()
                if source and source[0]:
                    item["source_url"] = source[0]
                    break
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get_task_detail(magnet: str) -> dict[str, Any]:
    with _connect() as connection:
        tables = _existing_tables(connection)
        task = None
        for table_name in ("offline_submission", "offline_submission_archive"):
            if table_name not in tables:
                continue
            archived_select = (
                "archived_at" if table_name == "offline_submission_archive"
                else "NULL AS archived_at"
            )
            task = connection.execute(
                f"""
            SELECT magnet, title, save_path, retry_count, last_status,
                   needs_manual, {archived_select},
                   CASE WHEN next_retry_at > datetime('now')
                        THEN next_retry_at END AS next_retry_at,
                   last_seen_at, completed_at, created_at
            FROM {table_name}
            WHERE magnet = ?
            """,
                (magnet,),
            ).fetchone()
            if task:
                break
        if not task:
            return {}
        task = _fill_retry_display(dict(task))

        existing_tables = _existing_tables(connection)
        details = []
        for table in ("sehua_data", "javbus", "t66y", "av_daily_update"):
            if table not in existing_tables:
                continue
            columns = {
                row["name"]
                for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            if "magnet" not in columns or "pub_url" not in columns:
                continue
            match_sql, match_params = _source_match_clause(magnet)
            source_row = connection.execute(
                f"SELECT * FROM {table} WHERE {match_sql} ORDER BY created_at DESC LIMIT 1",
                match_params,
            ).fetchone()
            if source_row:
                source = dict(source_row)
                details.append((table, source, columns))

        if not details:
            return {**task, "source_url": None, "source_detail": None}

        table, source, columns = details[0]
        if table == "sehua_data":
            detail = {
                "source": "涩花",
                "poster_url": source.get("post_url"),
                "local_poster_path": source.get("image_path"),
                "publish_date": source.get("publish_date"),
                "category": source.get("section_name"),
                "number": source.get("av_number"),
                "movie_type": source.get("movie_type"),
                "size": source.get("size"),
                "description": source.get("title"),
            }
        elif table == "javbus":
            detail = {
                "source": "JavBus",
                "poster_url": source.get("poster_url"),
                "publish_date": source.get("publish_date"),
                "category": source.get("sub_category"),
                "number": source.get("av_number"),
                "actress": source.get("actress"),
                "description": source.get("movie_info") or source.get("title"),
            }
        elif table == "t66y":
            detail = {
                "source": "草榴",
                "poster_url": source.get("poster_url"),
                "publish_date": source.get("publish_date"),
                "category": source.get("section_name"),
                "description": source.get("movie_info") or source.get("title"),
            }
        else:
            detail = {
                "source": "AV 日更",
                "poster_url": source.get("post_url"),
                "publish_date": source.get("publish_date"),
                "number": source.get("av_number"),
                "description": source.get("title"),
            }
        return {
            **{
                **dict(task),
                "title": dict(task).get("title") or detail.get("description") or detail.get("number"),
                "save_path": dict(task).get("save_path") or source.get("save_path"),
            },
            "source_url": source.get("pub_url"),
            "source_detail": detail,
        }


def fill_task_source_names(connection, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unnamed = [
        item
        for item in items
        if not str(item.get("title") or "").strip()
        or not str(item.get("save_path") or "").strip()
    ]
    if not unnamed:
        return items

    existing_tables = _existing_tables(connection)
    for item in unnamed:
        magnet = item.get("magnet") or item.get("resource_key")
        if not magnet:
            continue
        for table in ("sehua_data", "javbus", "t66y", "av_daily_update"):
            if table not in existing_tables:
                continue
            columns = {
                row["name"]
                for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            if "magnet" not in columns:
                continue
            match_sql, match_params = _source_match_clause(magnet)
            row = connection.execute(
                f"SELECT * FROM {table} WHERE {match_sql} ORDER BY created_at DESC LIMIT 1",
                match_params,
            ).fetchone()
            if not row:
                continue
            source = dict(row)
            item["title"] = item.get("title") or (
                source.get("title")
                or source.get("movie_name")
                or source.get("av_number")
            )
            source_path = source.get("save_path")
            if table == "av_daily_update" and not source_path:
                source_path = str(
                    (init.bot_config.get("av_daily_update") or {}).get(
                        "save_path", "/AV/日更"
                    )
                )
            item["save_path"] = item.get("save_path") or source_path
            break
    return items


def _source_match_clause(magnet: str) -> tuple[str, tuple[Any, ...]]:
    match = re.search(
        r"urn:btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})",
        magnet,
        re.IGNORECASE,
    )
    if match:
        return "magnet LIKE ?", (f"%{match.group(1)}%",)
    return "magnet = ?", (magnet,)


def get_subscriptions() -> list[dict[str, Any]]:
    config = init.bot_config
    rows: list[dict[str, Any]] = []

    av_config = config.get("av_daily_update") or {}
    rows.append(
        {
            "id": "av_daily",
            "name": "AV 日更",
            "enabled": bool(av_config.get("enable", False)),
            "schedule": _display_schedule(av_config, "0 20 * * *"),
            "path": av_config.get("save_path", "/AV/日更"),
            "table": "av_daily_update",
        }
    )

    sehua_config = config.get("sehua_spider") or {}
    rows.append(
        {
            "id": "sehua",
            "name": "涩花 Spider",
            "enabled": bool(sehua_config.get("enable", False)),
            "schedule": _display_schedule(sehua_config, "0 3 * * *"),
            "path": ", ".join(
                str(item.get("save_path", ""))
                for item in (sehua_config.get("sections") or [])
            ),
            "table": "sehua_data",
        }
    )

    rsshub = config.get("rsshub") or {}
    for source_id, display_name in (("javbus", "JavBus RSS"), ("t66y", "草榴 RSS")):
        source = rsshub.get(source_id) or {}
        categories = source.get("category") or source.get("sections") or []
        rows.append(
            {
                "id": source_id,
                "name": display_name,
                "enabled": bool(rsshub.get("rss_host")) and bool(categories),
                "schedule": "仅手动触发",
                "path": ", ".join(
                    str(item.get("save_path", "")) for item in categories
                ),
                "table": source_id,
            }
        )

    with _connect() as connection:
        existing_tables = _existing_tables(connection)
        for row in rows:
            table = str(row.pop("table"))
            if table not in existing_tables:
                row["records"] = 0
                row["completed"] = 0
                continue
            counts = connection.execute(
                f"SELECT COUNT(*), COALESCE(SUM(is_download = 1), 0) FROM {table}"
            ).fetchone()
            row["records"] = int(counts[0])
            row["completed"] = int(counts[1])
    return rows


def get_health() -> dict[str, Any]:
    config = init.bot_config
    database_ok = Path(init.DB_FILE).is_file()
    checks = [
        {
            "name": "Telegram Bot",
            "status": "healthy" if str(config.get("bot_token", "")) else "disabled",
            "detail": "已配置 Bot Token" if config.get("bot_token") else "未配置",
        },
        {
            "name": "115 OpenAPI",
            "status": "healthy" if init.openapi_115 is not None else "unavailable",
            "detail": "客户端已初始化" if init.openapi_115 is not None else "尚未初始化",
        },
        {
            "name": "SQLite",
            "status": "healthy" if database_ok else "unavailable",
            "detail": init.DB_FILE,
        },
        {
            "name": "Aria2",
            "status": (
                "healthy"
                if init.aria2_client is not None
                else ("disabled" if not (config.get("aria2") or {}).get("enable") else "unavailable")
            ),
            "detail": "客户端状态",
        },
        {
            "name": "Emby",
            "status": (
                "configured"
                if config.get("emby_server") and not str(config.get("emby_server", "")).startswith("http://your_")
                else "disabled"
            ),
            "detail": "仅检查配置，不主动请求外部服务",
        },
        {
            "name": "RSSHub",
            "status": (
                "configured"
                if (config.get("rsshub") or {}).get("rss_host", "").startswith("http")
                else "disabled"
            ),
            "detail": "仅检查配置，不主动请求外部服务",
        },
    ]
    return {
        "started_at": _PROCESS_STARTED_AT,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "checks": checks,
    }


_LOG_LINE_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\]\s+\[(DEBUG|INFO|WARN|WARNING|ERROR|CRITICAL)\]\s*(.*)$",
    re.IGNORECASE,
)

_LOG_MODULE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "sehua": ("涩花", "sehua", "花堂"),
    "strm": ("strm", "软链"),
    "offline": ("离线", "offline", "收尾", "清理", "配额", "retry", "冷却"),
    "115": ("115", "access_token", "open_115", "文件或目录", "目录["),
    "web": ("web", "uvicorn", "控制台", "fastapi", "/api/"),
}


def _match_log_level(line: str, level: str) -> bool:
    if level == "all":
        return True
    upper = line.upper()
    if level == "warn_error":
        return any(tag in upper for tag in ("[WARNING]", "[WARN]", "[ERROR]", "[CRITICAL]"))
    if level == "warning":
        return "[WARNING]" in upper or "[WARN]" in upper or "WARNING" in upper
    return f"[{level.upper()}]" in upper or level.upper() in upper


def _match_log_module(line: str, module: str) -> bool:
    if not module or module == "all":
        return True
    keywords = _LOG_MODULE_KEYWORDS.get(module)
    if not keywords:
        return True
    lower = line.lower()
    return any(keyword in lower for keyword in keywords)


def _classify_alert_module(message: str) -> str:
    lower = message.lower()
    if "strm" in lower or "软链" in lower:
        return "STRM"
    if "涩花" in lower or "sehua" in lower:
        return "涩花"
    if "离线" in lower or "offline" in lower or "配额" in lower or "清理" in lower:
        return "离线任务"
    if "access_token" in lower or "115" in lower or "open_115" in lower:
        return "115 API"
    if "httpx" in lower or "telegram" in lower or "getupdates" in lower or "bad gateway" in lower:
        return "网络/TG"
    return "系统"


_IGNORED_ALERT_PATTERNS = (
    "Bad Gateway",
    "httpx.ConnectError",
    "httpx.RemoteProtocolError",
    "httpx.ReadTimeout",
    "httpx.ConnectTimeout",
    "terminated by other getUpdates",
    "access_token 无效",
    "40140125",
)


def _is_ignored_alert(message: str) -> bool:
    return any(pattern in message for pattern in _IGNORED_ALERT_PATTERNS)


def _normalize_alert_fingerprint(message: str) -> tuple[str, str]:
    """Return (fingerprint, search_keyword) for grouping repeated log errors."""
    text = message.strip()
    if "File name too long" in text:
        return "STRM File name too long", "File name too long"
    if "access_token 无效" in text or "40140125" in text:
        return "115 access_token 无效", "access_token 无效"
    if "RemoteProtocolError" in text:
        return "Telegram httpx.RemoteProtocolError", "RemoteProtocolError"
    if "ConnectError" in text:
        return "网络 httpx.ConnectError", "ConnectError"
    if "Conflict: terminated by other getUpdates" in text:
        return "Telegram getUpdates 冲突", "terminated by other getUpdates"
    if "Bad Gateway" in text:
        return "Telegram Bad Gateway", "Bad Gateway"

    normalized = re.sub(r"[0-9a-f]{16,}", "<hex>", text, flags=re.IGNORECASE)
    normalized = re.sub(r"\b\d{4,}\b", "<id>", normalized)
    normalized = re.sub(r"\[[^\]]{1,120}\]", "[...]", normalized)
    fingerprint = normalized[:120]
    keyword = re.sub(r"\s+", " ", text).split(":")[0][:40].strip() or text[:30]
    return fingerprint, keyword


def get_logs(
    level: str = "all",
    limit: int = 300,
    keyword: str = "",
    module: str = "all",
) -> dict[str, Any]:
    log_path = Path(init.CONFIG) / "115bot.log"
    if not log_path.is_file():
        return {
            "lines": [],
            "path": str(log_path),
            "modified_at": None,
            "size": 0,
            "total_matched": 0,
        }

    with log_path.open("rb") as file:
        file.seek(0, 2)
        size = file.tell()
        file.seek(max(0, size - 2 * 1024 * 1024))
        raw = file.read().decode("utf-8", errors="replace")

    lines = [redact_text(line) for line in raw.splitlines() if line.strip()]
    if level != "all":
        lines = [line for line in lines if _match_log_level(line, level)]
    if module and module != "all":
        lines = [line for line in lines if _match_log_module(line, module)]
    keyword_clean = keyword.strip().lower()
    if keyword_clean:
        lines = [line for line in lines if keyword_clean in line.lower()]
    total_matched = len(lines)
    stat = log_path.stat()
    return {
        "lines": lines[-limit:],
        "path": str(log_path),
        "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(
            timespec="seconds"
        ),
        "size": stat.st_size,
        "total_matched": total_matched,
    }


def get_log_alerts(hours: int = 24, limit: int = 12) -> dict[str, Any]:
    log_path = Path(init.CONFIG) / "115bot.log"
    if not log_path.is_file():
        return {
            "hours": hours,
            "error_count": 0,
            "warning_count": 0,
            "total_count": 0,
            "items": [],
        }

    with log_path.open("rb") as file:
        file.seek(0, 2)
        size = file.tell()
        file.seek(max(0, size - 4 * 1024 * 1024))
        raw = file.read().decode("utf-8", errors="replace")

    now_local = datetime.now(_DISPLAY_TIMEZONE).replace(tzinfo=None)
    cutoff = now_local - timedelta(hours=max(1, hours))

    groups: dict[tuple[str, str], dict[str, Any]] = {}
    error_count = 0
    warning_count = 0

    for raw_line in raw.splitlines():
        match = _LOG_LINE_RE.match(raw_line.strip())
        if not match:
            continue
        ts_str, raw_level, msg = match.groups()
        level_norm = "WARNING" if raw_level.upper() in ("WARN", "WARNING") else raw_level.upper()
        if level_norm not in ("WARNING", "ERROR", "CRITICAL"):
            continue
        try:
            ts = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if ts < cutoff:
            continue

        redacted_msg = redact_text(msg)
        if _is_ignored_alert(redacted_msg):
            continue
        if level_norm in ("ERROR", "CRITICAL"):
            error_count += 1
        else:
            warning_count += 1

        fingerprint, keyword = _normalize_alert_fingerprint(redacted_msg)
        group_key = (level_norm, fingerprint)
        entry = groups.get(group_key)
        if entry is None:
            groups[group_key] = {
                "level": level_norm,
                "module": _classify_alert_module(redacted_msg),
                "count": 1,
                "last_seen": ts_str,
                "sample": redacted_msg[:260],
                "keyword": keyword,
            }
        else:
            entry["count"] += 1
            if ts_str >= entry["last_seen"]:
                entry["last_seen"] = ts_str
                entry["sample"] = redacted_msg[:260]

    items = sorted(
        groups.values(),
        key=lambda item: item["last_seen"],
        reverse=True,
    )[:limit]

    return {
        "hours": hours,
        "error_count": error_count,
        "warning_count": warning_count,
        "total_count": error_count + warning_count,
        "items": items,
    }


def get_115_overview(force_refresh: bool = False) -> dict[str, Any]:
    """Fetch 115 offline quota, space usage, and account VIP info with a 60s cache."""
    import time

    now_ts = time.time()
    cached = _115_OVERVIEW_CACHE.get("data")
    if (
        not force_refresh
        and cached is not None
        and (now_ts - float(_115_OVERVIEW_CACHE.get("ts") or 0.0)) < _115_OVERVIEW_TTL_SECONDS
    ):
        return cached

    client = init.openapi_115
    if client is None:
        return {
            "available": False,
            "user_name": "",
            "vip_level": "",
            "vip_expire": "",
            "quota": None,
            "space": None,
            "fetched_at": datetime.now(_DISPLAY_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S"),
            "error": "115 客户端尚未初始化",
        }

    quota_data = None
    space_data = None
    user_name = ""
    vip_level = ""
    vip_expire = ""
    err_msg = None

    try:
        q = client.get_quota_info()
        if isinstance(q, dict) and "count" in q:
            total = int(q.get("count") or 0)
            used = int(q.get("used") or 0)
            remaining = max(0, int(q.get("surplus") if q.get("surplus") is not None else total - used))
            percent = round((used / total) * 100, 1) if total > 0 else 0.0
            quota_data = {
                "used": used,
                "total": total,
                "remaining": remaining,
                "percent": percent,
            }
    except Exception as err:
        err_msg = f"获取离线配额失败: {err}"

    try:
        u = client.get_user_info()
        if isinstance(u, dict) and "user_name" in u:
            user_name = str(u.get("user_name") or "")
            vip_info = u.get("vip_info") or {}
            vip_level = str(vip_info.get("level_name") or "")
            expire_ts = int(vip_info.get("expire") or 0)
            if expire_ts > 0:
                if "长期" in vip_level:
                    vip_expire = "长期有效"
                else:
                    vip_expire = datetime.fromtimestamp(
                        expire_ts, tz=_DISPLAY_TIMEZONE
                    ).strftime("%Y-%m-%d")
            rt_space = u.get("rt_space_info") or {}
            all_total = rt_space.get("all_total") or {}
            all_use = rt_space.get("all_use") or {}
            all_remain = rt_space.get("all_remain") or {}
            total_bytes = float(all_total.get("size") or 0)
            used_bytes = float(all_use.get("size") or 0)
            space_pct = round((used_bytes / total_bytes) * 100, 1) if total_bytes > 0 else 0.0
            if all_total.get("size_format"):
                space_data = {
                    "used_format": str(all_use.get("size_format") or "0 B"),
                    "total_format": str(all_total.get("size_format") or "0 B"),
                    "remain_format": str(all_remain.get("size_format") or "0 B"),
                    "percent": space_pct,
                }
    except Exception as err:
        if not err_msg:
            err_msg = f"获取账号信息失败: {err}"

    result = {
        "available": bool(quota_data or space_data),
        "user_name": user_name,
        "vip_level": vip_level,
        "vip_expire": vip_expire,
        "quota": quota_data,
        "space": space_data,
        "fetched_at": datetime.now(_DISPLAY_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S"),
        "error": err_msg if not (quota_data or space_data) else None,
    }
    if result["available"]:
        _115_OVERVIEW_CACHE["ts"] = now_ts
        _115_OVERVIEW_CACHE["data"] = result
    return result
