import asyncio
import json
import sqlite3
import threading
import uuid
from datetime import datetime
from typing import Any, Literal

import init
from app.core.offline_submission_control import update_manual_submissions

OperationState = Literal["running", "completed", "failed"]
_operations: dict[str, dict[str, Any]] = {}
_operations_lock = threading.Lock()
_active_subscriptions: set[str] = set()


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(init.DB_FILE, timeout=30)
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.row_factory = sqlite3.Row
    return connection


def _record_audit(
    username: str,
    action: str,
    target: str,
    result: str,
    detail: dict[str, Any] | None = None,
) -> None:
    with _connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS web_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                target TEXT NOT NULL,
                result TEXT NOT NULL,
                detail TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            INSERT INTO web_audit_log (username, action, target, result, detail)
            VALUES (?, ?, ?, ?, ?)
            """,
            (username, action, target, result, json.dumps(detail or {}, ensure_ascii=False)),
        )


def update_tasks(
    username: str,
    action: Literal["retry", "ignore", "archive"],
    magnets: list[str] | None = None,
) -> dict[str, Any]:
    count = update_manual_submissions(action, magnets)
    _record_audit(
        username,
        f"task.{action}",
        "all" if magnets is None else f"{len(magnets)} selected",
        "completed",
        {"affected": count},
    )
    return {"action": action, "affected": count}


def _set_operation(operation_id: str, state: OperationState, message: str = "") -> None:
    with _operations_lock:
        operation = _operations.get(operation_id)
        if not operation:
            return
        operation["state"] = state
        operation["message"] = message
        operation["updated_at"] = datetime.now().isoformat(timespec="seconds")


def _run_javbus() -> None:
    from app.core.javbus import rss_javbus

    rss_config = init.bot_config.get("rsshub") or {}
    rss_host = str(rss_config.get("rss_host", "")).rstrip("/")
    if not rss_host:
        raise RuntimeError("RSSHub 地址未配置")
    javbus_config = rss_config.get("javbus") or {}
    categories = [
        category
        for category in (javbus_config.get("category") or [])
        if category.get("name") and category.get("route") and not category.get("need_input")
    ]
    if not categories:
        raise RuntimeError("没有可自动运行的 JavBus 类别")

    async def run_all() -> None:
        for category in categories:
            route = str(category.get("route", "")).rstrip("/").lstrip("/")
            await rss_javbus(
                str(category["name"]),
                f"{rss_host}/{route}",
                "",
            )

    asyncio.run(run_all())


def _run_subscription(source_id: str) -> None:
    if source_id == "av_daily":
        if not (init.bot_config.get("av_daily_update") or {}).get("enable", False):
            raise RuntimeError("AV 日更未启用")
        from app.core.av_daily_update import av_daily_update

        av_daily_update()
        return

    if source_id == "sehua":
        if not (init.bot_config.get("sehua_spider") or {}).get("enable", False):
            raise RuntimeError("涩花 Spider 未启用")
        from app.core.sehua_spider import sehua_spider_start

        sehua_spider_start()
        return

    if source_id == "javbus":
        _run_javbus()
        return

    if source_id == "t66y":
        from app.core.t66y import start_t66y_rss_async

        asyncio.run(start_t66y_rss_async(None))
        return

    raise ValueError(f"不支持的订阅来源: {source_id}")


def start_subscription(username: str, source_id: str) -> dict[str, Any]:
    with _operations_lock:
        if source_id in _active_subscriptions:
            raise RuntimeError(f"{source_id} 已有任务正在运行")
        _active_subscriptions.add(source_id)
        operation_id = uuid.uuid4().hex
        operation = {
            "id": operation_id,
            "source_id": source_id,
            "state": "running",
            "message": "已加入后台执行队列",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        _operations[operation_id] = operation

    _record_audit(username, "subscription.run", source_id, "started")

    def run() -> None:
        try:
            _run_subscription(source_id)
            _set_operation(operation_id, "completed", "任务执行完成")
            _record_audit(username, "subscription.run", source_id, "completed")
        except Exception as error:
            message = str(error)
            _set_operation(operation_id, "failed", message)
            if init.logger:
                init.logger.error(f"Web 订阅任务失败 [{source_id}]: {error}")
            _record_audit(
                username,
                "subscription.run",
                source_id,
                "failed",
                {"error": message},
            )
        finally:
            with _operations_lock:
                _active_subscriptions.discard(source_id)

    threading.Thread(
        target=run,
        daemon=True,
        name=f"web-subscription-{source_id}",
    ).start()
    return operation


def get_operation(operation_id: str) -> dict[str, Any] | None:
    with _operations_lock:
        operation = _operations.get(operation_id)
        return dict(operation) if operation else None


def get_recent_operations(limit: int = 20) -> list[dict[str, Any]]:
    with _operations_lock:
        return sorted(
            (dict(operation) for operation in _operations.values()),
            key=lambda item: item["created_at"],
            reverse=True,
        )[:limit]


def get_audit_logs(limit: int = 100) -> list[dict[str, Any]]:
    with _connect() as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='web_audit_log'"
        ).fetchone()
        if not exists:
            return []
        rows = connection.execute(
            """
            SELECT id, username, action, target, result, detail, created_at
            FROM web_audit_log
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["detail"] = json.loads(item["detail"] or "{}")
        except json.JSONDecodeError:
            item["detail"] = {"raw": item["detail"]}
        items.append(item)
    return items
