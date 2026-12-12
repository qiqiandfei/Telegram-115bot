# pyright: reportMissingImports=false
import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

from app.core.series_organizer import (
    build_series_plan,
    organize_series,
    parse_episode_numbers,
    parse_episode_numbers_input,
)
from app.handlers.download_handler import (
    _category_media_type,
    _find_category_by_path,
    _series_preview_message,
    _series_queue_message,
    _series_success_message,
    handle_download_edit_input,
    register_download_handlers,
)
from app.utils.cover_capture import get_series_cover_by_api
import init


class SeriesOrganizerTest(unittest.TestCase):
    def test_download_edit_uses_single_dispatcher(self):
        class FakeApplication:
            def __init__(self):
                self.handlers = []

            def add_handler(self, handler, group=0):
                self.handlers.append((group, handler))

        application = FakeApplication()
        previous_logger = init.logger
        init.logger = Mock()
        self.addCleanup(setattr, init, "logger", previous_logger)
        register_download_handlers(application)
        group_one_callbacks = [
            handler.callback.__name__
            for group, handler in application.handlers
            if group == 1
        ]

        self.assertEqual(group_one_callbacks, ["handle_download_edit_input"])

    @patch(
        "app.handlers.download_handler.handle_manual_rename",
        new_callable=AsyncMock,
    )
    @patch(
        "app.handlers.download_handler.handle_series_edit_input",
        new_callable=AsyncMock,
    )
    def test_download_edit_routes_series_and_movie_states(
        self, series_handler, movie_handler
    ):
        update = object()
        series_context = SimpleNamespace(user_data={"series_edit_data": {}})
        asyncio.run(handle_download_edit_input(update, series_context))
        series_handler.assert_awaited_once_with(update, series_context)
        movie_handler.assert_not_awaited()

        series_handler.reset_mock()
        movie_context = SimpleNamespace(user_data={"rename_data": {}})
        asyncio.run(handle_download_edit_input(update, movie_context))
        movie_handler.assert_awaited_once_with(update, movie_context)
        series_handler.assert_not_awaited()

    def test_parses_common_episode_names(self):
        self.assertEqual(parse_episode_numbers("Show.S03E05.1080p.mkv"), (5,))
        self.assertEqual(parse_episode_numbers("Show.S03.E06.1080p.mkv"), (6,))
        self.assertEqual(parse_episode_numbers("Show - 3x06.mkv"), (6,))
        self.assertEqual(parse_episode_numbers("Show 第07集.mkv"), (7,))
        self.assertEqual(parse_episode_numbers("Show.S03E08-E10.mkv"), (8, 9, 10))

    def test_builds_single_episode_append_name(self):
        plan = build_series_plan(
            "示例剧名 (2024)",
            3,
            ["release.S03E05.1080p.mkv"],
        )

        self.assertEqual(plan.season, 3)
        self.assertEqual(
            plan.files[0].target_name,
            "示例剧名 (2024) - S03E05.mkv",
        )

    def test_accepts_manual_episode_mapping(self):
        episodes = parse_episode_numbers_input("E05, E06", 2)
        plan = build_series_plan(
            "示例剧名",
            3,
            ["part-a.mkv", "part-b.mkv"],
            episodes,
        )

        self.assertEqual(
            [item.target_name for item in plan.files],
            [
                "示例剧名 - S03E05.mkv",
                "示例剧名 - S03E06.mkv",
            ],
        )

    def test_sorts_episode_files_naturally(self):
        plan = build_series_plan(
            "示例剧名",
            3,
            ["Show.E10.mkv", "Show.E02.mkv", "Show.E01.mkv"],
        )

        self.assertEqual(
            [item.source_name for item in plan.files],
            ["Show.E01.mkv", "Show.E02.mkv", "Show.E10.mkv"],
        )

    def test_organizes_new_file_into_existing_season_and_skips_duplicate(self):
        client = Fake115Client(
            existing={
                "/影视/剧集/外语剧集/示例剧名 (2024)/Season 03/"
                "示例剧名 (2024) - S03E04.mkv"
            }
        )
        client.add_directory("/影视/剧集/外语剧集/temp")
        plan = build_series_plan(
            "示例剧名 (2024)",
            3,
            ["source-a.mkv", "source-b.mkv"],
            [(4,), (5,)],
        )

        result = organize_series(
            client,
            "/影视/剧集/外语剧集/temp",
            "/影视/剧集/外语剧集",
            plan,
        )

        self.assertEqual(
            result["skipped"],
            ["示例剧名 (2024) - S03E04.mkv"],
        )
        self.assertEqual(
            result["created"],
            ["示例剧名 (2024) - S03E05.mkv"],
        )
        self.assertIn(
            "/影视/剧集/外语剧集/示例剧名 (2024)/Season 03/示例剧名 (2024) - S03E05.mkv",
            client.moved_targets,
        )
        self.assertIn(
            "/影视/剧集/外语剧集/temp",
            result["removed_directories"],
        )

    def test_keeps_source_directory_when_duplicate_file_remains(self):
        client = Fake115Client()
        client.add_directory("/影视/剧集/外语剧集/temp")
        client.add_file(
            "/影视/剧集/外语剧集/temp/source-a.mkv",
            {"file_id": "source", "fc": "1"},
        )
        client.add_file(
            "/影视/剧集/外语剧集/示例剧名/Season 03/"
            "示例剧名 - S03E04.mkv",
            {"file_id": "existing", "fc": "1"},
        )
        plan = build_series_plan(
            "示例剧名",
            3,
            ["source-a.mkv"],
            [(4,)],
        )

        result = organize_series(
            client,
            "/影视/剧集/外语剧集/temp",
            "/影视/剧集/外语剧集",
            plan,
        )

        self.assertNotIn(
            "/影视/剧集/外语剧集/temp",
            result["removed_directories"],
        )
        self.assertIn("/影视/剧集/外语剧集/temp", client.paths)

    def test_category_type_drives_series_detection(self):
        previous = init.bot_config
        init.bot_config = {
            "category_folder": [
                {
                    "name": "series",
                    "display_name": "剧集",
                    "media_type": "series",
                    "path_map": [{"name": "外语剧集", "path": "/剧集/外语"}],
                }
            ]
        }
        self.addCleanup(setattr, init, "bot_config", previous)

        category = _find_category_by_path("/剧集/外语")

        self.assertEqual(_category_media_type(category), "series")

    def test_series_preview_keeps_source_text_for_direct_edits(self):
        message = _series_preview_message(
            {
                "series_name": "示例剧名 (2024)",
                "season": 2,
                "files": ["Show.S02E01.1080p.mkv"],
                "episodes": [(1,)],
                "selected_path": "/影视/剧集/外语剧集",
            }
        )

        self.assertIn("Show.S02E01.1080p.mkv", message)
        self.assertIn("示例剧名 (2024) - S02E01.mkv", message)
        self.assertIn("/影视/剧集/外语剧集", message)

    def test_series_queue_message_escapes_markdown_v2(self):
        message = _series_queue_message(
            "Show.S02E01.1080p.mkv → 示例剧名 (2024) - S02E01.mkv"
        )

        self.assertIn(r"Show\.S02E01\.1080p\.mkv", message)
        self.assertIn(r"示例剧名 \(2024\) \- S02E01\.mkv", message)

    def test_series_success_message_uses_selected_season_overview(self):
        plan = build_series_plan("指环王：力量之戒", 2, [])
        result = {
            "season_path": "/影视/剧集/外语剧集/指环王：力量之戒/Season 02",
            "created": ["指环王：力量之戒 - S02E04.mkv"],
            "skipped": [],
        }
        series_info = {
            "series_name": "指环王：力量之戒",
            "season_number": 2,
            "brief": "第二季剧情简介",
            "post_url": "https://image.tmdb.org/t/p/w500/season-2.jpg",
            "tmdb_id": 84773,
        }

        message = _series_success_message(plan, result, series_info)

        self.assertIn("季度：S02", message)
        self.assertIn("简介：第二季剧情简介", message)

    @patch("app.utils.cover_capture.requests.get")
    def test_tmdb_fetches_exact_selected_season(self, mock_get):
        search_response = Mock(status_code=200)
        search_response.json.return_value = {
            "results": [
                {
                    "id": 84773,
                    "name": "指环王：力量之戒",
                    "original_name": "The Lord of the Rings: The Rings of Power",
                }
            ]
        }
        season_response = Mock(status_code=200)
        season_response.json.return_value = {
            "season_number": 2,
            "overview": "第二季剧情简介",
            "poster_path": "/season-2.jpg",
        }
        mock_get.side_effect = [search_response, season_response]
        previous = init.bot_config
        init.bot_config = {"tmdb_api_key": "test-key"}
        self.addCleanup(setattr, init, "bot_config", previous)

        result = get_series_cover_by_api("指环王：力量之戒", 2)

        self.assertEqual(result["tmdb_id"], 84773)
        self.assertEqual(result["season_number"], 2)
        self.assertEqual(result["brief"], "第二季剧情简介")
        self.assertTrue(result["post_url"].endswith("/season-2.jpg"))
        self.assertEqual(
            mock_get.call_args_list[1].args[0],
            "https://api.themoviedb.org/3/tv/84773/season/2",
        )

    @patch("app.utils.cover_capture.requests.get")
    def test_tmdb_rejects_wrong_season_response(self, mock_get):
        search_response = Mock(status_code=200)
        search_response.json.return_value = {
            "results": [{"id": 84773, "name": "指环王：力量之戒"}]
        }
        season_response = Mock(status_code=200)
        season_response.json.return_value = {
            "season_number": 1,
            "overview": "第一季剧情简介",
            "poster_path": "/season-1.jpg",
        }
        mock_get.side_effect = [search_response, season_response]
        previous = init.bot_config
        init.bot_config = {"tmdb_api_key": "test-key"}
        self.addCleanup(setattr, init, "bot_config", previous)

        result = get_series_cover_by_api("指环王：力量之戒", 2)

        self.assertEqual(result["brief"], "")
        self.assertEqual(result["post_url"], "")

    @patch("app.utils.cover_capture.requests.get")
    def test_tmdb_uses_year_and_sequel_marker_for_documentary(self, mock_get):
        search_response = Mock(status_code=200)
        search_response.json.return_value = {
            "results": [
                {
                    "id": 74313,
                    "name": "蓝色星球",
                    "original_name": "The Blue Planet",
                    "first_air_date": "2001-09-12",
                },
                {
                    "id": 68595,
                    "name": "蓝色星球2",
                    "original_name": "Blue Planet II",
                    "first_air_date": "2017-10-29",
                    "overview": "蓝色星球2剧集简介",
                },
            ]
        }
        missing_season_response = Mock(status_code=404)
        sequel_season_response = Mock(status_code=200)
        sequel_season_response.json.return_value = {
            "season_number": 1,
            "overview": "",
            "poster_path": "/blue-planet-2.jpg",
        }
        mock_get.side_effect = [
            search_response,
            missing_season_response,
            sequel_season_response,
        ]
        previous = init.bot_config
        init.bot_config = {"tmdb_api_key": "test-key"}
        self.addCleanup(setattr, init, "bot_config", previous)

        result = get_series_cover_by_api(
            "蓝色星球",
            2,
            "蓝色星球 第二季 Blue.Planet.II.2017.2160p",
        )

        self.assertEqual(result["tmdb_id"], 68595)
        self.assertEqual(result["season_number"], 2)
        self.assertEqual(result["tmdb_season_number"], 1)
        self.assertEqual(result["brief"], "蓝色星球2剧集简介")
        self.assertTrue(result["post_url"].endswith("/blue-planet-2.jpg"))
        self.assertEqual(
            [call.args[0] for call in mock_get.call_args_list[1:]],
            [
                "https://api.themoviedb.org/3/tv/68595/season/2",
                "https://api.themoviedb.org/3/tv/68595/season/1",
            ],
        )


class Fake115Client:
    def __init__(self, existing=None):
        self.paths = set(existing or ())
        self.file_infos = {}
        self.moved_targets = set()
        self.deleted_paths = set()
        for path in self.paths:
            self.add_file(path)

    def create_dir_recursive(self, path):
        return self.add_directory(path)

    def add_directory(self, path):
        info = {"file_id": path, "fc": "0"}
        self.paths.add(path)
        self.file_infos[path] = info
        return info

    def add_file(self, path, info=None):
        info = info or {"file_id": path, "fc": "1"}
        self.paths.add(path)
        self.file_infos[path] = info

    def get_file_info(self, path):
        if path in self.file_infos:
            return self.file_infos[path]
        if path in self.paths:
            info = {"file_id": path, "fc": "0"}
            self.file_infos[path] = info
            return info
        return None

    def is_directory(self, path):
        info = self.get_file_info(path)
        return bool(info and str(info.get("fc")) == "0")

    def get_file_list(self, params):
        directory = params["cid"]
        prefix = f"{directory}/"
        return [
            {
                "fid": child,
                "fn": Path(child).name,
                "fc": self.file_infos.get(child, {}).get("fc", "1"),
            }
            for child in sorted(self.paths)
            if child.startswith(prefix) and "/" not in child[len(prefix):]
        ]

    def rename(self, old_name, new_name):
        return True

    def move_file(self, source_path, target_path):
        target = str(Path(target_path) / Path(source_path).name)
        self.moved_targets.add(target)
        self.paths.add(target)
        self.paths.discard(source_path)
        self.file_infos.pop(source_path, None)
        self.file_infos[target] = {"file_id": target, "fc": "1"}
        return True

    def delete_single_file(self, path):
        if any(item.startswith(f"{path}/") for item in self.paths):
            return False
        self.paths.discard(path)
        self.file_infos.pop(path, None)
        self.deleted_paths.add(path)
        return True


if __name__ == "__main__":
    unittest.main()
