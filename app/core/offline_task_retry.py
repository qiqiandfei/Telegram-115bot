
import init
import time
import os
import asyncio
import shutil
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone
from app.utils.sqlitelib import *
from app.utils.message_queue import add_task_to_queue
from app.utils.offline_task import (
    find_offline_task,
    is_offline_task_completed,
    offline_task_key,
)
from app.utils.utils import check_quota
from telegram.helpers import escape_markdown
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

STALE_DELETE_LIMIT_PER_RUN = 5
DEFAULT_HARD_TIMEOUT_HOURS = 24
DEFAULT_RETRY_COOLDOWN_HOURS = 12
DEFAULT_MAX_SUBMIT_ATTEMPTS = 2
_stale_delete_count = 0
_manual_intervention_magnets = set()


def _offline_policy():
    config = init.bot_config.get('offline_protection', {})
    return (
        max(1, int(config.get('hard_timeout_hours', DEFAULT_HARD_TIMEOUT_HOURS))),
        max(1, int(config.get('retry_cooldown_hours', DEFAULT_RETRY_COOLDOWN_HOURS))),
        max(1, int(config.get('max_submit_attempts', DEFAULT_MAX_SUBMIT_ATTEMPTS))),
    )


def _task_by_url(tasks):
    if not isinstance(tasks, (list, tuple)):
        return {}
    return {
        offline_task_key(task.get('url')): task
        for task in tasks
        if isinstance(task, dict) and task.get('url')
    }


def _parse_db_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    except (TypeError, ValueError):
        return None


def _clear_expired_retry_cooldowns():
    with SqlLiteLib() as sqlite:
        sqlite.execute_sql(
            """
            UPDATE offline_submission
            SET next_retry_at = NULL
            WHERE next_retry_at IS NOT NULL
              AND next_retry_at <= datetime('now')
            """
        )


def _remember_active_tasks(active_tasks):
    if not active_tasks:
        return
    with SqlLiteLib() as sqlite:
        for task in active_tasks:
            sqlite.execute_sql(
                """
                UPDATE offline_submission
                SET title = COALESCE(NULLIF(title, ''), ?),
                    info_hash = COALESCE(?, info_hash),
                    last_seen_at = datetime('now'),
                    last_status = ?
                WHERE magnet = ?
                """,
                (
                    task.get('name') or task.get('title'),
                    task.get('info_hash'),
                    task.get('status'),
                    task['url'],
                ),
            )


def _remember_submission_metadata(items):
    with SqlLiteLib() as sqlite:
        has_archive = bool(
            sqlite.query_one(
                """
                SELECT 1 FROM sqlite_master
                WHERE type = 'table' AND name = 'offline_submission_archive'
                """
            )
        )
        for item in items:
            magnet = item.get("magnet")
            if not magnet:
                continue
            if has_archive and sqlite.query_one(
                "SELECT 1 FROM offline_submission_archive WHERE magnet = ?",
                (magnet,),
            ):
                continue
            sqlite.execute_sql(
                """
                INSERT INTO offline_submission
                    (magnet, title, save_path, first_seen_at, last_seen_at)
                VALUES (?, ?, ?, datetime('now'), datetime('now'))
                ON CONFLICT(magnet) DO UPDATE SET
                    title = COALESCE(NULLIF(offline_submission.title, ''), excluded.title),
                    save_path = COALESCE(NULLIF(offline_submission.save_path, ''), excluded.save_path),
                    last_seen_at = excluded.last_seen_at
                """,
                (magnet, item.get("title"), item.get("save_path")),
            )


def _record_submissions(magnets):
    with SqlLiteLib() as sqlite:
        for magnet in magnets:
            sqlite.execute_sql(
                """
                INSERT INTO offline_submission
                    (magnet, first_seen_at, last_seen_at, retry_count)
                VALUES (?, datetime('now'), datetime('now'), 1)
                ON CONFLICT(magnet) DO UPDATE SET
                    first_seen_at = datetime('now'),
                    last_seen_at = datetime('now'),
                    next_retry_at = NULL,
                    needs_manual = 0,
                    notified_at = NULL,
                    retry_count = offline_submission.retry_count + 1
                """,
                (magnet,),
            )


def _filter_pending_offline_items(items):
    global _stale_delete_count, _manual_intervention_magnets

    _clear_expired_retry_cooldowns()
    if not items:
        return []

    active_by_url = _task_by_url(init.openapi_115.get_offline_tasks())
    _remember_active_tasks(active_by_url.values())
    _remember_submission_metadata(items)
    hard_timeout_hours, retry_cooldown_hours, max_submit_attempts = _offline_policy()

    with SqlLiteLib() as sqlite:
        tracked = {
            row['magnet']: row
            for row in sqlite.query_all(
                "SELECT * FROM offline_submission WHERE magnet IN ({})".format(
                    ",".join("?" for _ in items)
                ),
                tuple(item['magnet'] for item in items),
            )
        }
        has_archive = bool(
            sqlite.query_one(
                """
                SELECT 1 FROM sqlite_master
                WHERE type = 'table' AND name = 'offline_submission_archive'
                """
            )
        )
        archived = (
            {
                row["magnet"]
                for row in sqlite.query_all(
                    "SELECT magnet FROM offline_submission_archive WHERE magnet IN ({})".format(
                        ",".join("?" for _ in items)
                    ),
                    tuple(item["magnet"] for item in items),
                )
            }
            if has_archive
            else set()
        )

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    pending = []
    for item in items:
        magnet = item.get('magnet')
        if not magnet:
            continue
        if magnet in archived:
            init.logger.info(f"任务[{item.get('title', magnet)}]已归档，跳过自动提交")
            continue

        active_task = active_by_url.get(offline_task_key(magnet))
        tracked_task = tracked.get(magnet, {})
        next_retry_at = _parse_db_time(tracked_task.get('next_retry_at'))
        if int(tracked_task.get('needs_manual') or 0) == -1:
            continue
        if next_retry_at and next_retry_at > now:
            init.logger.info(
                f"任务[{item.get('title', magnet)}]处于重试冷却期，跳过重复提交"
            )
            continue

        if not active_task:
            retry_count = int(tracked_task.get('retry_count') or 0)
            if retry_count >= max_submit_attempts:
                with SqlLiteLib() as sqlite:
                    sqlite.execute_sql(
                        """
                        UPDATE offline_submission
                        SET title = ?, save_path = ?, needs_manual = 1
                        WHERE magnet = ?
                        """,
                        (item.get('title'), item.get('save_path'), magnet),
                    )
                if not tracked_task.get('notified_at'):
                    _manual_intervention_magnets.add(magnet)
                init.logger.warning(
                    f"任务[{item.get('title', magnet)}]已提交 {retry_count} 次，"
                    f"达到上限 {max_submit_attempts}，不再自动扣除额度"
                )
                continue
            pending.append(item)
            continue

        if is_offline_task_completed(active_task):
            init.logger.info(f"任务[{active_task.get('name', magnet)}]已完成，等待本轮收尾处理")
            continue

        first_seen_at = _parse_db_time(tracked_task.get('first_seen_at'))
        age = now - first_seen_at if first_seen_at else timedelta()
        if age < timedelta(hours=hard_timeout_hours):
            init.logger.info(
                f"任务[{active_task.get('name', magnet)}]仍在115中运行，"
                f"跳过重复提交（已观察 {age.total_seconds() // 60:.0f} 分钟）"
            )
            continue

        with SqlLiteLib() as sqlite:
            sqlite.execute_sql(
                """
                UPDATE offline_submission
                SET next_retry_at = datetime('now', ?)
                WHERE magnet = ?
                """,
                (f"+{retry_cooldown_hours} hours", magnet),
            )

        if _stale_delete_count >= STALE_DELETE_LIMIT_PER_RUN:
            init.logger.warn(
                f"任务[{active_task.get('name', magnet)}]已超过硬超时，"
                "本轮删除限额已满，稍后处理"
            )
            continue

        init.logger.warn(
            f"任务[{active_task.get('name', magnet)}]已超过 "
            f"{hard_timeout_hours} 小时，精确删除后进入冷却"
        )
        if init.openapi_115.del_offline_task(active_task.get('info_hash')):
            _stale_delete_count += 1
            time.sleep(2)

    return pending


def cleanup_terminal_offline_tasks():
    """批量清理115已失败和已完成任务，不触碰运行中的任务。"""
    failed_cleared = init.openapi_115.clear_cloud_task(flag=2)
    time.sleep(3)
    completed_cleared = init.openapi_115.clear_cloud_task(flag=0)
    return failed_cleared is True and completed_cleared is True


def mark_submission_completed(magnet):
    with SqlLiteLib() as sqlite:
        sqlite.execute_sql(
            """
            UPDATE offline_submission
            SET needs_manual = 0,
                next_retry_at = NULL,
                completed_at = datetime('now')
            WHERE magnet = ?
            """,
            (magnet,),
        )


def _mark_source_completed(table: str, row_id: int, magnet: str | None) -> None:
    if table not in {"sehua_data", "av_daily_update", "t66y", "javbus"}:
        raise ValueError(f"不支持的完成来源: {table}")
    with SqlLiteLib() as sqlite:
        sqlite.execute_sql(
            f"UPDATE {table} SET is_download=1 WHERE id=?",
            (row_id,),
        )
    if magnet:
        mark_submission_completed(magnet)


def notify_manual_intervention():
    if not _manual_intervention_magnets:
        return
    with SqlLiteLib() as sqlite:
        count = sqlite.query_one(
            "SELECT COUNT(*) FROM offline_submission WHERE needs_manual=1"
        )
    if not count:
        return

    queued = add_task_to_queue(
        init.bot_config['allowed_user'],
        None,
        f"⚠️ 有 {count} 个离线任务已达到自动重试上限，已停止自动扣除额度。\n"
        "请发送 /rl 查看任务；可逐条重置重试或忽略。",
    )
    if queued:
        with SqlLiteLib() as sqlite:
            sqlite.execute_sql(
                """
                UPDATE offline_submission
                SET notified_at = datetime('now')
                WHERE needs_manual = 1 AND notified_at IS NULL
                """
            )
        _manual_intervention_magnets.clear()


def wait_for_message_queue_completion(task_name="任务", timeout=0):
    """
    等待消息队列中的所有任务完成（包括正在发送的消息）
    
    Args:
        task_name: 任务名称，用于日志输出
        timeout: 超时时间（秒），0表示无限期等待，默认为0
    """
    from app.utils.message_queue import message_queue, global_loop
    
    init.logger.info(f"等待{task_name}通知发送完成...")
    
    if global_loop:
        try:
            # 使用 queue.join() 等待所有任务完成（包括正在处理的）
            future = asyncio.run_coroutine_threadsafe(
                message_queue.join(),
                global_loop
            )
            # timeout=None 表示无限期等待
            future.result(timeout=None if timeout == 0 else timeout)
            
            # 额外等待，确保最后的消息真正发送完成
            # 因为超时错误虽然调用了task_done()，但消息可能还在Telegram服务器处理中
            init.logger.debug(f"队列已清空，额外等待5秒确保消息完全发送...")
            time.sleep(5)
            
            init.logger.info(f"所有{task_name}通知已发送完成，开始清理流程")
        except Exception as e:
            init.logger.error(f"等待消息队列完成时出错: {e}")
            # 降级方案：使用原有逻辑
            while not message_queue.empty():
                init.logger.debug(f"消息队列还有 {message_queue.qsize()} 个任务待处理，等待中...")
                time.sleep(5)
            time.sleep(10)  # 额外等待10秒确保最后的消息发送完成
            init.logger.info(f"所有{task_name}通知已发送完成（降级方案），开始清理流程")
    else:
        init.logger.warn("事件循环未初始化，使用降级方案等待")
        while not message_queue.empty():
            time.sleep(5)
        time.sleep(10)
        init.logger.info(f"所有{task_name}通知已发送完成（降级方案），开始清理流程")


def offline_task_retry():
    global _stale_delete_count
    _stale_delete_count = 0
    init.logger.info("开始涩花离线任务...")
    sehua_offline()
    init.logger.info("开始AV日更离线任务...")
    av_daily_offline()
    init.logger.info("开始t66y离线任务...")
    t66y_offline()
    init.logger.info("开始JavBus离线任务...")
    javbus_offline()
    notify_manual_intervention()


def sehua_offline():
    save_path_list= []
    check_results = []
    submitted_magnets = set()
    sections = init.bot_config.get('sehua_spider', {}).get('sections', [])
    for section in sections:
        section_name = section.get('name', '')
        save_path = section.get('save_path', f'/AV/涩花/{section_name}')
        sql = "select * from sehua_data WHERE is_download=0 and section_name=? order by publish_date desc"
        with SqlLiteLib() as sqlite:
            results = sqlite.query_all(sql, (section_name,))
            if not results:
                init.logger.info(f"[涩花][{section_name}]板块，没有找到需要离线任务~")
                continue
            init.logger.info(f"[涩花][{section_name}]板块，找到 {len(results)} 个需要离线的任务")
            check_results.extend(results)
            # 分批处理，每100个任务一批
            offline_groups = create_offline_group_by_save_path(results)
            if offline_groups is None:
                init.logger.warn("离线配额不足，跳过新任务提交")
                offline_groups = {}
            if offline_groups:
                for save_path, batches in offline_groups.items():
                    # 按年月分类存储
                    save_path = add_year_month_to_path(init.bot_config.get('sehua_spider', {}).get('sort_by_year_month', False), save_path)
                    if save_path not in save_path_list:
                        save_path_list.append(save_path)
                    for batch_tasks in batches:
                        task_count = len(batch_tasks.split('\n')) 
                        submitted_magnets.update(
                            offline2115(batch_tasks, task_count, save_path)
                        )
            else:
                init.logger.info(
                    f"[涩花][{section_name}]板块没有可新提交的离线任务"
                )
            final_save_path = add_year_month_to_path(
                init.bot_config.get('sehua_spider', {}).get('sort_by_year_month', False),
                save_path,
            )
            if final_save_path not in save_path_list:
                save_path_list.append(final_save_path)
            for item in results:
                item_save_path = add_year_month_to_path(
                    init.bot_config.get('sehua_spider', {}).get('sort_by_year_month', False),
                    item['save_path'],
                )
                if item_save_path not in save_path_list:
                    save_path_list.append(item_save_path)

    # 等待离线完成
    if submitted_magnets:
        time.sleep(300)
    domestic_original_count = 0
    domestic_original_success = 0
    asia_censored_count = 0
    asia_censored_success = 0
    asia_uncensored_count = 0
    asia_uncensored_success = 0
    hd_subtitle_count = 0
    hd_subtitle_success = 0
    
    # 创建一个共享的成功计数列表
    success_counters = [0, 0, 0, 0]  # [国产原创, 亚洲有码原创, 亚洲无码原创, 高清中文字幕]
    
    # 获取离线任务状态
    offline_task_status = init.openapi_115.get_offline_tasks()
    check_results = _postcheck_items(
        check_results, offline_task_status, submitted_magnets
    )
    images = []
    time_stamp = int(time.time())
    success_task = []
    for item in check_results:
        section_name = item['section_name']
        magnet = item['magnet']
        if section_name == '国产原创':
            domestic_original_count += 1
        elif section_name == '亚洲有码原创':
            asia_censored_count += 1
        elif section_name == '亚洲无码原创':
            asia_uncensored_count += 1
        elif section_name == '高清中文字幕':
            hd_subtitle_count += 1
        save_path = add_year_month_to_path(init.bot_config.get('sehua_spider', {}).get('sort_by_year_month', False), item['save_path'])
        task = find_offline_task(offline_task_status, magnet)
        if task:
            if is_offline_task_completed(task):
                sehua_success_proccesser(item, save_path, task, success_counters)
                images.append(item['image_path'])
                if section_name == '国产原创':
                    success_task.append({
                        "task": task,
                        "save_path": save_path,
                        "image_path": item['image_path'],
                        "completion": {
                            "table": "sehua_data",
                            "id": item["id"],
                            "magnet": item["magnet"],
                        },
                    })
                else:
                    success_task.append({
                        "task": task,
                        "save_path": save_path,
                        "completion": {
                            "table": "sehua_data",
                            "id": item["id"],
                            "magnet": item["magnet"],
                        },
                    })
            else:
                init.logger.warn(
                    f"{item['title']} 尚未完成，保留运行中的115任务 "
                    f"(status={task.get('status')!r}, percentDone={task.get('percentDone')!r})"
                )
        else:
            init.logger.warn(f"{item['title']} 未在115离线任务列表中找到")
    # 等待消息队列处理完成，避免在消息发送期间删除图片文件
    wait_for_message_queue_completion("涩花")

    # 从共享列表中获取最终的成功计数
    domestic_original_success = success_counters[0]
    asia_censored_success = success_counters[1]
    asia_uncensored_success = success_counters[2] 
    hd_subtitle_success = success_counters[3]
    
    # 收集有任务的类别信息
    messages = []
    if domestic_original_count > 0:
        message_line = escape_markdown(f"[国产原创]离线任务完成情况: {domestic_original_success}/{domestic_original_count}", version=2)
        messages.append(message_line)
        init.logger.info(f"[国产原创]离线任务完成情况: {domestic_original_success}/{domestic_original_count}")
    
    if asia_censored_count > 0:
        message_line = escape_markdown(f"[亚洲有码原创]离线任务完成情况: {asia_censored_success}/{asia_censored_count}", version=2)
        messages.append(message_line)
        init.logger.info(f"[亚洲有码原创]离线任务完成情况: {asia_censored_success}/{asia_censored_count}")
    
    if asia_uncensored_count > 0:
        message_line = escape_markdown(f"[亚洲无码原创]离线任务完成情况: {asia_uncensored_success}/{asia_uncensored_count}", version=2)
        messages.append(message_line)
        init.logger.info(f"[亚洲无码原创]离线任务完成情况: {asia_uncensored_success}/{asia_uncensored_count}")
    
    if hd_subtitle_count > 0:
        message_line = escape_markdown(f"[高清中文字幕]离线任务完成情况: {hd_subtitle_success}/{hd_subtitle_count}", version=2)
        messages.append(message_line)
        init.logger.info(f"[高清中文字幕]离线任务完成情况: {hd_subtitle_success}/{hd_subtitle_count}")

    # 只有当有任务时才发送消息
    if messages: 
        final_message = "**涩花离线任务完成情况:**\n" + "\n".join(messages)
        if domestic_original_success + asia_censored_success + asia_uncensored_success + hd_subtitle_success > 0:
            add_task_to_queue(init.bot_config['allowed_user'], f"{init.IMAGE_PATH}/sehua_daily_update.png", final_message)
        else:
            add_task_to_queue(init.bot_config['allowed_user'], f"{init.IMAGE_PATH}/teacher_pto.jpg", final_message)
    
    # 删除垃圾文件 创建strm文件
    for path in save_path_list:
        init.openapi_115.auto_clean_all(path)
        result = init.openapi_115.find_all_voideos(path, success_task, time_stamp)
        generate_strm_file(
            result,
            [item for item in success_task if item.get("save_path") == path],
        )
    
    cleanup_terminal_offline_tasks()
    
    # 删除临时文件
    del_images(images)
    

def del_images(images):
    if not images:
        return
    for image_path in images:
        if image_path and os.path.exists(image_path):
            try:
                os.remove(image_path)
                init.logger.debug(f"已删除已完成任务封面: {image_path}")
            except Exception as e:
                init.logger.warn(f"删除临时图片文件失败: {image_path}, 错误: {e}")
    
                
def sehua_success_proccesser(item, save_path, task, success_list):
    id = item['id']
    section_name = item['section_name']
    av_number = item['av_number']
    title = item['title']
    movie_type = item['movie_type']
    size = item['size']
    magnet = item['magnet']
    post_url = item['post_url']
    publish_date = item['publish_date']
    pub_url = item['pub_url']
    image_path = item['image_path']

    init.logger.info(f"{title} 离线下载成功！")
    
    # 更新成功计数器
    if section_name == '国产原创':
        success_list[0] += 1
    elif section_name == '亚洲有码原创':
        success_list[1] += 1
    elif section_name == '亚洲无码原创':
        success_list[2] += 1
    elif section_name == '高清中文字幕':
        success_list[3] += 1
    
    # 发送通知
    if init.bot_config.get('sehua_spider', {}).get('notify_me', False):
            msg_av_number = escape_markdown(f"#{av_number}", version=2)
            msg_title = escape_markdown(title, version=2)
            msg_date = escape_markdown(publish_date, version=2)
            msg_size = escape_markdown(size, version=2)
            msg_section = escape_markdown(section_name, version=2)
            msg_movie_type = escape_markdown(movie_type, version=2)
            if section_name == '国产原创':
                message = f"""
**涩花爬取通知**

**版块:**   {msg_section}
**标题:**   `{msg_title}`
**类型:**   {msg_movie_type}
**大小:**   {msg_size}
**发布日期:** {msg_date}
**下载链接:** `{magnet}`
**发布链接:** [点击查看详情]({pub_url})
            """
            else:
                message = f"""
**涩花爬取通知**

**版块:**    {msg_section}
**番号:**   `{msg_av_number.upper()}`
**标题:**   `{msg_title}`
**类型:**    {msg_movie_type}
**大小:**    {msg_size}
**发布日期:** {msg_date}
**下载链接:** `{magnet}`
**发布链接:** [点击查看详情]({pub_url})
                """
            if not init.aria2_client:
                add_task_to_queue(init.bot_config['allowed_user'], image_path, message)
            else:
                push2aria2(f"{save_path}/{task['name']}", init.bot_config['allowed_user'], image_path, message)
            


def av_daily_offline():
    update_list = []
    submitted_magnets = set()
    # 找到需要下载的AV
    with SqlLiteLib() as sqlite:
        sql = "SELECT av_number, magnet, publish_date, title, post_url, pub_url, id FROM av_daily_update WHERE is_download=0 ORDER BY publish_date DESC"
        need_offline_av = sqlite.query(sql)
        if not need_offline_av:
            init.logger.info("没有需要离线下载的日更")
            return
        for row in need_offline_av:
            update_list.append({
                "av_number": row[0],
                "magnet": row[1],
                "publish_date": row[2],
                "title": row[3],
                "post_url": row[4],
                "pub_url": row[5],
                "id": row[6],
                "success": False  # 初始状态为未成功
            })
    
    # 分批处理，每100个任务一批
    create_offline_url_list = create_offline_url(update_list)
    if create_offline_url_list is None:
        init.logger.warn("没有生成任何离线任务，可能是离线配额不足~")
        create_offline_url_list = []
    save_path = init.bot_config.get('av_daily_update', {}).get('save_path', '/AV/日更')
    # 按年月分类存储
    save_path = add_year_month_to_path(init.bot_config.get('av_daily_update', {}).get('sort_by_year_month', False), save_path)
    
    if create_offline_url_list:
        for offline_tasks in create_offline_url_list:
            # 离线到115
            submitted_magnets.update(
                offline2115(offline_tasks, len(update_list), save_path)
            )
    else:
        init.logger.info("AV日更没有可新提交的离线任务")
    
    # 等待离线完成
    if submitted_magnets:
        time.sleep(300)
    # 获取离线任务状态
    offline_task_status = init.openapi_115.get_offline_tasks()
    update_list = _postcheck_items(
        update_list, offline_task_status, submitted_magnets
    )
    time_stamp = int(time.time())
    success_task = []
    # 检查离线下载状态     
    for item in update_list:
        task = find_offline_task(offline_task_status, item['magnet'])
        if task:
            if is_offline_task_completed(task):
                av_daily_success_proccesser(item, task, save_path)
                success_task.append({
                    "task": task,
                    "save_path": save_path,
                    "completion": {
                        "table": "av_daily_update",
                        "id": item["id"],
                        "magnet": item["magnet"],
                    },
                })
                item['success'] = True
            else:
                init.logger.warn(
                    f"{item['av_number']} 尚未完成，保留运行中的115任务 "
                    f"(status={task.get('status')!r}, percentDone={task.get('percentDone')!r})"
                )
        else:
            init.logger.warn(f"{item['av_number']} 未在115离线任务列表中找到")
            
    # 等待消息队列处理完成，避免在消息发送期间进行清理操作
    wait_for_message_queue_completion("AV日更")
            
    # 发送总结消息
    total_count = len(update_list)
    success_count = sum(1 for item in update_list if item['success'])
    message = f"本次AV日更结束！总计离线：{total_count}， 成功：{success_count}， 失败：{total_count - success_count}"
    init.logger.info(message) 
    if total_count != success_count:
        init.logger.info("失败的任务会在下次自动重试，请检查日志。")
        message += "\n失败的任务会在下次自动重试，请留意日志或通知！"

    add_task_to_queue(init.bot_config['allowed_user'], f"{init.IMAGE_PATH}/av_daily_update.png", message)
    
    # 删除垃圾文件 创建strm文件
    init.openapi_115.auto_clean_all(save_path)
    # 创建软链
    result = init.openapi_115.find_all_voideos(save_path, success_task, time_stamp)
    generate_strm_file(
        result,
        [item for item in success_task if item.get("save_path") == save_path],
    )
    
    cleanup_terminal_offline_tasks()
    
    
def av_daily_success_proccesser(item, task, save_path):
    
    init.logger.info(f"{item['av_number'].upper()} 离线下载完成！")
    
    # 发送通知
    if init.bot_config.get('av_daily_update', {}).get('notify_me', False):
        msg_av_number = escape_markdown(f"#{item['av_number'].upper()}", version=2)
        msg_title = escape_markdown(item['title'], version=2)
        msg_date = escape_markdown(item['publish_date'], version=2)
        msg_magnet = escape_markdown(item['magnet'], version=2)
        pub_url = escape_markdown(item['pub_url'], version=2)
        message = f"""
**AV日更通知**

**番号:**   `{msg_av_number}`
**标题:**   `{msg_title}`
**发布日期:** {msg_date}
**下载链接:** `{msg_magnet}`
**发布链接:** [点击查看详情]({pub_url})
"""     
        if not init.aria2_client:
            add_task_to_queue(init.bot_config['allowed_user'], item['post_url'], message)
        else:
            push2aria2(f"{save_path}/{task['name']}", init.bot_config['allowed_user'], item['post_url'], message)


def offline2115(offline_tasks, task_count, save_path):
    magnets = set(filter(None, offline_tasks.splitlines()))
    # 调用115的离线下载API
    offline_success = init.openapi_115.offline_download_specify_path(
        offline_tasks,
        save_path)
    if not offline_success: 
        init.logger.error(f"{task_count}个离线任务添加离线失败!")
        magnets = set()
    else:
        init.logger.info(f"{task_count}个离线任务添加离线成功!")
        _record_submissions(offline_tasks.splitlines())

    time.sleep(2)
    return magnets


def _postcheck_items(items, offline_tasks, submitted_magnets):
    active_keys = set(_task_by_url(offline_tasks))
    submitted_keys = {
        offline_task_key(magnet)
        for magnet in submitted_magnets
        if offline_task_key(magnet)
    }
    tracked_keys = active_keys | submitted_keys
    return [
        item
        for item in items
        if offline_task_key(item.get('magnet')) in tracked_keys
    ]

def _batch_offline_magnets(magnets):
    batches = []
    current_batch = []
    for magnet in magnets:
        current_batch.append(magnet)
        if len(current_batch) == 100:
            batches.append("\n".join(current_batch))
            current_batch = []
    if current_batch:
        batches.append("\n".join(current_batch))
    return batches


def create_offline_url(res_list):
    res_list = _filter_pending_offline_items(res_list)
    if not res_list:
        return []
    allow_download = check_quota(len(res_list))
    if allow_download == 0:
        if res_list:
            init.logger.warn(f"离线配额不足，跳过本次{len(res_list)}个离线任务！")
            return None
        return []
    if allow_download < len(res_list):
        init.logger.warn(f"离线配额即将不足，只允许 {allow_download} 个任务离线，其余{len(res_list) - allow_download}任务自动丢弃~")
        res_list = res_list[:allow_download]

    magnets = []
    for item in res_list:
        if not item['magnet']:
            init.logger.warn(f"跳过无效的离线任务，标题: {item['title']}，下载链接为空")
            continue
        magnets.append(item['magnet'])
    return _batch_offline_magnets(magnets)


def create_offline_group_by_save_path(res_list):
    """
    根据保存路径分组离线任务，每个路径下的任务不超过100个
    """
    res_list = _filter_pending_offline_items(res_list)
    if not res_list:
        return {}
    allow_download = check_quota(len(res_list))
    if allow_download == 0:
        if res_list:
            init.logger.warn(f"离线配额不足，跳过本次{len(res_list)}个离线任务！")
            return None
        return {}
    if allow_download < len(res_list):
        init.logger.warn(f"离线配额即将不足，只允许 {allow_download} 个任务离线，其余{len(res_list) - allow_download}任务自动丢弃~")
        res_list = res_list[:allow_download]
    
    # 按保存路径分组
    path_groups = {}
    for item in res_list:
        if not item.get('magnet'):
            init.logger.warn(f"跳过无效的离线任务，标题: {item.get('title', 'Unknown')}，下载链接为空")
            continue
            
        save_path = item.get('save_path')
        if save_path not in path_groups:
            path_groups[save_path] = []
        path_groups[save_path].append(item['magnet'])
    
    # 每个路径下的任务分批处理，每批最多100个
    return {
        save_path: _batch_offline_magnets(magnets)
        for save_path, magnets in path_groups.items()
    }

def push2aria2(save_path, user_id, cover_image, message):
    # 为Aria2推送创建任务ID系统
    import uuid
    push_task_id = str(uuid.uuid4())[:8]
    
    # 初始化pending_push_tasks（如果不存在）
    if not hasattr(init, 'pending_push_tasks'):
        init.pending_push_tasks = {}
    
    # 存储推送任务数据
    init.pending_push_tasks[push_task_id] = {
        'path': save_path
    }
    
    device_name = init.bot_config.get('aria2', {}).get('device_name', 'Aria2') or 'Aria2'
    
    keyboard = [
        [InlineKeyboardButton(f"推送到{device_name}", callback_data=f"push2aria2_{push_task_id}")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    add_task_to_queue(user_id, cover_image, message, reply_markup)
    
    
def t66y_offline():
    save_path_list= []
    check_results = []
    submitted_magnets = set()
    
    # 查询所有未下载的任务
    sql = "select * from t66y WHERE is_download=0 order by publish_date desc"
    with SqlLiteLib() as sqlite:
        results = sqlite.query_all(sql)
        if not results:
            init.logger.info("t66y没有找到需要离线任务~")
            return
        
        init.logger.info(f"t66y找到 {len(results)} 个需要离线的任务")
        check_results.extend(results)
        
        # 分批处理
        offline_groups = create_offline_group_by_save_path(results)
        if offline_groups is None:
            init.logger.warn("离线配额不足，跳过新任务提交")
            offline_groups = {}
        if offline_groups:
            for save_path, batches in offline_groups.items():
                # 按年月分类存储
                save_path = add_year_month_to_path(init.bot_config.get('rsshub', {}).get('t66y', {}).get('sort_by_year_month', False), save_path)
                if save_path not in save_path_list:
                    save_path_list.append(save_path)
                for batch_tasks in batches:
                    task_count = len(batch_tasks.split('\n'))
                    submitted_magnets.update(
                        offline2115(batch_tasks, task_count, save_path)
                    )
        else:
            init.logger.info("t66y没有可新提交的离线任务")
        for item in results:
            final_save_path = add_year_month_to_path(
                init.bot_config.get('rsshub', {}).get('t66y', {}).get('sort_by_year_month', False),
                item['save_path'],
            )
            if final_save_path not in save_path_list:
                save_path_list.append(final_save_path)

    # 等待离线完成
    if submitted_magnets:
        time.sleep(300)
    
    # 统计各板块成功数
    section_stats = {} # {section_name: {'total': 0, 'success': 0}}
    
    # 初始化统计
    for item in check_results:
        section_name = item.get('section_name', '未知板块')
        if section_name not in section_stats:
            section_stats[section_name] = {'total': 0, 'success': 0}
        section_stats[section_name]['total'] += 1

    # 获取离线任务状态
    offline_task_status = init.openapi_115.get_offline_tasks()
    check_results = _postcheck_items(
        check_results, offline_task_status, submitted_magnets
    )
    time_stamp = int(time.time())
    success_task = []
    for item in check_results:
        magnet = item['magnet']
        save_path = add_year_month_to_path(init.bot_config.get('rsshub', {}).get('t66y', {}).get('sort_by_year_month', False), item['save_path'])
        section_name = item.get('section_name', '未知板块')
        
        task = find_offline_task(offline_task_status, magnet)
        if task:
            if is_offline_task_completed(task):
                t66y_success_proccesser(item, save_path, task)
                success_task.append({
                    "task": task,
                    "save_path": save_path,
                    "completion": {
                        "table": "t66y",
                        "id": item["id"],
                        "magnet": item["magnet"],
                    },
                })
                section_stats[section_name]['success'] += 1
            else:
                init.logger.warn(
                    f"{item['title']} 尚未完成，保留运行中的115任务 "
                    f"(status={task.get('status')!r}, percentDone={task.get('percentDone')!r})"
                )
        else:
            init.logger.warn(f"{item['title']} 未在115离线任务列表中找到")
    
    # 等待消息队列处理完成
    wait_for_message_queue_completion("t66y")
    
    # 生成汇总消息
    messages = []
    total_success = 0
    for section_name, stats in section_stats.items():
        if stats['total'] > 0:
            message_line = escape_markdown(f"[{section_name}]离线任务完成情况: {stats['success']}/{stats['total']}", version=2)
            messages.append(message_line)
            init.logger.info(f"[{section_name}]离线任务完成情况: {stats['success']}/{stats['total']}")
            total_success += stats['success']
            
    if messages:
        final_message = "**t66y离线任务完成情况:**\n" + "\n".join(messages)
        if total_success > 0:
            add_task_to_queue(init.bot_config['allowed_user'], f"{init.IMAGE_PATH}/rss_1024.jpg", final_message)
        else:
            add_task_to_queue(init.bot_config['allowed_user'], f"{init.IMAGE_PATH}/teacher_pto.jpg", final_message)
            
    # 删除垃圾文件
    for path in save_path_list:
        init.openapi_115.auto_clean_all(path, clean_empty_dir=True)
        # 创建软链
        result = init.openapi_115.find_all_voideos(path, success_task, time_stamp)
        generate_strm_file(
            result,
            [item for item in success_task if item.get("save_path") == path],
        )
        
    cleanup_terminal_offline_tasks()


def t66y_success_proccesser(item, save_path, task):
    id = item['id']
    title = item['title']
    movie_info = item['movie_info']
    poster_url = item['poster_url']
    magnet = item['magnet']
    pub_url = item['pub_url']
    pub_date = item['publish_date']
    
    init.logger.info(f"{title} 离线下载成功！")
    
    # 发送通知
    if init.bot_config.get('rsshub', {}).get('t66y', {}).get('notify_me', False):
        # 直接使用 movie_info
        message = movie_info
        
        # 如果 movie_info 为空，构建一个简单的消息
        if not message:
            msg_title = escape_markdown(title, version=2)
            msg_magnet = escape_markdown(magnet, version=2)
            message = f"""
                        **t66y订阅通知**

                        **标题:**   `{msg_title}`
                        ****发布日期:** {pub_date}
                        **下载链接:** `{msg_magnet}`
                        **发布链接:** [点击查看详情]({pub_url})
                        """
            message = escape_markdown(message, version=2)
        
        if not init.aria2_client:
            add_task_to_queue(init.bot_config['allowed_user'], poster_url, message)
        else:
            push2aria2(f"{save_path}/{task['name']}", init.bot_config['allowed_user'], poster_url, message)


def javbus_offline():
    save_path_list= []
    check_results = []
    images = []
    submitted_magnets = set()
    # 查询所有未下载的任务
    sql = "select * from javbus WHERE is_download=0 order by publish_date desc"
    with SqlLiteLib() as sqlite:
        results = sqlite.query_all(sql)
        if not results:
            init.logger.info("JavBus没有找到需要离线任务~")
            return
        
        init.logger.info(f"JavBus找到 {len(results)} 个需要离线的任务")
        check_results.extend(results)
        
        # 分批处理
        offline_groups = create_offline_group_by_save_path(results)
        if offline_groups is None:
            init.logger.warn("离线配额不足，跳过新任务提交")
            offline_groups = {}
        if offline_groups:
            for save_path, batches in offline_groups.items():
                # 按年月分类存储
                save_path = add_year_month_to_path(init.bot_config.get('rsshub', {}).get('javbus', {}).get('sort_by_year_month', False), save_path)
                if save_path not in save_path_list:
                    save_path_list.append(save_path)
                for batch_tasks in batches:
                    task_count = len(batch_tasks.split('\n'))
                    submitted_magnets.update(
                        offline2115(batch_tasks, task_count, save_path)
                    )
        else:
            init.logger.info("JavBus没有可新提交的离线任务")
        for item in results:
            final_save_path = add_year_month_to_path(
                init.bot_config.get('rsshub', {}).get('javbus', {}).get('sort_by_year_month', False),
                item['save_path'],
            )
            if final_save_path not in save_path_list:
                save_path_list.append(final_save_path)

    # 等待离线完成
    if submitted_magnets:
        time.sleep(300)

    # 获取离线任务状态
    offline_task_status = init.openapi_115.get_offline_tasks()
    check_results = _postcheck_items(
        check_results, offline_task_status, submitted_magnets
    )
    time_stamp = int(time.time())
    success_task = []
    total_success = 0
    total_offline = len(check_results)
    for item in check_results:
        magnet = item['magnet']
        save_path = add_year_month_to_path(init.bot_config.get('rsshub', {}).get('javbus', {}).get('sort_by_year_month', False), item['save_path'])
        image_path = item['poster_url']
        
        task = find_offline_task(offline_task_status, magnet)
        if task:
            if is_offline_task_completed(task):
                javbus_success_proccesser(item, save_path, task)
                success_task.append({
                    "task": task,
                    "save_path": save_path,
                    "image_path": image_path,
                    "completion": {
                        "table": "javbus",
                        "id": item["id"],
                        "magnet": item["magnet"],
                    },
                })
                total_success += 1
                images.append(image_path)
            else:
                init.logger.warn(
                    f"{item['title']} 尚未完成，保留运行中的115任务 "
                    f"(status={task.get('status')!r}, percentDone={task.get('percentDone')!r})"
                )
        else:
            init.logger.warn(f"{item['title']} 未在115离线任务列表中找到")
    
    # 等待消息队列处理完成
    wait_for_message_queue_completion("JavBus")
    
    # 生成汇总消息
    message = escape_markdown(f"JavBus订阅任务完成情况: {total_success}/{total_offline}", version=2) 
    if total_success > 0:
        add_task_to_queue(init.bot_config['allowed_user'], f"{init.IMAGE_PATH}/rss_javbus.jpg", message)
    else:
        add_task_to_queue(init.bot_config['allowed_user'], f"{init.IMAGE_PATH}/teacher_pto.jpg", message)
            
    # 删除垃圾文件
    for path in save_path_list:
        init.openapi_115.auto_clean_all(path)
        # 创建软链
        result = init.openapi_115.find_all_voideos(path, success_task, time_stamp)
        generate_strm_file(
            result,
            [item for item in success_task if item.get("save_path") == path],
        )
        
    # 删除本地临时文件
    del_images(images)
        
    cleanup_terminal_offline_tasks()


def javbus_success_proccesser(item, save_path, task):
    id = item['id']
    title = item['title']
    movie_info = item['movie_info']
    poster_url = item['poster_url']
    
    init.logger.info(f"{title} 离线下载成功！")
    
    # 发送通知
    if init.bot_config.get('rsshub', {}).get('javbus', {}).get('notify_me', False):
        # 直接使用 movie_info
        message = movie_info
        if not init.aria2_client:
            add_task_to_queue(init.bot_config['allowed_user'], poster_url, message)
        else:
            push2aria2(f"{save_path}/{task['name']}", init.bot_config['allowed_user'], poster_url, message)
            
            
def generate_strm_file(result, expected_tasks=None):
    strm_mode = init.bot_config.get('strm_mode', 'disable')
    expected_tasks = expected_tasks or []
    expected_completions = {
        tuple(sorted(item["completion"].items()))
        for item in expected_tasks
        if item.get("completion")
    }
    if strm_mode == 'disable':
        for completion in expected_completions or {
            tuple(sorted(item["completion"].items()))
            for item in result
            if item.get("completion")
        }:
            values = dict(completion)
            _mark_source_completed(
                values["table"],
                int(values["id"]),
                values.get("magnet"),
            )
        return
    
    strm_root = init.bot_config.get('strm_root', '/media/115')
    mount_root = init.bot_config.get('mount_root', '/CloudNAS/115')
    openlist_root = init.bot_config.get('openlist_root', '/115')

    completions = []
    errors = []
    for item in result:
        try:
            save_path = item['save_path']
            folder_name = item['folder_name']
            file_name = item['file_name']
            image_path = item['image_path']
            
            # 去除 save_path 可能带有的前导 /，防止 Path 拼接时被视为绝对路径重置根目录
            relative_save_path = save_path.lstrip('/')
            
            # 使用 【视频文件名】 作为 strm 文件名，防止同一文件夹下有多个视频时发生覆盖
            strm_file_name = f"{Path(file_name).stem}.strm"
            
            # 完整 strm 文件路径
            strm_file_path = Path(strm_root) / relative_save_path / folder_name / strm_file_name
            
            # 创建父目录（不存在则创建）
            strm_file_path.parent.mkdir(parents=True, exist_ok=True)
            
            # 如果有图片就当海报
            if image_path and os.path.exists(image_path):
                poster_path = Path(image_path)
                image_suffix = poster_path.suffix.lower()
                if image_suffix:
                    if image_suffix in ['.jpg', '.jpeg', '.png']:
                        shutil.copy2(image_path, strm_file_path.parent / f"poster{image_suffix}")
                    else:
                        shutil.copy2(image_path, strm_file_path.parent / "poster.jpg")
            
            # 构建 strm 内容路径 (指向实际挂载路径或网盘路径)
            # 使用 os.path.normpath 规范化路径，自动处理多余的 / (如 /115//AV/...)
            if strm_mode == "strm_local":
                real_path = os.path.normpath(f"{mount_root}/{save_path}/{folder_name}/{file_name}")
            else:
                real_path = os.path.normpath(f"{openlist_root}/{save_path}/{folder_name}/{file_name}")
                
            temporary_path = strm_file_path.with_name(
                f".{strm_file_path.name}.{uuid.uuid4().hex}.tmp"
            )
            try:
                temporary_path.write_text(real_path, encoding="utf-8")
                os.replace(temporary_path, strm_file_path)
            finally:
                if temporary_path.exists():
                    temporary_path.unlink()
            if init.logger:
                init.logger.info(
                    f"已创建STRM文件: {strm_file_path}，内容: {real_path}"
                )
            completion = item.get("completion")
            if completion and completion not in completions:
                completions.append(completion)
            
        except Exception as e:
            if init.logger:
                init.logger.error(
                    f"创建STRM文件失败 [{item.get('file_name', '')}]: {e}"
                )
            errors.append(e)

    if errors:
        raise RuntimeError(f"{len(errors)} 个 STRM 文件生成失败") from errors[0]
    completed_keys = {tuple(sorted(item.items())) for item in completions}
    missing = expected_completions - completed_keys
    if missing:
        raise RuntimeError(
            f"有 {len(missing)} 个已完成115任务未找到可生成的 STRM 文件"
        )
    for completion in completions:
        _mark_source_completed(
            completion["table"],
            int(completion["id"]),
            completion.get("magnet"),
        )


def add_year_month_to_path(need_add, original_path):
    if not need_add:
        return original_path
    current_yearmonth = datetime.now().strftime("%Y%m")
    return os.path.normpath(f"{original_path}/{current_yearmonth}")


if __name__ == '__main__':
    init.load_yaml_config()
    init.create_logger()
    av_daily_offline()