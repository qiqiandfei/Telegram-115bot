# pyright: reportMissingImports=false
import sqlite3
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

import init
from app.version import get_version
from app.web.auth import _sign, _verify, validate_credentials
from app.web.security import redact_text
from app.web.services.dashboard import get_dashboard_summary, get_task_detail
from app.web.services.sehua_data import (
    build_sehua_export_filename,
    get_sehua_data,
    get_sehua_filter_options,
    iter_sehua_magnets,
)
from app.core.offline_submission_control import update_manual_submissions
from app.web.services import operations
from app.web.services.config_center import (
    MASKED_SECRET,
    preview_config_changes,
    save_config_changes,
)


class WebConsoleServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "db.db"
        self.original_db_file = init.DB_FILE
        self.original_config = init.bot_config
        init.DB_FILE = str(self.db_path)
        init.bot_config = {
            "web_console": {
                "username": "admin",
                "password": "test-password",
            },
            "av_daily_update": {"save_path": "/AV/日更"},
            "sehua_spider": {
                "sections": [{"name": "高清中文字幕", "save_path": "/AV/涩花/高清中文字幕"}]
            },
        }
        self.config_path = Path(self.temp_dir.name) / "config.yaml"
        self.config_path.write_text(
            yaml.safe_dump(
                {
                    "log_level": "info",
                    "bot_token": "real-secret-token",
                    "web_console": {
                        "enable": False,
                        "username": "admin",
                        "password": "real-password",
                    },
                    "offline_protection": {"reserve_quota": 10},
                    "sehua_spider": {
                        "sections": [
                            {
                                "name": "高清中文字幕",
                                "save_path": "/AV/涩花/高清中文字幕",
                            }
                        ]
                    },
                    "future_extension": {
                        "keep_this": True,
                        "nested": {"value": "unchanged"},
                    },
                },
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        self.original_config_file = init.CONFIG_FILE
        init.CONFIG_FILE = str(self.config_path)
        self.strategy_path = Path(self.temp_dir.name) / "crawling_strategy.yaml"
        self.strategy_path.write_text(
            yaml.safe_dump(
                {
                    "title_regular": [
                        {
                            "section_name": "高清中文字幕",
                            "strategy_name": "无码字幕",
                            "pattern": "无码字幕",
                            "specify_save_path": "/AV/涩花/无码字幕",
                        }
                    ]
                },
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        self.original_strategy_file = init.STRATEGY_FILE
        init.STRATEGY_FILE = str(self.strategy_path)

        with sqlite3.connect(self.db_path) as connection:
            connection.executescript(
                """
                CREATE TABLE offline_submission (
                    magnet TEXT PRIMARY KEY,
                    title TEXT,
                    save_path TEXT,
                    info_hash TEXT,
                    first_seen_at DATETIME,
                    last_seen_at DATETIME,
                    next_retry_at DATETIME,
                    retry_count INTEGER DEFAULT 0,
                    last_status INTEGER,
                    needs_manual TINYINT DEFAULT 0,
                    notified_at DATETIME,
                    completed_at DATETIME,
                    created_at DATETIME
                );
                CREATE TABLE offline_submission_archive (
                    magnet TEXT PRIMARY KEY,
                    title TEXT,
                    save_path TEXT,
                    info_hash TEXT,
                    first_seen_at DATETIME,
                    last_seen_at DATETIME,
                    next_retry_at DATETIME,
                    retry_count INTEGER DEFAULT 0,
                    last_status INTEGER,
                    needs_manual TINYINT DEFAULT -1,
                    notified_at DATETIME,
                    completed_at DATETIME,
                    created_at DATETIME,
                    archived_at DATETIME NOT NULL,
                    archived_by TEXT,
                    archive_reason TEXT
                );
                CREATE TABLE javbus (
                    id INTEGER PRIMARY KEY,
                    title TEXT,
                    magnet TEXT,
                    save_path TEXT,
                    is_download TINYINT DEFAULT 0,
                    created_at DATETIME
                );
                CREATE TABLE sehua_data (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    section_name TEXT,
                    av_number TEXT,
                    title TEXT,
                    movie_type TEXT,
                    size TEXT,
                    magnet TEXT,
                    post_url TEXT,
                    publish_date DATETIME,
                    pub_url TEXT,
                    image_path TEXT,
                    save_path TEXT,
                    is_download TINYINT DEFAULT 0,
                    created_at DATETIME
                );
                """
            )
            recent = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            old = (datetime.now() - timedelta(days=40)).strftime("%Y-%m-%d %H:%M:%S")
            connection.execute(
                """
                INSERT INTO offline_submission
                    (magnet, title, save_path, needs_manual, completed_at, created_at)
                VALUES (?, ?, ?, 0, ?, ?)
                """,
                ("magnet:?xt=shared", "共享资源", "/AV/完成", recent, recent),
            )
            connection.execute(
                """
                INSERT INTO offline_submission
                    (magnet, title, save_path, needs_manual, created_at)
                VALUES (?, ?, ?, 1, ?)
                """,
                ("magnet:?xt=manual", "人工资源", "/AV/待处理", recent),
            )
            connection.execute(
                """
                INSERT INTO javbus
                    (title, magnet, save_path, is_download, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                ("共享资源", "magnet:?xt=shared", "/AV/完成", recent),
            )
            connection.execute(
                """
                INSERT INTO javbus
                    (title, magnet, save_path, is_download, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                ("旧资源", "magnet:?xt=old", "/电影", old),
            )
            connection.execute("ALTER TABLE javbus ADD COLUMN pub_url TEXT")
            connection.execute(
                "UPDATE javbus SET pub_url = ? WHERE magnet = ?",
                ("https://example.test/topic/1", "magnet:?xt=shared"),
            )

    def tearDown(self):
        init.DB_FILE = self.original_db_file
        init.bot_config = self.original_config
        init.CONFIG_FILE = self.original_config_file
        init.STRATEGY_FILE = self.original_strategy_file
        self.temp_dir.cleanup()

    def test_dashboard_groups_by_directory_and_deduplicates(self):
        summary = get_dashboard_summary(days=30, bucket="day")

        self.assertEqual(summary["totals"]["resources"], 2)
        self.assertEqual(summary["totals"]["completed"], 1)
        self.assertEqual(summary["totals"]["manual"], 1)
        self.assertEqual(summary["totals"]["directories"], 2)
        directories = {item["path"]: item for item in summary["directories"]}
        self.assertEqual(directories["/AV/完成"]["completed"], 1)
        self.assertEqual(directories["/AV/待处理"]["manual"], 1)
        self.assertEqual(len(summary["directory_time_series"]), 2)

    def test_dashboard_supports_all_time_and_week_bucket(self):
        summary = get_dashboard_summary(days=0, bucket="week")

        self.assertEqual(summary["range_days"], 0)
        self.assertEqual(summary["bucket"], "week")
        self.assertEqual(summary["totals"]["resources"], 3)

    def test_dashboard_pending_only_counts_active_offline_submissions(self):
        from app.web.services.dashboard import get_tasks

        recent = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        with sqlite3.connect(self.db_path) as connection:
            connection.executemany(
                """
                INSERT INTO javbus
                    (title, magnet, save_path, is_download, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                [
                    ("待提交资源", "magnet:?xt=unsubmitted", "/AV/待提交", recent),
                    ("已忽略资源", "magnet:?xt=ignored", "/AV/已忽略", recent),
                    ("已归档资源", "magnet:?xt=archived", "/AV/已归档", recent),
                ],
            )
            connection.execute(
                """
                INSERT INTO offline_submission
                    (magnet, title, save_path, needs_manual, created_at)
                VALUES (?, ?, ?, -1, ?)
                """,
                ("magnet:?xt=ignored", "已忽略资源", "/AV/已忽略", recent),
            )
            connection.execute(
                """
                INSERT INTO offline_submission_archive
                    (magnet, title, save_path, needs_manual, created_at, archived_at)
                VALUES (?, ?, ?, -1, ?, ?)
                """,
                (
                    "magnet:?xt=archived",
                    "已归档资源",
                    "/AV/已归档",
                    recent,
                    recent,
                ),
            )

        summary = get_dashboard_summary(days=30, bucket="day")
        pending = get_tasks(status="pending")

        self.assertEqual(summary["totals"]["pending"], pending["total"])
        self.assertEqual(summary["totals"]["pending"], 0)
        self.assertEqual(summary["totals"]["unsubmitted"], 1)
        self.assertEqual(summary["totals"]["ignored"], 2)

    def test_sync_directory_collects_all_pages(self):
        from app.core.open_115 import OpenAPI_115

        client = object.__new__(OpenAPI_115)
        client.get_file_info = lambda path: {"file_id": "root"}
        pages = {
            ("root", 0): [
                {"fid": "root-file", "fc": "4", "fn": "root.mp4"},
                {"fid": "season-1", "fc": 0, "fn": "Season 1"},
            ],
            ("season-1", 0): [
                {"fid": "one", "fc": "4", "fn": "one.mkv"},
                {"fid": "nested", "fc": 0, "fn": "Extras"},
            ],
            ("nested", 0): [
                {"fid": "three", "fc": "4", "fn": "three.mp4"},
            ],
        }
        client.get_file_list = (
            lambda params: pages.get((params["cid"], params["offset"]), [])
        )

        result = client.get_sync_dir("/media", limit=2)

        self.assertEqual(
            result,
            ["root.mp4", "Season 1/one.mkv", "Season 1/Extras/three.mp4"],
        )

        failed_client = object.__new__(OpenAPI_115)
        failed_client.get_file_info = lambda path: None
        with self.assertRaisesRegex(RuntimeError, "获取目录信息失败"):
            failed_client.get_sync_dir("/media")

    def test_sync_directories_include_config_strategy_and_database_paths(self):
        from app.web.services.strm_sync import get_sync_directories

        original_config = init.bot_config
        init.bot_config = {
            **original_config,
            "category_folder": [
                {
                    "name": "movies",
                    "display_name": "电影",
                    "path_map": [{"name": "外语电影", "path": "/影视/电影/外语"}],
                }
            ],
            "sehua_spider": {
                "sections": [
                    {"name": "高清", "save_path": "/AV/涩花/高清"},
                ]
            },
        }
        self.strategy_path.write_text(
            yaml.safe_dump(
                {
                    "title_regular": [
                        {
                            "section_name": "高清",
                            "strategy_name": "专题",
                            "pattern": "专题",
                            "specify_save_path": "/AV/涩花/专题",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                INSERT INTO javbus
                    (title, magnet, save_path, is_download, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                (
                    "数据库目录",
                    "magnet:?xt=directory",
                    "/AV/JavBus/数据库目录",
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
        try:
            paths = {item["path"] for item in get_sync_directories()}
            self.assertIn("/影视/电影/外语", paths)
            self.assertIn("/AV/涩花/高清", paths)
            self.assertIn("/AV/涩花/专题", paths)
            self.assertIn("/AV/JavBus/数据库目录", paths)
        finally:
            init.bot_config = original_config

    def test_generate_strm_marks_source_complete_only_after_write(self):
        from app.core.offline_task_retry import generate_strm_file

        strm_root = Path(self.temp_dir.name) / "download-strm"
        original_config = init.bot_config
        init.bot_config = {
            **original_config,
            "strm_mode": "strm_302",
            "strm_root": str(strm_root),
            "openlist_root": "/115",
            "mount_root": "/CloudNAS/115",
        }
        completion = {
            "table": "sehua_data",
            "id": 1,
            "magnet": "magnet:?xt=strm-complete",
        }
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                INSERT INTO sehua_data
                    (id, title, magnet, is_download, created_at)
                VALUES (1, '可靠STRM', ?, 0, datetime('now'))
                """,
                (completion["magnet"],),
            )
            connection.execute(
                """
                INSERT INTO offline_submission
                    (magnet, title, save_path, completed_at, created_at)
                VALUES (?, '可靠STRM', '/AV/测试', NULL, datetime('now'))
                """,
                (completion["magnet"],),
            )
        try:
            generate_strm_file(
                [
                    {
                        "save_path": "/AV/测试",
                        "folder_name": "IPZ-266",
                        "file_name": "IPZ-266.mp4",
                        "image_path": "",
                        "completion": completion,
                    }
                ]
            )
            with sqlite3.connect(self.db_path) as connection:
                source = connection.execute(
                    "SELECT is_download FROM sehua_data WHERE id = 1"
                ).fetchone()
                submission = connection.execute(
                    "SELECT completed_at FROM offline_submission WHERE magnet = ?",
                    (completion["magnet"],),
                ).fetchone()
            self.assertEqual(source[0], 1)
            self.assertIsNotNone(submission[0])
            target = strm_root / "AV" / "测试" / "IPZ-266" / "IPZ-266.strm"
            self.assertEqual(
                target.read_text(encoding="utf-8"),
                "/115/AV/测试/IPZ-266/IPZ-266.mp4",
            )
        finally:
            init.bot_config = original_config

    def test_generate_strm_failure_does_not_mark_source_complete(self):
        from app.core.offline_task_retry import generate_strm_file

        invalid_root = Path(self.temp_dir.name) / "not-a-directory"
        invalid_root.write_text("file", encoding="utf-8")
        original_config = init.bot_config
        init.bot_config = {
            **original_config,
            "strm_mode": "strm_302",
            "strm_root": str(invalid_root),
            "openlist_root": "/115",
        }
        completion = {
            "table": "javbus",
            "id": 9001,
            "magnet": "magnet:?xt=strm-failure",
        }
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                INSERT INTO javbus
                    (id, title, magnet, is_download, created_at)
                VALUES (?, '失败STRM', ?, 0, datetime('now'))
                """,
                (completion["id"], completion["magnet"]),
            )
        try:
            with self.assertRaises(RuntimeError):
                generate_strm_file(
                    [
                        {
                            "save_path": "/AV/测试",
                            "folder_name": "失败",
                            "file_name": "失败.mp4",
                            "image_path": "",
                            "completion": completion,
                        }
                    ]
                )
            with sqlite3.connect(self.db_path) as connection:
                source = connection.execute(
                    "SELECT is_download FROM javbus WHERE id = ?",
                    (completion["id"],),
                ).fetchone()
            self.assertEqual(source[0], 0)
        finally:
            init.bot_config = original_config

    def test_strm_generation_rejects_missing_completed_task_files(self):
        from app.core.offline_task_retry import generate_strm_file

        original_config = init.bot_config
        init.bot_config = {
            **original_config,
            "strm_mode": "strm_302",
            "strm_root": str(Path(self.temp_dir.name) / "missing-files"),
        }
        completion = {
            "table": "sehua_data",
            "id": 777,
            "magnet": "magnet:?xt=missing-strm-file",
        }
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                INSERT INTO sehua_data
                    (id, title, magnet, is_download, created_at)
                VALUES (?, '缺失文件', ?, 0, datetime('now'))
                """,
                (completion["id"], completion["magnet"]),
            )
        try:
            with self.assertRaisesRegex(RuntimeError, "未找到可生成"):
                generate_strm_file(
                    [],
                    [{"task": {"file_id": "completed-task"}, "completion": completion}],
                )
            with sqlite3.connect(self.db_path) as connection:
                source = connection.execute(
                    "SELECT is_download FROM sehua_data WHERE id = ?",
                    (completion["id"],),
                ).fetchone()
            self.assertEqual(source[0], 0)
        finally:
            init.bot_config = original_config

    def test_empty_strm_write_list_is_rejected(self):
        from app.handlers.download_handler import create_strm_file

        original_config = init.bot_config
        init.bot_config = {
            **original_config,
            "strm_mode": "strm_302",
            "strm_root": str(Path(self.temp_dir.name) / "empty-write"),
        }
        try:
            with self.assertRaisesRegex(RuntimeError, "没有找到视频"):
                create_strm_file("/AV/测试/Empty", [])
        finally:
            init.bot_config = original_config

    def test_strm_sync_updates_only_strm_files_and_persists_result(self):
        from app.web.services.strm_sync import (
            get_sync_job,
            start_sync_job,
        )

        strm_root = Path(self.temp_dir.name) / "strm"
        sync_root = strm_root / "影视" / "电影"
        sync_root.mkdir(parents=True)
        (sync_root / "old.strm").write_text("stale", encoding="utf-8")
        (sync_root / "metadata.nfo").write_text("keep", encoding="utf-8")
        (sync_root / "movie.strm").write_text("old", encoding="utf-8")
        original_openapi = init.openapi_115
        original_config = init.bot_config
        init.bot_config = {
            **original_config,
            "strm_mode": "strm_302",
            "strm_root": str(strm_root),
            "openlist_root": "/115",
            "category_folder": [
                {
                    "name": "movies",
                    "display_name": "电影",
                    "path_map": [{"name": "电影", "path": "/影视/电影"}],
                }
            ],
        }

        class FakeOpenApi:
            request_count = 10

            def get_sync_dir(
                self,
                path,
                progress_callback=None,
                cancel_callback=None,
            ):
                self.request_count += 2
                files = ["movie.mp4", "Series/new.mkv"]
                if progress_callback:
                    progress_callback(len(files))
                return files

        init.openapi_115 = FakeOpenApi()
        try:
            job = start_sync_job("admin", "/影视/电影")
            deadline = time.monotonic() + 3
            latest = get_sync_job(job["id"])
            while latest and latest["state"] in ("queued", "running"):
                if time.monotonic() > deadline:
                    self.fail("STRM 同步任务未在预期时间内结束")
                time.sleep(0.02)
                latest = get_sync_job(job["id"])

            self.assertIn(latest["state"], ("completed", "completed_with_errors"))
            self.assertEqual(latest["created_files"], 1)
            self.assertEqual(latest["updated_files"], 1)
            self.assertEqual(latest["deleted_files"], 1)
            self.assertFalse((sync_root / "old.strm").exists())
            self.assertTrue((sync_root / "metadata.nfo").exists())
            self.assertEqual(
                (sync_root / "movie.strm").read_text(encoding="utf-8"),
                "/115/影视/电影/movie.mp4",
            )
            self.assertEqual(
                (sync_root / "Series" / "new.strm").read_text(encoding="utf-8"),
                "/115/影视/电影/Series/new.mkv",
            )
        finally:
            init.openapi_115 = original_openapi
            init.bot_config = original_config

    def test_strm_sync_scan_failure_preserves_existing_strm(self):
        from app.web.services.strm_sync import get_sync_job, start_sync_job

        strm_root = Path(self.temp_dir.name) / "failed-scan"
        existing = strm_root / "影视" / "电影" / "existing.strm"
        existing.parent.mkdir(parents=True)
        existing.write_text("keep-me", encoding="utf-8")
        original_openapi = init.openapi_115
        original_config = init.bot_config
        init.bot_config = {
            **original_config,
            "strm_mode": "strm_302",
            "strm_root": str(strm_root),
            "category_folder": [
                {
                    "name": "movies",
                    "display_name": "电影",
                    "path_map": [{"name": "电影", "path": "/影视/电影"}],
                }
            ],
        }

        class FailingOpenApi:
            request_count = 0

            def get_sync_dir(self, *args, **kwargs):
                raise RuntimeError("115 目录读取失败")

        init.openapi_115 = FailingOpenApi()
        try:
            job = start_sync_job("admin", "/影视/电影")
            deadline = time.monotonic() + 3
            latest = get_sync_job(job["id"])
            while latest and latest["state"] in ("queued", "running"):
                if time.monotonic() > deadline:
                    self.fail("失败任务未在预期时间内结束")
                time.sleep(0.02)
                latest = get_sync_job(job["id"])

            self.assertEqual(latest["state"], "failed")
            self.assertTrue(existing.exists())
            self.assertEqual(existing.read_text(encoding="utf-8"), "keep-me")
        finally:
            init.openapi_115 = original_openapi
            init.bot_config = original_config

    def test_incremental_sync_preserves_strm_when_remote_directory_is_empty(self):
        from app.web.services.strm_sync import get_sync_job, start_sync_job

        strm_root = Path(self.temp_dir.name) / "empty-scan"
        existing = strm_root / "影视" / "电影" / "existing.strm"
        existing.parent.mkdir(parents=True)
        existing.write_text("keep-me", encoding="utf-8")
        original_openapi = init.openapi_115
        original_config = init.bot_config
        init.bot_config = {
            **original_config,
            "strm_mode": "strm_302",
            "strm_root": str(strm_root),
            "category_folder": [
                {
                    "name": "movies",
                    "display_name": "电影",
                    "path_map": [{"name": "电影", "path": "/影视/电影"}],
                }
            ],
        }

        class EmptyOpenApi:
            request_count = 0

            def get_sync_dir(self, *args, **kwargs):
                return []

        init.openapi_115 = EmptyOpenApi()
        try:
            job = start_sync_job("admin", "/影视/电影")
            deadline = time.monotonic() + 3
            latest = get_sync_job(job["id"])
            while latest and latest["state"] in ("queued", "running"):
                if time.monotonic() > deadline:
                    self.fail("空目录增量同步未在预期时间内结束")
                time.sleep(0.02)
                latest = get_sync_job(job["id"])

            self.assertEqual(latest["state"], "completed_with_errors")
            self.assertTrue(existing.exists())
            self.assertEqual(existing.read_text(encoding="utf-8"), "keep-me")
        finally:
            init.openapi_115 = original_openapi
            init.bot_config = original_config

    def test_unstable_remote_scan_preserves_stale_strm(self):
        from app.web.services.strm_sync import get_sync_job, start_sync_job

        strm_root = Path(self.temp_dir.name) / "unstable-scan"
        sync_root = strm_root / "影视" / "电影"
        sync_root.mkdir(parents=True)
        stale = sync_root / "stale.strm"
        stale.write_text("/115/影视/电影/stale.mp4", encoding="utf-8")
        original_openapi = init.openapi_115
        original_config = init.bot_config
        init.bot_config = {
            **original_config,
            "strm_mode": "strm_302",
            "strm_root": str(strm_root),
            "category_folder": [
                {
                    "name": "movies",
                    "display_name": "电影",
                    "path_map": [{"name": "电影", "path": "/影视/电影"}],
                }
            ],
        }

        class UnstableOpenApi:
            request_count = 0

            def __init__(self):
                self.calls = 0

            def get_sync_dir(self, *args, **kwargs):
                self.calls += 1
                return ["current.mp4"] if self.calls == 1 else ["current.mp4", "new.mp4"]

        init.openapi_115 = UnstableOpenApi()
        try:
            job = start_sync_job("admin", "/影视/电影")
            deadline = time.monotonic() + 3
            latest = get_sync_job(job["id"])
            while latest and latest["state"] in ("queued", "running"):
                if time.monotonic() > deadline:
                    self.fail("不稳定扫描任务未在预期时间内结束")
                time.sleep(0.02)
                latest = get_sync_job(job["id"])

            self.assertEqual(latest["state"], "completed_with_errors")
            self.assertTrue(stale.exists())
            self.assertTrue(any("两次扫描之间发生变化" in item["error"] for item in latest["detail"]))
        finally:
            init.openapi_115 = original_openapi
            init.bot_config = original_config

    def test_sehua_data_uses_cursor_pagination_and_exports_only_magnets(self):
        with sqlite3.connect(self.db_path) as connection:
            connection.executemany(
                """
                INSERT INTO sehua_data
                    (section_name, title, movie_type, magnet, publish_date, is_download, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("高清字幕", "资源一", "无码", "magnet:?xt=urn:btih:one", "2026-01-01", 1, "2026-01-01"),
                    ("高清字幕", "资源二", "有码", "magnet:?xt=urn:btih:two", "2026-01-15", 1, "2026-01-15"),
                    ("欧美专区", "资源三", "无码", "", "2026-02-01", 1, "2026-02-01"),
                    ("欧美专区", "资源四", "无码", "magnet:?xt=urn:btih:four", "2026-02-10", 1, "2026-02-10"),
                    ("待验证", "无效资源", "其他", "magnet:?xt=urn:btih:hidden", "2026-02-11", 0, "2026-02-11"),
                ],
            )

        first_page = get_sehua_data(page_size=1)
        self.assertEqual([item["id"] for item in first_page["items"]], [4])
        self.assertTrue(first_page["has_more"])
        self.assertEqual(first_page["next_cursor"], 4)
        second_page = get_sehua_data(page_size=1, cursor=first_page["next_cursor"])
        self.assertEqual([item["id"] for item in second_page["items"]], [3])

        filtered = get_sehua_data(
            page_size=20,
            section_name="高清字幕",
            title="资源二",
            date_from="2026-01-10",
            date_to="2026-01-31",
        )
        self.assertEqual([item["title"] for item in filtered["items"]], ["资源二"])
        self.assertEqual(filtered["total"], 1)
        jumped = get_sehua_data(page_size=1, page=3)
        self.assertEqual([item["title"] for item in jumped["items"]], ["资源二"])
        self.assertEqual(jumped["total"], 4)
        self.assertEqual(jumped["page"], 3)
        self.assertEqual(get_sehua_filter_options(), {
            "sections": ["欧美专区", "高清字幕"],
            "movie_types": ["无码", "有码"],
        })
        all_items = get_sehua_data(page_size=20)["items"]
        self.assertTrue(all(item["is_download"] == 1 for item in all_items))

        exported = b"".join(
            iter_sehua_magnets(section_name="高清字幕", movie_type="有码")
        ).decode("utf-8")
        self.assertEqual(exported, "magnet:?xt=urn:btih:two\n")
        all_exported = b"".join(iter_sehua_magnets()).decode("utf-8")
        self.assertNotIn("magnet:?xt=urn:btih:hidden", all_exported)
        title_exported = b"".join(iter_sehua_magnets(title="资源二")).decode("utf-8")
        self.assertEqual(title_exported, "magnet:?xt=urn:btih:two\n")
        self.assertEqual(
            build_sehua_export_filename(
                section_name="高清/字幕",
                movie_type="无码",
                date_from="2026-01-01",
                date_to="2026-01-31",
            ),
            "花堂影志-高清_字幕-无码-2026-01-01至2026-01-31.txt",
        )

    def test_auth_and_log_redaction(self):
        self.assertEqual(get_version(), "v3.5.2")
        self.assertTrue(validate_credentials("admin", "test-password"))
        self.assertFalse(validate_credentials("admin", "wrong"))
        token = _sign({"username": "admin", "expires_at": 4102444800})
        self.assertEqual(_verify(token), {"username": "admin", "expires_at": 4102444800})

        redacted = redact_text("bot_token=123456:secret access_token: abcdef")
        self.assertNotIn("123456:secret", redacted)
        self.assertNotIn("abcdef", redacted)
        self.assertIn("***REDACTED***", redacted)

    def test_manual_task_actions_only_touch_manual_rows(self):
        from app.web.services.dashboard import get_tasks

        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                UPDATE offline_submission
                SET next_retry_at = datetime('now', '-1 hour')
                WHERE magnet = ?
                """,
                ("magnet:?xt=manual",),
            )
        tasks = get_tasks(page=1, page_size=20, status="manual")
        self.assertIn("source_url", tasks["items"][0])
        self.assertIsNone(tasks["items"][0]["next_retry_at"])
        self.assertEqual(tasks["items"][0]["retry_state"], "manual")
        detail = get_task_detail("magnet:?xt=manual")
        self.assertIn("source_url", detail)
        self.assertIsNone(detail["source_url"])
        self.assertIsNone(detail["next_retry_at"])
        self.assertEqual(detail["retry_state"], "manual")
        self.assertEqual(detail["max_submit_attempts"], 2)
        self.assertEqual(
            update_manual_submissions("retry", ["magnet:?xt=shared"]),
            0,
        )
        self.assertEqual(
            update_manual_submissions("ignore", ["magnet:?xt=manual"]),
            1,
        )

        with sqlite3.connect(self.db_path) as connection:
            ignored = connection.execute(
                "SELECT needs_manual FROM offline_submission WHERE magnet = ?",
                ("magnet:?xt=manual",),
            ).fetchone()
            completed = connection.execute(
                "SELECT needs_manual FROM offline_submission WHERE magnet = ?",
                ("magnet:?xt=shared",),
            ).fetchone()
        self.assertEqual(ignored[0], -1)
        self.assertEqual(completed[0], 0)

        self.assertEqual(
            update_manual_submissions("retry", ["magnet:?xt=manual"]),
            1,
        )
        with sqlite3.connect(self.db_path) as connection:
            restored = connection.execute(
                "SELECT needs_manual, retry_count, next_retry_at FROM offline_submission WHERE magnet = ?",
                ("magnet:?xt=manual",),
            ).fetchone()
        self.assertEqual(restored[0], 0)
        self.assertEqual(restored[1], 0)
        self.assertIsNone(restored[2])

    def test_task_retry_display_states_are_explicit(self):
        magnet = "magnet:?xt=manual"
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                UPDATE offline_submission
                SET needs_manual = 0, retry_count = 1, last_status = -1,
                    next_retry_at = NULL
                WHERE magnet = ?
                """,
                (magnet,),
            )

        task = get_task_detail(magnet)
        self.assertEqual(task["retry_state"], "waiting_retry")
        self.assertIsNotNone(task["next_retry_at"])

        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                UPDATE offline_submission
                SET retry_count = 2, next_retry_at = datetime('now', '+1 hour')
                WHERE magnet = ?
                """,
                (magnet,),
            )
        self.assertEqual(get_task_detail(magnet)["retry_state"], "cooldown")

        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                UPDATE offline_submission
                SET next_retry_at = NULL
                WHERE magnet = ?
                """,
                (magnet,),
            )
        task = get_task_detail(magnet)
        self.assertEqual(task["retry_state"], "retry_exhausted")
        self.assertIsNone(task["next_retry_at"])

    def test_expired_retry_cooldown_is_cleared(self):
        from app.core.offline_task_retry import _filter_pending_offline_items

        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                UPDATE offline_submission
                SET next_retry_at = datetime('now', '-1 hour')
                WHERE magnet = ?
                """,
                ("magnet:?xt=manual",),
            )

        self.assertEqual(_filter_pending_offline_items([]), [])

        with sqlite3.connect(self.db_path) as connection:
            cooldown = connection.execute(
                "SELECT next_retry_at FROM offline_submission WHERE magnet = ?",
                ("magnet:?xt=manual",),
            ).fetchone()
        self.assertIsNone(cooldown[0])

    def test_next_offline_retry_schedule(self):
        from app.web.services.dashboard import _next_offline_retry_at

        self.assertEqual(
            _next_offline_retry_at(datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)),
            "2026-12-07 10:00:00",
        )
        self.assertEqual(
            _next_offline_retry_at(datetime(2026, 12, 7, 11, 0, tzinfo=timezone.utc)),
            "2026-12-08 01:00:00",
        )

    def test_task_search_filters_before_pagination(self):
        from app.web.services.dashboard import get_tasks

        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                INSERT INTO offline_submission
                    (magnet, title, save_path, needs_manual, created_at)
                VALUES (?, ?, ?, -1, datetime('now'))
                """,
                ("magnet:?xt=search-newest", "最新资源", "/AV/ignored/newest"),
            )
            connection.execute(
                """
                INSERT INTO offline_submission
                    (magnet, title, save_path, needs_manual, created_at)
                VALUES (?, ?, ?, -1, datetime('now', '-1 day'))
                """,
                ("magnet:?xt=search-target", "目标 MREC-016", "/AV/ignored/target"),
            )

        result = get_tasks(page=1, page_size=1, status="ignored", keyword="MREC-016")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["title"], "目标 MREC-016")

    def test_ignored_task_can_be_archived_and_restored(self):
        from app.core.offline_task_retry import _remember_submission_metadata
        from app.web.services.dashboard import get_tasks

        magnet = "magnet:?xt=manual"
        self.assertEqual(
            update_manual_submissions("archive", [magnet]),
            1,
        )

        archived = get_tasks(status="archived")
        ignored = get_tasks(status="ignored")
        self.assertEqual(archived["total"], 1)
        self.assertEqual(archived["items"][0]["magnet"], magnet)
        self.assertEqual(archived["items"][0]["retry_state"], "archived")
        self.assertEqual(ignored["total"], 0)

        _remember_submission_metadata(
            [{"magnet": magnet, "title": "人工资源", "save_path": "/AV/待处理"}]
        )
        with sqlite3.connect(self.db_path) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT 1 FROM offline_submission WHERE magnet = ?",
                    (magnet,),
                ).fetchone()
            )

        detail = get_task_detail(magnet)
        self.assertEqual(detail["retry_state"], "archived")
        self.assertIsNotNone(detail["archived_at"])

        self.assertEqual(
            update_manual_submissions("retry", [magnet]),
            1,
        )
        restored = get_task_detail(magnet)
        self.assertEqual(restored["retry_state"], "processing")
        self.assertEqual(restored["retry_count"], 0)
        self.assertIsNone(restored["archived_at"])
        self.assertEqual(get_tasks(status="archived")["total"], 0)

    def test_postcheck_excludes_unsubmitted_ignored_items(self):
        from app.core.offline_task_retry import _postcheck_items

        ignored = {"magnet": "magnet:?xt=urn:btih:ignored", "title": "已忽略"}
        submitted = {"magnet": "magnet:?xt=urn:btih:submitted", "title": "已提交"}
        active = {"magnet": "magnet:?xt=urn:btih:active", "title": "运行中"}
        offline_tasks = [{"url": active["magnet"], "status": 1}]

        result = _postcheck_items(
            [ignored, submitted, active],
            offline_tasks,
            {submitted["magnet"]},
        )

        self.assertEqual(
            [item["title"] for item in result],
            ["已提交", "运行中"],
        )

    def test_subscription_rejects_duplicate_running_job(self):
        original_runner = operations._run_subscription
        operations._run_subscription = lambda source_id: time.sleep(0.15)
        try:
            first = operations.start_subscription("admin", "javbus")
            with self.assertRaises(RuntimeError):
                operations.start_subscription("admin", "javbus")
            deadline = time.monotonic() + 2
            while operations.get_operation(first["id"])["state"] == "running":
                if time.monotonic() > deadline:
                    self.fail("后台订阅任务未结束")
                time.sleep(0.02)
            self.assertEqual(
                operations.get_operation(first["id"])["state"],
                "completed",
            )
        finally:
            operations._run_subscription = original_runner

    def test_config_preview_redacts_secrets_and_save_creates_backup(self):
        preview = preview_config_changes(
            {
                "log_level": "debug",
                "bot_token": MASKED_SECRET,
                "web_console.password": "new-password",
            }
        )
        self.assertNotIn("real-secret-token", preview["diff"])
        self.assertNotIn("new-password", preview["diff"])
        self.assertIn("log_level", preview["diff"])
        self.assertTrue(preview["restart_required"])

        result = save_config_changes(
            "admin",
            {
                "log_level": "debug",
                "bot_token": MASKED_SECRET,
            },
        )
        self.assertTrue(result["saved"])
        self.assertTrue(Path(str(self.config_path) + ".bak").is_file())
        saved = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["log_level"], "debug")
        self.assertEqual(saved["bot_token"], "real-secret-token")
        self.assertEqual(saved["future_extension"]["nested"]["value"], "unchanged")

    def test_dynamic_directory_schema_and_validation(self):
        from app.web.services.config_center import get_config_schema

        schema = get_config_schema()
        group_ids = [group["id"] for group in schema["groups"]]
        self.assertIn("directories", group_ids)
        self.assertIn("sehua", group_ids)
        self.assertIn("javbus", group_ids)
        self.assertIn("t66y", group_ids)
        field_paths = {
            field["path"]
            for group in schema["groups"]
            for section in group["sections"]
            for field in section["fields"]
        }
        self.assertIn("category_folder", field_paths)
        self.assertIn("sehua_spider.sections", field_paths)
        self.assertIn("rsshub.javbus.category", field_paths)
        self.assertIn("rsshub.t66y.sections", field_paths)

        result = preview_config_changes(
            {
                "category_folder": [
                    {
                        "name": "movies",
                        "display_name": "电影",
                        "media_type": "movie",
                        "path_map": [{"name": "外语电影", "path": "/影视/电影/外语电影"}],
                    },
                    {
                        "name": "series",
                        "display_name": "剧集",
                        "media_type": "series",
                        "path_map": [{"name": "外语剧集", "path": "/影视/剧集/外语剧集"}],
                    },
                ],
                "sehua_spider.sections": [
                    {"name": "国产原创", "save_path": "/AV/涩花/国产原创"}
                ],
            }
        )
        self.assertIn("category_folder", result["changes"])
        self.assertEqual(
            result["changes"]["category_folder"]["after"][1]["media_type"],
            "series",
        )
        self.assertIn("sehua_spider.sections", result["changes"])

        with self.assertRaises(ValueError):
            preview_config_changes(
                {"sehua_spider.sections": [{"name": "", "save_path": "/AV"}]}
            )

    def test_cron_config_legacy_conversion_and_full_preview(self):
        from app.web.services.config_center import get_config_schema
        from app.core.scheduler import get_sync_cron

        config_path = Path(init.CONFIG_FILE)
        current = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        current["av_daily_update"] = {
            "enable": True,
            "sync_time": "20:30",
        }
        config_path.write_text(
            yaml.safe_dump(current, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        schema = get_config_schema()
        fields = {
            field["path"]: field
            for group in schema["groups"]
            for section in group["sections"]
            for field in section["fields"]
        }
        self.assertEqual(fields["av_daily_update.cron"]["value"], "30 20 * * *")

        init.bot_config = {
            **init.bot_config,
            "av_daily_update": {"sync_time": "20:30"},
            "sehua_spider": {"cron": "0 */6 * * *"},
        }
        self.assertEqual(get_sync_cron("jav"), "30 20 * * *")
        self.assertEqual(get_sync_cron("sehua"), "0 */6 * * *")

        preview = preview_config_changes(
            {"av_daily_update.cron": "15 3 * * 1,4"}
        )
        self.assertIn("cron: 15 3 * * 1,4", preview["final_yaml"])
        self.assertTrue(preview["changed_lines"])
        self.assertNotIn("real-secret-token", preview["final_yaml"])

    def test_category_id_is_generated_and_javbus_input_remains_editable(self):
        result = preview_config_changes(
            {
                "category_folder": [
                    {
                        "display_name": "新分类",
                        "path_map": [{"name": "默认目录", "path": "/AV/新分类"}],
                    }
                ],
                "rsshub.javbus.category": [
                    {
                        "name": "厂商",
                        "route": "/javbus/search",
                        "need_input": True,
                        "save_path": "/AV/JavBus/厂商",
                    }
                ],
            }
        )
        category = result["changes"]["category_folder"]["after"][0]
        javbus = result["changes"]["rsshub.javbus.category"]["after"][0]
        self.assertTrue(category["name"].startswith("category_") or "_" in category["name"])
        self.assertEqual(category["media_type"], "movie")
        self.assertTrue(javbus["need_input"])

    def test_web_password_is_hashed_on_save(self):
        result = save_config_changes(
            "admin",
            {"web_console.password": "strong-local-password"},
        )
        self.assertTrue(result["saved"])
        saved = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        self.assertNotIn("password", saved["web_console"])
        self.assertTrue(saved["web_console"]["password_hash"].startswith("pbkdf2_sha256$"))
        init.bot_config = saved
        self.assertTrue(validate_credentials("admin", "strong-local-password"))
        self.assertFalse(validate_credentials("admin", "wrong-password"))

    def test_blank_secret_fields_preserve_existing_values(self):
        before = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        preview = preview_config_changes(
            {
                "log_level": "warning",
                "bot_token": "",
                "ai.api_key": "",
            }
        )
        result = save_config_changes(
            "admin",
            {
                "log_level": "warning",
                "bot_token": "",
                "ai.api_key": "",
            },
        )
        after = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(after["bot_token"], before["bot_token"])
        self.assertNotIn("ai", after)
        self.assertTrue(result["saved"])
        self.assertTrue(preview["secrets_redacted"])

    def test_sehua_strategy_preview_and_save(self):
        from app.web.services.config_center import get_config_schema

        schema = get_config_schema()
        sehua = next(group for group in schema["groups"] if group["id"] == "sehua")
        strategy_field = next(
            field
            for section in sehua["sections"]
            for field in section["fields"]
            if field["path"] == "strategy.title_regular"
        )
        self.assertEqual(strategy_field["value"][0]["section_name"], "高清中文字幕")
        self.assertTrue(strategy_field["columns"][0]["options"])
        self.assertIn(
            "require_heat",
            {column["key"] for column in strategy_field["columns"]},
        )
        self.assertIn(
            "require_reward",
            {column["key"] for column in strategy_field["columns"]},
        )

        preview = preview_config_changes(
            {
                "strategy.title_regular": [
                    {
                        "section_name": "高清中文字幕",
                        "strategy_name": "无码破解",
                        "pattern": "无码破解",
                        "require_heat": True,
                        "require_reward": False,
                        "specify_save_path": "/AV/涩花/无码破解",
                    }
                ]
            }
        )
        self.assertTrue(preview["strategy_changed"])
        self.assertIn("无码破解", preview["final_strategy_yaml"])
        result = save_config_changes("admin", {
            "strategy.title_regular": [
                {
                    "section_name": "高清中文字幕",
                    "strategy_name": "无码破解",
                    "pattern": "无码破解",
                    "require_heat": True,
                    "require_reward": False,
                    "specify_save_path": "/AV/涩花/无码破解",
                }
            ]
        })
        self.assertTrue(result["saved"])
        saved = yaml.safe_load(self.strategy_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["title_regular"][0]["pattern"], "无码破解")
        self.assertTrue(saved["title_regular"][0]["require_heat"])
        self.assertFalse(saved["title_regular"][0]["require_reward"])
        self.assertTrue(Path(str(self.strategy_path) + ".bak").is_file())

        with self.assertRaises(ValueError):
            preview_config_changes({
                "strategy.title_regular": [{
                    "section_name": "高清中文字幕",
                    "strategy_name": "非法正则",
                    "pattern": "[",
                    "specify_save_path": "",
                }]
            })

    def test_sehua_list_strategy_supports_heat_and_reward_labels(self):
        from app.core.sehua_spider import match_strategy, parse_section_page

        original_logger = init.logger
        init.logger = SimpleNamespace(
            debug=lambda *args, **kwargs: None,
            info=lambda *args, **kwargs: None,
        )
        html = """
        <table>
          <tbody id="normalthread_123">
            <tr>
              <td class="common">
                <a class="s xst" href="thread-123-1-1.html">无码破解 ABC-123</a>
                <img title="热度: 82" src="hot.gif">
                <img title="帖子被加分" src="reward.gif">
              </td>
              <td class="by">
                <em><span title="2026-12-28">今天</span></em>
              </td>
            </tr>
          </tbody>
        </table>
        """
        strategy = {
            "title_regular": [
                {
                    "section_name": "高清中文字幕",
                    "strategy_name": "热门加分",
                    "pattern": "无码破解",
                    "require_heat": True,
                    "require_reward": True,
                    "specify_save_path": "/AV/涩花/热门",
                }
            ]
        }
        self.strategy_path.write_text(
            yaml.safe_dump(strategy, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )

        try:
            topics = parse_section_page(
                html, "2026-12-28", 1, "高清中文字幕"
            )

            self.assertEqual(len(topics), 1)
            self.assertTrue(topics[0]["has_heat"])
            self.assertTrue(topics[0]["has_reward"])
            matched, save_path = match_strategy(
                {
                    "section_name": "高清中文字幕",
                    "title": "无码破解 ABC-123",
                    "save_path": "/AV/涩花/默认",
                    "has_heat": topics[0]["has_heat"],
                    "has_reward": topics[0]["has_reward"],
                }
            )
            self.assertTrue(matched)
            self.assertEqual(save_path, "/AV/涩花/热门")
        finally:
            init.logger = original_logger

    def test_sehua_label_strategy_rejects_missing_tag_and_keeps_legacy_rule(self):
        from app.core.sehua_spider import match_strategy

        original_logger = init.logger
        init.logger = SimpleNamespace(info=lambda *args, **kwargs: None)
        self.strategy_path.write_text(
            yaml.safe_dump(
                {
                    "title_regular": [
                        {
                            "section_name": "高清中文字幕",
                            "strategy_name": "热门",
                            "pattern": "无码破解",
                            "require_heat": True,
                            "require_reward": False,
                            "specify_save_path": "/AV/热门",
                        },
                        {
                            "section_name": "高清中文字幕",
                            "strategy_name": "普通兼容",
                            "pattern": "无码破解",
                            "specify_save_path": "/AV/普通",
                        },
                    ]
                },
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )

        try:
            matched, save_path = match_strategy(
                {
                    "section_name": "高清中文字幕",
                    "title": "无码破解 ABC-123",
                    "save_path": "/AV/默认",
                    "has_heat": False,
                    "has_reward": False,
                }
            )

            self.assertTrue(matched)
            self.assertEqual(save_path, "/AV/普通")
        finally:
            init.logger = original_logger

    def test_sehua_label_strategy_rejects_when_no_fallback_matches(self):
        from app.core.sehua_spider import match_strategy

        original_logger = init.logger
        init.logger = SimpleNamespace(info=lambda *args, **kwargs: None)
        self.strategy_path.write_text(
            yaml.safe_dump(
                {
                    "title_regular": [
                        {
                            "section_name": "高清中文字幕",
                            "strategy_name": "仅加分",
                            "pattern": ".+",
                            "require_reward": True,
                            "specify_save_path": "/AV/加分",
                        }
                    ]
                },
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        try:
            matched, save_path = match_strategy(
                {
                    "section_name": "高清中文字幕",
                    "title": "普通资源",
                    "save_path": "/AV/默认",
                    "has_heat": True,
                    "has_reward": False,
                }
            )
            self.assertFalse(matched)
            self.assertEqual(save_path, "")
        finally:
            init.logger = original_logger

    def test_empty_sehua_pattern_defaults_to_match_all(self):
        from app.core.sehua_spider import match_strategy

        original_logger = init.logger
        init.logger = SimpleNamespace(info=lambda *args, **kwargs: None)
        self.strategy_path.write_text(
            yaml.safe_dump(
                {
                    "title_regular": [
                        {
                            "section_name": "高清中文字幕",
                            "strategy_name": "全部",
                            "pattern": "",
                            "require_heat": False,
                            "require_reward": False,
                            "specify_save_path": "/AV/全部",
                        }
                    ]
                },
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        try:
            matched, save_path = match_strategy(
                {
                    "section_name": "高清中文字幕",
                    "title": "任意标题",
                    "save_path": "/AV/默认",
                }
            )
            self.assertTrue(matched)
            self.assertEqual(save_path, "/AV/全部")

            preview = preview_config_changes(
                {
                    "strategy.title_regular": [
                        {
                            "section_name": "高清中文字幕",
                            "strategy_name": "全部",
                            "pattern": "",
                            "specify_save_path": "/AV/全部",
                        }
                    ]
                }
            )
            self.assertIn("pattern: .+", preview["final_strategy_yaml"])
        finally:
            init.logger = original_logger

    def test_health_and_same_origin_controls(self):
        from app.web.server import create_app
        from fastapi.testclient import TestClient

        client = TestClient(create_app())
        health = client.get("/healthz")
        self.assertEqual(health.status_code, 200)
        self.assertIn(health.json()["status"], {"ok", "degraded"})
        response = client.post(
            "/api/auth/login",
            headers={"Origin": "https://evil.example"},
            json={"username": "admin", "password": "wrong"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")


class TelegramSessionServiceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_session_file = init.TG_SESSION_FILE
        self.original_config = init.bot_config
        init.TG_SESSION_FILE = str(Path(self.temp_dir.name) / "user_session.session")
        init.bot_config = {
            "tg_api_id": "12345",
            "tg_api_hash": "valid-api-hash",
        }

        from app.web.services import telegram_session

        self.service = telegram_session
        self.original_client = telegram_session.TelegramClient
        telegram_session._flows.clear()
        telegram_session._active_flow_id = None
        telegram_session._validation_in_progress = False
        telegram_session._validation_result = {
            "state": "unchecked",
            "checked_at": None,
            "account": None,
            "detail": None,
        }

        test = self

        class FakeTelegramClient:
            require_password = False
            password_attempts = 0
            authorized = False

            def __init__(self, **kwargs):
                self.session_path = f"{kwargs['session']}.session"
                test.client = self

            async def connect(self):
                return True

            async def disconnect(self):
                return None

            async def is_user_authorized(self):
                return self.authorized

            async def send_code_request(self, phone):
                self.phone = phone
                return SimpleNamespace(phone_code_hash="phone-code-hash")

            async def sign_in(self, **kwargs):
                if "code" in kwargs and self.require_password:
                    from telethon.errors import SessionPasswordNeededError

                    raise SessionPasswordNeededError(request=None)
                self.password_attempts += 1
                Path(self.session_path).write_text("generated-session", encoding="utf-8")

            async def get_me(self):
                return SimpleNamespace(first_name="测试用户", username="test_user")

        self.fake_client = FakeTelegramClient
        telegram_session.TelegramClient = FakeTelegramClient

    def tearDown(self):
        self.service.TelegramClient = self.original_client
        self.service._flows.clear()
        self.service._active_flow_id = None
        self.service._validation_in_progress = False
        init.TG_SESSION_FILE = self.original_session_file
        init.bot_config = self.original_config
        self.temp_dir.cleanup()

    async def test_code_login_replaces_session_only_after_success(self):
        Path(init.TG_SESSION_FILE).write_text("old-session", encoding="utf-8")

        flow = await self.service.start_telegram_session(
            "admin", "+8613812345678", replace=True
        )
        self.assertEqual(flow["state"], "awaiting_code")
        self.assertEqual(flow["phone_masked"], "+861****5678")
        self.assertEqual(Path(init.TG_SESSION_FILE).read_text(), "old-session")

        completed = await self.service.submit_telegram_code(
            "admin", flow["request_id"], "12345"
        )
        self.assertEqual(completed["state"], "completed")
        self.assertEqual(completed["account"]["username"], "test_user")
        self.assertEqual(
            Path(init.TG_SESSION_FILE).read_text(encoding="utf-8"),
            "generated-session",
        )
        self.assertEqual(Path(init.TG_SESSION_FILE).stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.service._flows)

    async def test_two_factor_password_is_a_separate_safe_step(self):
        self.fake_client.require_password = True
        flow = await self.service.start_telegram_session(
            "admin", "+8613812345678"
        )
        password_flow = await self.service.submit_telegram_code(
            "admin", flow["request_id"], "12345"
        )
        self.assertEqual(password_flow["state"], "awaiting_password")
        self.assertFalse(Path(init.TG_SESSION_FILE).exists())

        completed = await self.service.submit_telegram_password(
            "admin", flow["request_id"], "secret-password"
        )
        self.assertEqual(completed["state"], "completed")
        self.assertTrue(Path(init.TG_SESSION_FILE).is_file())

    async def test_cancel_removes_temporary_state_and_preserves_existing_session(self):
        target = Path(init.TG_SESSION_FILE)
        target.write_text("old-session", encoding="utf-8")
        flow = await self.service.start_telegram_session(
            "admin", "+8613812345678", replace=True
        )

        result = await self.service.cancel_telegram_session(
            "admin", flow["request_id"]
        )

        self.assertTrue(result["cancelled"])
        self.assertEqual(target.read_text(encoding="utf-8"), "old-session")
        self.assertFalse(list(target.parent.glob(".telegram-login-*")))
        self.assertIsNone(self.service._active_flow_id)

    async def test_session_validity_check_uses_cache_and_preserves_file(self):
        target = Path(init.TG_SESSION_FILE)
        target.write_text("existing-session", encoding="utf-8")
        self.fake_client.authorized = True

        first = await self.service.check_telegram_session(force=True)
        self.assertEqual(first["state"], "valid")
        self.assertEqual(first["account"]["username"], "test_user")
        self.assertEqual(target.read_text(encoding="utf-8"), "existing-session")

        self.fake_client.authorized = False
        cached = await self.service.check_telegram_session()
        self.assertEqual(cached["state"], "valid")

        refreshed = await self.service.check_telegram_session(force=True)
        self.assertEqual(refreshed["state"], "invalid")
        self.assertEqual(target.read_text(encoding="utf-8"), "existing-session")


if __name__ == "__main__":
    unittest.main()
