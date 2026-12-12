import sqlite3
from contextlib import closing

import init
from typing import Literal

Action = Literal["retry", "ignore", "archive"]


def update_manual_submissions(action: Action, magnets: list[str] | None = None) -> int:
    if magnets == []:
        return 0

    if action not in ("retry", "ignore", "archive"):
        raise ValueError(f"不支持的操作: {action}")

    placeholders = ", ".join("?" for _ in magnets) if magnets is not None else ""
    params = tuple(magnets or ())
    magnet_filter = f" AND magnet IN ({placeholders})" if magnets is not None else ""

    with (
        closing(sqlite3.connect(init.DB_FILE, timeout=30)) as connection,
        connection,
    ):
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.row_factory = sqlite3.Row

        if action == "retry":
            where = (
                "needs_manual IN (1, -1)"
                if magnets is not None
                else "needs_manual = 1"
            )
            active = connection.execute(
                f"UPDATE offline_submission SET retry_count = 0, needs_manual = 0, "
                f"next_retry_at = NULL, notified_at = NULL "
                f"WHERE {where} {magnet_filter}",
                params,
            ).rowcount
            archived_count = 0
            if magnets is not None:
                archive = connection.execute(
                    """
                    SELECT 1 FROM sqlite_master
                    WHERE type = 'table' AND name = 'offline_submission_archive'
                    """
                ).fetchone()
                if archive:
                    archived_rows = connection.execute(
                        f"""
                        SELECT magnet, title, save_path, info_hash, first_seen_at,
                               last_seen_at, retry_count, last_status, created_at
                        FROM offline_submission_archive
                        WHERE 1 = 1 {magnet_filter}
                        """,
                        params,
                    ).fetchall()
                    for row in archived_rows:
                        connection.execute(
                            """
                            INSERT OR IGNORE INTO offline_submission (
                                magnet, title, save_path, info_hash, first_seen_at,
                                last_seen_at, retry_count, last_status, needs_manual,
                                next_retry_at, notified_at, completed_at, created_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, 0, ?, 0, NULL, NULL, NULL, ?)
                            """,
                            (
                                row["magnet"],
                                row["title"],
                                row["save_path"],
                                row["info_hash"],
                                row["first_seen_at"],
                                row["last_seen_at"],
                                row["last_status"],
                                row["created_at"],
                            ),
                        )
                    if archived_rows:
                        connection.execute(
                            f"""
                            DELETE FROM offline_submission_archive
                            WHERE magnet IN ({placeholders})
                            """,
                            params,
                        )
                        archived_count = len(archived_rows)
            return active + archived_count

        where = (
            "needs_manual IN (1, -1)"
            if action == "archive" and magnets is not None
            else "needs_manual = -1"
            if action == "archive"
            else "needs_manual = 1"
        )
        selected = connection.execute(
            f"SELECT COUNT(*) FROM offline_submission "
            f"WHERE {where} AND completed_at IS NULL {magnet_filter}",
            params,
        ).fetchone()
        count = int(selected[0] if selected else 0)
        if count == 0:
            return 0

        if action == "ignore":
            connection.execute(
                f"""
                UPDATE offline_submission
                SET needs_manual = -1,
                    next_retry_at = NULL,
                    notified_at = datetime('now')
                WHERE needs_manual = 1 AND completed_at IS NULL {magnet_filter}
                """,
                params,
            )
            return count

        connection.execute(
            f"""
            INSERT INTO offline_submission_archive (
                magnet, title, save_path, info_hash, first_seen_at, last_seen_at,
                next_retry_at, retry_count, last_status, needs_manual, notified_at,
                completed_at, created_at, archived_at, archived_by, archive_reason
            )
            SELECT magnet, title, save_path, info_hash, first_seen_at, last_seen_at,
                   NULL, retry_count, last_status, -1, notified_at,
                   completed_at, created_at, datetime('now'), 'web_console', 'manual'
            FROM offline_submission
            WHERE needs_manual IN (1, -1)
              AND completed_at IS NULL {magnet_filter}
            ON CONFLICT(magnet) DO UPDATE SET
                title = COALESCE(excluded.title, offline_submission_archive.title),
                save_path = COALESCE(
                    excluded.save_path, offline_submission_archive.save_path
                ),
                info_hash = COALESCE(
                    excluded.info_hash, offline_submission_archive.info_hash
                ),
                first_seen_at = COALESCE(
                    excluded.first_seen_at, offline_submission_archive.first_seen_at
                ),
                last_seen_at = excluded.last_seen_at,
                retry_count = excluded.retry_count,
                last_status = excluded.last_status,
                needs_manual = -1,
                notified_at = excluded.notified_at,
                created_at = COALESCE(
                    excluded.created_at, offline_submission_archive.created_at
                ),
                archived_at = datetime('now'),
                archive_reason = excluded.archive_reason
            """,
            params,
        )
        connection.execute(
            f"""
            DELETE FROM offline_submission
            WHERE needs_manual IN (1, -1)
              AND completed_at IS NULL {magnet_filter}
            """,
            params,
        )
        return count
