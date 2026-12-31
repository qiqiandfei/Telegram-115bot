import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "app") not in sys.path:
    sys.path.insert(0, str(ROOT / "app"))

import init
from app.core import offline_task_retry
from app.handlers import download_handler
from app.utils.strm_path import (
    MAX_PATH_COMPONENT_BYTES,
    safe_path_component,
    safe_relative_path,
    write_strm_atomically,
)
from app.web.services import strm_sync


class OfflineStrmFixesTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.original_db_file = init.DB_FILE
        self.original_config = init.bot_config
        self.original_openapi = init.openapi_115
        self.original_logger = init.logger
        self.original_aria2 = init.aria2_client
        self.original_image_path = init.IMAGE_PATH

        init.DB_FILE = str(self.root / "db.sqlite")
        init.IMAGE_PATH = str(self.root / "images")
        init.aria2_client = None
        init.logger = mock.MagicMock()
        init.bot_config = {
            "allowed_user": 123456,
            "strm_mode": "strm_302",
            "strm_root": str(self.root / "strm"),
            "openlist_root": "/115",
            "mount_root": "/CloudNAS/115",
            "sehua_spider": {
                "notify_me": True,
                "sort_by_year_month": False,
                "sections": [
                    {"name": "国产原创", "save_path": "/AV/涩花/国产原创"},
                    {"name": "亚洲无码原创", "save_path": "/AV/涩花/亚洲无码原创"},
                ],
            },
            "offline_protection": {
                "enable": True,
                "reserve_quota": 5,
                "hard_timeout_hours": 24,
                "retry_cooldown_hours": 12,
                "max_submit_attempts": 2,
            },
        }
        self._init_db()

    def tearDown(self):
        init.DB_FILE = self.original_db_file
        init.bot_config = self.original_config
        init.openapi_115 = self.original_openapi
        init.logger = self.original_logger
        init.aria2_client = self.original_aria2
        init.IMAGE_PATH = self.original_image_path
        self.temp_dir.cleanup()

    def _init_db(self):
        with sqlite3.connect(init.DB_FILE) as conn:
            conn.execute(
                """
                CREATE TABLE sehua_data (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    section_name TEXT,
                    av_number TEXT,
                    title TEXT,
                    movie_type TEXT,
                    size TEXT,
                    magnet TEXT,
                    post_url TEXT,
                    publish_date TEXT,
                    pub_url TEXT,
                    image_path TEXT,
                    save_path TEXT,
                    is_download INTEGER DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE offline_submission (
                    magnet TEXT PRIMARY KEY,
                    title TEXT,
                    source TEXT,
                    retry_count INTEGER DEFAULT 0,
                    first_seen_at TEXT,
                    last_submitted_at TEXT,
                    last_status INTEGER,
                    next_retry_at TEXT,
                    needs_manual INTEGER DEFAULT 0,
                    notified_at TEXT,
                    completed_at TEXT,
                    archived_at TEXT
                )
                """
            )

    def test_long_filename_and_short_atomic_temp_name(self):
        # Exact 224-byte filename from production log that previously triggered Errno 36
        # because temp file added +38 bytes (262 > 255).
        real_stem = (
            "489155.com@【AI增强】浪味小仙女【姐姐被操喷水了】"
            "姐姐长姐姐短长大要把姐姐操，先用手和玩具把姐姐搞喷水后，"
            "在往姐姐嫩逼里来一发“精髓”姐姐被操喷水了】"
        )
        strm_name = safe_path_component(real_stem, suffix=".strm")
        self.assertLessEqual(len(strm_name.encode("utf-8")), MAX_PATH_COMPONENT_BYTES)
        target = self.root / "strm" / strm_name
        remote_content = f"/115/AV/涩花/国产原创/202612/{real_stem}.mp4"
        write_strm_atomically(target, remote_content)
        self.assertTrue(target.exists())
        self.assertEqual(target.read_text(encoding="utf-8"), remote_content)

        # Even longer >300-byte names must be truncated deterministically without collisions
        very_long_a = "超长标题测试" * 20 + "_A"
        very_long_b = "超长标题测试" * 20 + "_B"
        safe_a = safe_path_component(very_long_a, suffix=".strm")
        safe_b = safe_path_component(very_long_b, suffix=".strm")
        self.assertLessEqual(len(safe_a.encode("utf-8")), MAX_PATH_COMPONENT_BYTES)
        self.assertLessEqual(len(safe_b.encode("utf-8")), MAX_PATH_COMPONENT_BYTES)
        self.assertTrue(safe_a.endswith(".strm"))
        self.assertNotEqual(safe_a, safe_b)
        self.assertEqual(safe_a, safe_path_component(very_long_a, suffix=".strm"))

        # Overlong directory segments are also truncated safely
        safe_dir = safe_relative_path(Path("AV") / very_long_a)
        for part in safe_dir.parts:
            self.assertLessEqual(len(part.encode("utf-8")), MAX_PATH_COMPONENT_BYTES)

    def test_strm_sync_and_download_handler_handle_overlong_names(self):
        overlong_folder = "超长目录名" * 25
        overlong_file = "超长视频文件名" * 25 + ".mp4"
        strm_root = (self.root / "strm").resolve()

        target, remote_file = strm_sync._local_target(
            "/AV/涩花", f"{overlong_folder}/{overlong_file}", strm_root
        )
        content = strm_sync._strm_content(
            remote_file, "strm_302", Path("/CloudNAS/115"), Path("/115")
        )
        strm_sync._write_atomically(target, content)
        self.assertTrue(target.exists())
        # Content must preserve the full original 115 path
        self.assertEqual(content, f"/115/AV/涩花/{overlong_folder}/{overlong_file}")
        self.assertEqual(target.read_text(encoding="utf-8"), content)

        # download_handler.create_strm_file
        written = download_handler.create_strm_file(
            f"/AV/测试/{overlong_folder}", [overlong_file]
        )
        self.assertEqual(written, 1)

    def test_generate_strm_file_marks_succeeded_tasks_even_on_partial_failure(self):
        with sqlite3.connect(init.DB_FILE) as conn:
            conn.execute(
                "INSERT INTO sehua_data (id, section_name, title, magnet, save_path, is_download) "
                "VALUES (1, '国产原创', 'OK片', 'magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', '/AV/涩花/国产原创', 0)"
            )
            conn.execute(
                "INSERT INTO sehua_data (id, section_name, title, magnet, save_path, is_download) "
                "VALUES (2, '国产原创', 'FAIL片', 'magnet:?xt=urn:btih:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', '/AV/涩花/国产原创', 0)"
            )

        comp_ok = {
            "table": "sehua_data",
            "id": 1,
            "magnet": "magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        }
        comp_fail = {
            "table": "sehua_data",
            "id": 2,
            "magnet": "magnet:?xt=urn:btih:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        }
        result = [
            {
                "save_path": "/AV/涩花/国产原创",
                "folder_name": "ok_folder",
                "file_name": "ok_video.mp4",
                "image_path": "",
                "completion": comp_ok,
            },
            {
                "save_path": "/AV/涩花/国产原创",
                "folder_name": "fail_folder",
                "file_name": "fail_video.mp4",
                "image_path": "",
                "completion": comp_fail,
            },
        ]

        original_write = offline_task_retry.write_strm_atomically

        def flaky_write(path, content):
            if "fail_video" in str(path):
                raise OSError("simulated disk error")
            return original_write(path, content)

        completed_out = set()
        with mock.patch.object(offline_task_retry, "write_strm_atomically", side_effect=flaky_write):
            with self.assertRaises(RuntimeError):
                offline_task_retry.generate_strm_file(
                    result,
                    [{"completion": comp_ok}, {"completion": comp_fail}],
                    completed_out=completed_out,
                )

        # Task 1 must be marked completed even though task 2 failed
        self.assertEqual(len(completed_out), 1)
        with sqlite3.connect(init.DB_FILE) as conn:
            rows = dict(conn.execute("SELECT id, is_download FROM sehua_data").fetchall())
        self.assertEqual(rows[1], 1)
        self.assertEqual(rows[2], 0)

    def test_sehua_offline_isolates_sections_and_prevents_duplicate_notifications(self):
        img1 = self.root / "img1.jpg"
        img2 = self.root / "img2.jpg"
        img3 = self.root / "img3.jpg"
        for p in (img1, img2, img3):
            p.write_bytes(b"fakeimg")

        m1 = "magnet:?xt=urn:btih:1111111111111111111111111111111111111111"
        m2 = "magnet:?xt=urn:btih:2222222222222222222222222222222222222222"
        m3 = "magnet:?xt=urn:btih:3333333333333333333333333333333333333333"

        with sqlite3.connect(init.DB_FILE) as conn:
            conn.executemany(
                """
                INSERT INTO sehua_data
                (id, section_name, av_number, title, movie_type, size, magnet, post_url, publish_date, pub_url, image_path, save_path, is_download)
                VALUES (?, ?, ?, ?, '无码', '1G', ?, '', '2026-12-28', 'https://example.com', ?, ?, 0)
                """,
                [
                    (1, "国产原创", "CN-1", "国产成功片", m1, str(img1), "/AV/涩花/国产原创"),
                    (2, "国产原创", "CN-2", "国产失败片", m2, str(img2), "/AV/涩花/国产原创"),
                    (3, "亚洲无码原创", "JP-3", "无码成功片", m3, str(img3), "/AV/涩花/亚洲无码原创"),
                ],
            )
            conn.executemany(
                "INSERT INTO offline_submission (magnet, title, source, last_status) VALUES (?, ?, 'sehua', 2)",
                [(m1, "国产成功片"), (m2, "国产失败片"), (m3, "无码成功片")],
            )

        fake_115 = mock.MagicMock()
        fake_115.get_offline_tasks.return_value = [
            {"url": m1, "name": "国产成功片", "status": 2, "percentDone": 100},
            {"url": m2, "name": "国产失败片", "status": 2, "percentDone": 100},
            {"url": m3, "name": "无码成功片", "status": 2, "percentDone": 100},
        ]
        cleaned_paths = []
        fake_115.auto_clean_all.side_effect = lambda path, **kw: cleaned_paths.append(path) or True

        def fake_find_videos(path, success_task, ts):
            # Only return videos for task 1 and task 3; task 2 intentionally missing to simulate failure
            out = []
            for st in success_task:
                if st["save_path"] != path:
                    continue
                if st["completion"]["id"] == 2:
                    continue
                out.append(
                    {
                        "save_path": path,
                        "folder_name": st["task"]["name"],
                        "file_name": f"{st['task']['name']}.mp4",
                        "image_path": st.get("image_path", ""),
                        "completion": st["completion"],
                    }
                )
            return out

        fake_115.find_all_voideos.side_effect = fake_find_videos
        fake_115.clear_cloud_task.return_value = True
        init.openapi_115 = fake_115

        sent_messages = []

        def fake_queue(user_id, img, msg, *args, **kwargs):
            sent_messages.append(msg)
            return True

        with mock.patch.object(offline_task_retry, "add_task_to_queue", side_effect=fake_queue), \
             mock.patch.object(offline_task_retry, "wait_for_message_queue_completion"), \
             mock.patch.object(offline_task_retry, "create_offline_group_by_save_path", return_value={}), \
             mock.patch.object(offline_task_retry.time, "sleep"):
            # Run 1
            offline_task_retry.sehua_offline()

            # Both sections must have been cleaned despite failure in section 1
            self.assertEqual(cleaned_paths, ["/AV/涩花/国产原创", "/AV/涩花/亚洲无码原创"])

            # Only the 2 completed items (id=1, id=3) should be notified (plus 1 summary)
            item_notifs = [m for m in sent_messages if "**涩花爬取通知**" in m]
            self.assertEqual(len(item_notifs), 2)
            self.assertTrue(any("国产成功片" in m for m in item_notifs))
            self.assertTrue(any("无码成功片" in m for m in item_notifs))
            self.assertFalse(any("国产失败片" in m for m in item_notifs))

            # DB states: id=1 and id=3 marked completed, id=2 still pending
            with sqlite3.connect(init.DB_FILE) as conn:
                rows = dict(conn.execute("SELECT id, is_download FROM sehua_data").fetchall())
                subs = dict(
                    conn.execute(
                        "SELECT magnet, completed_at IS NOT NULL FROM offline_submission"
                    ).fetchall()
                )
            self.assertEqual(rows, {1: 1, 2: 0, 3: 1})
            self.assertEqual(subs, {m1: 1, m2: 0, m3: 1})

            # Completed cover deleted; failed task cover preserved for retry
            self.assertFalse(img1.exists())
            self.assertTrue(img2.exists())

            # Run 2 (retry): already-completed tasks must NOT send duplicate notifications
            sent_messages.clear()
            offline_task_retry.sehua_offline()
            item_notifs_run2 = [m for m in sent_messages if "**涩花爬取通知**" in m]
            self.assertEqual(item_notifs_run2, [])

    def test_strategy_rule_tester_and_log_alerts(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from app.web.services.config_center import test_strategy_rules
        from app.web.services.dashboard import get_log_alerts, get_logs

        draft_rules = [
            {
                "strategy_name": "国产AI热度",
                "section_name": "国产原创",
                "pattern": "AI增强",
                "require_heat": True,
                "require_reward": False,
                "specify_save_path": "/AV/涩花/AI精选",
            },
            {
                "strategy_name": "坏正则",
                "section_name": "国产原创",
                "pattern": "[unclosed",
                "require_heat": False,
                "require_reward": False,
                "specify_save_path": "",
            },
        ]

        # Missing heat -> filtered, with detailed evaluation & regex error reported
        miss = test_strategy_rules(
            section_name="国产原创",
            title="【AI增强】测试标题",
            has_heat=False,
            has_reward=False,
            rules=draft_rules,
        )
        self.assertFalse(miss["allowed"])
        self.assertEqual(len(miss["evaluations"]), 2)
        self.assertTrue(miss["evaluations"][0]["pattern_matched"])
        self.assertFalse(miss["evaluations"][0]["heat_ok"])
        self.assertIn("无效正则", miss["evaluations"][1]["error"])

        # With heat -> allowed and uses specify_save_path
        hit = test_strategy_rules(
            section_name="国产原创",
            title="【AI增强】测试标题",
            has_heat=True,
            has_reward=False,
            rules=draft_rules,
        )
        self.assertTrue(hit["allowed"])
        self.assertEqual(hit["save_path"], "/AV/涩花/AI精选")
        self.assertEqual(hit["matched_rule"]["strategy_name"], "国产AI热度")

        # Section without rules -> default allow
        default_pass = test_strategy_rules(
            section_name="亚洲无码原创",
            title="任意标题",
            rules=draft_rules,
        )
        self.assertTrue(default_pass["allowed"])
        self.assertEqual(default_pass["save_path"], "/AV/涩花/亚洲无码原创")

        # Log alerts aggregation & filtered logs
        orig_config_dir = init.CONFIG
        try:
            init.CONFIG = str(self.root)
            now_dt = datetime.now(ZoneInfo("Asia/Shanghai"))
            older_str = (now_dt.replace(second=0)).strftime("%Y-%m-%d %H:%M:%S")
            newer_str = (now_dt.replace(second=59)).strftime("%Y-%m-%d %H:%M:%S")
            log_file = self.root / "115bot.log"
            log_file.write_text(
                "\n".join(
                    [
                        f"[{older_str}] [INFO] 普通信息日志",
                        f"[{newer_str}] [ERROR] 处理更新时发生异常: Bad Gateway",
                        f"[{newer_str}] [ERROR] 处理更新时发生异常: httpx.ConnectError:",
                        f"[{newer_str}] [WARNING] 获取离线下载任务列表失败: {{'state': False, 'message': 'access_token 无效', 'code': 40140125, 'data': []}}",
                        f"[{older_str}] [ERROR] 创建STRM文件失败 [a.mp4]: [Errno 36] File name too long: '/media/115/a'",
                        f"[{older_str}] [ERROR] 创建STRM文件失败 [b.mp4]: [Errno 36] File name too long: '/media/115/b'",
                        f"[{newer_str}] [WARNING] 离线配额不足，跳过新任务提交",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            alerts = get_log_alerts(hours=24, limit=10)
            # TG network errors & normal 2h access_token expiry must be ignored; newest alert first
            self.assertEqual(alerts["error_count"], 2)
            self.assertEqual(alerts["warning_count"], 1)
            self.assertEqual(len(alerts["items"]), 2)
            self.assertEqual(alerts["items"][0]["last_seen"], newer_str)
            self.assertEqual(alerts["items"][1]["module"], "STRM")
            self.assertEqual(alerts["items"][1]["count"], 2)

            filtered = get_logs(level="warn_error", limit=50, keyword="File name too long", module="strm")
            self.assertEqual(len(filtered["lines"]), 2)
            self.assertEqual(filtered["total_matched"], 2)
        finally:
            init.CONFIG = orig_config_dir

    def test_media_vault_and_series_organizer_tools(self):
        from app.web.services.media_vault import (
            build_share_text,
            delete_media_vault_item,
            get_media_vault,
            get_media_vault_filters,
            record_media_vault_entry,
            update_media_vault_note,
        )
        from app.web.services.media_tools import (
            preview_series_organize,
            submit_quick_offline,
        )

        # 1. Record two seasons of the same series (same tmdb_id -> merged into 1 work, 2 items)
        m1 = "magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        m2 = "magnet:?xt=urn:btih:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        id_s1 = record_media_vault_entry(
            media_type="series",
            title="权力的游戏",
            tmdb_id=1399,
            year="2011",
            rating=8.4,
            category_name="美剧",
            download_url=m1,
            save_path="/影视/剧集/美剧/权力的游戏/Season 1",
            season=1,
            episode_label="全10集",
            file_name="Game.of.Thrones.S01.2160p.HDR.REMUX",
        )
        id_s2 = record_media_vault_entry(
            media_type="series",
            title="权力的游戏",
            tmdb_id=1399,
            year="2011",
            download_url=m2,
            save_path="/影视/剧集/美剧/权力的游戏/Season 2",
            season=2,
            episode_label="全10集",
        )
        self.assertEqual(id_s1, id_s2)

        # Duplicate same magnet should not increase item_count
        record_media_vault_entry(
            media_type="series",
            title="权力的游戏",
            tmdb_id=1399,
            download_url=m1,
            season=1,
        )
        update_media_vault_note(id_s1, "强烈推荐")

        listing = get_media_vault(page=1, page_size=20, media_type="series", keyword="权力")
        self.assertEqual(listing["total"], 1)
        work = listing["items"][0]
        self.assertEqual(work["item_count"], 2)
        self.assertEqual(work["note"], "强烈推荐")
        self.assertEqual(work["items"][0]["season"], 1)
        self.assertIn("4K", work["items"][0]["quality"])
        self.assertEqual(work["items"][1]["season"], 2)

        filters = get_media_vault_filters()
        self.assertIn("美剧", filters["categories"])
        self.assertIn("2011", filters["years"])

        share_text = build_share_text([id_s1])
        self.assertIn("权力的游戏", share_text)
        self.assertIn("S01", share_text)
        self.assertIn("S02", share_text)
        self.assertIn(m1, share_text)

        # Deleting 1 item updates item_count to 1
        self.assertTrue(delete_media_vault_item(work["items"][0]["id"]))
        listing_after = get_media_vault(page=1, page_size=20, media_type="series")
        self.assertEqual(listing_after["items"][0]["item_count"], 1)

        # 2. Preview series organizer with custom episode override
        preview = preview_series_organize(
            source_path="/影视/剧集/美剧/raw_folder",
            save_path="/影视/剧集/美剧",
            series_name="绝命毒师",
            season=1,
            filenames=["ep01.mkv", "ep02_03.mkv"],
            episode_overrides=["1", "2-3"],
        )
        self.assertEqual(preview["season_path"], "/影视/剧集/美剧/绝命毒师/Season 1")
        self.assertEqual(preview["files"][0]["target_name"], "绝命毒师 - S01E01.mkv")
        self.assertEqual(preview["files"][1]["target_name"], "绝命毒师 - S01E02-E03.mkv")

        # 3. Quick offline batch submission
        fake_115 = mock.MagicMock()
        fake_115.offline_download_specify_path.return_value = True
        init.openapi_115 = fake_115
        with mock.patch("app.web.services.media_tools._record_audit"):
            res = submit_quick_offline(
                username="admin",
                links=[m1, m2, "not-a-valid-link"],
                save_path="/影视/电影/外语电影",
                media_type="movie",
                title="沙丘2",
            )
        self.assertEqual(res["submitted"], 2)
        self.assertEqual(res["invalid"], ["not-a-valid-link"])
        self.assertEqual(res["mode"], "batch_offline")

        # 4. Same magnet recorded first without year/tmdb_id and later with full TMDB metadata -> must merge into 1 row
        m_dup = "magnet:?xt=urn:btih:cccccccccccccccccccccccccccccccccccccccc"
        id_a = record_media_vault_entry(
            media_type="movie",
            title="误杀瞒天记3",
            download_url=m_dup,
            save_path="/影视/电影/外语电影",
        )
        id_b = record_media_vault_entry(
            media_type="movie",
            title="误杀瞒天记3",
            tmdb_id=999999,
            year="2026",
            release_date="2026-10-02",
            country="印度",
            actors="阿贾耶·德乌干 / 塔布",
            genres="剧情 / 悬疑",
            rating=8.2,
            overview="精彩续集剧情简介",
            download_url=m_dup,
            save_path="/影视/电影/外语电影/误杀瞒天记3",
        )
        self.assertEqual(id_a, id_b)
        merged = get_media_vault(page=1, page_size=10, media_type="movie", keyword="阿贾耶")
        self.assertEqual(merged["total"], 1)
        self.assertEqual(merged["items"][0]["country"], "印度")
        self.assertEqual(merged["items"][0]["actors"], "阿贾耶·德乌干 / 塔布")
        self.assertEqual(merged["items"][0]["item_count"], 1)

    def test_smart_sha1_junk_filter_and_year_month_idempotency(self):
        from app.utils.junk_filter import load_known_ad_sha1s, select_junk_files

        # 1. Batch with: non-media spam, subtitles (keep), cross-folder ad video (same SHA1 in 2 dirs),
        #    multi-clip real short videos (80M & 120M, unique SHA1 -> keep), tiny 10M video (delete),
        #    and ad-keyword video (delete).
        ad_sha = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
        candidates = [
            {"fid": "1", "pid": "d1", "fn": "489155.com 收藏不迷路.txt", "fs": 1024, "sha": "T1"},
            {"fid": "2", "pid": "d1", "fn": "聚合全网直播.html", "fs": 2048, "sha": "T2"},
            {"fid": "3", "pid": "d1", "fn": "中文字幕.srt", "fs": 40960, "sha": "SUB1"},
            {"fid": "4", "pid": "d1", "fn": "社 區 最 新 情 報.mp4", "fs": 45 * 1024 * 1024, "sha": ad_sha},
            {"fid": "5", "pid": "d2", "fn": "随机改名广告.mp4", "fs": 45 * 1024 * 1024, "sha": ad_sha},
            {"fid": "6", "pid": "d1", "fn": "国产合集_片段1.mp4", "fs": 80 * 1024 * 1024, "sha": "REAL1"},
            {"fid": "7", "pid": "d1", "fn": "国产合集_片段2.mp4", "fs": 120 * 1024 * 1024, "sha": "REAL2"},
            {"fid": "8", "pid": "d2", "fn": "国产单集短视频.mp4", "fs": 220 * 1024 * 1024, "sha": "REAL3"},
            {"fid": "9", "pid": "d2", "fn": "tiny_intro.mp4", "fs": 10 * 1024 * 1024, "sha": "TINY1"},
        ]

        junk = select_junk_files(candidates)
        junk_fids = {item["fid"] for item in junk}
        # Must delete: txt(1), html(2), cross-folder ad(4, 5), tiny video(9)
        self.assertEqual(junk_fids, {"1", "2", "4", "5", "9"})
        # Real short videos (6, 7, 8) and subtitle (3) MUST be preserved!
        self.assertIn(ad_sha, load_known_ad_sha1s())

        # 2. Later single-task run with renamed ad video -> caught by remembered SHA1 blacklist!
        single_run = [
            {"fid": "10", "pid": "d3", "fn": "完全看不出是广告.mp4", "fs": 45 * 1024 * 1024, "sha": ad_sha},
            {"fid": "11", "pid": "d3", "fn": "正常短视频.mp4", "fs": 95 * 1024 * 1024, "sha": "REAL4"},
        ]
        junk2 = select_junk_files(single_run)
        self.assertEqual({item["fid"] for item in junk2}, {"10"})

        # 3. add_year_month_to_path must be idempotent (never produce /202612/202612)
        once = offline_task_retry.add_year_month_to_path(True, "/AV/涩花/国产原创")
        twice = offline_task_retry.add_year_month_to_path(True, once)
        self.assertEqual(once, twice)


if __name__ == "__main__":
    unittest.main()
