# -*- coding: utf-8 -*-
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
import init
import threading
from app.core.subscribe_movie import schedule_movie
from apscheduler.triggers.interval import IntervalTrigger
from app.core.av_daily_update import av_daily_update
from app.handlers.offline_task_handler import try_to_offline2115_again
from app.core.sehua_spider import sehua_spider_start
from app.core.offline_task_retry import offline_task_retry

scheduler = BlockingScheduler()

def get_sync_cron(category):
    defaults = {
        "sehua": "5 0 * * *",
        "jav": "0 20 * * *",
    }
    config_keys = {
        "sehua": "sehua_spider",
        "jav": "av_daily_update",
    }
    config = init.bot_config.get(config_keys[category]) or {}
    value = str(config.get("cron", config.get("sync_time", defaults[category]))).strip()
    if ":" in value and len(value) == 5:
        try:
            hour, minute = value.split(":")
            value = f"{int(minute)} {int(hour)} * * *"
        except ValueError:
            pass
    try:
        CronTrigger.from_crontab(value)
        return value
    except ValueError as error:
        if init.logger:
            init.logger.warn(
                f"解析{category}定时规则失败: {error}，使用默认值 {defaults[category]}"
            )
        return defaults[category]

def clear_request_count():
    """清除115请求计数"""
    init.logger.info(f"昨日累计115 OpenAPI请求次数: [{init.openapi_115.request_count}]")
    cache_hit_rate = (init.openapi_115.cache_hit / init.openapi_115.request_count * 100) if init.openapi_115.request_count > 0 else 0
    init.logger.info(f"昨日累计115 缓存命中率: [{cache_hit_rate:.2f}%]")
    init.logger.info("正在重置115请求计数...")
    init.openapi_115.clear_request_count()
    init.logger.info("115请求计数已重置！")

# 定义任务列表
tasks = []

def init_tasks():
    global tasks

    tasks = [
        {"id": "subscribe_movie_task", "func": schedule_movie, "interval": 4 * 60 * 60, "task_type": "interval"},
        {"id": "av_daily_update_task", "func": av_daily_update, "cron": get_sync_cron("jav"), "task_type": "cron"},
        {"id": "offline_task_retry_task", "func": offline_task_retry, "cron": "0 9,18 * * *", "task_type": "cron"},
        {"id": "retry_failed_downloads", "func": try_to_offline2115_again, "interval": 12 * 60 * 60, "task_type": "interval"},
        {"id": "clear_request_count_task", "func": clear_request_count, "cron": "0 0 * * *", "task_type": "cron"},
        {"id": "sehua_spider_task", "func": sehua_spider_start, "cron": get_sync_cron("sehua"), "task_type": "cron"}
    ]


def subscribe_scheduler():
    # 初始化任务列表，确保配置已加载
    init_tasks()
    
    for task in tasks:
        if not scheduler.get_job(task["id"]):
            if task['task_type'] == 'interval':
                scheduler.add_job(
                    task["func"],
                    IntervalTrigger(seconds=task["interval"]),
                    id=task["id"],
                )
            if task['task_type'] == 'cron':
                scheduler.add_job(
                    task["func"],
                    CronTrigger.from_crontab(task["cron"]),
                    id=task["id"],
                )
    # 确保调度器是启动状态
    if not scheduler.running:
        scheduler.start()


def reload_scheduler_config():
    """Apply supported interval/cron changes without restarting the bot."""
    init_tasks()
    for task in tasks:
        trigger = (
            IntervalTrigger(seconds=task["interval"])
            if task["task_type"] == "interval"
            else CronTrigger.from_crontab(task["cron"])
        )
        if scheduler.get_job(task["id"]):
            scheduler.reschedule_job(task["id"], trigger=trigger)
        elif scheduler.running:
            scheduler.add_job(
                task["func"],
                trigger,
                id=task["id"],
            )
    if init.logger:
        init.logger.info("定时任务配置已热重载")
    return {
        task["id"]: str(scheduler.get_job(task["id"]).trigger)
        for task in tasks
        if scheduler.get_job(task["id"])
    }


def stop_all_subscriptions():
    for task in tasks:
        job = scheduler.get_job(task['id'])
        if job:
            scheduler.remove_job(task['id'])
            init.logger.info(f"任务 {task['id']} 已停止")
        else:
            init.logger.info(f"任务 {task['id']} 不存在")




def start_scheduler_in_thread():
    thread = threading.Thread(target=subscribe_scheduler)
    thread.daemon = True  # 设置为守护线程，主线程退出时自动结束
    thread.start()

