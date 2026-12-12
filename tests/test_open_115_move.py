# pyright: reportMissingImports=false
import unittest
import sys
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

import init
from app.core.open_115 import OpenAPI_115


class Open115MoveTest(unittest.TestCase):
    def setUp(self):
        self.client = OpenAPI_115.__new__(OpenAPI_115)
        self.client.file_info_cache = {}
        self.client.copy_file = Mock(return_value=True)
        self.client.get_file_info = Mock()
        previous_logger = init.logger
        init.logger = Mock()
        self.addCleanup(setattr, init, "logger", previous_logger)

    @patch("app.core.open_115.time.sleep")
    def test_treats_timeout_as_success_when_source_was_deleted(self, _sleep):
        self.client.delete_single_file = Mock(return_value=None)
        self.client.get_file_info.return_value = None

        self.assertTrue(
            self.client.move_file("/source/file.mkv", "/target")
        )
        self.client.delete_single_file.assert_called_once_with("/source/file.mkv")

    @patch("app.core.open_115.time.sleep")
    def test_retries_delete_while_source_still_exists(self, _sleep):
        self.client.delete_single_file = Mock(
            side_effect=[None, None, True]
        )
        self.client.get_file_info.return_value = {"file_id": "source"}

        self.assertTrue(
            self.client.move_file("/source/file.mkv", "/target")
        )
        self.assertEqual(self.client.delete_single_file.call_count, 3)

    @patch("app.core.open_115.time.sleep")
    def test_returns_failure_after_copy_when_delete_cannot_finish(self, _sleep):
        self.client.delete_single_file = Mock(return_value=None)
        self.client.get_file_info.return_value = {"file_id": "source"}

        self.assertFalse(
            self.client.move_file("/source/file.mkv", "/target")
        )
        self.assertEqual(self.client.delete_single_file.call_count, 3)


if __name__ == "__main__":
    unittest.main()
