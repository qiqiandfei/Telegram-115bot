import threading
import time
from typing import Any

import init
from app.core.series_organizer import (
    build_series_plan,
    infer_series_name,
    list_video_files,
    organize_series,
    parse_episode_token,
    parse_season,
)
from app.web.services.media_vault import record_media_vault_entry
from app.web.services.operations import _record_audit


def get_quick_submit_categories() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for category in init.bot_config.get("category_folder") or []:
        display = str(category.get("display_name") or category.get("name") or "")
        media_type = str(category.get("media_type") or (
            "series" if str(category.get("name", "")).lower() == "series" else "movie"
        ))
        for item in category.get("path_map") or []:
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            result.append(
                {
                    "group": display,
                    "name": str(item.get("name") or path),
                    "path": path,
                    "media_type": media_type,
                }
            )
    return result


def _web_auto_download_task(
    *,
    link: str,
    save_path: str,
    media_type: str,
    season: int | None,
    title: str,
    user_id: int | None,
) -> None:
    """Autonomous Web offline workflow when user already provided the title (no TG rename prompt)."""
    from app.handlers.download_handler import (
        create_strm_file,
        get_movie_notice,
        notice_emby_scan_library,
        _series_queue_message,
        _series_review_keyboard,
        _series_preview_message,
        _series_success_message,
    )
    from app.utils.cover_capture import fetch_tmdb_rich_metadata
    from app.utils.message_queue import add_task_to_queue
    from app.utils.offline_task import find_offline_task, is_offline_task_completed
    from telegram.helpers import escape_markdown

    clean_title = title.strip()
    info_hash = None
    try:
        ok = init.openapi_115.offline_download_specify_path(link, save_path)
        if not ok:
            raise RuntimeError("提交 115 离线下载失败")

        task = None
        completed = False
        for _ in range(120):
            time.sleep(5)
            tasks = init.openapi_115.get_offline_tasks() or []
            task = find_offline_task(tasks, link)
            if task:
                info_hash = task.get("info_hash")
                if is_offline_task_completed(task):
                    completed = True
                    break
                if int(task.get("status") or 0) == -1:
                    raise RuntimeError(f"115 离线任务失败: {task.get('name', clean_title)}")

        if not completed or not task:
            if info_hash:
                init.openapi_115.del_offline_task(info_hash)
            if user_id:
                add_task_to_queue(
                    user_id,
                    None,
                    escape_markdown(f"⏳ [{clean_title}] Web 快速离线超时，请稍后重试", version=2),
                )
            return

        resource_name = str(task.get("name") or clean_title)
        final_path = f"{save_path.rstrip('/')}/{resource_name}"

        if init.openapi_115.is_directory(final_path):
            init.openapi_115.auto_clean_all(final_path)

        meta = fetch_tmdb_rich_metadata(media_type, clean_title)

        if media_type == "series":
            files = list_video_files(init.openapi_115, final_path)
            if not files:
                raise RuntimeError("离线目录中没有找到可整理的视频文件")
            target_season = parse_season(season) or 1
            plan = build_series_plan(clean_title, target_season, files)
            ep_sets = [item.episode_numbers for item in plan.files]
            all_clear = bool(ep_sets) and all(bool(ep) for ep in ep_sets) and len(set(ep_sets)) == len(ep_sets)

            if all_clear:
                result = organize_series(init.openapi_115, final_path, save_path, plan)
                create_strm_file(result["season_path"], result["created"])
                notice_emby_scan_library(result["season_path"])
                record_media_vault_entry(
                    media_type="series",
                    title=clean_title,
                    original_title=meta["original_title"],
                    tmdb_id=meta["tmdb_id"],
                    year=meta["year"],
                    release_date=meta["release_date"],
                    country=meta["country"],
                    actors=meta["actors"],
                    genres=meta["genres"],
                    poster_url=meta["post_url"],
                    rating=meta["rating"],
                    overview=meta["overview"],
                    download_url=link,
                    save_path=result["season_path"],
                    season=plan.season,
                    episode_label=f"共 {len(result['created'])} 集" if result.get("created") else "",
                    file_name=resource_name,
                    source="web",
                )
                if user_id:
                    series_info = {
                        "series_name": meta["title"] or clean_title,
                        "season_number": plan.season,
                        "tmdb_season_number": plan.season,
                        "brief": meta["overview"],
                        "post_url": meta["post_url"],
                        "tmdb_id": meta["tmdb_id"],
                    }
                    msg = _series_success_message(plan, result, series_info)
                    add_task_to_queue(user_id, meta["post_url"] or None, _series_queue_message(msg))
            else:
                # Ambiguous episodes: queue for Web/TG review
                task_id = str(int(time.time() * 1000))
                if not hasattr(init, "pending_tasks"):
                    init.pending_tasks = {}
                init.pending_tasks[task_id] = {
                    "user_id": user_id,
                    "action": "series_review",
                    "media_type": "series",
                    "selected_path": save_path,
                    "final_path": final_path,
                    "resource_name": resource_name,
                    "link": link,
                    "series_name": plan.series_name,
                    "season": plan.season,
                    "files": files,
                    "episodes": ep_sets,
                }
                if user_id:
                    msg = _series_preview_message(init.pending_tasks[task_id])
                    add_task_to_queue(
                        user_id,
                        None,
                        message=_series_queue_message(msg),
                        keyboard=_series_review_keyboard(task_id),
                    )
            return

        # Movie autonomous flow: rename directly to user's title -> STRM -> Emby -> Vault -> final TG notice
        new_final_path = final_path
        if resource_name != clean_title:
            if init.openapi_115.rename(final_path, clean_title):
                new_final_path = f"{save_path.rstrip('/')}/{clean_title}"

        file_list = init.openapi_115.get_files_from_dir(new_final_path)
        if file_list:
            create_strm_file(new_final_path, file_list)

        record_media_vault_entry(
            media_type="movie",
            title=clean_title,
            original_title=meta["original_title"],
            tmdb_id=meta["tmdb_id"],
            year=meta["year"],
            release_date=meta["release_date"],
            country=meta["country"],
            actors=meta["actors"],
            genres=meta["genres"],
            poster_url=meta["post_url"],
            rating=meta["rating"],
            overview=meta["overview"],
            download_url=link,
            save_path=new_final_path,
            file_name=resource_name,
            source="web",
        )

        movie_info = {
            "movie_name": meta["title"] or clean_title,
            "year": int(meta["year"]) if meta["year"].isdigit() else None,
            "brief": meta["overview"],
            "post_url": meta["post_url"],
        }
        notice_msg = get_movie_notice(movie_info, new_final_path, clean_title)
        if user_id:
            add_task_to_queue(user_id, meta["post_url"] or None, message=notice_msg)
    except Exception as error:
        if init.logger:
            init.logger.error(f"Web 快速离线收尾失败[{clean_title}]: {error}", exc_info=True)
        if user_id:
            add_task_to_queue(
                user_id,
                None,
                escape_markdown(f"❌ [{clean_title}] Web 快速离线处理失败：{error}", version=2),
            )
    finally:
        if info_hash:
            try:
                init.openapi_115.del_offline_task(info_hash, del_source_file=0)
            except Exception:
                pass


def submit_quick_offline(
    *,
    username: str,
    links: list[str],
    save_path: str,
    media_type: str = "movie",
    season: int | None = None,
    title: str = "",
) -> dict[str, Any]:
    if init.openapi_115 is None:
        raise RuntimeError("115 客户端尚未初始化")
    clean_path = str(save_path or "").strip()
    if not clean_path.startswith("/"):
        raise ValueError("保存目录必须为以 / 开头的 115 路径")

    cleaned_links = [line.strip() for line in links if line and line.strip()]
    if not cleaned_links:
        raise ValueError("请至少输入一条磁力 / ED2K / 115 分享链接")

    valid_links: list[str] = []
    invalid_links: list[str] = []
    for link in cleaned_links:
        lower = link.lower()
        if (
            lower.startswith("magnet:")
            or lower.startswith("ed2k://")
            or "115.com/s/" in lower
            or "115cdn.com/s/" in lower
            or "anxia.com/s/" in lower
        ):
            valid_links.append(link)
        else:
            invalid_links.append(link)

    if not valid_links:
        raise ValueError("未识别到有效的 magnet / ed2k / 115 分享链接")

    submitted: list[str] = []
    failed: list[str] = []
    user_id = init.bot_config.get("allowed_user")
    clean_title = title.strip()
    mode = "batch_offline"

    if len(valid_links) == 1 and clean_title:
        # Autonomous Web workflow: no TG rename prompt, writes vault once on completion
        link = valid_links[0]
        thread = threading.Thread(
            target=_web_auto_download_task,
            kwargs={
                "link": link,
                "save_path": clean_path,
                "media_type": "series" if media_type == "series" else "movie",
                "season": season,
                "title": clean_title,
                "user_id": user_id,
            },
            name=f"web-auto-dl-{int(time.time())}",
            daemon=True,
        )
        thread.start()
        submitted.append(link)
        mode = "web_auto_workflow"
    elif len(valid_links) == 1 and user_id:
        from app.handlers.download_handler import download_task

        link = valid_links[0]
        thread = threading.Thread(
            target=download_task,
            args=(link, clean_path, user_id),
            kwargs={
                "media_type": "series" if media_type == "series" else "movie",
                "season": season,
            },
            name=f"web-quick-dl-{int(time.time())}",
            daemon=True,
        )
        thread.start()
        submitted.append(link)
        mode = "single_workflow"
    else:
        for i in range(0, len(valid_links), 100):
            batch = valid_links[i : i + 100]
            ok = init.openapi_115.offline_download_specify_path("\n".join(batch), clean_path)
            if ok:
                submitted.extend(batch)
            else:
                failed.extend(batch)

    _record_audit(
        username,
        "offline.quick_submit",
        clean_path,
        "completed" if submitted else "failed",
        {
            "submitted": len(submitted),
            "failed": len(failed),
            "invalid": len(invalid_links),
            "media_type": media_type,
            "mode": mode,
        },
    )
    return {
        "submitted": len(submitted),
        "failed": len(failed),
        "invalid": invalid_links,
        "save_path": clean_path,
        "mode": mode,
    }


def list_pending_series_reviews() -> list[dict[str, Any]]:
    pending = getattr(init, "pending_tasks", None) or {}
    items: list[dict[str, Any]] = []
    for task_id, data in pending.items():
        if not isinstance(data, dict) or data.get("action") != "series_review":
            continue
        files = data.get("files") or []
        episodes = data.get("episodes") or []
        plan = build_series_plan(
            data.get("series_name") or infer_series_name(data.get("resource_name", "")),
            data.get("season") or 1,
            files,
            episodes if episodes else None,
        )
        items.append(
            {
                "task_id": str(task_id),
                "resource_name": str(data.get("resource_name") or ""),
                "source_path": str(data.get("final_path") or ""),
                "save_path": str(data.get("selected_path") or ""),
                "link": str(data.get("link") or ""),
                "series_name": plan.series_name,
                "season": plan.season,
                "files": [
                    {
                        "source_name": item.source_name,
                        "episode": "-".join(str(n) for n in item.episode_numbers),
                        "target_name": item.target_name,
                    }
                    for item in plan.files
                ],
            }
        )
    return items


def preview_series_organize(
    *,
    source_path: str,
    save_path: str,
    series_name: str = "",
    season: int = 1,
    episode_overrides: list[str] | None = None,
    filenames: list[str] | None = None,
) -> dict[str, Any]:
    clean_source = str(source_path or "").strip()
    clean_save = str(save_path or "").strip()
    if not clean_source.startswith("/") or not clean_save.startswith("/"):
        raise ValueError("源目录和目标目录必须是 115 绝对路径")

    if filenames is None:
        if init.openapi_115 is None:
            raise RuntimeError("115 客户端尚未初始化")
        files = list_video_files(init.openapi_115, clean_source)
    else:
        files = list(filenames)

    if not files:
        raise ValueError("目录中没有找到可整理的视频文件")

    resolved_name = (series_name or "").strip() or infer_series_name(clean_source.rstrip("/").split("/")[-1])
    parsed_season = parse_season(season)
    if parsed_season is None:
        raise ValueError("季度编号必须为正整数")

    parsed_episodes: list[tuple[int, ...]] | None = None
    if episode_overrides:
        parsed_episodes = []
        for token in episode_overrides:
            nums = parse_episode_token(token)
            if not nums:
                raise ValueError(f"无效的集号格式: {token}")
            parsed_episodes.append(nums)

    plan = build_series_plan(resolved_name, parsed_season, files, parsed_episodes)
    return {
        "source_path": clean_source,
        "save_path": clean_save,
        "series_name": plan.series_name,
        "season": plan.season,
        "season_path": f"{clean_save.rstrip('/')}/{plan.series_name}/Season {plan.season}",
        "files": [
            {
                "source_name": item.source_name,
                "episode": "-".join(str(n) for n in item.episode_numbers),
                "target_name": item.target_name,
            }
            for item in plan.files
        ],
    }


def apply_series_organize(
    *,
    username: str,
    source_path: str,
    save_path: str,
    series_name: str,
    season: int,
    files: list[str],
    episodes: list[str],
    task_id: str | None = None,
    download_url: str = "",
) -> dict[str, Any]:
    if init.openapi_115 is None:
        raise RuntimeError("115 客户端尚未初始化")
    parsed_episodes = []
    for token in episodes:
        nums = parse_episode_token(token)
        if not nums:
            raise ValueError(f"无效的集号格式: {token}")
        parsed_episodes.append(nums)

    plan = build_series_plan(series_name, season, files, parsed_episodes)
    result = organize_series(init.openapi_115, source_path, save_path, plan)

    from app.handlers.download_handler import create_strm_file, notice_emby_scan_library

    strm_written = create_strm_file(result["season_path"], result["created"])
    emby_notified = notice_emby_scan_library(result["season_path"])

    # Remove pending TG task if triggered from pending queue
    pending = getattr(init, "pending_tasks", None)
    if task_id and isinstance(pending, dict):
        task_data = pending.pop(task_id, None)
        if not download_url and isinstance(task_data, dict):
            download_url = str(task_data.get("link") or "")

    if download_url:
        ep_label = f"共 {len(result['created'])} 集" if result.get("created") else ""
        record_media_vault_entry(
            media_type="series",
            title=plan.series_name,
            download_url=download_url,
            save_path=result["season_path"],
            season=plan.season,
            episode_label=ep_label,
            file_name=source_path.rstrip("/").split("/")[-1],
            source="web",
        )

    _record_audit(
        username,
        "series.organize",
        result["season_path"],
        "completed",
        {
            "series_name": plan.series_name,
            "season": plan.season,
            "created": len(result["created"]),
            "skipped": len(result["skipped"]),
            "strm_written": strm_written,
            "emby_notified": emby_notified,
        },
    )
    return {
        "season_path": result["season_path"],
        "created": result["created"],
        "skipped": result["skipped"],
        "strm_written": strm_written,
        "emby_notified": emby_notified,
    }
