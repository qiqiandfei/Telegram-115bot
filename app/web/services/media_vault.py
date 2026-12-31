import hashlib
import re
import sqlite3
from datetime import datetime
from typing import Any

import init

_BTIH_RE = re.compile(r"urn:btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})", re.IGNORECASE)
_QUALITY_RE = re.compile(r"\b(2160p|4k|1080p|720p|remux|hdr10\+?|hdr|dv|dolby\s*vision)\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(init.DB_FILE, timeout=30)
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.row_factory = sqlite3.Row
    ensure_media_vault_tables(connection)
    return connection


def ensure_media_vault_tables(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS media_vault (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            media_type TEXT NOT NULL,
            tmdb_id INTEGER,
            title TEXT NOT NULL,
            original_title TEXT DEFAULT '',
            year TEXT DEFAULT '',
            release_date TEXT DEFAULT '',
            country TEXT DEFAULT '',
            actors TEXT DEFAULT '',
            genres TEXT DEFAULT '',
            category_name TEXT DEFAULT '',
            save_path TEXT DEFAULT '',
            poster_url TEXT DEFAULT '',
            rating REAL DEFAULT 0,
            overview TEXT DEFAULT '',
            note TEXT DEFAULT '',
            source TEXT DEFAULT 'manual',
            item_count INTEGER DEFAULT 0,
            last_downloaded_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    existing_cols = {
        str(row[1])
        for row in connection.execute("PRAGMA table_info(media_vault)").fetchall()
    }
    for col_name, col_def in (
        ("release_date", "TEXT DEFAULT ''"),
        ("country", "TEXT DEFAULT ''"),
        ("actors", "TEXT DEFAULT ''"),
        ("genres", "TEXT DEFAULT ''"),
    ):
        if col_name not in existing_cols:
            connection.execute(f"ALTER TABLE media_vault ADD COLUMN {col_name} {col_def}")
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_media_vault_tmdb
        ON media_vault(media_type, tmdb_id)
        WHERE tmdb_id IS NOT NULL AND tmdb_id > 0
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_media_vault_filter
        ON media_vault(media_type, category_name, last_downloaded_at DESC)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS media_vault_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            media_id INTEGER NOT NULL,
            source_type TEXT DEFAULT 'magnet',
            download_url TEXT NOT NULL,
            url_hash TEXT NOT NULL,
            season INTEGER,
            episode_label TEXT DEFAULT '',
            quality TEXT DEFAULT '',
            size TEXT DEFAULT '',
            file_name TEXT DEFAULT '',
            save_path TEXT DEFAULT '',
            downloaded_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (media_id) REFERENCES media_vault(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_media_vault_items_dedup
        ON media_vault_items(media_id, url_hash)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_media_vault_items_media
        ON media_vault_items(media_id, season, downloaded_at DESC)
        """
    )


def detect_source_type(url: str) -> str:
    lower = (url or "").strip().lower()
    if lower.startswith("magnet:"):
        return "magnet"
    if lower.startswith("ed2k://"):
        return "ed2k"
    if "115.com/s/" in lower or "115cdn.com/s/" in lower or "anxia.com/s/" in lower:
        return "115_share"
    return "other"


def compute_url_hash(url: str) -> str:
    cleaned = (url or "").strip()
    match = _BTIH_RE.search(cleaned)
    if match:
        return f"btih:{match.group(1).upper()}"
    return f"sha1:{hashlib.sha1(cleaned.encode('utf-8')).hexdigest()}"


def infer_quality(*texts: str) -> str:
    found: list[str] = []
    for text in texts:
        for match in _QUALITY_RE.findall(text or ""):
            token = match.upper().replace(" ", "")
            if token == "2160P":
                token = "4K"
            if token not in found:
                found.append(token)
    return " ".join(found[:3])


def infer_year(*texts: str) -> str:
    for text in texts:
        if not text:
            continue
        match = _YEAR_RE.search(str(text))
        if match:
            return match.group(0)
    return ""


def _resolve_category_name(save_path: str, explicit_name: str = "") -> str:
    if explicit_name:
        return explicit_name
    normalized = (save_path or "").rstrip("/")
    for category in init.bot_config.get("category_folder") or []:
        for entry in category.get("path_map") or []:
            path = str(entry.get("path", "")).rstrip("/")
            if path and (normalized == path or normalized.startswith(f"{path}/")):
                return str(entry.get("name") or category.get("display_name") or "")
    return ""


def record_media_vault_entry(
    *,
    media_type: str,
    title: str,
    download_url: str,
    save_path: str = "",
    category_name: str = "",
    tmdb_id: int | None = None,
    original_title: str = "",
    year: str = "",
    release_date: str = "",
    country: str = "",
    actors: str = "",
    genres: str = "",
    poster_url: str = "",
    rating: float | int | str = 0,
    overview: str = "",
    source: str = "manual",
    season: int | None = None,
    episode_label: str = "",
    quality: str = "",
    size: str = "",
    file_name: str = "",
) -> int | None:
    """Upsert a movie/series into `media_vault` and record its download link in `media_vault_items`."""
    clean_title = (title or "").strip()
    clean_url = (download_url or "").strip()
    if not clean_title or not clean_url:
        return None

    norm_type = "series" if str(media_type).lower() == "series" else "movie"
    norm_tmdb = int(tmdb_id) if tmdb_id and int(tmdb_id) > 0 else None
    norm_release = str(release_date or "").strip()
    norm_year = str(year or "").strip() or (norm_release[:4] if len(norm_release) >= 4 and norm_release[:4].isdigit() else "") or infer_year(clean_title, file_name)
    norm_category = _resolve_category_name(save_path, category_name)
    norm_quality = (quality or "").strip() or infer_quality(file_name, clean_title)
    try:
        norm_rating = round(float(rating or 0), 1)
    except (TypeError, ValueError):
        norm_rating = 0.0
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    url_hash = compute_url_hash(clean_url)

    with _connect() as conn:
        row = None
        if norm_tmdb:
            row = conn.execute(
                "SELECT * FROM media_vault WHERE media_type = ? AND tmdb_id = ?",
                (norm_type, norm_tmdb),
            ).fetchone()
        if row is None:
            # Deduplicate if this exact magnet/link already belongs to a work
            row = conn.execute(
                """
                SELECT mv.*
                FROM media_vault mv
                JOIN media_vault_items mvi ON mvi.media_id = mv.id
                WHERE mv.media_type = ? AND mvi.url_hash = ?
                LIMIT 1
                """,
                (norm_type, url_hash),
            ).fetchone()
        if row is None:
            row = conn.execute(
                """
                SELECT * FROM media_vault
                WHERE media_type = ? AND title = ? AND (year = ? OR year = '' OR ? = '')
                ORDER BY id DESC LIMIT 1
                """,
                (norm_type, clean_title, norm_year, norm_year),
            ).fetchone()

        if row is None:
            cursor = conn.execute(
                """
                INSERT INTO media_vault (
                    media_type, tmdb_id, title, original_title, year,
                    release_date, country, actors, genres,
                    category_name, save_path, poster_url, rating, overview,
                    source, item_count, last_downloaded_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    norm_type,
                    norm_tmdb,
                    clean_title,
                    (original_title or "").strip(),
                    norm_year,
                    norm_release,
                    (country or "").strip(),
                    (actors or "").strip(),
                    (genres or "").strip(),
                    norm_category,
                    save_path,
                    poster_url or "",
                    norm_rating,
                    overview or "",
                    source,
                    now_str,
                    now_str,
                    now_str,
                ),
            )
            media_id = int(cursor.lastrowid)
        else:
            media_id = int(row["id"])
            conn.execute(
                """
                UPDATE media_vault
                SET tmdb_id = COALESCE(?, tmdb_id),
                    original_title = CASE WHEN ? <> '' THEN ? ELSE original_title END,
                    year = CASE WHEN ? <> '' THEN ? ELSE year END,
                    release_date = CASE WHEN ? <> '' THEN ? ELSE release_date END,
                    country = CASE WHEN ? <> '' THEN ? ELSE country END,
                    actors = CASE WHEN ? <> '' THEN ? ELSE actors END,
                    genres = CASE WHEN ? <> '' THEN ? ELSE genres END,
                    category_name = CASE WHEN ? <> '' THEN ? ELSE category_name END,
                    save_path = CASE WHEN ? <> '' THEN ? ELSE save_path END,
                    poster_url = CASE WHEN ? <> '' THEN ? ELSE poster_url END,
                    rating = CASE WHEN ? > 0 THEN ? ELSE rating END,
                    overview = CASE WHEN ? <> '' THEN ? ELSE overview END,
                    last_downloaded_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    norm_tmdb,
                    (original_title or "").strip(),
                    (original_title or "").strip(),
                    norm_year,
                    norm_year,
                    norm_release,
                    norm_release,
                    (country or "").strip(),
                    (country or "").strip(),
                    (actors or "").strip(),
                    (actors or "").strip(),
                    (genres or "").strip(),
                    (genres or "").strip(),
                    norm_category,
                    norm_category,
                    save_path,
                    save_path,
                    poster_url or "",
                    poster_url or "",
                    norm_rating,
                    norm_rating,
                    overview or "",
                    overview or "",
                    now_str,
                    now_str,
                    media_id,
                ),
            )

        source_type = detect_source_type(clean_url)
        conn.execute(
            """
            INSERT INTO media_vault_items (
                media_id, source_type, download_url, url_hash, season,
                episode_label, quality, size, file_name, save_path, downloaded_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(media_id, url_hash) DO UPDATE SET
                download_url = excluded.download_url,
                season = COALESCE(excluded.season, media_vault_items.season),
                episode_label = CASE WHEN excluded.episode_label <> '' THEN excluded.episode_label ELSE media_vault_items.episode_label END,
                quality = CASE WHEN excluded.quality <> '' THEN excluded.quality ELSE media_vault_items.quality END,
                size = CASE WHEN excluded.size <> '' THEN excluded.size ELSE media_vault_items.size END,
                file_name = CASE WHEN excluded.file_name <> '' THEN excluded.file_name ELSE media_vault_items.file_name END,
                save_path = CASE WHEN excluded.save_path <> '' THEN excluded.save_path ELSE media_vault_items.save_path END,
                downloaded_at = excluded.downloaded_at
            """,
            (
                media_id,
                source_type,
                clean_url,
                url_hash,
                season,
                episode_label or "",
                norm_quality,
                size or "",
                file_name or "",
                save_path or "",
                now_str,
            ),
        )
        count = int(
            conn.execute(
                "SELECT COUNT(*) FROM media_vault_items WHERE media_id = ?",
                (media_id,),
            ).fetchone()[0]
        )
        conn.execute(
            "UPDATE media_vault SET item_count = ?, updated_at = ? WHERE id = ?",
            (count, now_str, media_id),
        )
    return media_id


def get_media_vault_filters() -> dict[str, list[str]]:
    with _connect() as conn:
        categories = [
            str(row[0])
            for row in conn.execute(
                "SELECT DISTINCT category_name FROM media_vault WHERE category_name <> '' ORDER BY category_name"
            ).fetchall()
        ]
        years = [
            str(row[0])
            for row in conn.execute(
                "SELECT DISTINCT year FROM media_vault WHERE year <> '' ORDER BY year DESC"
            ).fetchall()
        ]
    return {"categories": categories, "years": years}


def get_media_vault(
    *,
    page: int = 1,
    page_size: int = 20,
    media_type: str = "all",
    category_name: str = "",
    year: str = "",
    keyword: str = "",
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if media_type in ("movie", "series"):
        clauses.append("media_type = ?")
        params.append(media_type)
    if category_name:
        clauses.append("category_name = ?")
        params.append(category_name)
    if year:
        clauses.append("year = ?")
        params.append(year)
    if keyword.strip():
        like = f"%{keyword.strip()}%"
        clauses.append("(title LIKE ? OR original_title LIKE ? OR actors LIKE ? OR country LIKE ? OR note LIKE ?)")
        params.extend([like, like, like, like, like])

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    offset = max(0, (page - 1) * page_size)

    with _connect() as conn:
        total = int(
            conn.execute(f"SELECT COUNT(*) FROM media_vault {where_sql}", params).fetchone()[0]
        )
        rows = conn.execute(
            f"""
            SELECT *
            FROM media_vault
            {where_sql}
            ORDER BY COALESCE(last_downloaded_at, created_at) DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, page_size, offset),
        ).fetchall()

        media_ids = [int(row["id"]) for row in rows]
        items_by_media: dict[int, list[dict[str, Any]]] = {mid: [] for mid in media_ids}
        if media_ids:
            placeholders = ",".join("?" for _ in media_ids)
            item_rows = conn.execute(
                f"""
                SELECT *
                FROM media_vault_items
                WHERE media_id IN ({placeholders})
                ORDER BY COALESCE(season, 0) ASC, downloaded_at DESC, id DESC
                """,
                media_ids,
            ).fetchall()
            for item_row in item_rows:
                items_by_media[int(item_row["media_id"])].append(dict(item_row))

    entries = []
    for row in rows:
        entry = dict(row)
        entry["items"] = items_by_media.get(int(row["id"]), [])
        entries.append(entry)

    return {
        "items": entries,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def refresh_media_vault_tmdb(media_id: int) -> dict[str, Any] | None:
    from app.utils.cover_capture import fetch_tmdb_rich_metadata

    with _connect() as conn:
        row = conn.execute("SELECT * FROM media_vault WHERE id = ?", (media_id,)).fetchone()
        if row is None:
            return None
        meta = fetch_tmdb_rich_metadata(
            row["media_type"],
            row["title"],
            year=row["year"] or None,
            tmdb_id=row["tmdb_id"],
        )
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        # Avoid UNIQUE(media_type, tmdb_id) conflict if another row already has this tmdb_id
        conflict = None
        if meta.get("tmdb_id"):
            conflict = conn.execute(
                "SELECT id FROM media_vault WHERE media_type = ? AND tmdb_id = ? AND id <> ?",
                (row["media_type"], meta["tmdb_id"], media_id),
            ).fetchone()
        tmdb_to_set = None if conflict else meta.get("tmdb_id")
        conn.execute(
            """
            UPDATE media_vault
            SET tmdb_id = COALESCE(?, tmdb_id),
                original_title = CASE WHEN ? <> '' THEN ? ELSE original_title END,
                year = CASE WHEN ? <> '' THEN ? ELSE year END,
                release_date = CASE WHEN ? <> '' THEN ? ELSE release_date END,
                country = CASE WHEN ? <> '' THEN ? ELSE country END,
                actors = CASE WHEN ? <> '' THEN ? ELSE actors END,
                genres = CASE WHEN ? <> '' THEN ? ELSE genres END,
                poster_url = CASE WHEN ? <> '' THEN ? ELSE poster_url END,
                rating = CASE WHEN ? > 0 THEN ? ELSE rating END,
                overview = CASE WHEN ? <> '' THEN ? ELSE overview END,
                updated_at = ?
            WHERE id = ?
            """,
            (
                tmdb_to_set,
                meta["original_title"],
                meta["original_title"],
                meta["year"],
                meta["year"],
                meta["release_date"],
                meta["release_date"],
                meta["country"],
                meta["country"],
                meta["actors"],
                meta["actors"],
                meta["genres"],
                meta["genres"],
                meta["post_url"],
                meta["post_url"],
                meta["rating"],
                meta["rating"],
                meta["overview"],
                meta["overview"],
                now_str,
                media_id,
            ),
        )
        updated = conn.execute("SELECT * FROM media_vault WHERE id = ?", (media_id,)).fetchone()
        return dict(updated) if updated else None


def update_media_vault_note(media_id: int, note: str) -> bool:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE media_vault SET note = ?, updated_at = ? WHERE id = ?",
            (note.strip()[:500], now_str, media_id),
        )
        return cursor.rowcount > 0


def delete_media_vault_entry(media_id: int) -> bool:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM media_vault WHERE id = ?", (media_id,))
        return cursor.rowcount > 0


def delete_media_vault_item(item_id: int) -> bool:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _connect() as conn:
        row = conn.execute(
            "SELECT media_id FROM media_vault_items WHERE id = ?", (item_id,)
        ).fetchone()
        if row is None:
            return False
        media_id = int(row["media_id"])
        conn.execute("DELETE FROM media_vault_items WHERE id = ?", (item_id,))
        count = int(
            conn.execute(
                "SELECT COUNT(*) FROM media_vault_items WHERE media_id = ?", (media_id,)
            ).fetchone()[0]
        )
        conn.execute(
            "UPDATE media_vault SET item_count = ?, updated_at = ? WHERE id = ?",
            (count, now_str, media_id),
        )
        return True


def build_share_text(media_ids: list[int]) -> str:
    if not media_ids:
        return ""
    placeholders = ",".join("?" for _ in media_ids)
    with _connect() as conn:
        works = conn.execute(
            f"SELECT * FROM media_vault WHERE id IN ({placeholders}) ORDER BY id DESC",
            media_ids,
        ).fetchall()
        item_rows = conn.execute(
            f"""
            SELECT * FROM media_vault_items
            WHERE media_id IN ({placeholders})
            ORDER BY COALESCE(season, 0) ASC, downloaded_at DESC
            """,
            media_ids,
        ).fetchall()

    items_by_media: dict[int, list[sqlite3.Row]] = {}
    for item in item_rows:
        items_by_media.setdefault(int(item["media_id"]), []).append(item)

    blocks: list[str] = []
    for work in works:
        kind = "📺 剧集" if work["media_type"] == "series" else "🎬 电影"
        year_part = f" ({work['year']})" if work["year"] else ""
        rating_part = f" ⭐{work['rating']}" if work["rating"] else ""
        header = f"{kind} {work['title']}{year_part}{rating_part}"
        lines = [header]
        if work["category_name"]:
            lines.append(f"分类：{work['category_name']}")
        if work["country"]:
            lines.append(f"地区：{work['country']}")
        if work["actors"]:
            lines.append(f"主演：{work['actors']}")
        if work["note"]:
            lines.append(f"备注：{work['note']}")
        for idx, item in enumerate(items_by_media.get(int(work["id"]), []), start=1):
            meta = []
            if item["season"] is not None:
                meta.append(f"S{int(item['season']):02d}")
            if item["episode_label"]:
                meta.append(item["episode_label"])
            if item["quality"]:
                meta.append(item["quality"])
            if item["size"]:
                meta.append(item["size"])
            prefix = f"[{' · '.join(meta)}] " if meta else f"[{idx}] "
            lines.append(f"{prefix}{item['download_url']}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _escape_md2_code(value: str) -> str:
    return (value or "").replace("\\", "\\\\").replace("`", "\\`")


def build_share_markdown_v2(media_ids: list[int]) -> str:
    if not media_ids:
        return ""
    from telegram.helpers import escape_markdown

    placeholders = ",".join("?" for _ in media_ids)
    with _connect() as conn:
        works = conn.execute(
            f"SELECT * FROM media_vault WHERE id IN ({placeholders}) ORDER BY id DESC",
            media_ids,
        ).fetchall()
        item_rows = conn.execute(
            f"""
            SELECT * FROM media_vault_items
            WHERE media_id IN ({placeholders})
            ORDER BY COALESCE(season, 0) ASC, downloaded_at DESC
            """,
            media_ids,
        ).fetchall()

    items_by_media: dict[int, list[sqlite3.Row]] = {}
    for item in item_rows:
        items_by_media.setdefault(int(item["media_id"]), []).append(item)

    blocks: list[str] = []
    for work in works:
        kind = "📺 剧集" if work["media_type"] == "series" else "🎬 电影"
        year_part = f" ({work['year']})" if work["year"] else ""
        rating_part = f" ⭐{work['rating']}" if work["rating"] else ""
        header = escape_markdown(f"{kind} {work['title']}{year_part}{rating_part}", version=2)
        lines = [f"*{header}*"]
        if work["category_name"]:
            lines.append(escape_markdown(f"分类：{work['category_name']}", version=2))
        if work["country"]:
            lines.append(escape_markdown(f"地区：{work['country']}", version=2))
        if work["actors"]:
            lines.append(escape_markdown(f"主演：{work['actors']}", version=2))
        if work["note"]:
            lines.append(escape_markdown(f"备注：{work['note']}", version=2))
        for idx, item in enumerate(items_by_media.get(int(work["id"]), []), start=1):
            meta = []
            if item["season"] is not None:
                meta.append(f"S{int(item['season']):02d}")
            if item["episode_label"]:
                meta.append(item["episode_label"])
            if item["quality"]:
                meta.append(item["quality"])
            if item["size"]:
                meta.append(item["size"])
            prefix = escape_markdown(f"[{' · '.join(meta)}] " if meta else f"[{idx}] ", version=2)
            code_url = _escape_md2_code(str(item["download_url"]))
            lines.append(f"{prefix}`{code_url}`")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def send_media_share_to_telegram(media_ids: list[int]) -> dict[str, Any]:
    text = build_share_markdown_v2(media_ids)
    if not text:
        raise ValueError("没有可分享的影视记录")
    user_id = init.bot_config.get("allowed_user")
    if not user_id:
        raise RuntimeError("未配置 allowed_user，无法发送到 Telegram")
    from app.utils.message_queue import add_task_to_queue

    queued = add_task_to_queue(user_id, None, text[:3900])
    if not queued:
        raise RuntimeError("消息入队失败")
    return {"sent": True, "length": len(text)}
