import copy
import difflib
import hashlib
import re
import os
import shutil
import tempfile
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

import init
from app.web.services.operations import _record_audit
from app.web.auth import hash_password

MASKED_SECRET = "***REDACTED***"


def _field(
    path: str,
    label: str,
    description: str,
    control: str,
    *,
    options: list[str] | None = None,
    restart: bool = False,
    columns: list[dict[str, Any]] | None = None,
    storage: str = "config",
) -> dict[str, Any]:
    return {
        "path": path,
        "label": label,
        "description": description,
        "control": control,
        "options": options,
        "restart_required": restart,
        "columns": columns,
        "storage": storage,
    }


FIELD_GROUPS = [
    {
        "id": "directories",
        "title": "通用保存目录",
        "description": "管理普通磁力下载时可选择的一级分类和二级目录。这是机器人最常用的目录体系。",
        "icon": "folder",
        "sections": [
            {
                "title": "分类目录",
                "description": "配置 Telegram 中看到的显示名称、媒体类型与 115 保存目录。剧集分类会额外提示季度编号。",
                "fields": [
                    _field(
                        "category_folder",
                        "目录分类",
                        "下载完成后用于选择保存位置。媒体类型决定是否进入电影或剧集整理流程；剧集类型会额外提示季度编号。",
                        "category-list",
                    ),
                    _field(
                        "save_strategy",
                        "保存策略",
                        "ask_before_save 每次询问；use_previous_by_default 自动复用上次保存位置。",
                        "select",
                        options=["ask_before_save", "use_previous_by_default"],
                    ),
                ],
            }
        ],
    },
    {
        "id": "av-daily",
        "title": "AV 日更",
        "description": "每日 JavBee/AV 数据同步的时间、保存目录和通知策略。",
        "icon": "video",
        "sections": [
            {
                "title": "运行策略",
                "description": "定时抓取开关和执行时间；关闭后不会自动运行日更任务。",
                "fields": [
                    _field("av_daily_update.enable", "启用日更", "是否允许定时同步最新 AV 数据。", "switch"),
                    _field("av_daily_update.cron", "定时规则", "标准 5 位 Cron：分 时 日 月 星期。每日 20:00 填 0 20 * * *；每周一/四 03:30 填 30 3 * * 1,4。", "cron"),
                ],
            },
            {
                "title": "保存与通知",
                "description": "所有 AV 日更资源统一使用此目录，完成后可选发送 Telegram 通知。",
                "fields": [
                    _field("av_daily_update.save_path", "保存目录", "日更资源离线到 115 的基础目录。", "path"),
                    _field("av_daily_update.notify_me", "完成后通知", "下载或抓取结束后是否发送 Telegram 通知。", "switch"),
                    _field("av_daily_update.sort_by_year_month", "按年月整理", "开启后在基础目录下自动创建 年/月 子目录。", "switch"),
                ],
            },
        ],
    },
    {
        "id": "sehua",
        "title": "涩花 Spider",
        "description": "涩花站点、版块、执行时间和各版块保存目录。",
        "icon": "spider",
        "sections": [
            {
                "title": "抓取设置",
                "description": "控制涩花浏览器爬虫的运行时间与访问域名。",
                "fields": [
                    _field("sehua_spider.enable", "启用爬虫", "关闭后定时任务不会运行。Web 立即运行仍会提示未启用。", "switch"),
                    _field("sehua_spider.cron", "定时规则", "标准 5 位 Cron：分 时 日 月 星期。例如每天 00:05 填 5 0 * * *；每月 1/15 日 03:00 填 0 3 1,15 * *。", "cron"),
                    _field("sehua_spider.base_url", "站点域名", "涩花入口域名；可填写临时域名，不需要包含 https://。", "text"),
                ],
            },
            {
                "title": "版块目录",
                "description": "每个版块独立保存。可按需要增加或删除版块，但名称需与爬虫支持的版块完全一致。",
                "fields": [
                    _field(
                        "sehua_spider.sections",
                        "版块列表",
                        "版块名称和对应 115 保存目录；可动态增加、删除和排序。",
                        "path-list",
                        columns=[
                            {"key": "name", "label": "版块名称"},
                            {"key": "save_path", "label": "115 保存目录", "type": "path"},
                        ],
                    ),
                ],
            },
            {
                "title": "标题过滤与分类策略",
                "description": "策略保存在独立的 crawling_strategy.yaml。支持标题正则，并可要求帖子带有“热度”或“被加分”标签。同一规则内条件同时满足；未配置标签条件的旧规则行为不变。",
                "fields": [
                    _field(
                        "strategy.title_regular",
                        "标题规则",
                        "规则按从上到下匹配。正则忽略大小写；指定目录留空时回退到版块默认目录。可用 `.*` 表示匹配该版块全部作品。",
                        "path-list",
                        storage="strategy",
                        columns=[
                            {"key": "section_name", "label": "应用版块", "type": "select", "width": "minmax(170px, 0.9fr)"},
                            {"key": "strategy_name", "label": "策略名称", "width": "minmax(140px, 0.7fr)"},
                            {"key": "pattern", "label": "标题正则", "type": "regex", "width": "minmax(320px, 1.35fr)"},
                            {"key": "require_heat", "label": "热帖", "type": "boolean", "width": "64px"},
                            {"key": "require_reward", "label": "被加分", "type": "boolean", "width": "64px"},
                            {"key": "specify_save_path", "label": "分类目录（可空）", "type": "optional-path", "width": "minmax(280px, 1fr)"},
                        ],
                    ),
                ],
            },
            {
                "title": "完成策略",
                "description": "完成后通知以及目录层级整理。",
                "fields": [
                    _field("sehua_spider.notify_me", "完成后通知", "每次离线处理完成后发送汇总通知。", "switch"),
                    _field("sehua_spider.sort_by_year_month", "按年月整理", "在版块目录后追加 年/月 层级。", "switch"),
                ],
            },
        ],
    },
    {
        "id": "javbus",
        "title": "JavBus RSS",
        "description": "JavBus 只在 Telegram / Web 手动触发，不参与定时调度。",
        "icon": "rss",
        "sections": [
            {
                "title": "RSSHub 连接",
                "description": "JavBus 从 RSSHub 按类别分页抓取；“最新”只取首页，其他类别持续翻页直到无数据或达到单次数量上限。",
                "fields": [
                    _field("rsshub.rss_host", "RSSHub 地址", "部署 RSSHub 的 HTTP(S) 地址，必须可从机器人容器访问。", "text"),
                    _field("rsshub.javbus.timeout", "请求超时", "单次 RSS 请求允许的最长等待秒数。", "number"),
                    _field("rsshub.javbus.max_subscribe", "单次最大数量", "0 表示不限制；大于 0 时，每次手动订阅最多成功入库该数量。按厂商/女优搜索时建议设置合理上限。", "number"),
                ],
            },
            {
                "title": "订阅类别目录",
                "description": "Telegram 的 /rss 选择类别后手动运行；需要查询参数的类别会要求输入女优、厂商等关键词。不需要参数时直接使用路由。",
                "fields": [
                    _field(
                        "rsshub.javbus.category",
                        "类别列表",
                        "名称、RSS 路由、查询参数需求及 115 保存目录。查询参数用于将搜索词追加到路由末尾。",
                        "path-list",
                        columns=[
                            {"key": "name", "label": "类别名称", "width": "minmax(140px, .75fr)"},
                            {"key": "route", "label": "RSS 路由", "width": "minmax(240px, 1.2fr)"},
                            {"key": "save_path", "label": "115 保存目录", "type": "path", "width": "minmax(320px, 1.5fr)"},
                            {"key": "need_input", "label": "查询参数", "type": "boolean-choice", "width": "88px"},
                        ],
                    ),
                ],
            },
            {
                "title": "完成策略",
                "description": "JavBus 订阅完成后的通知和目录整理规则。",
                "fields": [
                    _field("rsshub.javbus.notify_me", "完成后通知", "订阅资源完成离线后发送通知。", "switch"),
                    _field("rsshub.javbus.sort_by_year_month", "按年月整理", "在类别目录后追加 年/月 层级。", "switch"),
                ],
            },
        ],
    },
    {
        "id": "t66y",
        "title": "草榴 RSS",
        "description": "草榴只在 Telegram / Web 手动触发，每次读取各版块的 today RSS。",
        "icon": "rss",
        "sections": [
            {
                "title": "抓取与目录",
                "description": "每次运行依次读取已配置版块的 today RSS；只解析单部影片条目，RSS 中包含多部影片的条目会跳过。",
                "fields": [
                    _field("rsshub.t66y.timeout", "请求超时", "每个版块请求 today RSS 时的最长等待秒数。", "number"),
                    _field(
                        "rsshub.t66y.sections",
                        "版块列表",
                        "版块名称决定 RSS section ID；每次运行读取该版块当天 RSS 的全部有效单部影片条目，没有独立数量上限。",
                        "path-list",
                        columns=[
                            {"key": "name", "label": "版块名称"},
                            {"key": "save_path", "label": "115 保存目录", "type": "path"},
                        ],
                    ),
                ],
            },
            {
                "title": "完成策略",
                "description": "草榴资源完成后的通知与目录整理。",
                "fields": [
                    _field("rsshub.t66y.notify_me", "完成后通知", "资源完成后发送 Telegram 通知。", "switch"),
                    _field("rsshub.t66y.sort_by_year_month", "按年月整理", "在版块目录后追加 年/月 层级。", "switch"),
                ],
            },
        ],
    },
    {
        "id": "download",
        "title": "下载与播放",
        "description": "清理策略、离线保护、STRM、Emby 与 Aria2。",
        "icon": "download",
        "sections": [
            {
                "title": "文件清理与额度保护",
                "description": "控制完成目录的垃圾清理以及自动离线任务的额度消耗上限。",
                "fields": [
                    _field("clean_policy.switch", "离线后自动清理", "开启后自动清理非媒体垃圾、跨目录重复广告视频与极小广告片，保护正常短视频不被误删。", "select", options=["on", "off"]),
                    _field("clean_policy.less_than", "垃圾扫描上限", "仅扫描小于该大小的文件作为清理候选（例如 300M），不误删正常短视频正片。", "text"),
                    _field("offline_protection.enable", "启用离线额度保护", "额度接近阈值后停止新的自动离线任务，手动离线不受影响。", "switch"),
                    _field("offline_protection.reserve_quota", "预留离线额度百分比", "保留指定比例的月度离线额度。", "number"),
                    _field("offline_protection.hard_timeout_hours", "挂起判定小时", "任务运行超过该时长后视为挂起。", "number"),
                    _field("offline_protection.retry_cooldown_hours", "重试冷却小时", "挂起任务删除后等待多久才能再次提交。", "number"),
                    _field("offline_protection.max_submit_attempts", "最大提交次数", "每个磁链最多自动提交次数，达到后进入人工处理。", "number"),
                ],
            },
            {
                "title": "302 / STRM 播放链路",
                "description": "先选择播放模式，再填写该模式实际需要的路径。strm_302 的内容是 OpenList 路径；strm_local 的内容是 CD2 挂载路径。",
                "fields": [
                    _field("strm_mode", "播放模式", "strm_302：STRM 指向 OpenList（推荐）；strm_local：STRM 指向 CD2 本地挂载；disable：不生成 STRM，也不通知 Emby。", "strm-mode", options=["strm_302", "strm_local", "disable"]),
                    _field("strm_root", "Emby STRM 根目录", "本机生成 .strm 文件的位置，也是 Emby 媒体库看到的路径。两种 STRM 模式都会使用。", "path"),
                    _field("openlist_root", "OpenList 115 根目录", "仅 strm_302 使用。STRM 文件中的播放路径将以此目录为前缀，并由 OpenList 提供 302 跳转。", "path"),
                    _field("mount_root", "CD2 115 挂载根目录", "仅 strm_local 使用。STRM 文件中的播放路径将以此本地挂载目录为前缀。", "path"),
                    _field("emby_server", "Emby 地址", "生成 STRM 后通知该 Emby Server 扫描更新；禁用 STRM 时无需配置。", "text"),
                    _field("api_key", "Emby API Key", "用于调用 Emby 扫库接口；不修改时保持原值。", "password"),
                ],
            },
            {
                "title": "Aria2",
                "description": "下载完成时可将资源推送至 Aria2。",
                "fields": [
                    _field("aria2.enable", "启用 Aria2", "启用后需要有效 RPC 地址和密钥，配置修改后需重启。", "switch", restart=True),
                    _field("aria2.device_name", "设备名称", "Telegram 推送按钮中显示的设备名。", "text"),
                    _field("aria2.host", "Aria2 地址", "Aria2 RPC 服务地址。", "text", restart=True),
                    _field("aria2.port", "Aria2 端口", "通常为 6800。", "number", restart=True),
                    _field("aria2.rpc_secret", "RPC 密钥", "Aria2 RPC Secret；不修改时保持原值。", "password", restart=True),
                    _field("aria2.download_path", "下载目录", "Aria2 容器中的目标下载目录。", "path"),
                ],
            },
        ],
    },
    {
        "id": "services",
        "title": "Web 与外部服务",
        "description": "控制台、日志、AI、TMDB 和浏览器行为。",
        "icon": "service",
        "sections": [
            {
                "title": "Web 控制台",
                "description": "控制台监听与登录设置；修改后需要重启容器。",
                "fields": [
                    _field("web_console.enable", "启用控制台", "关闭后机器人启动时不再启动 Web 服务。", "switch", restart=True),
                    _field("web_console.host", "监听地址", "建议局域网使用 0.0.0.0，并通过防火墙或反向代理保护。", "text", restart=True),
                    _field("web_console.port", "端口", "控制台 HTTP 端口。", "number", restart=True),
                    _field("web_console.username", "管理员用户名", "Web 控制台唯一管理员账号。", "text", restart=True),
                    _field("web_console.password", "管理员密码", "请使用强密码；不修改时保持原值。", "password", restart=True),
                    _field("log_level", "日志级别", "控制写入 115bot.log 的详细程度。", "select", options=["debug", "info", "warning", "error", "critical"]),
                ],
            },
            {
                "title": "AI 与元数据",
                "description": "可选 AI 服务、电影封面元数据与 Selenium 浏览器超时。",
                "fields": [
                    _field("ai.api_url", "AI API 地址", "OpenAI 兼容 API 的基础地址。", "text"),
                    _field("ai.api_key", "AI API Key", "AI 服务密钥；不修改时保持原值。", "password"),
                    _field("ai.model", "AI 模型", "调用时使用的模型名称。", "text"),
                    _field("tmdb_api_key", "TMDB API Key", "电影封面和简介检索使用的 TMDB API 凭据。", "password"),
                    _field("selenium_timeout", "浏览器超时秒数", "Selenium 页面加载允许的最长时间。", "number"),
                ],
            },
        ],
    },
    {
        "id": "credentials",
        "title": "机器人凭据",
        "description": "Telegram 与 115 的身份凭据，全部以掩码方式编辑。",
        "icon": "key",
        "sections": [
            {
                "title": "Telegram Bot",
                "description": "机器人连接、授权用户和视频转存所需凭据。",
                "fields": [
                    _field("bot_token", "Bot Token", "Telegram BotFather 创建的 Token，修改后需重启。", "password", restart=True),
                    _field("allowed_user", "授权用户 ID", "允许使用机器人功能的 Telegram 用户 ID。", "text", restart=True),
                    _field("bot_name", "Bot 名称", "用于视频转存的机器人用户名，例如 @your_bot。", "text", restart=True),
                    _field("tg_api_id", "Telegram API ID", "Telegram 用户客户端 API ID，视频转存大文件时需要。", "password", restart=True),
                    _field("tg_api_hash", "Telegram API Hash", "Telegram 用户客户端 API Hash。", "password", restart=True),
                ],
            },
            {
                "title": "115 Open API",
                "description": "优先使用 App ID；也可以使用 Access/Refresh Token。",
                "fields": [
                    _field("115_app_id", "115 App ID", "115 开放平台应用 ID。", "password", restart=True),
                    _field("access_token", "Access Token", "直接授权模式下使用；通常可留空并使用 App ID。", "password", restart=True),
                    _field("refresh_token", "Refresh Token", "直接授权模式下用于刷新 Access Token。", "password", restart=True),
                ],
            },
        ],
    },
]


ALL_FIELDS = {
    field["path"]: field
    for group in FIELD_GROUPS
    for section in group["sections"]
    for field in section["fields"]
}
SENSITIVE_FIELDS = {
    path for path, field in ALL_FIELDS.items() if field["control"] == "password"
}


def _get_path(config: dict[str, Any], path: str, default: Any = None) -> Any:
    current: Any = config
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def _set_path(config: dict[str, Any], path: str, value: Any) -> None:
    current = config
    parts = path.split(".")
    for part in parts[:-1]:
        next_value = current.get(part)
        if not isinstance(next_value, dict):
            next_value = {}
            current[part] = next_value
        current = next_value
    current[parts[-1]] = value


def _load_file() -> dict[str, Any]:
    path = Path(init.CONFIG_FILE)
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    with path.open("r", encoding="utf-8") as file:
        value = yaml.safe_load(file)
    if not isinstance(value, dict):
        raise ValueError("配置文件顶层必须是对象")
    return value


def _load_strategy_file() -> dict[str, Any]:
    path = Path(init.STRATEGY_FILE)
    if not path.is_file():
        return {"title_regular": []}
    with path.open("r", encoding="utf-8") as file:
        value = yaml.safe_load(file) or {}
    if not isinstance(value, dict):
        raise ValueError("爬取策略文件顶层必须是对象")
    return value


def get_config_schema() -> dict[str, Any]:
    config = _load_file()
    strategy = _load_strategy_file()
    groups = copy.deepcopy(FIELD_GROUPS)
    for group in groups:
        for section in group["sections"]:
            for field in section["fields"]:
                source = strategy if field["storage"] == "strategy" else config
                source_path = field["path"].removeprefix("strategy.")
                value = _get_path(source, source_path, "" if field["control"] != "category-list" and field["control"] != "path-list" else [])
                if field["path"] == "strategy.title_regular":
                    field["columns"][0]["options"] = [
                        str(item.get("name", ""))
                        for item in (config.get("sehua_spider") or {}).get("sections", [])
                        if item.get("name")
                    ]
                if (
                    field["path"] == "web_console.password"
                    and not value
                    and _get_path(config, "web_console.password_hash")
                ):
                    value = MASKED_SECRET
                if field["path"] in {"av_daily_update.cron", "sehua_spider.cron"} and not value:
                    legacy_path = field["path"].replace(".cron", ".sync_time")
                    legacy_value = _get_path(config, legacy_path)
                    if isinstance(legacy_value, str) and ":" in legacy_value:
                        try:
                            hour, minute = legacy_value.split(":")
                            value = f"{int(minute)} {int(hour)} * * *"
                        except ValueError:
                            value = ""
                field["sensitive"] = field["path"] in SENSITIVE_FIELDS
                field["secret_configured"] = bool(field["sensitive"] and value)
                field["value"] = "" if field["sensitive"] else value
    return {
        "groups": groups,
        "config_path": str(Path(init.CONFIG_FILE)),
        "backup_suffix": ".bak",
        "strategy_path": str(Path(init.STRATEGY_FILE)),
    }


def _coerce_list(path: str, value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError(f"{path} 必须是列表")
    result = []
    for index, raw_item in enumerate(value):
        if not isinstance(raw_item, dict):
            raise ValueError(f"{path}[{index}] 必须是对象")
        item = copy.deepcopy(raw_item)
        if path == "category_folder":
            if not str(item.get("display_name", "")).strip():
                raise ValueError(f"{path}[{index}] 缺少显示名称")
            existing_name = str(item.get("name", "")).strip()
            if not existing_name:
                base = re.sub(r"[^a-zA-Z0-9]+", "_", str(item["display_name"]).lower()).strip("_")
                suffix = hashlib.sha1(str(item["display_name"]).encode("utf-8")).hexdigest()[:6]
                item["name"] = f"{base or 'category'}_{suffix}"
            mappings = item.get("path_map")
            if not isinstance(mappings, list) or not mappings:
                raise ValueError(f"{path}[{index}] 至少需要一个目录")
            media_type = str(item.get("media_type") or "movie").strip().lower()
            if media_type not in {"movie", "series", "other"}:
                raise ValueError(
                    f"{path}[{index}] 的媒体类型必须是 movie、series 或 other"
                )
            item["media_type"] = media_type
            for mapping_index, mapping in enumerate(mappings):
                if not isinstance(mapping, dict) or not str(mapping.get("name", "")).strip() or not str(mapping.get("path", "")).strip():
                    raise ValueError(f"{path}[{index}] 第 {mapping_index + 1} 个目录不完整")
            item["path_map"] = [
                {"name": str(mapping["name"]).strip(), "path": str(mapping["path"]).strip()}
                for mapping in mappings
            ]
            item["name"] = str(item["name"]).strip()
        else:
            field = ALL_FIELDS[path]
            columns = {column["key"]: column for column in field["columns"] or []}
            for key, column in columns.items():
                raw_column = item.get(key, "" if column.get("type") != "boolean" else False)
                if column.get("type") in {"boolean", "readonly-boolean", "boolean-choice"}:
                    if not isinstance(raw_column, bool):
                        raise ValueError(f"{path}[{index}].{key} 必须是布尔值")
                    item[key] = raw_column
                elif column.get("type") == "optional-path":
                    item[key] = str(raw_column or "").strip()
                    if item[key] and not item[key].startswith("/"):
                        raise ValueError(f"{path}[{index}].{key} 必须使用 / 开头的绝对路径")
                else:
                    item[key] = str(raw_column).strip()
                    if path == "strategy.title_regular" and key == "pattern" and not item[key]:
                        item[key] = ".+"
                    if not item[key]:
                        raise ValueError(f"{path}[{index}].{key} 不能为空")
                    if column.get("type") == "select" and column.get("options") and item[key] not in column["options"]:
                        raise ValueError(f"{path}[{index}].{key} 不在可选版块中")
                    if column.get("type") == "regex":
                        try:
                            re.compile(item[key], re.IGNORECASE)
                        except re.error as error:
                            raise ValueError(f"{path}[{index}].{key} 不是有效正则: {error}") from error
            item = {key: item[key] for key in columns}
        result.append(item)
    return result


def _coerce_value(path: str, value: Any) -> Any:
    field = ALL_FIELDS[path]
    control = field["control"]
    if control in {"category-list", "path-list"}:
        return _coerce_list(path, value)
    if control == "switch":
        if not isinstance(value, bool):
            raise ValueError(f"{path} 必须是布尔值")
        return value
    if control == "number":
        try:
            number = int(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{path} 必须是整数") from error
        if number < 0:
            raise ValueError(f"{path} 不能小于 0")
        return number
    if control in {"select", "strm-mode"} and value not in (field["options"] or []):
        raise ValueError(f"{path} 的值不受支持")
    if control == "cron":
        from apscheduler.triggers.cron import CronTrigger

        value = str(value).strip()
        try:
            CronTrigger.from_crontab(value)
        except ValueError as error:
            raise ValueError(
                f"{path} 不是有效的 5 位 Cron 表达式"
            ) from error
    if control in {"text", "password", "time", "cron", "path", "select"} and not isinstance(value, str):
        value = str(value)
    if control == "time":
        try:
            hour, minute = (int(part) for part in value.split(":"))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{path} 格式必须为 HH:MM") from error
        if len(value) != 5 or hour > 23 or minute > 59:
            raise ValueError(f"{path} 不是有效时间")
    if control == "path" and not value.startswith("/"):
        raise ValueError(f"{path} 必须使用以 / 开头的绝对路径")
    return value


def build_config_changes(changes: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    current = _load_file()
    current_strategy = _load_strategy_file()
    updated = copy.deepcopy(current)
    updated_strategy = copy.deepcopy(current_strategy)
    applied: dict[str, Any] = {}
    ignored: list[str] = []
    for path, raw_value in changes.items():
        if path not in ALL_FIELDS:
            raise ValueError(f"不允许修改配置项: {path}")
        if path in SENSITIVE_FIELDS and raw_value in {MASKED_SECRET, ""}:
            ignored.append(path)
            continue
        value = _coerce_value(path, raw_value)
        field = ALL_FIELDS[path]
        if field["storage"] == "strategy":
            storage = updated_strategy
            storage_path = path.removeprefix("strategy.")
        else:
            storage = updated
            storage_path = path
        old_value = _get_path(storage, storage_path)
        if value != old_value:
            _set_path(storage, storage_path, value)
            applied[path] = {
                "before": MASKED_SECRET if path in SENSITIVE_FIELDS else old_value,
                "after": MASKED_SECRET if path in SENSITIVE_FIELDS else value,
                "restart_required": bool(ALL_FIELDS[path]["restart_required"]),
                "storage": field["storage"],
            }
    return {"config": updated, "strategy": updated_strategy}, {"changes": applied, "ignored_secrets": ignored}


def _redacted_config(config: dict[str, Any]) -> dict[str, Any]:
    redacted = copy.deepcopy(config)
    for path in SENSITIVE_FIELDS:
        if _get_path(redacted, path) is not None:
            _set_path(redacted, path, MASKED_SECRET)
    if _get_path(redacted, "web_console.password_hash") is not None:
        _set_path(redacted, "web_console.password_hash", MASKED_SECRET)
    return redacted


def preview_config_changes(changes: dict[str, Any]) -> dict[str, Any]:
    updated_documents, result = build_config_changes(changes)
    updated = updated_documents["config"]
    updated_strategy = updated_documents["strategy"]
    current_text = yaml.safe_dump(_redacted_config(_load_file()), allow_unicode=True, sort_keys=False)
    updated_text = yaml.safe_dump(_redacted_config(updated), allow_unicode=True, sort_keys=False)
    current_strategy_text = yaml.safe_dump(
        _load_strategy_file(), allow_unicode=True, sort_keys=False
    )
    updated_strategy_text = yaml.safe_dump(
        updated_strategy, allow_unicode=True, sort_keys=False
    )
    current_lines = current_text.splitlines()
    updated_lines = updated_text.splitlines()
    changed_lines: set[int] = set()
    matcher = difflib.SequenceMatcher(a=current_lines, b=updated_lines)
    for tag, _, _, first_updated, last_updated in matcher.get_opcodes():
        if tag != "equal":
            changed_lines.update(range(first_updated, last_updated))
    result["final_yaml"] = updated_text
    result["final_strategy_yaml"] = updated_strategy_text
    result["secrets_redacted"] = True
    result["changed_lines"] = sorted(changed_lines)
    result["diff"] = "\n".join(
        difflib.unified_diff(
            current_lines,
            updated_lines,
            fromfile="config.yaml（当前）",
            tofile="config.yaml（保存后）",
            lineterm="",
        )
    )
    result["restart_required"] = any(item["restart_required"] for item in result["changes"].values())
    result["strategy_changed"] = current_strategy_text != updated_strategy_text
    return result


def save_config_changes(username: str, changes: dict[str, Any]) -> dict[str, Any]:
    updated_documents, result = build_config_changes(changes)
    updated = updated_documents["config"]
    updated_strategy = updated_documents["strategy"]
    if not result["changes"]:
        return {**result, "saved": False, "restart_required": False}

    if not changes:
        raise ValueError("没有可保存的配置变更")

    if (
        "web_console.password" in result["changes"]
        and changes.get("web_console.password") != MASKED_SECRET
    ):
        password = str(changes["web_console.password"])
        if len(password) < 10:
            raise ValueError("Web 管理员密码至少需要 10 个字符")
        web_config = updated.get("web_console")
        if not isinstance(web_config, dict):
            web_config = {}
            updated["web_console"] = web_config
        web_config["password_hash"] = hash_password(password)
        web_config.pop("password", None)

    config_path = Path(init.CONFIG_FILE)
    backup_path = config_path.with_suffix(config_path.suffix + ".bak")
    strategy_path = Path(init.STRATEGY_FILE)
    strategy_backup_path = strategy_path.with_suffix(strategy_path.suffix + ".bak")
    config_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(config_path, backup_path)
    if strategy_path.is_file():
        shutil.copy2(strategy_path, strategy_backup_path)
    temporary_path: str | None = None
    strategy_temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=config_path.parent,
            prefix=".config-",
            suffix=".yaml",
            delete=False,
        ) as temporary:
            temporary_path = temporary.name
            yaml.safe_dump(updated, temporary, allow_unicode=True, sort_keys=False)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, config_path)
        if result["changes"] and any(
            item.get("storage") == "strategy"
            for item in result["changes"].values()
        ):
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=strategy_path.parent,
                prefix=".strategy-",
                suffix=".yaml",
                delete=False,
            ) as strategy_temporary:
                strategy_temporary_path = strategy_temporary.name
                yaml.safe_dump(updated_strategy, strategy_temporary, allow_unicode=True, sort_keys=False)
                strategy_temporary.flush()
                os.fsync(strategy_temporary.fileno())
            os.replace(strategy_temporary_path, strategy_path)
    except Exception:
        if temporary_path and os.path.exists(temporary_path):
            os.remove(temporary_path)
        if strategy_temporary_path and os.path.exists(strategy_temporary_path):
            os.remove(strategy_temporary_path)
        shutil.copy2(backup_path, config_path)
        if strategy_path.is_file() and strategy_backup_path.is_file():
            shutil.copy2(strategy_backup_path, strategy_path)
        raise

    init.bot_config = updated
    token_sync_result = None
    if (
        init.openapi_115 is not None
        and any(path in {"access_token", "refresh_token"} for path in result["changes"])
    ):
        try:
            token_sync_result = init.openapi_115.sync_token_from_config(verify=True)
            if token_sync_result.get("updated"):
                from app.web.services.dashboard import invalidate_115_overview_cache
                invalidate_115_overview_cache()
        except Exception as error:
            if init.logger:
                init.logger.warning(f"115 Token 热更新失败: {error}")

    if any(
        path.endswith(".cron")
        for path in result["changes"]
    ):
        try:
            from app.core.scheduler import reload_scheduler_config

            reload_scheduler_config()
        except Exception as error:
            if init.logger:
                init.logger.warning(f"定时任务热重载失败: {error}")

    restart_required = any(
        item["restart_required"]
        for path, item in result["changes"].items()
        if not (
            token_sync_result
            and token_sync_result.get("updated")
            and path in {"access_token", "refresh_token"}
        )
    )
    _record_audit(
        username,
        "config.save",
        str(config_path),
        "completed",
        {
            "changed_fields": sorted(result["changes"]),
            "restart_required": restart_required,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
        },
    )
    return {
        **result,
        "saved": True,
        "restart_required": restart_required,
        "backup_path": str(backup_path),
        "strategy_path": str(strategy_path),
        "strategy_backup_path": str(strategy_backup_path) if strategy_backup_path.is_file() else None,
    }


def test_strategy_rules(
    *,
    section_name: str,
    title: str,
    has_heat: bool = False,
    has_reward: bool = False,
    rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate a sample title against crawling_strategy rules without saving."""
    section_clean = str(section_name or "").strip()
    title_clean = str(title or "").strip()

    if rules is None:
        strategy_path = Path(init.STRATEGY_FILE)
        if strategy_path.is_file():
            loaded = yaml.safe_load(strategy_path.read_text(encoding="utf-8")) or {}
            source_rules = loaded.get("title_regular") or []
        else:
            source_rules = []
    else:
        source_rules = rules

    # Default save path for the section from bot_config
    default_save_path = f"/AV/涩花/{section_clean}"
    for sec in (init.bot_config.get("sehua_spider") or {}).get("sections") or []:
        if sec.get("name") == section_clean and sec.get("save_path"):
            default_save_path = str(sec["save_path"])
            break

    section_rules = [
        (idx, rule)
        for idx, rule in enumerate(source_rules)
        if isinstance(rule, dict) and str(rule.get("section_name", "")).strip() == section_clean
    ]

    if not section_rules:
        return {
            "allowed": True,
            "reason": f"版块「{section_clean}」未配置过滤规则，默认全部放行",
            "matched_rule": None,
            "save_path": default_save_path,
            "section_rule_count": 0,
            "evaluations": [],
        }

    evaluations: list[dict[str, Any]] = []
    matched_rule: dict[str, Any] | None = None
    final_save_path = ""

    for idx, rule in section_rules:
        strategy_name = str(
            rule.get("strategy_name") or rule.get("name") or f"规则 #{idx + 1}"
        ).strip()
        pattern_raw = str(rule.get("pattern") or "").strip()
        effective_pattern = pattern_raw or ".+"
        require_heat = bool(rule.get("require_heat", False))
        require_reward = bool(rule.get("require_reward", False))
        specify_save_path = str(rule.get("specify_save_path") or "").strip()

        regex_error: str | None = None
        pattern_matched = False
        try:
            pattern_matched = bool(re.search(effective_pattern, title_clean, re.IGNORECASE))
        except re.error as err:
            regex_error = f"无效正则: {err}"

        heat_ok = (not require_heat) or bool(has_heat)
        reward_ok = (not require_reward) or bool(has_reward)
        matched = (regex_error is None) and pattern_matched and heat_ok and reward_ok

        eval_row = {
            "index": idx,
            "strategy_name": strategy_name,
            "section_name": section_clean,
            "pattern": pattern_raw or ".+ (默认全匹配)",
            "require_heat": require_heat,
            "require_reward": require_reward,
            "specify_save_path": specify_save_path,
            "pattern_matched": pattern_matched,
            "heat_ok": heat_ok,
            "reward_ok": reward_ok,
            "matched": matched,
            "error": regex_error,
        }
        evaluations.append(eval_row)

        if matched and matched_rule is None:
            matched_rule = eval_row
            final_save_path = specify_save_path or default_save_path

    if matched_rule is not None:
        return {
            "allowed": True,
            "reason": f"命中策略「{matched_rule['strategy_name']}」",
            "matched_rule": matched_rule,
            "save_path": final_save_path,
            "section_rule_count": len(section_rules),
            "evaluations": evaluations,
        }

    return {
        "allowed": False,
        "reason": f"未命中版块「{section_clean}」下的 {len(section_rules)} 条规则，将被过滤",
        "matched_rule": None,
        "save_path": "",
        "section_rule_count": len(section_rules),
        "evaluations": evaluations,
    }
