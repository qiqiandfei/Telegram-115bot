from typing import Literal

from app.utils.sqlitelib import SqlLiteLib

Action = Literal["retry", "ignore"]


def update_manual_submissions(action: Action, magnets: list[str] | None = None) -> int:
    if magnets == []:
        return 0

    with SqlLiteLib() as sqlite:
        where = (
            "needs_manual IN (1, -1)"
            if action == "retry" and magnets is not None
            else "needs_manual = 1"
        )
        params: tuple[str, ...] = ()
        if magnets is not None:
            placeholders = ", ".join("?" for _ in magnets)
            where += f" AND magnet IN ({placeholders})"
            params = tuple(magnets)

        selected = sqlite.query_one(
            f"SELECT COUNT(*) FROM offline_submission WHERE {where}",
            params,
        )
        count = int(selected or 0)
        if count == 0:
            return 0

        if action == "retry":
            sqlite.execute_sql(
                f"""
                UPDATE offline_submission
                SET retry_count = 0,
                    needs_manual = 0,
                    next_retry_at = NULL,
                    notified_at = NULL
                WHERE {where}
                """,
                params,
            )
        elif action == "ignore":
            sqlite.execute_sql(
                f"""
                UPDATE offline_submission
                SET needs_manual = -1,
                    next_retry_at = NULL,
                    notified_at = datetime('now')
                WHERE {where}
                """,
                params,
            )
        else:
            raise ValueError(f"不支持的操作: {action}")
    return count
