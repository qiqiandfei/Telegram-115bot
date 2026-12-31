# -*- coding: utf-8 -*-
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
for path in (str(ROOT), str(APP_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import init
from app.core import offline_task_retry, open_115, scheduler
from app.utils.sqlitelib import SqlLiteLib
from app.utils.ttl_cache import BoundedTTLCache


class FakeLogger:
    def __init__(self):
        self.messages = []

    def info(self, msg):
        self.messages.append(("info", msg))

    def warn(self, msg):
        self.messages.append(("warn", msg))

    def warning(self, msg):
        self.messages.append(("warning", msg))

    def error(self, msg):
        self.messages.append(("error", msg))


class CoreOptimizationsTests(unittest.TestCase):
    def setUp(self):
        self._orig_logger = init.logger
        self._orig_token_file = init.TOKEN_FILE
        self._orig_openapi = init.openapi_115
        self._orig_bot_config = dict(init.bot_config)
        init.logger = FakeLogger()

    def tearDown(self):
        init.logger = self._orig_logger
        init.TOKEN_FILE = self._orig_token_file
        init.openapi_115 = self._orig_openapi
        init.bot_config = self._orig_bot_config

    def test_bounded_ttl_cache_lru_and_expiration(self):
        now = [100.0]
        cache = BoundedTTLCache(maxsize=2, ttl=10.0, clock=lambda: now[0])

        cache["a"] = 1
        cache["b"] = 2
        # 访问 "a" 使其成为最近使用
        self.assertEqual(cache["a"], 1)
        # 插入 "c" 应淘汰最久未使用的 "b"
        cache["c"] = 3
        self.assertIn("a", cache)
        self.assertNotIn("b", cache)
        self.assertIn("c", cache)
        self.assertEqual(len(cache), 2)

        # 推进时间超过 TTL
        now[0] = 115.0
        self.assertNotIn("a", cache)
        self.assertNotIn("c", cache)
        self.assertEqual(len(cache), 0)
        self.assertIsNone(cache.get("a"))

    def test_bounded_ttl_cache_thread_safety(self):
        cache = BoundedTTLCache(maxsize=50, ttl=60.0)
        errors = []

        def worker(worker_id):
            try:
                for i in range(100):
                    key = f"k-{worker_id}-{i % 20}"
                    cache[key] = i
                    _ = cache.get(key)
                    if i % 7 == 0:
                        cache.pop(key, None)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(idx,)) for idx in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertLessEqual(len(cache), 50)

    def test_init_pending_dicts_are_bounded_ttl_caches(self):
        self.assertIsInstance(init.pending_tasks, BoundedTTLCache)
        self.assertIsInstance(init.pending_push_tasks, BoundedTTLCache)

    def test_sqlitelib_enables_wal_and_returns_execute_status(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test.db")
            sqlite = SqlLiteLib()
            sqlite.connect(db_path)
            try:
                mode = sqlite.query_one("PRAGMA journal_mode")
                self.assertEqual(str(mode).lower(), "wal")

                ok = sqlite.execute_sql(
                    "CREATE TABLE sample (id INTEGER PRIMARY KEY, name TEXT)"
                )
                self.assertTrue(ok)

                ok_insert = sqlite.execute_sql(
                    "INSERT INTO sample (id, name) VALUES (?, ?)", (1, "alice")
                )
                self.assertTrue(ok_insert)

                # 触发主键冲突，execute_sql 应返回 False 而不是静默返回 None
                dup_insert = sqlite.execute_sql(
                    "INSERT INTO sample (id, name) VALUES (?, ?)", (1, "bob")
                )
                self.assertFalse(dup_insert)
            finally:
                sqlite.close()

    def test_open115_concurrent_token_refresh_only_calls_api_once(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            token_path = os.path.join(tmpdir, "115_tokens.json")
            init.TOKEN_FILE = token_path

            client = open_115.OpenAPI_115.__new__(open_115.OpenAPI_115)
            client.access_token = "old_access"
            client.refresh_token = "old_refresh"
            client._token_refresh_lock = threading.Lock()
            client.file_info_cache = BoundedTTLCache(maxsize=10, ttl=60)
            client.save_token_to_file("old_access", "old_refresh", token_path)

            call_count = {"n": 0}
            count_lock = threading.Lock()

            class FakeResponse:
                status_code = 200

                def json(self):
                    return {
                        "state": True,
                        "data": {
                            "access_token": "new_access",
                            "refresh_token": "new_refresh",
                        },
                    }

            def fake_post(url, headers=None, data=None, timeout=None):
                with count_lock:
                    call_count["n"] += 1
                time.sleep(0.05)
                return FakeResponse()

            errors = []
            barrier = threading.Barrier(4)

            def run_refresh():
                try:
                    barrier.wait()
                    client.refresh_access_token(failed_access_token="old_access")
                except Exception as exc:
                    errors.append(exc)

            with mock.patch.object(open_115.requests, "post", side_effect=fake_post):
                threads = [threading.Thread(target=run_refresh) for _ in range(4)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()

            self.assertEqual(errors, [])
            self.assertEqual(call_count["n"], 1)
            self.assertEqual(client.access_token, "new_access")
            self.assertEqual(client.refresh_token, "new_refresh")

            with open(token_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["access_token"], "new_access")
            self.assertEqual(saved["refresh_token"], "new_refresh")
            # 确保没有残留临时文件
            leftover_tmp = [name for name in os.listdir(tmpdir) if ".tmp." in name]
            self.assertEqual(leftover_tmp, [])

    def test_wait_for_offline_tasks_exits_early_when_terminal(self):
        fake_115 = mock.MagicMock()
        fake_115.get_offline_tasks.side_effect = [
            [
                {"url": "magnet:?xt=urn:btih:AAA", "status": 1, "percentDone": 50},
                {"url": "magnet:?xt=urn:btih:BBB", "status": 2, "percentDone": 100},
            ],
            [
                {"url": "magnet:?xt=urn:btih:AAA", "status": 2, "percentDone": 100},
                {"url": "magnet:?xt=urn:btih:BBB", "status": -1, "percentDone": 0},
            ],
        ]
        init.openapi_115 = fake_115

        sleeps = []
        with mock.patch.object(offline_task_retry.time, "sleep", side_effect=sleeps.append):
            result = offline_task_retry._wait_for_offline_tasks(
                ["magnet:?xt=urn:btih:AAA", "magnet:?xt=urn:btih:BBB"],
                max_wait=300,
                poll_interval=20,
            )

        self.assertEqual(sleeps, [20, 20])
        self.assertEqual(fake_115.get_offline_tasks.call_count, 2)
        self.assertEqual(len(result), 2)

    def test_wait_for_offline_tasks_stops_at_max_wait(self):
        fake_115 = mock.MagicMock()
        fake_115.get_offline_tasks.return_value = [
            {"url": "magnet:?xt=urn:btih:AAA", "status": 1, "percentDone": 10},
        ]
        init.openapi_115 = fake_115

        sleeps = []
        with mock.patch.object(offline_task_retry.time, "sleep", side_effect=sleeps.append):
            result = offline_task_retry._wait_for_offline_tasks(
                ["magnet:?xt=urn:btih:AAA"],
                max_wait=50,
                poll_interval=20,
            )

        self.assertEqual(sleeps, [20, 20, 10])
        self.assertEqual(fake_115.get_offline_tasks.call_count, 3)
        self.assertEqual(len(result), 1)

    def test_wait_for_offline_tasks_empty_input_skips_polling(self):
        fake_115 = mock.MagicMock()
        init.openapi_115 = fake_115
        result = offline_task_retry._wait_for_offline_tasks([])
        self.assertIsNone(result)
        fake_115.get_offline_tasks.assert_not_called()

    def test_scheduler_excludes_deprecated_subscribe_movie_task(self):
        scheduler.init_tasks()
        task_ids = {t["id"] for t in scheduler.tasks}
        self.assertNotIn("subscribe_movie_task", task_ids)
        self.assertIn("av_daily_update_task", task_ids)
        self.assertIn("offline_task_retry_task", task_ids)
        self.assertIn("retry_failed_downloads", task_ids)
        self.assertIn("clear_request_count_task", task_ids)
        self.assertIn("sehua_spider_task", task_ids)

    def test_logger_supports_exc_info_and_rotating_file_handler(self):
        from logging.handlers import RotatingFileHandler
        from app.utils.logger import Logger

        with tempfile.TemporaryDirectory() as tmpdir:
            orig_config = init.CONFIG
            root_logger = __import__("logging").getLogger()
            orig_handlers = list(root_logger.handlers)
            try:
                init.CONFIG = tmpdir
                root_logger.handlers.clear()
                logger = Logger(debug_model=False)
                rotating = [h for h in root_logger.handlers if isinstance(h, RotatingFileHandler)]
                self.assertEqual(len(rotating), 1)
                self.assertEqual(rotating[0].maxBytes, 10 * 1024 * 1024)
                self.assertEqual(rotating[0].backupCount, 5)
                try:
                    raise RuntimeError("boom")
                except RuntimeError as exc:
                    logger.error(f"测试异常: {exc}", exc_info=True)
            finally:
                for h in list(root_logger.handlers):
                    h.close()
                root_logger.handlers[:] = orig_handlers
                init.CONFIG = orig_config

    def test_open115_make_api_request_handles_non_json_200(self):
        client = open_115.OpenAPI_115.__new__(open_115.OpenAPI_115)
        client.access_token = "tok"
        client.lock = threading.Lock()
        client.last_req_time = 0
        client.request_count = 0
        client.lifetime_vip = True

        class FakeHtmlResponse:
            status_code = 200
            text = "<html>502 Bad Gateway</html>"

            def json(self):
                raise ValueError("Expecting value")

        fake_session = mock.MagicMock()
        fake_session.get.return_value = FakeHtmlResponse()
        client.session = fake_session

        res = client._make_api_request("GET", "https://proapi.115.com/test")
        self.assertEqual(res["code"], -1)
        self.assertIn("Invalid JSON response", res["message"])

    def test_seed_refresh_token_sync_and_legacy_migration_and_manual_update(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            token_path = os.path.join(tmpdir, "115_tokens.json")
            init.TOKEN_FILE = token_path

            # 1. 模拟老版本 115_tokens.json（不含 seed_refresh_token），config.yaml 是旧的种子
            with open(token_path, "w", encoding="utf-8") as f:
                json.dump({"access_token": "rotated_access", "refresh_token": "rotated_refresh"}, f)
            init.bot_config = {
                "access_token": "old_cfg_access",
                "refresh_token": "old_cfg_refresh",
            }

            client = open_115.OpenAPI_115.__new__(open_115.OpenAPI_115)
            client.base_url = "https://proapi.115.com"
            client.access_token = "rotated_access"
            client.refresh_token = "rotated_refresh"
            client.seed_refresh_token = ""
            client._token_refresh_lock = threading.Lock()
            client.session = mock.MagicMock()

            # 首次同步：只补录 seed_refresh_token，绝不覆盖正在使用的轮换凭证
            res_legacy = client.sync_token_from_config(verify=False)
            self.assertFalse(res_legacy["updated"])
            self.assertEqual(client.access_token, "rotated_access")
            self.assertEqual(client.refresh_token, "rotated_refresh")
            saved = json.load(open(token_path, encoding="utf-8"))
            self.assertEqual(saved["access_token"], "rotated_access")
            self.assertEqual(saved["seed_refresh_token"], "old_cfg_refresh")

            # 2. 普通重载（config.yaml 未变更）：仍然不覆盖轮换凭证
            res_same = client.sync_token_from_config(verify=False)
            self.assertFalse(res_same["updated"])
            self.assertEqual(client.access_token, "rotated_access")

            # 3. 2 小时自动刷新落盘时应保留 seed_refresh_token
            client.save_token_to_file("rotated_access_2", "rotated_refresh_2", token_path)
            saved2 = json.load(open(token_path, encoding="utf-8"))
            self.assertEqual(saved2["seed_refresh_token"], "old_cfg_refresh")

            # 4. 用户在 config.yaml 贴了新 Token 后重载：自动热替换并更新 seed_refresh_token
            init.bot_config["access_token"] = "brand_new_access"
            init.bot_config["refresh_token"] = "brand_new_refresh"
            with mock.patch.object(client, "verify_token", return_value=(True, "测试用户")):
                res_new = client.sync_token_from_config(verify=True)
            self.assertTrue(res_new["updated"])
            self.assertTrue(res_new["verified"])
            self.assertEqual(client.access_token, "brand_new_access")
            self.assertEqual(client.refresh_token, "brand_new_refresh")
            saved3 = json.load(open(token_path, encoding="utf-8"))
            self.assertEqual(saved3["seed_refresh_token"], "brand_new_refresh")

            # 5. Web 控制台手动更新：验活失败时不破坏现有有效凭证
            with mock.patch.object(client, "verify_token", return_value=(False, "access_token 无效")):
                res_bad = client.update_tokens_manually("bad_a", "bad_r", verify=True)
            self.assertFalse(res_bad["ok"])
            self.assertEqual(client.access_token, "brand_new_access")

            # 6. Web 控制台手动更新：验活通过后热更新并保留原 seed_refresh_token
            with mock.patch.object(client, "verify_token", return_value=(True, "测试用户")):
                res_ok = client.update_tokens_manually("manual_a", "manual_r", verify=True)
            self.assertTrue(res_ok["ok"])
            self.assertEqual(client.access_token, "manual_a")
            self.assertEqual(client.refresh_token, "manual_r")
            saved4 = json.load(open(token_path, encoding="utf-8"))
            self.assertEqual(saved4["access_token"], "manual_a")
            self.assertEqual(saved4["seed_refresh_token"], "brand_new_refresh")


if __name__ == "__main__":
    unittest.main()
