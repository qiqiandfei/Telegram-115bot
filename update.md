# Telegram-115Bot v3.5.0

## 本次更新

### Web 控制台

新增与 Telegram 机器人运行在同一容器内的 Web 管理控制台，不需要部署第二个服务。

控制台提供：

- 资源总览：按保存目录、时间、完成状态聚合
- 任务中心：查看离线任务，单条或批量重试、忽略
- 需人工处理快捷入口：点击总览统计直接进入对应任务列表
- 任务来源跳转：标题和详情页可直接打开涩花、JavBus、草榴或 AV 日更原始页面
- 订阅管理：查看订阅状态并手动触发
- 运行日志：支持日志级别筛选和敏感信息脱敏
- 操作审计：记录配置保存、任务处理和订阅运行
- 亮色/暗色主题与移动端适配

### 配置中心

配置不再需要手工编辑大段 YAML：

- 按业务拆分为通用目录、AV 日更、涩花、JavBus、草榴、下载播放、外部服务和凭据
- `category_folder` 支持动态增加一级分类及保存目录，内部标识自动生成
- 涩花、JavBus、草榴版块和保存目录均可动态增删
- 每项配置包含用途说明、默认行为与是否需要重启的提示
- 保存前显示脱敏后的最终 YAML，仅高亮本次修改内容
- 敏感字段显示为空并标明“已设置”，留空保存时严格保留原值
- Web 登录密码修改后自动转换为 PBKDF2 哈希
- 保存前自动生成 `config.yaml.bak`
- 未知扩展字段会被保留，不会因 Web 保存而丢失

### 涩花抓取策略

将 `crawling_strategy.yaml` 纳入 Web 配置：

- 支持可视化管理 `title_regular`
- 版块从 `config.yaml` 的涩花版块中选择
- 支持策略名称、标题正则和分类保存目录
- 正则表达式保存前自动校验
- 分类目录可留空，自动使用版块默认目录
- 保存时同时备份 `crawling_strategy.yaml`
- 配置预览同时展示两个 YAML 文件

规则行为与爬虫一致：

- 某版块配置规则后，只入库匹配标题
- 未配置规则的版块默认全部通过
- 多条规则按顺序匹配
- 首条命中规则决定保存目录

### Cron 定时任务

AV 日更和涩花定时任务升级为标准 5 位 Cron：

```yaml
av_daily_update:
  cron: "0 20 * * *"

sehua_spider:
  cron: "0 3 * * *"
```

- 支持每天、每周、每月、间隔等组合
- 保存时使用 APScheduler 校验表达式
- Cron 修改可热重载调度器
- 旧 `sync_time: "HH:MM"` 配置仍兼容

### RSS 订阅说明与操作

- JavBus：仅手动触发；“最新”只抓首页，其他类别自动分页，达到 `max_subscribe` 后停止
- 草榴：仅手动触发；逐个读取配置版块的 today RSS，仅入库有效单部影片
- JavBus `need_input` 改为清晰的“是 / 否”选择
- 订阅页面明确标注 RSS 运行规则

### AV 封面来源迁移

- 默认优先从 JavBus 获取封面
- JavBus 失败后通过内置浏览器回退 JavDB
- JavDB 不使用普通 HTTP 请求，降低 IP 风控风险
- 只将远程封面 URL 交给 Telegram，不缓存图片
- 两个来源均失败时继续发送原有兜底图片

### 下载与播放配置

Web 配置按真实业务链路展示：

- `strm_302`：OpenList 根目录 → STRM → Emby
- `strm_local`：CD2 挂载根目录 → STRM → Emby
- `disable`：不生成 STRM，也不通知 Emby
- 当前播放模式会明确提示哪些路径正在使用
- Aria2 描述调整为“下载完成时可推送至 Aria2”

### 稳定性与安全

- `JavBus` / `JavDB` 回退与图片占位逻辑稳定化
- SQLite 增加等待与忙时超时
- Web 写接口增加同源检查
- 增加 CSP、禁止 iframe、MIME 嗅探保护等响应头
- 登录失败限流
- HTTPS 反向代理下自动使用 Secure Cookie
- 提供免登录 `/healthz` 健康检查
- 任务状态、配置和订阅操作写入审计日志

### 构建体验

- 前端使用 React + TypeScript + Vite + Ant Design
- 生产镜像仅复制已编译 `web/dist`
- `./build.sh` 自动判断前端源码是否变化
- 前端未变化时复用编译产物，重建更快
- `./build.sh --force` 可强制重编译
- `./build-full.sh` 适合干净环境完整构建

## Web 控制台配置

```yaml
web_console:
  enable: true
  host: 0.0.0.0
  port: 8000
  username: admin
  password: 你的强密码
```

首次通过配置中心修改密码后，明文 `password` 会转换为 PBKDF2 `password_hash`。旧明文密码配置仍兼容。

Web 默认仅建议用于可信局域网；不要直接公网暴露 8000 端口，公网使用请通过带认证的 HTTPS 反向代理。

## 升级注意

- 升级前备份整个 `/config` 目录
- 建议将 AV 日更和涩花的 `sync_time: "HH:MM"` 迁移为 `cron`
- `crawling_strategy.yaml` 仍是独立文件，Web 保存时会保留并自动备份
- 标记“需重启”的配置需要重新创建容器
- Web 密码与 Telegram、115、AI 等凭据不同：Web 密码可哈希；需要对外调用的 Token/API Key 仍需保留原值
- 人工“全部重试”可能再次消耗离线额度

## 构建

```bash
./build.sh
```

修改前端后脚本会自动执行 `npm run build`；未修改时直接复用 `web/dist`。

完整构建：

```bash
./build-full.sh
```

有使用问题欢迎在群内讨论：[TG讨论群](https://t.me/+FTPNla_7SCc3ZWVl)
