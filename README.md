# Media Auto Organizer

部署在 fnOS NAS（Docker Compose）上的媒体自动归档系统：扫描统一下载目录，识别 CAT3 与 JAV 视频并清洗文件名，归档到 Jellyfin 对应的媒体库。

当前进度：**Phase 1（基础识别）、Phase 2（扫描 / 稳定性检测 / FFprobe / 目录分析 / SQLite 状态记录）、Phase 3（归档引擎）、Phase 4（人工审核 CLI 与安全归档）、Phase 5（Docker 部署）与 Phase 6（Web 审核界面 + 基础认证）已完成**。详细部署步骤见 `DEPLOY.md`，业务规范见 `AGENTS.md`。

## 已实现能力

- 配置与规则加载、严格校验（缺字段/未知字段/越界值直接报错）。
- JAV 番号识别、CAT3 中英文标题/年份识别、发行标签清理、证据化置信度。
- 定时扫描与稳定性检测：递归签名（相对路径 + 大小 + mtime），源变化重置等待；忽略隐藏项及多下载工具临时文件后缀。
- FFprobe 确认真实视频流；无有效视频流或部分检测失败进入人工审核。
- 目录分析：单视频文件、单视频目录（保留 srt/ass/图片/nfo 等伴随文件）、多视频目录（同一片名或伴随文件无法归属 → 审核；多部独立影片且伴随文件可唯一归属 → 清晰分组并归档到各自目录）。
- SQLite 状态记录：`media_items` / `media_files` / `review_tasks` / `operation_logs`，含状态机校验、操作日志、`ANALYZING` 中断恢复与重分析幂等。
- **归档引擎（Phase 3）**：
  - **Dry Run 默认开启**（`general.dry_run: true`）：只计算目标路径、SHA-256 与冲突/重复检查，不移动文件，条目置为 `DRY_RUN`。
  - 正式归档：恢复 `ARCHIVED` 前校验源签名、目标目录/文件冲突保护、SHA-256 重复检测。
  - 安全移动：同盘 hardlink+unlink（不支持时检查后 rename），绝不覆盖；跨盘复制到隐藏临时文件 → SHA-256 校验 → 改名 → 删除源文件，校验失败保留源文件。
  - 崩溃恢复：`ARCHIVING` 状态在下次运行时按 `media_files` 记录逐文件校验/续传；目标哈希不一致等异常记录为 `FAILED`。
  - 冲突（目标目录已存在、目标文件已存在等）进入 `REVIEW_REQUIRED` 并生成审核任务；人工 `review approve` 后允许复用已存在的目标目录并覆盖同名目标文件（目录内其他现有文件保留），覆盖会记录 `TARGET_OVERWRITE` 审计日志；自动归档阶段仍绝不覆盖。内容重复（SHA-256 与已归档主视频相同）进入 `DUPLICATE` 并保留源文件。
- **人工审核（Phase 4）**：
  - `review list` / `review show <任务ID>`：查看待审核任务、条目字段、源文件与最近日志。
  - `review edit <任务ID>`：修改媒体类型（`--type`）、中文片名、英文片名、年份、JAV 番号或直接指定目标名称（`--name`）；修改后自动重算标准名称并更新审核建议。
  - `review approve <任务ID>`：重新校验源签名（源内容变化则拒绝确认并重置为 `STABILIZING`）→ 条目转 `CLASSIFIED` → 调用归档引擎做冲突/去重/安全移动（遵循 `general.dry_run`）；人工通过可复用已存在目标目录并按同名覆盖目标文件（仅此时允许覆盖，自动归档仍严格禁止覆盖），源签名、跨盘 SHA-256 校验、重复检测等安全校验仍不会绕过。
  - `review reject <任务ID>`：标记任务为 `REJECTED`，条目不归档；可附带 `--reason`。
- **Docker 部署（Phase 5）**：`Dockerfile`（Python 3.12 + ffmpeg/ffprobe，非 root `1000:1001`）、`DEPLOY.md` 部署指南、宿主 `compose/media-organizer/docker-compose.yml`（仅发布 WebUI 端口、无 privileged、只读根文件系统、`read_only` 挂载配置、`restart: unless-stopped`、`init: true`；下载目录挂载模式由 `DOWNLOADS_MODE` 控制，WebUI 切换正式运行需 `rw`）。常驻进程写入持久化滚动日志 `logs/organizer.log`，支持 SIGTERM 优雅退出，重启后自动恢复 `ARCHIVING` 条目。
- **Web 审核界面（Phase 6）**：FastAPI + 原生响应式前端（桌面侧栏 / 移动端底部导航与底部抽屉、浅色/深色主题、无外部 CDN）。包含基础登录认证（`WEBUI_USERNAME` / `WEBUI_PASSWORD` 首次初始化，密码 PBKDF2 哈希持久化于 SQLite；HMAC 签名 HTTP-only Cookie 会话带用户名与会话版本号；登录与设置页密码输入框支持「小眼睛」切换明文/隐藏）、总览统计、审核任务列表/详情/编辑/通过/拒绝、媒体条目按状态筛选；**设置页支持修改用户名、修改登录密码（旧会话全部失效）、Dry Run / 正式运行切换，以及识别规则与高级规则热更新**：按“运行与扫描 / 识别与规则 / 账号安全 / 目录与说明”四个标签组织（标签状态写入 `/settings?tab=...`，旧 `tab=advanced` 兼容映射到识别与规则）。「识别与规则」按功能领域分组：通用识别规则（阈值、视频扩展名、忽略后缀）、JAV 识别（域名/号段/正则/排除标签/权重，带启用开关，关闭后隐藏该组）、CAT3 识别（命名模板、年份范围、单一「噪声/标签词」列表、权重，带启用开关，关闭后隐藏该组；标签正则、歧义标签、括号内标签、系列关键词/分隔符以及全部内置标签词表均已彻底删除，识别器仅保留年份边界/括号结构/续集数字等结构规则，`rules.cat3` 仅保留 `year_min`/`year_max`/`weights`，可配置噪声词只有运行的 `cat3_noise_words`，疑难标题/年份由可选 TMDB 辅助校正）、探测与伴随文件（FFprobe 超时/可执行文件、字幕/图片/NFO 扩展名、忽略目录名 `ignore_directories`，默认忽略 `云盘缓存文件`）；不再区分“基础规则/高级规则”。置信度权重默认以“权重预设（默认 / 更严格 / 更宽松 / 自定义）”展示并说明各档效果，详细权重默认折叠，展开后可滑块 + 数值微调（含中文说明、默认值与 JAV/CAT3 计算公式）；每组卡片支持「恢复本组默认」（仅填回草稿，仍需预览应用）；顶部提供单文件名快速测试：输入后约 0.4 秒自动在线防抖测试（在线期间显示「正在查询 TMDB…」），也可点「在线测试」/Enter 立即测试；预览默认样本缩减为最多 4 个，单文件名 TMDB 候选查询最多 3 个；JAV 与 CAT3 同时关闭时显示醒目告警；正则会校验长度并拒绝疑似嵌套量词。所有识别规则修改先通过“预览并应用”：服务端用草稿规则对内置样本和现有条目文件名生成“当前 vs 应用后”的分类对比，可编辑测试文件名重新预览，确认后才写入 SQLite 运行时覆盖并唤醒后台线程；确认应用时会把预览差异摘要写入 `operation_logs`（`RECOGNITION_RULES_APPLY`）。校验失败不会落库。`rules.yaml` 仍作为基础默认值，WebUI 覆盖优先于文件值，支持「恢复全部默认」或按组恢复默认。扫描源目录/归档目标目录为容器挂载点，WebUI 只读展示，需改 `.env` 后重建容器；`rules.yaml` 仍可作为高级规则默认值的文件来源，WebUI 的高级规则覆盖优先。容器内由 `python -m app.web` 同时启动 Web 与后台扫描/归档线程，人工确认仍走全部安全检查。前端支持真实路径路由：`/dashboard`（总览，访问 `/` 会重定向到 `/dashboard`）、`/reviews`、`/items`、`/settings`、`/login`（未登录访问受保护页面会跳到 `/login?next=...`，登录后返回原页面；已登录访问 `/login` 自动回总览）；筛选参数写入查询串，支持刷新直达与浏览器前进/后退。

## CAT3 命名规则

| 情况 | 标准名称（目录名 = 视频文件基名） |
|---|---|
| 有中文名 + 年份 | `中文片名 (年份)`，例如 `戏梦巴黎 (2003)`；英文名保留在识别结果与数据库字段中，不进入名称 |
| 无中文名 + 英文名可靠 + 年份 | `English Title (Year)`，例如 `The Dreamers (2003)` |
| 缺年份 / 清洗有歧义 / 仅英文但不可靠 | 不生成正式名称（`cleaned_title` 为空），进入人工审核 |

实际文件名为基名加原始扩展名；目录名与基名一致。不得编造年份或翻译片名。归档时与主视频同名的伴随文件（字幕后缀等）改为标准基名，其余伴随文件保留原名和相对目录结构。

CAT3 对不可预期噪声的处理：
- **不维护内置噪声词典**：年份之后的内容统一视为元数据噪声并结构化忽略；括号内中文且括号外已有中文标题时忽略括号内容；片名尾随续集数字（如 3）保留。
- 用户额外噪声只需维护单一「噪声/标签词」列表 `cat3_noise_words`，按独立片段/词或括号内容匹配清理；不追求覆盖所有噪声。
- 疑难标题（前缀噪声等）由可选 TMDB 元数据辅助确认修正；未配置 TMDB、超时、限流或未匹配时，回退到结构识别结果，不阻塞归档。
- 仍对缺年份、多年份冲突、中英文顺序异常等高风险情况保留告警/人工审核。

## 状态机

```text
DISCOVERED -> STABILIZING -> READY -> ANALYZING -> CLASSIFIED -> ARCHIVING -> ARCHIVED
                                      |               |             |
                                      v               v             v
                               REVIEW_REQUIRED  DRY_RUN / DUPLICATE  FAILED
```

- Phase 2 结束于 `CLASSIFIED` / `REVIEW_REQUIRED` / `FAILED`；Phase 3 负责 `CLASSIFIED → DRY_RUN/ARCHIVING → ARCHIVED`、`DUPLICATE`、冲突与恢复。
- 已归档条目（`ARCHIVED` / `ARCHIVING`）不会被扫描自动重置；源内容变化只会重置未归档条目。
- 多视频清晰分组条目会把分组信息保存在 `media_items.archive_plan`（JSON），归档后 `media_files.target_path` 记录每个文件的最终路径。

## 忽略的临时文件

`config/rules.yaml` 的 `scan.ignore_extensions` 覆盖：浏览器/通用（`.part` `.partial` `.crdownload` `.download` `.opdownload` `.tmp`）、网盘（`.downloading` `.baiduyun.*`）、BT/P2P（`.!qB` `.!ut` `.bc!` `.aria2` `.part.met` `.torrent`）、迅雷（`.xltd` `.xltd.cfg` `.td` `.td.cfg`）、FlashGet（`.jc!` `.jcd`），以及隐藏文件。

## 目录结构

```text
.
├── AGENTS.md
├── DEPLOY.md                # 部署 / Dry Run 切换 / 备份恢复 / 排障
├── Dockerfile / .dockerignore
├── README.md
├── requirements.txt / requirements-dev.txt
├── config/
│   ├── config.yaml          # 主配置（general.dry_run 默认 true）
│   └── rules.yaml           # 识别规则、扫描忽略项、ffprobe、命名模板
├── app/
│   ├── cli.py               # python -m app.cli analyze|scan|archive|review
│   ├── main.py              # python -m app.main 常驻定时扫描 + 归档
│   ├── config.py / models.py
│   ├── recognizers/{jav,cat3,classifier}.py
│   ├── scanner/{signature,scanner}.py
│   ├── analyzer/{ffprobe,analyzer}.py
│   ├── archive/{mover,engine}.py
│   ├── metadata/tmdb.py     # 可选 TMDB 元数据辅助（WebUI 配置凭据/参数，SQLite 缓存）
│   ├── review.py            # Phase 4 人工审核业务
│   ├── logging_setup.py     # 持久化滚动日志
│   ├── web/                 # Phase 6 WebUI：__init__.py(API/认证) / __main__.py / security.py / static/
│   ├── database/{schema,repository}.py
│   └── utils/{text,files}.py
└── tests/
    ├── conftest.py
    ├── test_jav.py / test_cat3.py / test_classifier.py / test_config.py
    ├── test_ffprobe.py / test_analyzer.py / test_database.py
    ├── test_scanner.py / test_cli_scan.py / test_ignore_rules.py
    ├── test_mover.py / test_archive.py
    ├── test_review.py
    ├── test_web.py / test_tmdb.py
    ├── test_deploy_files.py
```

## 本地运行

需要 Python 3.11+（部署目标为 3.12+）；扫描分析需要系统安装 `ffprobe`（可用 `rules.yaml` 的 `scan.ffprobe_executable` 指定路径）。

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt

# 运行测试（全部使用临时目录）
.venv/bin/python -m pytest -q

# 纯文本识别示例（不触碰文件系统）
.venv/bin/python -m app.cli analyze \
  'SSNI-378-UC' \
  '[戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT' \
  '银饰[完整未删节]Silver.Ornaments.Uncut.2005'

# 扫描一次（写 SQLite，不移动文件）
.venv/bin/python -m app.cli scan --config config/config.yaml --rules config/rules.yaml

# 归档一次（由 general.dry_run 决定演练还是正式移动）
.venv/bin/python -m app.cli archive --config config/config.yaml --rules config/rules.yaml

# 人工审核（任务 ID 来自 review list）
.venv/bin/python -m app.cli review list
.venv/bin/python -m app.cli review show 1
.venv/bin/python -m app.cli review edit 1 --year 2006          # 或 --type/--chinese-title/--english-title/--code/--name
.venv/bin/python -m app.cli review approve 1                   # Dry Run 下只演练；dry_run=false 时安全归档
.venv/bin/python -m app.cli review reject 1 --reason "不需要"

# 常驻定时扫描 + 归档（按 scan.interval_seconds 循环；--no-archive 只扫描）
.venv/bin/python -m app.main --config config/config.yaml --rules config/rules.yaml
# 仅运行若干轮后退出（便于调试）
.venv/bin/python -m app.main --config config/config.yaml --rules config/rules.yaml --cycles 2

# 启动 Web 审核界面 + 后台扫描线程（默认 http://0.0.0.0:8080）
export WEBUI_USERNAME=admin WEBUI_PASSWORD='change-me' WEBUI_SECRET_KEY='random-secret'
.venv/bin/python -m app.web --config config/config.yaml --rules config/rules.yaml
# 只启动 Web、不跑后台扫描线程
.venv/bin/python -m app.web --config config/config.yaml --rules config/rules.yaml --no-worker
```

WebUI 环境变量：`WEBUI_USERNAME` / `WEBUI_PASSWORD`（必填，仅首次用于初始化数据库凭据；之后在 WebUI「设置」页修改用户名和密码）、`WEBUI_SECRET_KEY`（可选，留空时由用户名+密码派生）、`WEBUI_HOST` / `WEBUI_PORT`（默认 `0.0.0.0:8080`）、`WEBUI_SESSION_HOURS`（默认 12）、`WEBUI_COOKIE_SECURE`（HTTPS 反代时设 `1`）。运行模式切换保存在 SQLite `runtime_settings`（`dry_run=true/false`），优先于 `config.yaml` 的 `general.dry_run`。全部 TMDB 设置都在 WebUI「设置 → 识别与规则」顶部的 TMDB 卡片管理并保存到 SQLite（无需 `.env`）：`Access Token（v4，优先）` / `API Key（v3）`、匹配语言、请求超时、缓存天数、启用开关；支持「测试凭据」调用 TMDB `/configuration` 验证可用性（不会回显或记录密钥），保存后立即生效。未配置或关闭时完全离线；配置后只对 CAT3/未识别条目做标题年份校验，结果缓存于 SQLite `metadata_cache`。登录页支持「保持登录」（30 天）与「忘记密码？」容器内重置提示，执行 `python -m app.cli web-reset-password --config /app/config/config.yaml` 即可重置密码并使旧会话失效（支持 `--username` / `--password`，不传密码则生成随机密码）。设置页各卡片支持折叠/展开并记忆状态；「识别与规则」顶部快速测试卡片保持展开，其余规则卡片默认收起以降低页面密度，展开后显示完整说明与字段。

说明：默认 `config.yaml` 中路径是容器内路径（`/downloads`、`/app/data/...`），本机调试时请复制一份配置并改为本地绝对路径；`analyze` / `scan` / `archive` / `review` 均支持 `--json`。正式归档前请先确认 `general.dry_run` 已设为 `false`，并建议先用 Dry Run 检查结果。

## Docker 目录（已落盘）

```text
/vol1/1000/docker/
├── compose/media-organizer/
│   ├── .env                  # 路径 / UID / DOWNLOADS_MODE=rw / WEBUI_* 初始凭据与会话配置
│   └── docker-compose.yml    # 编排文件（WebUI + 后台线程同容器，仅发布 WebUI 端口）
└── appdata/media-organizer/
    ├── config/{config.yaml, rules.yaml}   # 持久化配置
    ├── data/                              # organizer.sqlite3
    └── logs/                              # organizer.log（5MB × 3 滚动）
```

部署命令见 `DEPLOY.md`：

```bash
cd /vol1/1000/docker/compose/media-organizer
docker compose config
docker compose pull   # 远程镜像 ghcr.io/314432150/media-auto-organizer:latest（GitHub Actions 构建发布）
docker compose up -d
```

镜像发布工作流位于 `.github/workflows/docker.yml`：push `main` 触发测试并推送 `latest`/`main`/`sha-*`，push `v*` 标签发布版本标签，PR 仅测试不发布；详见 `DEPLOY.md`。
