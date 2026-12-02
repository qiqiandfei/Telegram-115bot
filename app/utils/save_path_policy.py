# -*- coding: utf-8 -*-

import init


ASK_BEFORE_SAVE = "ask_before_save"
USE_PREVIOUS_BY_DEFAULT = "use_previous_by_default"


def should_use_previous_save_path(save_path: str | None) -> bool:
    strategy = init.bot_config.get("save_strategy", ASK_BEFORE_SAVE)
    if strategy != USE_PREVIOUS_BY_DEFAULT:
        return False

    if not save_path:
        return False

    return save_path in {
        category["path"]
        for main_category in init.bot_config.get("category_folder", [])
        for category in main_category.get("path_map", [])
        if category.get("path")
    }
