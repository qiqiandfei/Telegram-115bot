<div align="center">
    <h1>115Bot - Telegram 机器人</h1>
    <p>简体中文 | <a href="./README_EN.md">[English]</a> </p>
</div>

一个基于 Python 的 Telegram 机器人，用于管理和控制 115 网盘，支持离线下载、视频上传、目录同步等功能。

## Tg讨论群

使用问题 & Bug反馈

[加入](https://t.me/+FTPNla_7SCc3ZWVl)

## 部署&使用

📖[部署&使用](https://github.com/qiqiandfei/Telegram-115bot/wiki)


### 目录结构
```
.
├── app
│   ├── 115bot.py                 # 程序入口脚本
│   ├── config.yaml.example       # 配置文件模板
│   ├── core                      # 核心功能
│   ├── handlers                  # Telegram handlers
│   ├── images                    # 图片
│   ├── init.py                   # 初始化脚本
│   └── utils                     # 有用的工具
├── build.sh                      # 本地构建脚本
├── config                        # 配置目录
├── create_tg_session_file.py     # 创建tg_session脚本
├── docker-compose.yaml           # docker-compose
├── Dockerfile                    
├── Dockerfile.base
├── legacy                        # 历史遗留
├── LICENSE
├── README_EN.md
├── README.md
├── requirements.txt              # 项目依赖
```

## 使用指南

### 基本命令

- `/start`   - 显示帮助信息
- `/auth`    - 115 授权设置
- `reload`   - 重载配置
- `/rl`      - 重试列表
- `/av`      - 番号下载
- `/cjav`    - 手动爬取javbee
- `/csh`     - 手动爬取涩花
- `/rss`     - rss订阅
- `/sync`    - 同步目录并创建软链
- `/q`       - 取消当前会话

### Web 控制台

Web 控制台与机器人运行在同一个容器中，提供资源总览、任务与订阅管理、配置中心、Telegram Session 管理，以及 STRM 目录同步。

“STRM 同步”支持增量同步和完整重建。Web 与 `/sync` 共用后台任务队列，同一时间只允许一个同步任务；同步完成、失败或取消后会通过 Telegram 通知。

1. 修改 `config/config.yaml`：

```yaml
web_console:
  enable: true
  host: 0.0.0.0
  port: 8000
  username: admin
  password: your_strong_password
```

2. `docker-compose.yaml` 已映射 `8000:8000`，重启容器后访问 `http://服务器地址:8000`。
3. 不要直接将控制台暴露到公网；建议仅在局域网使用或通过带认证的 HTTPS 反向代理访问。

总览支持按最近 7 天、30 天、90 天、180 天、一年或全部时间查看资源，并可按日、周、月以及保存目录进行聚合。

Web 操作和配置保存会写入“操作审计”。通过配置中心首次修改 Web 密码后，明文密码会转换为 PBKDF2 哈希；旧配置中的明文密码仍可登录并兼容。容器健康探针可访问免登录的 `/healthz`。

### 电影与剧集磁力下载

给保存分类配置 `media_type` 后，机器人会区分电影与剧集整理流程：

```yaml
category_folder:
  - name: movies
    display_name: 电影
    media_type: movie
    path_map:
      - name: 外语电影
        path: /影视/电影/外语电影
  - name: series
    display_name: 剧集
    media_type: series
    path_map:
      - name: 外语剧集
        path: /影视/剧集/外语剧集
```

选择剧集分类后需要输入季度编号。离线完成后，机器人会识别视频集数并提供预览；用户可修改剧名、季度和每个文件的集数映射。确认后文件会合并到：

```text
剧集名称/Season 03/剧集名称 - S03E05.mkv
```

整季包和单集追加使用同一流程。已有集数默认跳过，已有剧集目录和季度目录不会被覆盖。

### 115 开放平台申请

**强烈建议申请 115 开放平台以获得更好的使用体验！**
- 申请地址：[115开放平台](https://open.115.com/)
- 审核通过后将 `115_app_id` 填入配置文件中

如不想使用 115 开放平台，请使用之前的镜像版本 `qiqiandfei/115-bot:v2.3.7`

### 视频下载配置

由于 Telegram Bot API 限制，无法下载超过 20MB 的视频文件。如需下载大视频，请配置 Telegram 客户端：

#### 配置方法
Telegram API申请地址：[Telegram Development Platform](https://my.telegram.org/auth)

申请成功后可以获取到tg_api_id和tg_api_hash

确保配置文件中以下三个参数配置正确：
```
# bot_name
bot_name: "@yourbotname"

# telegram 的api信息
tg_api_id: 1122334
tg_api_hash: 1yh3j4k9dsk0fj3jdufnwrhf62j1k33f
```
**生成 user_session的方法**
1. 在 Web 控制台的“配置中心”填写 `tg_api_id` 和 `tg_api_hash`
2. 重启服务后打开“Telegram 登录”
3. 输入国际格式手机号并获取 Telegram 验证码
4. 如果账号开启两步验证，再输入两步验证密码
5. 登录成功后重启容器，使新的 `config/user_session.session` 生效

Web 流程只在验证全部成功后覆盖 Session；取消或验证失败不会破坏现有文件。也可以继续使用 `create_tg_session_file.py` 作为离线备用方式。

在“Telegram 登录”页面可以手动检查 Session 有效性。服务启动时也会自动异步检查一次，检查结果缓存 24 小时；视频下载发现未授权时会立即将状态标记为失效。网络或代理故障只显示“检查失败”，不会删除现有 Session。

> **注意**：如果不配置此步骤，机器人仍可正常运行，只是无法处理超过 20MB 的视频文件。

### 重要提醒

⚠️ **同步功能说明**：`/sync` 与 Web STRM 同步只清理失效的 `.strm` 文件，不会删除 NFO、图片、字幕等元数据。任务会分页扫描115目录并复用全局请求限速；大型目录仍应在低峰时执行，触发115限流时可停止后再次增量运行。

## 许可证
```
MIT License

Copyright (c) 2025 qiqiandfei

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 免责声明
本项目仅供学习和研究使用，请遵守相关法律法规，不得用于商业用途。使用者需自行承担使用风险！

如果这个项目对您有帮助，请献上一个⭐！

## Buy me a coffee~
![请我喝咖啡](https://alist.qiqiandfei.fun:8843/d/Syncthing/yufei/%E4%B8%AA%E4%BA%BA/%E8%B5%9E%E8%B5%8F.png)