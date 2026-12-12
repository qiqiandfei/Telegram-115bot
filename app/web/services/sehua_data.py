import re
import sqlite3
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import init


_PAGE_COLUMNS = """
    id, section_name, av_number, title, movie_type, size, magnet,
    post_url, publish_date, pub_url, save_path, is_download, created_at
"""
_EXPORT_BATCH_SIZE = 1000
_TELEGRAM_DOCUMENT_LIMIT = 50 * 1024 * 1024
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(init.DB_FILE, timeout=30)
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.row_factory = sqlite3.Row
    return connection


def _table_exists(connection: sqlite3.Connection) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sehua_data'"
    ).fetchone() is not None


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _where_clause(
    *,
    section_name: str = "",
    movie_type: str = "",
    title: str = "",
    date_from: str = "",
    date_to: str = "",
    cursor: int | None = None,
    magnets_only: bool = False,
) -> tuple[str, list[Any]]:
    clauses: list[str] = ["is_download = 1"]
    params: list[Any] = []
    if section_name:
        clauses.append("section_name = ?")
        params.append(section_name)
    if movie_type:
        clauses.append("movie_type = ?")
        params.append(movie_type)
    if title:
        clauses.append("title LIKE ? ESCAPE '\\'")
        params.append(f"%{_escape_like(title)}%")
    if date_from:
        clauses.append("publish_date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("publish_date <= ?")
        params.append(f"{date_to} 23:59:59.999")
    if cursor is not None:
        clauses.append("id < ?")
        params.append(cursor)
    if magnets_only:
        clauses.append("magnet IS NOT NULL AND trim(magnet) <> ''")
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def get_sehua_data(
    *,
    page_size: int = 20,
    page: int = 1,
    cursor: int | None = None,
    section_name: str = "",
    movie_type: str = "",
    title: str = "",
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    with _connect() as connection:
        if not _table_exists(connection):
            return {
                "items": [],
                "next_cursor": None,
                "has_more": False,
                "total": 0,
                "page": page,
            }

        count_sql, count_params = _where_clause(
            section_name=section_name,
            movie_type=movie_type,
            title=title,
            date_from=date_from,
            date_to=date_to,
        )
        total = int(connection.execute(
            f"SELECT COUNT(*) FROM sehua_data {count_sql}", count_params
        ).fetchone()[0])

        if cursor is None and page > 1:
            offset = (page - 1) * page_size
            boundary = connection.execute(
                f"""
                SELECT id
                FROM sehua_data
                {count_sql}
                ORDER BY id DESC
                LIMIT 1 OFFSET ?
                """,
                (*count_params, offset),
            ).fetchone()
            if boundary is None:
                return {
                    "items": [],
                    "next_cursor": None,
                    "has_more": False,
                    "total": total,
                    "page": page,
                }
            cursor = int(boundary["id"]) + 1

        where_sql, params = _where_clause(
            section_name=section_name,
            movie_type=movie_type,
            title=title,
            date_from=date_from,
            date_to=date_to,
            cursor=cursor,
        )
        rows = connection.execute(
            f"""
            SELECT {_PAGE_COLUMNS}
            FROM sehua_data
            {where_sql}
            ORDER BY id DESC
            LIMIT ?
            """,
            (*params, page_size + 1),
        ).fetchall()

    has_more = len(rows) > page_size
    items = [dict(row) for row in rows[:page_size]]
    return {
        "items": items,
        "next_cursor": items[-1]["id"] if items and has_more else None,
        "has_more": has_more,
        "total": total,
        "page": page,
    }


def get_sehua_filter_options() -> dict[str, list[str]]:
    with _connect() as connection:
        if not _table_exists(connection):
            return {"sections": [], "movie_types": []}
        sections = connection.execute(
            """
            SELECT DISTINCT section_name
            FROM sehua_data
            WHERE is_download = 1
              AND section_name IS NOT NULL AND trim(section_name) <> ''
            ORDER BY section_name
            """
        ).fetchall()
        movie_types = connection.execute(
            """
            SELECT DISTINCT movie_type
            FROM sehua_data
            WHERE is_download = 1
              AND movie_type IS NOT NULL AND trim(movie_type) <> ''
            ORDER BY movie_type
            """
        ).fetchall()
    return {
        "sections": [str(row[0]) for row in sections],
        "movie_types": [str(row[0]) for row in movie_types],
    }


def build_sehua_export_filename(
    *,
    section_name: str = "",
    movie_type: str = "",
    title: str = "",
    date_from: str = "",
    date_to: str = "",
) -> str:
    parts = ["花堂影志"]
    if section_name:
        parts.append(section_name)
    if movie_type:
        parts.append(movie_type)
    if title:
        parts.append(title)
    if date_from or date_to:
        parts.append(f"{date_from or '不限'}至{date_to or '不限'}")
    if len(parts) == 1:
        parts.append("全部")
    filename = "-".join(parts).replace(" ", "_") + ".txt"
    filename = _INVALID_FILENAME_CHARS.sub("_", filename).strip(" .")
    if len(filename) <= 160:
        return filename
    return filename[:156].rstrip(" .") + ".txt"


def export_content_disposition(filename: str) -> str:
    fallback = filename.encode("ascii", "ignore").decode("ascii") or "sehua-data.txt"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename)}"


def iter_sehua_magnets(
    *,
    section_name: str = "",
    movie_type: str = "",
    title: str = "",
    date_from: str = "",
    date_to: str = "",
) -> Iterator[bytes]:
    last_id: int | None = None
    while True:
        with _connect() as connection:
            if not _table_exists(connection):
                return
            where_sql, params = _where_clause(
                section_name=section_name,
                movie_type=movie_type,
                title=title,
                date_from=date_from,
                date_to=date_to,
                cursor=last_id,
                magnets_only=True,
            )
            rows = connection.execute(
                f"""
                SELECT id, magnet
                FROM sehua_data
                {where_sql}
                ORDER BY id DESC
                LIMIT ?
                """,
                (*params, _EXPORT_BATCH_SIZE),
            ).fetchall()
        if not rows:
            return
        yield "".join(f"{str(row['magnet']).strip()}\n" for row in rows).encode("utf-8")
        last_id = int(rows[-1]["id"])


def create_sehua_export_file(
    *,
    section_name: str = "",
    movie_type: str = "",
    title: str = "",
    date_from: str = "",
    date_to: str = "",
) -> tuple[Path, int]:
    suffix = Path(
        build_sehua_export_filename(
            section_name=section_name,
            movie_type=movie_type,
            title=title,
            date_from=date_from,
            date_to=date_to,
        )
    ).suffix
    file_handle = tempfile.NamedTemporaryFile(
        mode="wb", suffix=suffix, prefix="sehua-export-", delete=False
    )
    size = 0
    try:
        with file_handle:
            for chunk in iter_sehua_magnets(
                section_name=section_name,
                movie_type=movie_type,
                title=title,
                date_from=date_from,
                date_to=date_to,
            ):
                file_handle.write(chunk)
                size += len(chunk)
        return Path(file_handle.name), size
    except Exception:
        Path(file_handle.name).unlink(missing_ok=True)
        raise


async def send_sehua_export_to_telegram(
    *,
    section_name: str = "",
    movie_type: str = "",
    title: str = "",
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    from telegram import Bot, InputFile

    filename = build_sehua_export_filename(
        section_name=section_name,
        movie_type=movie_type,
        title=title,
        date_from=date_from,
        date_to=date_to,
    )
    export_path, size = create_sehua_export_file(
        section_name=section_name,
        movie_type=movie_type,
        title=title,
        date_from=date_from,
        date_to=date_to,
    )
    try:
        if size == 0:
            raise ValueError("当前过滤条件下没有可导出的磁力链接")
        if size > _TELEGRAM_DOCUMENT_LIMIT:
            raise ValueError("导出文件超过 Telegram Bot 50MB 限制，请缩小过滤范围后重试")

        token = str(init.bot_config.get("bot_token") or "").strip()
        chat_id = init.bot_config.get("allowed_user")
        if not token or not chat_id:
            raise RuntimeError("Telegram Bot Token 或授权用户未配置")

        async with Bot(token=token) as bot:
            with export_path.open("rb") as stream:
                await bot.send_document(
                    chat_id=chat_id,
                    document=InputFile(stream, filename=filename),
                    caption="花堂影志导出完成",
                )
        return {"sent": True, "filename": filename, "size": size}
    finally:
        export_path.unlink(missing_ok=True)
