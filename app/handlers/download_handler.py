# -*- coding: utf-8 -*-

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, CommandHandler, ConversationHandler, \
    MessageHandler, filters, CallbackQueryHandler
from telegram.error import TelegramError
from telegram.helpers import escape_markdown
import init
import os
import re
import time
import uuid
from pathlib import Path
from app.utils.cover_capture import get_movie_cover_by_api, get_series_cover_by_api
from app.utils.message_queue import add_task_to_queue
from app.utils.ai import get_movie_tmdb_name_with_ai
import requests
from textwrap import dedent
from enum import Enum
from warnings import filterwarnings
from telegram.warnings import PTBUserWarning
from app.utils.sqlitelib import *
from concurrent.futures import ThreadPoolExecutor
from app.core.open_115 import RenameFailedError
from app.core.series_organizer import (
    build_series_plan,
    infer_series_name,
    list_video_files,
    organize_series,
    parse_episode_numbers_input,
    parse_season,
)
from app.utils.save_path_policy import should_use_previous_save_path
from app.utils.ai import get_series_tmdb_name_with_ai

filterwarnings(action="ignore", message=r".*CallbackQueryHandler", category=PTBUserWarning)

SELECT_MAIN_CATEGORY, SELECT_SUB_CATEGORY, SELECT_SEASON = range(10, 13)

# 全局线程池，用于处理下载任务
download_executor = ThreadPoolExecutor(max_workers=5, thread_name_prefix="Movie_Download")

class DownloadUrlType(Enum):
    ED2K = "ED2K"
    THUNDER = "thunder"
    MAGNET = "magnet"
    HTTP = "http"
    UNKNOWN = "unknown"
    
    def __str__(self):
        return self.value


def _find_category(category_name):
    return next(
        (
            category
            for category in init.bot_config.get("category_folder", [])
            if category.get("name") == category_name
        ),
        None,
    )


def _find_category_by_path(save_path):
    for category in init.bot_config.get("category_folder", []):
        if any(item.get("path") == save_path for item in category.get("path_map", [])):
            return category
    return None


def _category_media_type(category):
    if not category:
        return "movie"
    media_type = str(category.get("media_type") or "movie").strip().lower()
    return media_type if media_type in {"movie", "series", "other"} else "movie"


async def _ask_for_series_season(update):
    keyboard = [
        [
            InlineKeyboardButton("S01 / 无季编号", callback_data="season_1"),
            InlineKeyboardButton("S02", callback_data="season_2"),
            InlineKeyboardButton("S03", callback_data="season_3"),
        ],
        [InlineKeyboardButton("S00 特别篇", callback_data="season_0")],
        [InlineKeyboardButton("其他季度（输入数字）", callback_data="season_custom")],
        [InlineKeyboardButton("取消", callback_data="season_cancel")],
    ]
    text = (
        "📺 已选择剧集。\n"
        "请确认这一批资源属于哪一季：\n\n"
        "如果是没有季编号的国产剧，请选择“S01 / 无季编号”，"
        "默认使用 S01 以兼容媒体库。"
    )
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    return SELECT_SEASON


def _submit_download(link, save_path, user_id, *, media_type="movie", season=None):
    download_executor.submit(
        download_task,
        link,
        save_path,
        user_id,
        media_type,
        season,
    )


async def start_d_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    usr_id = update.message.from_user.id
    if not init.check_user(usr_id):
        await update.message.reply_text("⚠️ 对不起，您无权使用115机器人！")
        return ConversationHandler.END
    magnet_link = update.message.text.strip()
    context.user_data["link"] = magnet_link  # 将用户参数存储起来
    init.logger.info(f"download link: {magnet_link}")
    dl_url_type = is_valid_link(magnet_link)
    # 检查链接格式是否正确
    if dl_url_type == DownloadUrlType.UNKNOWN:
        await update.message.reply_text("⚠️ 下载链接格式错误，请修改后重试！")
        return ConversationHandler.END
    # 保存下载类型到context.user_data
    context.user_data["dl_url_type"] = dl_url_type
    last_save_path = getattr(init, "bot_session", {}).get("movie_last_save")
    if should_use_previous_save_path(last_save_path):
        category = _find_category_by_path(last_save_path)
        media_type = _category_media_type(category)
        context.user_data["selected_path"] = last_save_path
        context.user_data["media_type"] = media_type
        if media_type == "series":
            return await _ask_for_series_season(update)
        await update.message.reply_text(
            f"✅ 已为您添加到下载队列！\n保存路径: {last_save_path}\n请稍后~"
        )
        _submit_download(magnet_link, last_save_path, usr_id)
        return ConversationHandler.END

    # 显示主分类（电影/剧集）
    keyboard = [
        [InlineKeyboardButton(f"📁 {category['display_name']}", callback_data=category['name'])] for category in
        init.bot_config['category_folder']
    ]
    # 只在有最后保存路径时才显示该选项
    if hasattr(init, 'bot_session') and "movie_last_save" in init.bot_session:
        last_save_path = init.bot_session['movie_last_save']
        keyboard.append([InlineKeyboardButton(f"📁 上次保存: {last_save_path}", callback_data="last_save_path")])
    keyboard.append([InlineKeyboardButton("取消", callback_data="cancel")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    await context.bot.send_message(chat_id=update.effective_chat.id, text="❓请选择要保存到哪个分类：",
                                   reply_markup=reply_markup)
    return SELECT_MAIN_CATEGORY


async def select_main_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    init.logger.info(f"select_main_category 收到回调: data={query.data!r}")

    query_data = query.data
    try:
        if query_data == "cancel":
            return await quit_conversation(update, context)
        elif query_data == "last_save_path":
            if hasattr(init, 'bot_session') and "movie_last_save" in init.bot_session:
                last_save_path = init.bot_session["movie_last_save"]
                link = context.user_data["link"]
                user_id = update.effective_user.id
                category = _find_category_by_path(last_save_path)
                media_type = _category_media_type(category)
                context.user_data["selected_path"] = last_save_path
                context.user_data["media_type"] = media_type
                if media_type == "series":
                    return await _ask_for_series_season(update)
                await query.edit_message_text("✅ 已为您添加到下载队列！\n请稍后~")
                _submit_download(link, last_save_path, user_id)
                return ConversationHandler.END
            else:
                await query.edit_message_text("❌ 未找到最后一次保存路径，请重新选择分类")
                return ConversationHandler.END
        else:
            context.user_data["selected_main_category"] = query_data
            category = _find_category(query_data)
            if not category:
                init.logger.error(f"未在category_folder中找到匹配项: query_data={query_data!r}, 可用name={[item.get('name') for item in init.bot_config['category_folder']]}")
                await query.edit_message_text("❌ 未找到对应的分类配置，请检查config.yaml后重试！")
                return ConversationHandler.END
            context.user_data["media_type"] = _category_media_type(category)
            sub_categories = category.get("path_map", [])

            # 创建子分类按钮
            keyboard = [
                [InlineKeyboardButton(f"📁 {category['name']}", callback_data=category['path'])] for category in sub_categories
            ]
            keyboard.append([InlineKeyboardButton("取消", callback_data="cancel")])
            reply_markup = InlineKeyboardMarkup(keyboard)

            await query.edit_message_text("❓请选择分类保存目录：", reply_markup=reply_markup)

            return SELECT_SUB_CATEGORY
    except Exception as e:
        init.logger.error(f"select_main_category 处理失败: {e}", exc_info=True)
        await query.edit_message_text("❌ 处理分类选择时出错，请重新发送磁力链接！")
        return ConversationHandler.END


async def select_sub_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    init.logger.info(f"select_sub_category 收到回调: data={query.data!r}")

    try:
        # 获取用户选择的路径
        selected_path = query.data
        if selected_path == "cancel":
            return await quit_conversation(update, context)
        # 保存最后一次选择路径
        if not hasattr(init, 'bot_session'):
            init.bot_session = {}
        init.bot_session['movie_last_save'] = selected_path
        link = context.user_data["link"]
        user_id = update.effective_user.id
        media_type = context.user_data.get("media_type", "movie")
        context.user_data["selected_path"] = selected_path
        if media_type == "series":
            return await _ask_for_series_season(update)

        await query.edit_message_text("✅ 已为您添加到下载队列！\n请稍后~")
        _submit_download(link, selected_path, user_id, media_type=media_type)
        return ConversationHandler.END
    except Exception as e:
        init.logger.error(f"select_sub_category 处理失败: {e}", exc_info=True)
        await query.edit_message_text("❌ 处理保存目录时出错，请重新发送磁力链接！")
        return ConversationHandler.END


async def _submit_series_download(update: Update, context: ContextTypes.DEFAULT_TYPE, season: int):
    selected_path = context.user_data.get("selected_path")
    link = context.user_data.get("link")
    if not selected_path or not link:
        await update.effective_message.edit_text("❌ 任务信息已过期，请重新发送磁力链接。")
        return ConversationHandler.END
    await update.effective_message.edit_text(
        f"✅ 已为您添加到下载队列！\n"
        f"保存路径: {selected_path}\n季度: S{season:02d}\n请稍后~"
    )
    _submit_download(
        link,
        selected_path,
        update.effective_user.id,
        media_type="series",
        season=season,
    )
    return ConversationHandler.END


async def select_series_season_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    value = query.data.removeprefix("season_")
    if value == "cancel":
        return await quit_conversation(update, context)
    if value == "custom":
        await query.edit_message_text(
            "📝 请输入季度编号，例如 `3`、`S03`；特别篇请输入 `0`。",
            parse_mode="Markdown",
        )
        return SELECT_SEASON
    season = parse_season(value)
    if season is None:
        await query.edit_message_text("❌ 季度编号无效，请输入 0-999 的数字。")
        return SELECT_SEASON
    return await _submit_series_download(update, context, season)


async def select_series_season_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    season = parse_season(update.message.text)
    if season is None:
        await update.message.reply_text("❌ 季度编号无效，请输入 0-999，例如 3 或 S03。")
        return SELECT_SEASON
    selected_path = context.user_data.get("selected_path")
    link = context.user_data.get("link")
    if not selected_path or not link:
        await update.message.reply_text("❌ 任务信息已过期，请重新发送磁力链接。")
        return ConversationHandler.END
    await update.message.reply_text(
        f"✅ 已为您添加到下载队列！\n"
        f"保存路径: {selected_path}\n季度: S{season:02d}\n请稍后~"
    )
    _submit_download(
        link,
        selected_path,
        update.effective_user.id,
        media_type="series",
        season=season,
    )
    return ConversationHandler.END


async def handle_retry_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理重试任务的回调"""
    query = update.callback_query
    await query.answer()
    
    try:
        # 从callback_data中提取task_id
        task_id = query.data.replace("retry_", "")
        
        # 从全局存储中获取任务数据
        if hasattr(init, 'pending_tasks') and task_id in init.pending_tasks:
            task_data = init.pending_tasks[task_id]
            
            # 添加到重试列表
            save_failed_download_to_db(
                task_data["resource_name"], 
                task_data["link"], 
                task_data["selected_path"]
            )
            
            await query.edit_message_text("✅ 已将失败任务添加到重试列表，系统将自动重试！")
            
            # 清理已使用的任务数据
            del init.pending_tasks[task_id]
        else:
            await query.edit_message_text("❌ 任务数据已过期")
        
    except Exception as e:
        init.logger.error(f"处理重试回调失败: {e}")
        await query.edit_message_text("❌ 添加到重试列表失败，请稍后再试")


async def handle_download_failure(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理下载失败时的用户选择"""
    query = update.callback_query
    await query.answer()
    
    choice = query.data
    
    if choice == "cancel_download":
        # 取消下载
        await query.edit_message_text("✅ 已取消，可尝试更换磁力重试！")


async def quit_conversation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 检查是否是回调查询
    if update.callback_query:
        await update.callback_query.edit_message_text(text="🚪用户退出本次会话")
    else:
        await context.bot.send_message(chat_id=update.effective_chat.id, text="🚪用户退出本次会话")
    return ConversationHandler.END


def is_valid_link(link: str) -> DownloadUrlType:    
    # 定义链接模式字典
    patterns = {
        DownloadUrlType.MAGNET: r'^magnet:\?xt=urn:btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})(?:&.+)?$',
        DownloadUrlType.ED2K: r'^ed2k://\|file\|.+\|[0-9]+\|[a-fA-F0-9]{32}\|',
        DownloadUrlType.THUNDER: r'^thunder://[a-zA-Z0-9=]+',
        DownloadUrlType.HTTP: r'^(http|https)://[^\s]+$'
    }
    
    # 检查基本链接类型
    for url_type, pattern in patterns.items():
        if re.match(pattern, link):
            return url_type
        
    return DownloadUrlType.UNKNOWN


def create_strm_file(new_name, file_list):
    strm_mode = init.bot_config.get('strm_mode', 'disable')
    # 检查是否需要创建软链
    if strm_mode == "disable":
        return 0
    if not file_list:
        raise RuntimeError(f"STRM 已启用，但目录中没有找到视频: {new_name}")
    init.logger.debug(f"Original new_name: {new_name}")

    from app.utils.strm_path import (
        safe_path_component,
        safe_relative_path,
        write_strm_atomically,
    )

    cd2_mount_root = Path(init.bot_config.get('mount_root', '/CloudNAS/115'))
    strm_root = Path(init.bot_config.get('strm_root', '/media/115'))

    relative_path = Path(new_name).relative_to(Path(new_name).anchor)
    cd2_mount_path = cd2_mount_root.joinpath(relative_path)
    strm_path = strm_root.joinpath(safe_relative_path(relative_path))

    init.logger.debug(f"cd2_mount_root: {cd2_mount_root}")
    init.logger.debug(f"strm_root: {strm_root}")
    init.logger.debug(f"cd2_mount_path: {cd2_mount_path}")
    init.logger.debug(f"strm_path: {strm_path}")

    strm_path.mkdir(parents=True, exist_ok=True)
    written = 0
    for file in file_list:
        target_file = strm_path / safe_path_component(Path(file).stem, suffix=".strm")
        if strm_mode == "strm_local":
            mkv_file = cd2_mount_path / file
        else:
            mkv_file = Path(
                init.bot_config.get('openlist_root', '/115')
            ) / relative_path / Path(file)

        write_strm_atomically(target_file, str(mkv_file))
        written += 1
        init.logger.info(
            f"strm文件创建成功，{target_file} -> {mkv_file}"
        )

    return written


def notice_emby_scan_library(path):
    strm_root = Path(init.bot_config.get("strm_root", ""))
    if not strm_root:
        init.logger.warn("未设置strm_root，无法扫库！")
        return False
    relative_path = Path(path).relative_to(Path(path).anchor)
    movie_path_in_emby = strm_root / relative_path
    emby_server = init.bot_config['emby_server']
    api_key = init.bot_config['api_key']
    if api_key is None or api_key.strip() == "" or api_key.strip().lower() == "your_api_key":
        init.logger.warn("Emby API Key 未配置，跳过通知Emby扫库")
        return False
    if str(emby_server).endswith("/"):
        emby_server = emby_server[:-1]
    url = f"{emby_server}/Library/Media/Updated"
    headers = {
        "accept": "*/*",
        "X-Emby-Token": api_key,
        "Content-Type": "application/json"
    }
    data = {
        "Updates": [
            {
                "Path": str(movie_path_in_emby),
                "UpdateType": "Created"
            }
        ]
    }
    emby_response = requests.post(
        url,
        headers=headers,
        json=data,
        timeout=(5, 15),
    )
    if emby_response.ok:
        init.logger.info("通知Emby扫库成功！")
        return True
    init.logger.error(
        f"通知Emby扫库失败：{emby_response.status_code} {emby_response.text}"
    )
    return False


def save_failed_download_to_db(title, magnet, save_path):
    """保存失败的下载任务到数据库"""
    try:
        with SqlLiteLib() as sqlite:
            # 检查是否已存在相同的任务
            check_sql = "SELECT * FROM offline_task WHERE magnet = ? AND save_path = ? AND title = ?"
            existing = sqlite.query_one(check_sql, (magnet, save_path, title))
            
            if not existing:
                sql = "INSERT INTO offline_task (title, magnet, save_path) VALUES (?, ?, ?)"
                sqlite.execute_sql(sql, (title, magnet, save_path))
                init.logger.info(f"[{title}]已添加到重试列表")
    except Exception as e:
        raise str(e)
    
    
def download_task(link, selected_path, user_id, media_type="movie", season=None):
    """异步下载任务"""
    from app.utils.message_queue import add_task_to_queue
    info_hash = ""
    try:
        offline_success = init.openapi_115.offline_download_specify_path(link, selected_path)
        if not offline_success:
            add_task_to_queue(user_id, f"{init.IMAGE_PATH}/male023.png", message=f"❌ 离线遇到错误！")
            return
            
        # 检查下载状态
        download_success, resource_name, info_hash = init.openapi_115.check_offline_download_success(link)
        
        if download_success:
            init.logger.info(f"✅ {resource_name} 离线下载成功！")
            time.sleep(1)
            
            # 处理下载结果
            final_path = f"{selected_path}/{resource_name}"
            if init.openapi_115.is_directory(final_path):
                # 如果下载的内容是目录，清除垃圾文件
                init.openapi_115.auto_clean_all(final_path)
            else:
                # 如果下载的内容是文件，为文件套一个文件夹
                temp_folder = Path(resource_name).stem
                init.openapi_115.create_dir_for_file(selected_path, temp_folder)
                # 移动文件到临时目录
                init.openapi_115.move_file(final_path, f"{selected_path}/{temp_folder}")
                final_path = f"{selected_path}/{temp_folder}"
                resource_name = temp_folder
            
            # 为避免callback_data长度限制，使用时间戳作为唯一标识符
            task_id = str(int(time.time() * 1000))  # 毫秒时间戳作为唯一ID
            
            # 将任务数据存储到全局字典中（临时存储）
            if not hasattr(init, 'pending_tasks'):
                init.pending_tasks = {}
            
            init.pending_tasks[task_id] = {
                "user_id": user_id,
                "action": "manual_rename",
                "media_type": media_type,
                "season": season,
                "final_path": final_path,
                "resource_name": resource_name,
                "selected_path": selected_path,
                "link": link,
                "add2retry": False
            }

            if media_type == "series":
                files = list_video_files(init.openapi_115, final_path)
                if not files:
                    raise RuntimeError("离线目录中没有找到可整理的视频文件")
                series_name = (
                    get_series_tmdb_name_with_ai(resource_name)
                    or infer_series_name(resource_name)
                )
                series_plan = build_series_plan(series_name, season, files)
                init.pending_tasks[task_id].update(
                    {
                        "action": "series_review",
                        "series_name": series_plan.series_name,
                        "season": series_plan.season,
                        "files": files,
                        "episodes": [item.episode_numbers for item in series_plan.files],
                    }
                )
                message = _series_preview_message(init.pending_tasks[task_id])
                add_task_to_queue(
                    user_id,
                    None,
                    message=_series_queue_message(message),
                    keyboard=_series_review_keyboard(task_id),
                )
                return
            
            # 发送下载成功通知，包含选择按钮
            keyboard = [
                [InlineKeyboardButton("指定标准的TMDB名称", callback_data=f"rename_{task_id}")],
                [InlineKeyboardButton("取消", callback_data=f"cancel_{task_id}")],
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            movie_name = get_movie_tmdb_name_with_ai(resource_name)  # 预调用AI接口，提前准备
            if movie_name:
                message = f"✅ \\[`{resource_name}`\\]离线下载完成\\!\n\n根据AI识别，推荐的TMDB名称是：`{movie_name}`\n\n请确认！"
            else:
                message = f"✅ \\[`{resource_name}`\\]离线下载完成\\!\n\n如需削刮，请为资源指定TMDB的标准名称！"
            
            add_task_to_queue(user_id, None, message=message, keyboard=reply_markup)
            
        else:
            # 下载超时，删除任务并提供选择
            init.openapi_115.del_offline_task(info_hash)
            init.logger.warn(f"❌ {resource_name} 离线下载超时")
            
            # 为失败重试也使用时间戳ID
            retry_task_id = str(int(time.time() * 1000))
            
            # 将重试任务数据存储到全局字典中
            if not hasattr(init, 'pending_tasks'):
                init.pending_tasks = {}
                
            init.pending_tasks[retry_task_id] = {
                "user_id": user_id,
                "action": "retry_download",
                "media_type": media_type,
                "season": season,
                "selected_path": selected_path,
                "resource_name": resource_name,
                "link": link,
                "add2retry": True
            }
            
            # 提供重试选项
            keyboard = [
                [InlineKeyboardButton("指定TMDB名称并添加到重试列表", callback_data=f"rename_{retry_task_id}")],
                [InlineKeyboardButton("取消", callback_data="cancel_download")]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            message = f"`{link}`\n\n😭 离线下载超时，请选择后续操作："
            
            add_task_to_queue(user_id, None, message=message, keyboard=reply_markup)
            
    except Exception as e:
        init.logger.error(f"💀下载遇到错误: {str(e)}")
        add_task_to_queue(user_id, f"{init.IMAGE_PATH}/male023.png",
                            message=f"❌ 下载任务执行出错: {escape_markdown(str(e), version=2)}")
    finally:
        # 清除云端任务，避免重复下载
        init.openapi_115.del_offline_task(info_hash, del_source_file=0)


def _series_preview_message(task_data):
    plan = build_series_plan(
        task_data["series_name"],
        task_data["season"],
        task_data["files"],
        task_data["episodes"],
    )
    lines = [
        "📺 剧集识别结果",
        "",
        f"剧名：{plan.series_name}",
        f"季度：S{plan.season:02d}",
        f"目标目录：{Path(task_data['selected_path']) / plan.series_name / f'Season {plan.season:02d}'}",
        "",
        "文件处理预览：",
    ]
    for item in plan.files:
        status = "✅" if item.episode_numbers else "❓"
        lines.append(f"{status} {item.source_name}")
        lines.append(f"   → {item.target_name}")
    if any(not item.episode_numbers for item in plan.files):
        lines.extend(["", "⚠️ 仍有文件未识别集数，请先修改集数映射。"])
    return "\n".join(lines)


def _series_queue_message(message):
    return escape_markdown(str(message), version=2)


def _series_success_message(plan, result, series_info):
    lines = [
        "✅ 剧集整理完成！",
        f"剧名：{series_info['series_name'] or plan.series_name}",
        f"季度：S{plan.season:02d}",
    ]
    if series_info["brief"]:
        brief = " ".join(series_info["brief"].split())
        lines.extend(["", f"简介：{brief[:500]}"])
    else:
        lines.extend(["", "简介：暂无"])
    lines.extend(
        [
            "",
            f"目录：{result['season_path']}",
            f"新增：{len(result['created'])} 个文件",
        ]
    )
    if result["skipped"]:
        lines.append(f"已存在并跳过：{len(result['skipped'])} 个文件")
        lines.extend(f"  - {name}" for name in result["skipped"])
    return "\n".join(lines)


def _series_review_keyboard(task_id):
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("确认整理", callback_data=f"series_confirm_{task_id}")],
            [InlineKeyboardButton("修改识别", callback_data=f"series_edit_{task_id}")],
            [InlineKeyboardButton("取消", callback_data=f"cancel_{task_id}")],
        ]
    )


def _series_edit_keyboard(task_id):
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("修改剧名", callback_data=f"series_field_name_{task_id}")],
            [InlineKeyboardButton("修改季度", callback_data=f"series_field_season_{task_id}")],
            [InlineKeyboardButton("修改集数映射", callback_data=f"series_field_episodes_{task_id}")],
            [InlineKeyboardButton("返回识别结果", callback_data=f"series_back_{task_id}")],
        ]
    )


def _get_pending_task(task_id):
    return getattr(init, "pending_tasks", {}).get(task_id)


async def handle_series_review_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data.startswith("series_confirm_"):
        task_id = data.removeprefix("series_confirm_")
        task_data = _get_pending_task(task_id)
        if not task_data:
            await query.edit_message_text("❌ 任务已过期，请重新下载。")
            return
        try:
            build_series_plan(
                task_data["series_name"],
                task_data["season"],
                task_data["files"],
                task_data["episodes"],
            )
            if any(not numbers for numbers in task_data["episodes"]):
                raise ValueError("仍有文件未识别集数")
        except ValueError as error:
            await query.edit_message_text(
                f"❌ {_safe_callback_text(error)}，请点击“修改识别”补齐后再确认。",
                reply_markup=_series_edit_keyboard(task_id),
            )
            return
        del init.pending_tasks[task_id]
        await query.edit_message_text("⏳ 已加入剧集整理队列，请稍后确认结果。")
        download_executor.submit(_organize_series_task, task_data, task_id)
        return

    if data.startswith("series_edit_"):
        task_id = data.removeprefix("series_edit_")
        task_data = _get_pending_task(task_id)
        if not task_data:
            await query.edit_message_text("❌ 任务已过期，请重新下载。")
            return
        await query.edit_message_text(
            _series_preview_message(task_data),
            reply_markup=_series_edit_keyboard(task_id),
        )
        return

    if data.startswith("series_back_"):
        task_id = data.removeprefix("series_back_")
        task_data = _get_pending_task(task_id)
        if not task_data:
            await query.edit_message_text("❌ 任务已过期，请重新下载。")
            return
        context.user_data.pop("series_edit_data", None)
        await query.edit_message_text(
            _series_preview_message(task_data),
            reply_markup=_series_review_keyboard(task_id),
        )
        return

    field, task_id = data.removeprefix("series_field_").split("_", 1)
    task_data = _get_pending_task(task_id)
    if not task_data:
        await query.edit_message_text("❌ 任务已过期，请重新下载。")
        return
    context.user_data.pop("rename_data", None)
    context.user_data["series_edit_data"] = {"field": field, "task_id": task_id}
    if field == "name":
        await query.edit_message_text(
            f"当前剧名：`{task_data['series_name']}`\n\n"
            "请直接回复新的标准剧名；已有剧集请复制现有目录名称。",
            parse_mode="Markdown",
        )
    elif field == "season":
        await query.edit_message_text(
            f"当前季度：`S{task_data['season']:02d}`\n\n"
            "请输入季度编号，例如 3、S03；特别篇请输入 0。",
            parse_mode="Markdown",
        )
    else:
        lines = [
            "📝 请回复每个文件的集数映射。",
            "",
            "可以输入顺序列表：E05, E06",
            "也可以指定序号：1: E05",
            "",
            "当前文件：",
        ]
        lines.extend(
            f"{index}. {Path(filename).name}"
            for index, filename in enumerate(task_data["files"], 1)
        )
        await query.edit_message_text("\n".join(lines))


async def handle_series_edit_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    edit_data = context.user_data.get("series_edit_data")
    if not edit_data:
        return
    task_id = edit_data["task_id"]
    task_data = _get_pending_task(task_id)
    if not task_data:
        context.user_data.pop("series_edit_data", None)
        await update.message.reply_text("❌ 任务已过期，请重新下载。")
        return

    field = edit_data["field"]
    value = update.message.text.strip()
    try:
        if field == "name":
            series_name = infer_series_name(value) if not value else value
            build_series_plan(series_name, task_data["season"], [])
            task_data["series_name"] = series_name
        elif field == "season":
            season = parse_season(value)
            if season is None:
                raise ValueError("季度编号无效")
            task_data["season"] = season
        else:
            episodes = parse_episode_numbers_input(value, len(task_data["files"]))
            if episodes is None:
                raise ValueError(
                    f"请输入 {len(task_data['files'])} 个集数，可使用逗号分隔"
                )
            task_data["episodes"] = episodes
    except ValueError as error:
        await update.message.reply_text(f"❌ {_safe_callback_text(error)}")
        return

    context.user_data.pop("series_edit_data", None)
    await update.message.reply_text(
        _series_preview_message(task_data),
        reply_markup=_series_review_keyboard(task_id),
    )


def _organize_series_task(task_data, task_id):
    try:
        plan = build_series_plan(
            task_data["series_name"],
            task_data["season"],
            task_data["files"],
            task_data["episodes"],
        )
        result = organize_series(
            init.openapi_115,
            task_data["final_path"],
            task_data["selected_path"],
            plan,
        )
        create_strm_file(result["season_path"], result["created"])
        notice_emby_scan_library(result["season_path"])
        series_info = get_series_cover_by_api(
            plan.series_name,
            plan.season,
            task_data.get("resource_name", ""),
        )
        try:
            from app.utils.cover_capture import fetch_tmdb_rich_metadata
            from app.web.services.media_vault import record_media_vault_entry

            if task_data.get("link"):
                meta = fetch_tmdb_rich_metadata(
                    "series",
                    series_info.get("series_name") or plan.series_name,
                    tmdb_id=series_info.get("tmdb_id"),
                )
                record_media_vault_entry(
                    media_type="series",
                    title=meta["title"] or series_info.get("series_name") or plan.series_name,
                    original_title=meta["original_title"],
                    tmdb_id=meta["tmdb_id"] or series_info.get("tmdb_id"),
                    year=meta["year"],
                    release_date=meta["release_date"],
                    country=meta["country"],
                    actors=meta["actors"],
                    genres=meta["genres"],
                    poster_url=series_info.get("post_url") or meta["post_url"],
                    rating=meta["rating"],
                    overview=series_info.get("brief") or meta["overview"],
                    download_url=task_data["link"],
                    save_path=result["season_path"],
                    season=plan.season,
                    episode_label=f"共 {len(result['created'])} 集" if result.get("created") else "",
                    file_name=task_data.get("resource_name") or "",
                    source="manual",
                )
        except Exception as vault_err:
            init.logger.warn(f"记录剧集到光影典藏失败: {vault_err}")
        message = _series_success_message(plan, result, series_info)
        add_task_to_queue(
            task_data["user_id"],
            series_info["post_url"] or None,
            _series_queue_message(message),
        )
    except Exception as error:
        init.logger.error(f"剧集整理失败[{task_id}]: {error}", exc_info=True)
        add_task_to_queue(
            task_data["user_id"],
            f"{init.IMAGE_PATH}/male023.png",
            _series_queue_message(f"❌ 剧集整理失败：{error}"),
        )


def _safe_callback_text(value):
    return str(value).replace("`", "").replace("*", "")[:500]


async def handle_manual_rename_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理手动重命名的回调"""
    query = update.callback_query
    await query.answer()
    
    try:
        # 从callback_data中提取task_id
        task_id = query.data.replace("rename_", "")
        
        # 从全局存储中获取任务数据
        if hasattr(init, 'pending_tasks') and task_id in init.pending_tasks:
            task_data = init.pending_tasks[task_id]
            
            # 将数据保存到用户上下文中（用于后续的重命名操作）
            context.user_data.pop("series_edit_data", None)
            context.user_data["rename_data"] = task_data

            await query.edit_message_text(f"`{task_data['resource_name']}`\n\n📝 请直接回复TMDB标准名称进行重命名：\n\\(点击资源名称自动复制\\)", parse_mode='MarkdownV2')

            # 清理已使用的任务数据
            del init.pending_tasks[task_id]
        else:
            await query.edit_message_text("❌ 任务数据已过期，请重新下载")
        
    except Exception as e:
        init.logger.error(f"处理手动重命名回调失败: {e}")
        await query.edit_message_text("❌ 处理失败，请稍后再试")
        
        
async def handle_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理取消按钮的回调"""
    query = update.callback_query
    await query.answer()
    
    try:
        # 从callback_data中提取task_id
        task_id = query.data.replace("cancel_", "")
        
        # 从全局存储中清理任务数据
        if hasattr(init, 'pending_tasks') and task_id in init.pending_tasks:
            task_data = init.pending_tasks[task_id]
            resource_name = task_data.get('resource_name', '未知资源')
            
            # 清理任务数据
            del init.pending_tasks[task_id]
            
            # 清理用户上下文中的重命名数据（如果存在）
            if "rename_data" in context.user_data:
                del context.user_data["rename_data"]
            
            await query.edit_message_text(f"✅ 已取消对资源 `{resource_name}` 的重命名操作！", parse_mode='MarkdownV2')
            init.logger.info(f"用户取消了对资源 {resource_name} 的重命名操作")
        else:
            await query.edit_message_text("✅ 重命名操作已取消！")
            
    except Exception as e:
        init.logger.error(f"处理取消重命名操作时出错: {str(e)}")
        await query.edit_message_text("✅ 重命名操作已取消！")


async def handle_manual_rename(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理手动重命名（通过独立的消息处理器）"""
    # 检查用户是否有待处理的重命名数据
    rename_data = context.user_data.get("rename_data")
    if not rename_data:
        return
    
    # 获取重命名所需的数据
    old_resource_name = rename_data["resource_name"]
    selected_path = rename_data["selected_path"]
    download_url = rename_data["link"]
    add2retry = rename_data["add2retry"]
    final_path = rename_data["final_path"]
    
    new_resource_name = ""
    try:
        new_resource_name = update.message.text.strip()
        
        # 添加到重试列表
        if add2retry:
            save_failed_download_to_db(
                new_resource_name, 
                download_url, 
                selected_path
            )
            await context.bot.send_message(chat_id=update.effective_chat.id, text="✅ 已将失败任务添加到重试列表，系统将自动重试！")
            context.user_data.pop("rename_data", None)
            return

        # 手动重命名前再次清理原目录，避免用户确认前目录内容发生变化
        if init.openapi_115.is_directory(final_path):
            if not init.openapi_115.auto_clean_all(final_path):
                init.logger.warn(f"重命名前垃圾清理失败: {final_path}")

        # 执行重命名
        if not init.openapi_115.rename(final_path, new_resource_name):
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text="❌ 目录重命名失败，原目录已保留，请稍后重试！"
            )
            return
        
        # 构建新的路径
        new_final_path = f"{selected_path}/{new_resource_name}"
        
        # 获取文件列表并创建STRM文件
        file_list = init.openapi_115.get_files_from_dir(new_final_path)
        create_strm_file(new_final_path, file_list)
        
        # 发送封面图片（如果有的话）
        cover_url = ""
        
        # 根据分类获取封面
        movie_info = get_movie_cover_by_api(new_resource_name)
        cover_url = movie_info["post_url"]
        try:
            from app.utils.cover_capture import fetch_tmdb_rich_metadata
            from app.web.services.media_vault import record_media_vault_entry

            if download_url:
                meta = fetch_tmdb_rich_metadata(
                    "movie",
                    movie_info.get("movie_name") or new_resource_name,
                    year=movie_info.get("year"),
                    tmdb_id=movie_info.get("tmdb_id"),
                )
                record_media_vault_entry(
                    media_type="movie",
                    title=meta["title"] or movie_info.get("movie_name") or new_resource_name,
                    original_title=meta["original_title"] or movie_info.get("original_title") or "",
                    tmdb_id=meta["tmdb_id"] or movie_info.get("tmdb_id"),
                    year=meta["year"] or str(movie_info.get("year") or ""),
                    release_date=meta["release_date"] or str(movie_info.get("release_date") or ""),
                    country=meta["country"],
                    actors=meta["actors"],
                    genres=meta["genres"],
                    poster_url=cover_url or meta["post_url"],
                    rating=meta["rating"] or movie_info.get("rating") or 0,
                    overview=meta["overview"] or movie_info.get("brief") or "",
                    download_url=download_url,
                    save_path=new_final_path,
                    file_name=new_resource_name,
                    source="manual",
                )
        except Exception as vault_err:
            init.logger.warn(f"记录电影到光影典藏失败: {vault_err}")
        
        # 通知Emby扫库
        message = get_movie_notice(movie_info, new_final_path, new_resource_name)
        if cover_url:
            try:
                init.logger.info(f"cover_url: {cover_url}")
                if not init.aria2_client:
                    try:
                        # 发送通知给授权用户
                        add_task_to_queue(
                            init.bot_config['allowed_user'], 
                            cover_url, 
                            message=message
                        )
                    except TelegramError as e:
                        init.logger.warn(f"Telegram API error: {e}")
                    except Exception as e:
                        init.logger.warn(f"Unexpected error: {e}")
                else:
                    # 推送到aria2
                    push2aria2(new_final_path, cover_url, message, update.effective_chat.id)
            except TelegramError as e:
                init.logger.warn(f"Telegram API error: {e}")
            except Exception as e:
                init.logger.warn(f"Unexpected error: {e}")
        else:
            if not init.aria2_client:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=message,
                    parse_mode='MarkdownV2'
                )
            else:
                # 推送到aria2
                push2aria2(new_final_path, cover_url, message, update.effective_chat.id)
        
        # 清除重命名数据，结束当前操作
        context.user_data.pop("rename_data", None)
        init.logger.info(f"重命名操作完成：{old_resource_name} -> {new_resource_name}")
        
    except RenameFailedError as e:
        init.logger.warn(f"捕获到重命名失败异常: {e}")
        resource_hint = new_resource_name or old_resource_name
        message = f"⚠️ 资源已存在或已入库。\n\n请直接在EMBY中搜索：{resource_hint}"
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=message
        )
        init.logger.warning(
            f"重命名失败，保留源目录等待人工处理: {final_path}"
        )
        context.user_data.pop("rename_data", None)
    except Exception as e:
        init.logger.error(f"重命名处理失败: {e}")
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"❌ 重命名失败: {str(e)}"
        )
        # 出错时也清除数据，结束当前操作
        context.user_data.pop("rename_data", None)


async def handle_download_edit_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "series_edit_data" in context.user_data:
        return await handle_series_edit_input(update, context)
    if "rename_data" in context.user_data:
        return await handle_manual_rename(update, context)


def get_movie_notice(movie_info: dict, new_final_path: str, new_resource_name: str) -> str:
    is_noticed = notice_emby_scan_library(new_final_path)

    # 1. 字段判空兜底处理
    name = movie_info.get("movie_name") or "未知电影"
    year = movie_info.get("year") or "未知年份"
    brief = movie_info.get("brief") or "暂无简介"

    # 2. 根据状态控制状态图标与提示文案
    status_icon, status_msg = (
        ("👻", "已通知Emby扫库，请稍后确认！")
        if is_noticed
        else ("⚠️", "未能通知Emby，请先配置'EMBY API KEY'！")
    )

    # 3. 使用 dedent 消除多行字符串前导缩进
    message = dedent(f"""\
        **电影名称:** `{name}`
        **年份:** `{year}`
        **简介:** `{brief}`
        **✅ 重命名成功:** `{new_resource_name}`
        **{status_icon} {status_msg}**
    """)
    return message
        
        
def push2aria2(new_final_path, cover_url, message, user_id):
    
    # 为Aria2推送创建任务ID系统
    import uuid
    push_task_id = str(uuid.uuid4())[:8]
    
    # 初始化pending_push_tasks（如果不存在）
    if not hasattr(init, 'pending_push_tasks'):
        init.pending_push_tasks = {}
    
    # 存储推送任务数据
    init.pending_push_tasks[push_task_id] = {
        'path': new_final_path
    }
    
    device_name = init.bot_config.get('aria2', {}).get('device_name', 'Aria2') or 'Aria2'
    
    keyboard = [
        [InlineKeyboardButton(f"推送到{device_name}", callback_data=f"push2aria2_{push_task_id}")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    if cover_url:
        add_task_to_queue(user_id, cover_url, message=message, keyboard=reply_markup)
    else:
        add_task_to_queue(user_id, None, message=message, keyboard=reply_markup)


def register_download_handlers(application):
    # 命令形式的下载交互
    download_command_handler = ConversationHandler(
         entry_points=[
            MessageHandler(
                filters.TEXT & filters.Regex(r'^(magnet:|ed2k://|ED2K://|thunder://|http://|https://)(?!.*\n).+$'),
                start_d_command
            )
        ],
        states={
            SELECT_MAIN_CATEGORY: [CallbackQueryHandler(select_main_category)],
            SELECT_SUB_CATEGORY: [CallbackQueryHandler(select_sub_category)],
            SELECT_SEASON: [
                CallbackQueryHandler(select_series_season_callback, pattern=r"^season_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, select_series_season_text),
            ],
        },
        fallbacks=[CommandHandler("q", quit_conversation)],
    )
    application.add_handler(download_command_handler)
    
    # 添加独立的回调处理器处理异步任务的后续操作
    application.add_handler(CallbackQueryHandler(handle_manual_rename_callback, pattern=r"^rename_"))
    application.add_handler(CallbackQueryHandler(handle_retry_callback, pattern=r"^retry_"))
    application.add_handler(CallbackQueryHandler(handle_cancel_callback, pattern=r"^cancel_"))
    application.add_handler(CallbackQueryHandler(handle_download_failure, pattern=r"^cancel_download$"))
    application.add_handler(
        CallbackQueryHandler(handle_series_review_callback, pattern=r"^series_")
    )
    
    application.add_handler(
        MessageHandler(
            filters.TEXT
            & ~filters.COMMAND
            & ~filters.Regex(
                r"^(magnet:|ed2k://|ED2K://|thunder://|http://|https://)"
            ),
            handle_download_edit_input,
        ),
        group=1,
    )
    init.logger.info("✅ Downloader处理器已注册")