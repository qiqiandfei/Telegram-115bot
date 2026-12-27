<div align="center">
    <h1>115Bot - Telegram Bot</h1>
    <p>English | <a href="./README.md">[简体中文]</a></p>
</div>

A Python-based Telegram bot for managing and controlling 115 Network Disk, supporting offline downloads, video uploads, directory synchronization, and more.

## Tg group

Usage Issues & Bug Reports

[Join](https://t.me/+FTPNla_7SCc3ZWVl)

## Update Log
v3.2.1
- Added crawling filter rule configuration, allowing precise scraping through title keyword regex. Matched resources can also be assigned to specific save directories for easy categorization. For rule configuration details, please refer to the instructions in "/config/crawling_strategy.yaml".
- Optimized request strategies, significantly reducing API request frequency.
- Code improvements and bug fixes.

v3.2.0
- Added SeHua spider, crawl sehua data you specify and offline download them to 115 every midnight.
- Updated interaction experience. Command "/dl", "/av" update to async model, offline download to 115 will not block. Both of the max download queue is 5.
- Updated interaction flow. If you want to add a record to retry list, you must to specify the TMDB name. Once the retry succeeds, the bot will never ask for it again.
- Added “/reload” command to reload configuration
- Added a log file. By default, it will be saved in "/config/115bot.log" and overwritten when the container restarts.
- Code optimization and bug fixes

v3.1.0
- Removed AV subscription feature, added AV daily update functionality that automatically updates and downloads the latest resources to 115 daily, can be enabled or disabled in the configuration file. If the offline download fails, the bot will retry every 6 hours until successful.
- Added direct AV number offline download feature, input 'av ipz-266' to automatically download to 115, eliminating the need to search for magnet links
- A new “Retry List” feature has been added. When offline access fails, you can add it to the retry list, and the robot will attempt offline access again after a fixed interval. When you no longer need it, you can clear this list at any time.
- Added bot menu
- Code optimization and bug fixes

v3.0.0
- Refactored underlying interface, all 115 requests now use the open platform API for faster and more stable performance!
- Optimized video file upload, supporting large video uploads
- Temporarily disabled AV subscription feature, will update when a stable and reliable interface is found

v2.3.7
- Fixed the bug where subscription wasn't automatically cancelled after manually downloading subscribed movies

v2.3.6
- Fixed error with subscribe movie download
- Due to the triggering of JAVDB's anti-crawling mechanism, the crawling failed and the AV subscription function was temporarily closed. A stable solution will be updated later.

v2.3.5
- Fixed escaping errors in MarkdownV2 formatting for offline download timeout alert messages  
- Optimized movie subscription download logic  

v2.3.4
- bug fix

v2.3.3
- bug fix

v2.3.2
- bug fix

v2.3.1
- When the actress subscription offline download failed, bot will try to change the magnet link

v2.3.0
- Added movie subscription feature
- Fixed various bugs

v2.2.0
- Fixed various bugs

## Background
This project originated from the need to optimize personal daily viewing experience. As a movie enthusiast, I use the combination of 115 Network Disk + CloudDrive2 + Emby to manage and watch media content.

Imagine this scenario:

While commuting, you come across an interesting movie. Simply send the magnet link to the TG bot, and it will:
- Automatically download the movie to the specified category directory in 115 Network Disk
- Intelligently clean up advertisement files
- Automatically create STRM files and notify Emby for media library scanning

When you return home after work, just prepare some snacks and drinks, open Emby, and enjoy a well-organized viewing experience. Let a good movie wash away your daily fatigue and help you relax.

## Known Issues
- Limited support for TV series. Downloading series directly may cause unexpected issues
- Directory synchronization will clear the entire folder, including metadata (quite aggressive)

If you'd like to help improve this project, welcome to [join](https://t.me/qiqiandfei)!

## Features

- � **115 Account Management**
  - Based on 115 Open Platform
  - Uses official API for stable and reliable service

- ⬇️ **Offline Download**
  - Support multiple download protocols: Magnet links, Thunder, ed2k, FTP, HTTPS
  - Intelligent automatic category storage
  - Advertisement file cleanup
  - Automatic STRM file creation

- 🎬 **AV Number Download**
  - Input AV number to automatically download offline
  - Intelligent advertisement file cleanup

- 🎭 **Movie Subscription**
  - Support automatic movie resource subscription
  - Automatic offline download when new resources are available
  - Intelligent advertisement file cleanup
  - Automatic STRM file creation

- 🔄 **Directory Synchronization**
  - Shared background synchronization for Web Console and Telegram `/sync`
  - Incremental reconciliation and full STRM rebuild
  - Preserves NFO, artwork, subtitles, and other non-STRM metadata
  - Telegram notification after completion, cancellation, or failure
  - Seamless Emby media library integration

- � **Video Processing**
  - Support automatic video file upload to 115 Network Disk (Note: Consumes VPS/proxy traffic, use with caution)

## Quick Start

### Requirements

- Docker environment
- Python 3.12+
- Accessible Telegram network environment

### Installation

1. **Clone Project**
   ```bash
   git clone https://github.com/qiqiandfei/Telegram-115bot.git
   cd 115bot
   ```

2. **Configure Settings**
   - Copy configuration template
     ```bash
     cp config/config.yaml.example config/config.yaml
     ```
   - Edit `config.yaml`, fill in necessary configurations:
     - Telegram Bot Token
     - Telegram authorized user
     - 115 Network Disk configuration
     - Directory mapping settings

3. **Docker Deployment**

   **Local**
   ```bash
   # Build base image
   docker build -t 115bot:base -f Dockerfile.base .
   
   # Build application image
   docker build -t 115bot:latest .
   
   # Run container
   docker run -d \
     --name tg-bot-115 \
     --restart unless-stopped \
     -e TZ=Asia/Shanghai \
     -v /path/to/config:/config \
     -v /path/to/tmp:/tmp \
     -v /path/to/media:/media \
     -v /path/to/CloudNAS:/CloudNAS:rslave \
     115bot:latest
   ```
   
   **Docker Compose (Recommended)**
   ```yaml
   version: '3.8'
   services:
    115-bot:
      container_name: tg-bot-115
      environment:
        TZ: Asia/Shanghai
      image: qiqiandfei/115-bot:latest
      # privileged: True
      restart: unless-stopped
      volumes:
        - /path/to/config:/config  # Configuration path
        - /path/to/tmp:/tmp        # Temp path
        - /path/to/media:/media    # Emby media library directory (symlink directory)
        - /path/to/CloudNAS:/CloudNAS:rslave # CloudDrive2 mount directory
   ```

## Configuration

Please refer to the comments in `config/config.yaml.example` for configuration details.

### Directory Structure
```
.
├── app
│   ├── 115bot.py                 # Entry point script
│   ├── config.yaml.example       # Template of configuration
│   ├── core                      # Core functions
│   ├── handlers                  # Telegram handlers
│   ├── images                    # Images
│   ├── init.py                   # Init script
│   └── utils                     # Utils
├── build.sh                      # local build shell
├── config                        # dir of configuration
├── create_tg_session_file.py     # create tg_session file
├── docker-compose.yaml           # docker-compose
├── Dockerfile                    
├── Dockerfile.base
├── legacy                        
├── LICENSE
├── README_EN.md
├── README.md
├── requirements.txt              
```

## Usage Guide

### Basic Commands

- `/start`   - Show help information
- `/auth`    - 115 authorization setup
- `/reload`  - reload the configuration
- `/rl`      - Retry list
- `/av`      - AV number download
- `/sync`    - Sync directory and create symlinks
- `/sm`      - Subscribe to movies
- `/q`       - Cancel current session

### Web Console

The web console runs in the same container as the bot. The current read-only version includes resource summaries by directory and time, task status, subscription status, and redacted logs.

Enable it in `config/config.yaml`:

```yaml
web_console:
  enable: true
  host: 0.0.0.0
  port: 8000
  username: admin
  password: your_strong_password
```

The Compose file maps `8000:8000`. After restarting the container, open `http://server-address:8000`. Keep the console on a trusted LAN or behind an authenticated HTTPS reverse proxy.

Web operations and configuration writes are recorded in the audit view. Saving a new web password converts it to PBKDF2 format. The unauthenticated `/healthz` endpoint can be used by monitoring or orchestration systems.

### 115 Open Platform Application

**Strongly recommend applying for 115 Open Platform for better user experience**
- Application URL: [115 Open Platform](https://open.115.com/)
- After approval, fill in the `115_app_id` in the configuration file

If you don't want to use the 115 Open Platform, please use the previous image version `qiqiandfei/115-bot:v2.3.7`

### Video Download Configuration

Due to Telegram Bot API limitations, videos larger than 20MB cannot be downloaded. To download large videos, please configure the Telegram client:

#### Configuration
Telegram API application address: [Telegram Development Platform](https://my.telegram.org/auth)

When your application is successful, you will receive a “tg_api_id” and “tg_api_hash”.

Ensure that these three parameters are correct:
```
# bot_name
bot_name: "@yourbotname"

# telegram api info
tg_api_id: 1122334
tg_api_hash: 1yh3j4k9dsk0fj3jdufnwrhf62j1k33f
```

**Create `user_session.session` from the Web console**
1. Enter `tg_api_id` and `tg_api_hash` in **Settings**
2. Restart the service, then open **Telegram Login**
3. Enter your phone number in international format and the Telegram verification code
4. Enter your two-step verification password when prompted
5. Restart the container to load the new `config/user_session.session`

The Session file is replaced atomically only after the complete login succeeds. Cancellation or verification failure preserves the existing file. `create_tg_session_file.py` remains available as an offline fallback.

> **Note**: If you don't configure this step, the bot will still work normally, but cannot handle video files larger than 20MB.

### Important Warning

⚠️ **Synchronization Note**: Telegram `/sync` and Web synchronization remove only stale `.strm` files and preserve NFO, artwork, subtitles, and other metadata. 115 directories are scanned page by page under the shared request limiter. For very large directories, run during off-peak hours and restart incrementally if 115 rate limiting pauses the job.

### License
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
## Disclaimer
This project is intended solely for educational and research purposes. Please comply with all applicable laws and regulations, and refrain from using it for commercial purposes. Users assume all risks associated with its use!

If this project has been helpful to you, please give it a ⭐!

## Buy me a coffee~
![Buy me a coffee](https://alist.qiqiandfei.fun:8843/d/Syncthing/yufei/%E4%B8%AA%E4%BA%BA/%E8%B5%9E%E8%B5%8F.png)
