# -*- coding: utf-8 -*-

import init
from app.utils.sqlitelib import *
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, CommandHandler, MessageHandler, filters, CallbackQueryHandler
from app.utils.message_queue import add_task_to_queue
import time
import hashlib
from warnings import filterwarnings
from telegram.warnings import PTBUserWarning
from telegram.error import TelegramError
from app.utils.cover_capture import get_movie_cover_by_api
from app.utils.offline_task import find_offline_task, is_offline_task_completed

filterwarnings(action="ignore", message=r".*CallbackQueryHandler", category=PTBUserWarning)


def get_failed_tasks():
    """获取所有失败的下载任务"""
    with SqlLiteLib() as sqlite:
        sql = "SELECT * FROM offline_task WHERE is_download = 0"
        return sqlite.query_all(sql)

def mark_task_as_completed(task_id: int):
    """标记任务为已完成"""
    with SqlLiteLib() as sqlite:
        sql = "UPDATE offline_task SET is_download = 1, completed_at = datetime('now') WHERE id = ?"
        sqlite.execute_sql(sql, (task_id,))
        
def update_retry_time(task_id: int):
    """更新重试次数"""
    with SqlLiteLib() as sqlite:
        sql = "UPDATE offline_task SET retry_count = retry_count + 1 WHERE id = ?"
        sqlite.execute_sql(sql, (task_id,))
        
def clear_failed_tasks():
    """清空所有失败的重试任务"""
    with SqlLiteLib() as sqlite:
        sql = "DELETE FROM offline_task WHERE is_download = 0"
        sqlite.execute_sql(sql, ())
    

def try_to_offline2115_again():
    """重新尝试失败的下载任务"""
    failed_tasks = get_failed_tasks()
    if not failed_tasks:
        init.logger.info("重试列表为空，暂时没有需要重试的任务！")
        return
    
    from app.core.offline_task_retry import create_offline_url
    create_offline_url_list = create_offline_url(failed_tasks)
    for offline_tasks in create_offline_url_list:
        if not offline_tasks:
            continue
        offline_success = init.openapi_115.offline_download_specify_path(offline_tasks, failed_tasks[0]['save_path'])
        if offline_success:
            init.logger.info(f"重试任务 {offline_tasks} 添加离线成功")
        else:
            init.logger.error(f"重试任务 {offline_tasks} 添加离线失败")
        time.sleep(2)  

    time.sleep(300)  # 等待5秒，确保任务状态更新
    
    success_list= []
    offline_task_status = init.openapi_115.get_offline_tasks()
    for failed_task in failed_tasks:
        task_id = failed_task['id']
        link = failed_task['magnet']
        title = failed_task['title']
        save_path = failed_task['save_path']
        retry_count = failed_task['retry_count']
        task = find_offline_task(offline_task_status, link)
        if task:
                if is_offline_task_completed(task):
                    resource_name = task['name']
                    init.logger.info(f"重试任务 {title} 下载完成！")
                    # 处理下载成功后的清理和重命名准备
                    if init.openapi_115.is_directory(f"{save_path}/{resource_name}"):
                        # 清除垃圾文件
                        if not init.openapi_115.auto_clean_all(
                            f"{save_path}/{resource_name}"
                        ):
                            init.logger.warn(
                                f"重试任务 {title} 垃圾清理失败: "
                                f"{save_path}/{resource_name}"
                            )
                        old_name = f"{save_path}/{resource_name}"
                    else:
                        init.openapi_115.create_dir_for_file(f"{save_path}", "temp")
                        # 移动文件到临时目录
                        init.openapi_115.move_file(f"{save_path}", f"{save_path}/temp")
                        old_name = f"{save_path}/temp"
                    
                    # 执行重命名
                    if not init.openapi_115.rename(old_name, title):
                        init.logger.error(
                            f"重试任务 {title} 重命名失败，保留原目录: {old_name}"
                        )
                        continue
                    new_final_path = f"{save_path}/{title}"
                    file_list = init.openapi_115.get_files_from_dir(new_final_path)
                    # 创建软链
                    from app.handlers.download_handler import create_strm_file, notice_emby_scan_library
                    create_strm_file(new_final_path, file_list)
                    
                    # 发送封面图片（如果有的话）
                    cover_url = ""
                    
                    # 根据分类获取封面
                    movie_info = get_movie_cover_by_api(title)
                    cover_url = movie_info["post_url"]
                    
                    # 检查是否为订阅内容
                    from app.core.subscribe_movie import is_subscribe, update_subscribe
                    if is_subscribe(title):
                        # 更新订阅信息
                        update_subscribe(title, cover_url, link)
                        init.logger.info(f"订阅影片[{title}]已手动下载成功！")
                    
                    # 通知Emby扫库
                    notice_emby_scan_library(new_final_path)
                    # 避免link过长
                    if len(link) > 600:
                        link = link[:600] + "..."
                    
                    message = f"""✅ **重试任务 `{title}` 下载成功！**

**资源名称:** `{title}`
**磁力链接:** `{link}`
**保存路径:** `{save_path}`
        """
                    if cover_url:
                        try:
                            init.logger.info(f"cover_url: {cover_url}")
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
                        add_task_to_queue(init.bot_config['allowed_user'], None, message=message)
                    
                    # 标记任务为完成
                    mark_task_as_completed(task_id)
                    success_list.append(task['info_hash'])
                    
                else:
                    init.logger.warn(f"重试任务 {title} 尚未完成，保留115任务并增加重试计数")
                    # 更新重试次数
                    update_retry_time(task_id)
        else:
            init.logger.warn(f"重试任务 {title} 未在115离线任务列表中找到")
    from app.core.offline_task_retry import (
        cleanup_terminal_offline_tasks,
        notify_manual_intervention,
    )
    cleanup_terminal_offline_tasks()
    notify_manual_intervention()
    


PAGE_SIZE = 5


def _get_manual_retry_page(page=1):
    """获取指定页的人工处理任务。"""
    with SqlLiteLib() as sqlite:
        manual_count = sqlite.query_one(
            "SELECT COUNT(*) FROM offline_submission WHERE needs_manual=1"
        ) or 0
        total_pages = max(1, (manual_count + PAGE_SIZE - 1) // PAGE_SIZE)
        page = max(1, min(int(page), total_pages))
        manual_list = sqlite.query_all(
            """
            SELECT * FROM offline_submission
            WHERE needs_manual = 1
            ORDER BY last_seen_at DESC, magnet ASC
            LIMIT ? OFFSET ?
            """,
            (PAGE_SIZE, (page - 1) * PAGE_SIZE),
        )
    return page, total_pages, manual_count, manual_list


def _build_retry_list(page=1):
    """构造重试列表消息和操作按钮。"""
    retry_list = get_failed_tasks()
    page, total_pages, manual_count, manual_list = _get_manual_retry_page(page)

    lines = [
        "需要人工处理的自动离线任务：",
        f"共有 {manual_count} 条；第 {page}/{total_pages} 页。",
    ]
    keyboard = []
    for local_index, task in enumerate(manual_list, 1):
        token = hashlib.sha1(task['magnet'].encode()).hexdigest()[:12]
        title = task.get('title') or task['magnet']
        lines.append(
            f"{local_index}. {title}\n"
            f"重试次数：{task.get('retry_count', 0)}\n"
            f"磁链：{task['magnet']}"
        )
        keyboard.append([
            InlineKeyboardButton(
                f"重试 {local_index}",
                callback_data=f"mr_{token}_{page}",
            ),
            InlineKeyboardButton(
                f"忽略 {local_index}",
                callback_data=f"mi_{token}_{page}",
            ),
        ])

    if total_pages > 1:
        navigation = []
        if page > 1:
            if page > 2:
                navigation.append(InlineKeyboardButton(
                    "首页",
                    callback_data="rl_page_1",
                ))
            navigation.append(InlineKeyboardButton(
                "⬅️ 上一页",
                callback_data=f"rl_page_{page - 1}",
            ))
        if page < total_pages:
            navigation.append(InlineKeyboardButton(
                "下一页 ➡️",
                callback_data=f"rl_page_{page + 1}",
            ))
            if page < total_pages - 1:
                navigation.append(InlineKeyboardButton(
                    "末页",
                    callback_data=f"rl_page_{total_pages}",
                ))
        keyboard.append(navigation)

    if retry_list:
        lines.append(
            f"\n手动下载重试列表另有 {len(retry_list)} 条，可使用“清空手动列表”。"
        )
        keyboard.append([
            InlineKeyboardButton("清空手动列表", callback_data="clear_all")
        ])
    if manual_list:
        keyboard.append([
            InlineKeyboardButton(
                f"本页重试（{len(manual_list)}）",
                callback_data=f"page_retry_{page}",
            ),
            InlineKeyboardButton(
                f"本页忽略（{len(manual_list)}）",
                callback_data=f"page_ignore_{page}",
            ),
        ])
    if manual_count:
        keyboard.append([
            InlineKeyboardButton(f"全部重试（{manual_count}）", callback_data="bulk_retry"),
            InlineKeyboardButton(f"全部忽略（{manual_count}）", callback_data="bulk_ignore"),
        ])
    keyboard.append([InlineKeyboardButton("关闭", callback_data="return")])

    return "\n\n".join(lines), InlineKeyboardMarkup(keyboard), manual_count


async def _render_retry_list(message, page=1):
    """在命令消息或回调消息上刷新重试列表。"""
    text, keyboard, manual_count = _build_retry_list(page)
    retry_count = len(get_failed_tasks())
    if not manual_count and not retry_count:
        text = "🈳当前没有需要处理的重试任务"
        keyboard = None
    if hasattr(message, "edit_message_text"):
        await message.edit_message_text(text, reply_markup=keyboard)
    else:
        await message.reply_text(text, reply_markup=keyboard)


async def view_retry_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """查看手动电影重试和自动离线失败任务。"""
    await _render_retry_list(update.message)


async def handle_retry_list_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """切换重试列表分页，或从确认页面返回列表。"""
    query = update.callback_query
    await query.answer()
    page = int(query.data.rsplit("_", 1)[1])
    await _render_retry_list(query, page)


def _find_submission_by_token(token):
    with SqlLiteLib() as sqlite:
        rows = sqlite.query_all(
            "SELECT magnet FROM offline_submission WHERE needs_manual=1"
        )
    return next(
        (
            row['magnet']
            for row in rows
            if hashlib.sha1(row['magnet'].encode()).hexdigest()[:12] == token
        ),
        None,
    )
    
    
async def handle_clear_retry_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理清空重试列表的回调"""
    query = update.callback_query
    await query.answer()
    callback_data = query.data
    
    if callback_data == "clear_all":
        clear_failed_tasks()
        await query.edit_message_text("✅ 重试列表已清空！")
    elif callback_data == "return":
        await query.edit_message_text("操作已取消")


async def handle_manual_offline_decision(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    action, token, page = query.data.split("_", 2)
    magnet = _find_submission_by_token(token)
    if not magnet:
        await query.answer("该任务已处理或不存在。", show_alert=True)
        await _render_retry_list(query, page)
        return

    if action == "mr":
        with SqlLiteLib() as sqlite:
            sqlite.execute_sql(
                """
                UPDATE offline_submission
                SET retry_count = 0,
                    needs_manual = 0,
                    next_retry_at = NULL,
                    notified_at = NULL
                WHERE magnet = ?
                """,
                (magnet,),
            )
        message = "已重置任务，将在下一次定时任务中重新提交。"
    else:
        with SqlLiteLib() as sqlite:
            sqlite.execute_sql(
                """
                UPDATE offline_submission
                SET needs_manual = -1,
                    next_retry_at = NULL,
                    notified_at = datetime('now')
                WHERE magnet = ?
                """,
                (magnet,),
            )
        message = "已忽略任务，后续不会再自动提交或扣额度。"
    await query.answer(message, show_alert=False)
    await _render_retry_list(query, page)


async def handle_bulk_offline_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    callback_data = query.data
    is_page_action = callback_data.startswith(("page_", "confirm_page_"))
    page = (
        int(callback_data.rsplit("_", 1)[1])
        if is_page_action
        else 1
    )
    _, _, manual_count, manual_list = _get_manual_retry_page(page)
    count = len(manual_list) if is_page_action else manual_count
    action = callback_data.rsplit("_", 1)[-1]
    if is_page_action:
        action = (
            callback_data
            .removeprefix("confirm_")
            .removeprefix("page_")
            .rsplit("_", 1)[0]
        )

    if callback_data.startswith(("bulk_", "page_")):
        await query.answer()
        scope = f"本页这 {count} 个" if is_page_action else f"这 {count} 个"
        if action == "retry":
            text = (
                f"确定让{scope}任务全部重新自动提交吗？\n\n"
                "每个任务最多会再次使用一轮离线额度。"
            )
            confirm_callback = (
                f"confirm_page_retry_{page}"
                if is_page_action
                else "confirm_bulk_retry"
            )
        else:
            text = (
                f"确定忽略{scope}任务吗？\n\n"
                "之后不会自动提交，也不会继续消耗额度。"
            )
            confirm_callback = (
                f"confirm_page_ignore_{page}"
                if is_page_action
                else "confirm_bulk_ignore"
            )
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("确认", callback_data=confirm_callback),
                InlineKeyboardButton("取消", callback_data=f"rl_page_{page}"),
            ]]),
        )
        return

    magnets = [task['magnet'] for task in manual_list] if is_page_action else None
    if not count:
        await query.answer("这些任务已被处理或不存在。", show_alert=True)
        await _render_retry_list(query, page)
        return

    if action == "retry":
        with SqlLiteLib() as sqlite:
            if magnets is None:
                sqlite.execute_sql(
                    """
                    UPDATE offline_submission
                    SET retry_count = 0,
                        needs_manual = 0,
                        next_retry_at = NULL,
                        notified_at = NULL
                    WHERE needs_manual = 1
                    """
                )
            else:
                placeholders = ", ".join("?" for _ in magnets)
                sqlite.execute_sql(
                    f"""
                    UPDATE offline_submission
                    SET retry_count = 0,
                        needs_manual = 0,
                        next_retry_at = NULL,
                        notified_at = NULL
                    WHERE needs_manual = 1 AND magnet IN ({placeholders})
                    """,
                    tuple(magnets),
                )
        message = f"已重置 {count} 个任务，将在下一次定时任务重新提交。"
    else:
        with SqlLiteLib() as sqlite:
            if magnets is None:
                sqlite.execute_sql(
                    """
                    UPDATE offline_submission
                    SET needs_manual = -1,
                        next_retry_at = NULL,
                        notified_at = datetime('now')
                    WHERE needs_manual = 1
                    """
                )
            else:
                placeholders = ", ".join("?" for _ in magnets)
                sqlite.execute_sql(
                    f"""
                    UPDATE offline_submission
                    SET needs_manual = -1,
                        next_retry_at = NULL,
                        notified_at = datetime('now')
                    WHERE needs_manual = 1 AND magnet IN ({placeholders})
                    """,
                    tuple(magnets),
                )
        message = f"已忽略 {count} 个任务，后续不会自动提交或扣额。"
    await query.answer(message, show_alert=False)
    await _render_retry_list(query, page)


def register_offline_task_handlers(application):
    """注册离线任务处理器"""
    # 添加独立的命令处理器用于查看重试列表
    application.add_handler(CommandHandler("rl", view_retry_list))
    
    # 添加独立的清空重试列表处理器
    application.add_handler(CallbackQueryHandler(handle_clear_retry_list, pattern="^(clear_all|return)$"))
    application.add_handler(
        CallbackQueryHandler(handle_retry_list_page, pattern=r"^rl_page_\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(
            handle_manual_offline_decision,
            pattern=r"^m[ri]_[0-9a-f]{12}_\d+$",
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            handle_bulk_offline_action,
            pattern=(
                r"^(bulk_retry|bulk_ignore|confirm_bulk_retry|"
                r"confirm_bulk_ignore|page_(retry|ignore)_\d+|"
                r"confirm_page_(retry|ignore)_\d+)$"
            ),
        )
    )
    init.logger.info("✅ Offline Task处理器已注册")