# -*- coding: utf-8 -*-

import re


def offline_task_key(url):
    if not url:
        return None
    match = re.search(r'btih:([0-9a-z]+)', str(url), re.IGNORECASE)
    if match:
        return match.group(1).lower()
    return str(url)


def is_offline_task_completed(task):
    if not task:
        return False
    try:
        status = int(task.get('status'))
    except (TypeError, ValueError):
        status = None
    try:
        percent_done = float(task.get('percentDone'))
    except (TypeError, ValueError):
        percent_done = None
    return status == 2 or (percent_done is not None and percent_done >= 100)


def find_offline_task(tasks, url):
    if not isinstance(tasks, (list, tuple)):
        return None
    key = offline_task_key(url)
    return next(
        (
            task
            for task in tasks
            if isinstance(task, dict)
            and offline_task_key(task.get('url')) == key
        ),
        None,
    )
