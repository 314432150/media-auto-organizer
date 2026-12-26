# Deployment Guide — Media Auto Organizer

本文件说明在 fnOS / Docker Compose 环境下的部署、运行、Dry Run 切换、升级、备份与排障流程。业务规范见 `AGENTS.md`。

## 1. 目录规划

```text
/vol1/1000/docker/
├── compose/media-organizer/
│   ├── docker-compose.yml     # 编排文件（WebUI + 后台扫描/归档同容器）
│   └── .env                   # 编排变量（路径、UID/GID、WebUI 登录凭据、挂载模式）
└── appdata/media-organizer/   # 持久化数据（不随容器重建丢失）
    ├── config/
    │   ├── config.yaml        # 业务配置（general.dry_run 等）
    │   └── rules.yaml         # 识别规则、临时文件忽略项
    ├── data/
    │   └── organizer.sqlite3  # SQLite 状态、审核任务与操作日志
    └── logs/
        └── organizer.log      # 应用运行日志（5MB × 3 滚动）
```

媒体目录（默认，可在 `.env` 修改）：

```text
/vol2/1000/media/
├── downloads/    # 统一下载收件箱（Dry Run 时只读挂载）
├── CAT3/         # CAT3 Jellyfin 媒体库
└── JAV/          # JAV Jellyfin 媒体库
```

## 2. `.env` 变量

位置：`/vol1/1000/docker/compose/media-organizer/.env`

| 变量 | 默认值 | 说明 |
|---|---|---|
| `COMPOSE_PROJECT_NAME` | `media-organizer` | Compose 项目名 |
| `TZ` | `Asia/Shanghai` | 容器时区 |
| `PUID` / `PGID` | `1000` / `1001` | 容器运行 UID/GID（需与 appdata 属主一致） |
| `BUILD_CONTEXT` | 仓库绝对路径 | 构建镜像的代码目录 |
| `APPDATA_DIR` | `/vol1/1000/docker/appdata/media-organizer` | 持久化配置/数据/日志目录 |
| `DOWNLOADS_DIR` | `/vol2/1000/media/downloads` | 下载收件箱宿主机路径 |
| `CAT3_DIR` | `/vol2/1000/media/CAT3` | CAT3 媒体库宿主机路径 |
| `JAV_DIR` | `/vol2/1000/media/JAV` | JAV 媒体库宿主机路径 |
| `DOWNLOADS_MODE` | `ro` | 下载目录挂载模式。需要从 WebUI 切换 Dry Run/正式运行时设为 `rw`（Dry Run 仍由 `dry_run` 控制不写文件） |
| `WEBUI_BIND_ADDR` | `0.0.0.0` | WebUI 宿主机监听地址；反代场景可设 `127.0.0.1` |
| `WEBUI_HOST_PORT` | `8080` | WebUI 宿主机端口（容器内固定 8080） |
| `WEBUI_USERNAME` | `admin` | WebUI 初始用户名：仅首次启动时初始化到 SQLite `web_auth`；之后请在 WebUI「设置 → 修改用户名」修改 |
| `WEBUI_PASSWORD` | 必填 | WebUI 初始密码：仅首次启动时用于初始化 SQLite 中的 PBKDF2 凭据；之后请在 WebUI「设置 → 修改登录密码」修改 |
| `WEBUI_SECRET_KEY` | 可留空 | 会话 Cookie HMAC 密钥；留空时由用户名+密码派生 |
| `WEBUI_SESSION_HOURS` | `12` | 登录会话有效期（小时） |
| `WEBUI_COOKIE_SECURE` | `0` | 通过 HTTPS 反代访问时设为 `1`，Cookie 仅 HTTPS 发送 |
| `TMDB_ACCESS_TOKEN` | 空 | 可选的 `.env` 回退配置：TMDB v4 Read Access Token；推荐直接在 WebUI 设置页保存 |
| `TMDB_API_KEY` | 空 | 可选的 `.env` 回退配置：TMDB v3 API Key；WebUI 凭据优先于 `.env` |
| `TMDB_LANGUAGE` | `zh-CN` | TMDB 标题匹配语言 |
| `TMDB_TIMEOUT_SECONDS` | `10` | TMDB 请求超时（1–60 秒） |
| `TMDB_CACHE_DAYS` | `30` | TMDB 查询结果 SQLite 缓存天数（0 表示不缓存） |
| `TMDB_ENABLED` | `auto` | `auto` 时只要填写 Token/Key 就启用；设为 `0`/`false` 可显式关闭 |

### TMDB 元数据辅助（可选，WebUI 推荐）

- **WebUI 设置**：打开「设置 → 识别与规则」，卡片位于页面顶部（快速测试下方），可填写 `Access Token（v4，优先）` 或 `API Key（v3，备选）`，保存后立即用于扫描/在线预览，无需重启容器；支持「清除 WebUI 凭据」。
- **测试凭据**：点击「测试凭据」会请求 TMDB `/configuration` 验证凭据可用性；输入框有内容时测试输入值（不保存），留空则测试当前生效凭据；成功/401/403/网络失败均给出明确状态提示，且不会回显密钥。
- 凭据保存在本地 SQLite `runtime_settings`（`tmdb_access_token` / `tmdb_api_key`），**WebUI 凭据整体优先于 `.env`**；接口与操作日志不会回显或记录密钥值。清除 WebUI 凭据后，如 `.env` 仍有值会自动回退到 `.env`。
- `.env` 仍可保留 `TMDB_ACCESS_TOKEN` / `TMDB_API_KEY` 作为回退/无 WebUI 配置方式；`.env` 修改后需要 `docker compose up -d --force-recreate` 重建容器生效。`TMDB_ENABLED=0` 可强制禁用 TMDB（优先级最高）。
- WebUI「目录与说明」与「TMDB 元数据辅助」卡片会显示当前来源（WebUI / .env / 未配置），不显示密钥。
- 容器需要能访问 `https://api.themoviedb.org`。在扫描分析 / 预览中，CAT3 或未识别条目会尝试用 TMDB 搜索并匹配标题与年份；只有标题相似度达标且年份一致时才会用 TMDB 结果修正片名/年份（例如清理前缀噪声），请求失败、超时或未匹配时保留离线结构识别结果，不阻塞归档。
- 查询结果缓存在 SQLite `metadata_cache` 表（默认 30 天），避免重复请求；缓存天数可通过 `TMDB_CACHE_DAYS` 调整。

## 3. 首次部署

```bash
cd /vol1/1000/docker/compose/media-organizer

# 1) 校验编排与变量
docker compose config

# 2) 拉取远程镜像（由 GitHub Actions 构建并推送到 GHCR）
docker compose pull

# 3) 启动（默认 Dry Run，下载目录只读）
docker compose up -d

# 4) 查看状态与日志
docker compose ps
docker compose logs -f --tail=100
```

启动后访问 Web 审核界面：`http://<NAS_IP>:8080`（用户名/密码见 `.env` 的 `WEBUI_USERNAME` / `WEBUI_PASSWORD`）。

验证持久化文件：

```bash
ls -l /vol1/1000/docker/appdata/media-organizer/data/organizer.sqlite3
tail -n 50 /vol1/1000/docker/appdata/media-organizer/logs/organizer.log
```

容器安全设置（编排已固定）：

- 不使用 `privileged`，除 WebUI 端口（默认 `8080`，可改 `WEBUI_HOST_PORT`）外不发布其他端口，不连接 Jellyfin API。
- 容器内默认入口 `python -m app.web`：同时提供 WebUI 与后台扫描/归档线程；如只需无界面运行，可在 compose 中把 `command` 覆盖为 `["python","-m","app.main","--config","/app/config/config.yaml","--rules","/app/config/rules.yaml"]`。
- 根文件系统 `read_only: true`，仅 `/tmp` 为 tmpfs。
- `no-new-privileges:true`，以非 root（`PUID:PGID`）运行。
- `restart: unless-stopped`，`init: true`，`stop_grace_period: 60s`（收到 SIGTERM 会完成当前周期后退出）。
- 配置目录 `/app/config` 只读挂载，数据与日志目录可写挂载。

## 4. Dry Run 与正式归档切换

初始配置 `general.dry_run: true`：只扫描、识别并写入计划路径与 SHA-256，**不移动文件**，条目状态为 `DRY_RUN`。

### 方式 A：WebUI 设置页切换（推荐）

1. 确认 `.env` 中 `DOWNLOADS_MODE=rw` 并已重建/启动容器（否则设置页会提示下载目录不可写并拒绝切换）。
2. 登录 WebUI →「设置」→ 查看当前运行模式 → 点击「切换为正式运行」并确认。
3. 切换结果保存在 SQLite `runtime_settings`（覆盖 `config.yaml` 的 `general.dry_run`），立即唤醒后台扫描线程；已有 `DRY_RUN` 条目会在安全检查通过后真实归档。
4. 可随时点击「切回 Dry Run 演练」；已归档条目不回滚。

### 方式 B：修改持久化配置并重建容器

```bash
# 1) 编辑持久化配置，将 dry_run 改为 false
#    /vol1/1000/docker/appdata/media-organizer/config/config.yaml
#    general:
#      dry_run: false

# 2) 将下载目录挂载改为可写
#    /vol1/1000/docker/compose/media-organizer/.env
#    DOWNLOADS_MODE=rw

# 3) 重建容器使挂载模式生效
cd /vol1/1000/docker/compose/media-organizer
docker compose up -d --force-recreate
docker compose logs -f --tail=100
```

注意：

- 如果 WebUI 已写入运行时覆盖（`runtime_settings` 的 `dry_run`），它以覆盖值为准；执行 `DELETE FROM runtime_settings WHERE key='dry_run';` 可恢复以 `config.yaml` 为准。
- 只改 `dry_run: false` 但下载目录仍是 `ro` 时，移动会失败并保留源文件、记录 `MOVE_ERROR`，条目停在 `ARCHIVING` 待恢复；恢复挂载后会自动续传或按校验结果处理。
- 切回预览：WebUI 设置页切回，或 `dry_run: true` 后重启。
- 正式归档前建议先做一次**备份**（见第 7 节）。

## 5. Web 审核界面

- 访问地址：`http://<NAS_IP>:8080`（端口由 `.env` 的 `WEBUI_HOST_PORT` 控制；本机当前部署为 `8090`）。页面路由：`/dashboard`（总览，`/` 自动 307 重定向到 `/dashboard`）、`/reviews`、`/items`、`/settings`、`/login`；未登录访问受保护页面会跳至 `/login?next=...`，登录后回原页面；已登录访问 `/login` 自动回总览。
- 初始凭据：`.env` 的 `WEBUI_USERNAME` / `WEBUI_PASSWORD`，仅在首次启动（`web_auth` 表为空）时初始化数据库凭据；之后修改 `.env` 不会覆盖已有用户名或密码，请登录后在 WebUI「设置」中修改。
- 认证方式：密码以 PBKDF2-HMAC-SHA256（120000 次迭代 + 随机盐）保存于 SQLite `web_auth`；登录后签发带用户名与会话版本号的 HMAC 签名 HTTP-only Cookie（`SameSite=Lax`，默认 12 小时）。修改用户名或密码都会递增会话版本，所有旧会话（包括其他设备）立即失效，当前页面自动换发新 Cookie。所有 `/api/*`（除登录/健康检查）均要求登录。
- 功能：
  - **总览**：各状态条目数量、待审核数量、当前是否 Dry Run。
  - **审核任务**：按状态筛选；查看任务原因、条目字段、文件列表、最近日志；编辑媒体类型/中英文片名/年份/JAV 番号/目标名称；通过（走与 CLI 相同的签名校验与安全归档流程，遵循当前运行模式）或拒绝。
  - **媒体条目**：按状态筛选查看所有条目及目标路径/错误信息。
  - **设置**（按标签分为「运行与扫描 / 识别与规则 / 账号安全 / 目录与说明」，当前标签写入 `/settings?tab=...`，刷新/回退保持；旧 `tab=advanced` 自动映射到「识别与规则」）：
    - 运行模式切换（Dry Run ↔ 正式运行）：需下载目录可写（`DOWNLOADS_MODE=rw`）；保存于 `runtime_settings`，重启后仍保留，并立即唤醒后台线程。
    - 扫描参数（`runtime_settings` 持久化，保存后唤醒后台线程即时生效，重启仍保留）：
      - 扫描间隔 `scan_interval_seconds`（1–86400 秒）
      - 等待稳定 `scan_stable_seconds`（1–86400 秒）
      - 忽略隐藏文件/目录 `ignore_hidden`
    - **识别与规则**（按功能领域分组，不再区分“基础规则/高级规则”；草稿修改后先预览、确认后才应用）：
      - 通用识别规则：自动归档置信度阈值 `auto_archive_threshold`（0.01–1.0）、视频扩展名 `video_extensions`、忽略的临时文件后缀 `ignore_extensions`
      - JAV 识别（带「启用 JAV 识别」开关，关闭时隐藏整块 JAV 设置并提示不参与识别）：`pattern` 正则、`suffix_markers`、`exclude_labels`、`domain_suffixes`、`reject_number_ranges`、JAV 置信度权重
      - CAT3 识别（带「启用 CAT3 识别」开关，关闭时隐藏整块 CAT3 设置并提示不参与识别）：命名模板 `naming.cat3_chinese` / `naming.cat3_english`（必须含 `{title}`、`{year}`；当前仅支持这两个占位符，可自定义格式如 `{title} ({year})`、`{title} [{year}]`、`{year} - {title}`）、`year_min/year_max`、单一「噪声/标签词」列表 `cat3_noise_words`、CAT3 置信度权重。常见画质/字幕/语言/版本标签、标签正则、歧义标签、括号内标签、系列关键词/分隔符等已从 `rules.yaml`、配置模型、高级规则 API 及识别器内置词表中彻底删除（`rules.cat3` 仅保留 `year_min`/`year_max`/`weights`）；识别器只保留年份边界、括号结构与续集数字等结构规则；`cat3_noise_words` 是唯一启用的额外噪声词列表（站点名、特供版、特殊后缀等），适用于独立片段与括号内容；疑难标题/年份可由可选 TMDB 辅助校正
      - 探测与伴随文件：FFprobe 超时 `ffprobe_timeout_seconds`、`ffprobe_executable`、`subtitle_extensions`、`image_extensions`、`nfo_extensions`、忽略目录名 `ignore_directories`（默认包含 `云盘缓存文件`，不递归进入，支持 `*` 通配符）
      - 权重默认以“权重预设”展示（默认（推荐） / 更严格（保守） / 更宽松（激进） / 自定义），并说明各档加减分缩放效果与适用场景；详细权重默认折叠，展开后可逐项“滑块 + 数值输入”微调，每项带中文说明与默认值。界面同时给出 JAV/CAT3 置信度计算公式。
      - 每张功能卡片（通用 / JAV / CAT3 / 探测与伴随文件）提供「恢复本组默认」：只把该组草稿字段填回 `rules.yaml` 默认值，仍不会自动保存，需「预览并应用」确认。
      - 页面顶部提供「快速测试文件名」：输入后约 0.4 秒自动在线防抖测试（也可点击「在线测试」或按 Enter 立即测试）；在线测试期间页面显示「正在查询 TMDB…」状态（未配置 TMDB 时显示正在识别）。过期请求自动取消，不保存设置。
      - 默认预览样本已缩减为 3 个内置样本 + 最多 1 个现有条目主文件名（最多 4 个），避免首次开启 TMDB 时等待过久；可在预览弹窗中手动增删测试文件名。单文件名 TMDB 查询最多尝试 3 个候选标题。
      - 当 JAV 与 CAT3 识别同时关闭时显示醒目提示：所有条目都会进入人工审核。
      - 保存前必须通过服务端完整规则安全校验（正则编译、命名分组、权重键、年份范围、占位符、正则会限制长度并拒绝疑似嵌套量词如 `(a+)+`）；校验失败不会写入任何设置。
      - 确认应用时，服务端会按预览样本重新计算差异摘要并写入 `operation_logs`（操作 `RECOGNITION_RULES_APPLY`），记录变化数量与变化样例。
    - **预览与应用流程**：点击「预览并应用」→ 服务端用草稿规则对默认样本（内置示例 + 现有条目主视频文件名）分类并与当前有效规则对比，返回“当前 / 应用后”的媒体类型、建议名称、决策与告警；弹窗内可编辑测试文件名并“重新生成预览”；点击“确认应用设置”后才真正落库并唤醒后台线程。取消则不保存。
    - 恢复默认：识别与规则页「恢复全部默认」同时清除运行时覆盖与 `advanced_rules`（回退到 `config.yaml` / `rules.yaml` 默认值，不影响运行模式与账号）；运行与扫描页「恢复默认」清除 scan/分类/基础列表运行时覆盖（不影响高级规则、运行模式和账号）。
    - 修改用户名：需验证当前密码；新用户名需为 3-32 位字母、数字、下划线、点或连字符，且不能与当前用户名相同；成功后旧用户名立即失效，其他会话失效，当前页保持登录。
    - 修改登录密码：校验当前密码、最小 8 位、不得与当前密码相同；成功后当前页保持登录，其他会话失效。
- 目录与规则优先级边界：
  - **扫描源目录 / 归档目标目录**（`/downloads`、`/media/CAT3`、`/media/JAV`）来自容器 bind mount，由 `.env` 的 `DOWNLOADS_DIR` / `CAT3_DIR` / `JAV_DIR` 决定；WebUI 仅只读展示容器内路径与可写状态，**不能在运行时直接改写**。需要更换时修改 `.env` 中宿主机路径后执行 `docker compose up -d --force-recreate`；更换下载挂载源后新目录会重新扫描，旧数据库条目按原路径保留。
  - **识别规则与高级规则**：WebUI 保存的规则以 SQLite 运行时覆盖（`runtime_settings`）保存，优先级高于 `/app/config/rules.yaml`（宿主机 `/vol1/1000/docker/appdata/media-organizer/config/rules.yaml`）。`rules.yaml` 仍作为基础默认值，宿主机可直接编辑后重启生效；若 WebUI 已保存覆盖，需要点「恢复默认」或在 SQLite 清除对应键才会回退到文件值。规则改动只影响之后新分析/新扫描条目，已有 `REVIEW_REQUIRED`/`DRY_RUN`/`ARCHIVED` 条目不会自动重算。
  - 安全锁定的项保持只读：`archive.never_overwrite` 恒为 `true`（绝不覆盖）、`archive.preserve_sidecars` 保留伴随文件、`review.enabled` 与路径/时区/数据库等基础设施配置不在 WebUI 实时修改。
- 忘记密码/用户名重置：停止容器后删除 `web_auth` 表记录（例如 `docker compose run --rm --no-deps media-organizer python -c "import sqlite3; c=sqlite3.connect('/app/data/organizer.sqlite3'); c.execute('DELETE FROM web_auth'); c.commit()"`），重新启动即按 `.env` 的 `WEBUI_USERNAME` / `WEBUI_PASSWORD` 重新初始化用户名和密码。
- 界面为响应式单页应用（桌面侧栏 + 移动端底部导航 / 底部抽屉），支持浅色/深色系统主题；所有静态资源内置（`/static/*`），不依赖外部 CDN。
- 安全建议：仅内网使用；如需公网访问请放在 HTTPS 反向代理后，并设置 `WEBUI_COOKIE_SECURE=1`、把 `WEBUI_BIND_ADDR` 设为 `127.0.0.1`（或仅反代可达的地址）。基础认证不包含验证码/双因素，密码请使用随机强口令。

## 6. 容器内使用审核与归档 CLI

```bash
cd /vol1/1000/docker/compose/media-organizer

# 待审核任务
docker compose exec media-organizer python -m app.cli review list

# 查看详情（任务 ID 来自 list）
docker compose exec media-organizer python -m app.cli review show 1

# 修改字段：媒体类型 / 中英文片名 / 年份 / 番号 / 目标名称
docker compose exec media-organizer python -m app.cli review edit 1 --year 2006
docker compose exec media-organizer python -m app.cli review edit 1 --type JAV --code SSNI-378
docker compose exec media-organizer python -m app.cli review edit 1 --name "自定义名称 (2006)"

# 通过：重新校验源签名与安全检查后归档（遵循 general.dry_run）
docker compose exec media-organizer python -m app.cli review approve 1

# 拒绝（不归档）
docker compose exec media-organizer python -m app.cli review reject 1 --reason "不需要"

# 手动触发一次扫描/归档（常驻进程也会自动执行）
docker compose exec media-organizer python -m app.cli scan
docker compose exec media-organizer python -m app.cli archive
```

CLI 默认读取镜像内 `/app/config/config.yaml` 与 `/app/config/rules.yaml`；由于 compose 将宿主机 `appdata/media-organizer/config` 挂载到 `/app/config`，实际操作的是持久化配置。

## 7. 备份与恢复

需要备份的内容（都不在容器层）：

- `/vol1/1000/docker/appdata/media-organizer/config/`
- `/vol1/1000/docker/appdata/media-organizer/data/organizer.sqlite3`

```bash
# 建议先停止容器以保证 SQLite 一致（或使用 sqlite3 .backup）
cd /vol1/1000/docker/compose/media-organizer
docker compose stop

tar -czf /vol1/1000/docker/media-organizer-backup-$(date +%Y%m%d).tar.gz \
  -C /vol1/1000/docker appdata/media-organizer

docker compose start
```

恢复：停止容器 → 解压覆盖 `appdata/media-organizer` → 确认目录属主为 `PUID:PGID` → `docker compose start`。`ARCHIVING` 状态的条目在下次运行时按 `media_files` 记录逐文件校验续传/清理。

修改 `rules.yaml` 或 `config.yaml` 后需注意：仓库中的 `config/` 是镜像内默认副本；实际运行以 `appdata/media-organizer/config/` 为准，升级代码不会覆盖宿主机配置。

## 8. 远程镜像与升级（GitHub Actions → GHCR）

### 8.1 镜像发布工作流

仓库内 `.github/workflows/docker.yml`：

- **触发时机**：
  - `push` 到 `main`：先跑 pytest，通过后构建并推送 `latest`、`main`、`sha-<短哈希>` 标签；
  - 推送 `v*` 标签：运行测试并推送版本标签（如 `v1.0.0`）与 `sha-<短哈希>`；
  - Pull Request：只运行测试，不推送镜像；
  - `workflow_dispatch`：支持在 GitHub Actions 页面手动重跑发布。
- **镜像地址**：`ghcr.io/314432150/media-auto-organizer`（`linux/amd64`，匹配当前 fnOS x86_64 环境）。
- **为什么不在每个分支 push 都发布**：功能分支提交会快速产生大量无用镜像标签；以 `main` 作为可部署分支、`v*` 作为正式版本即可，且每次都先通过 pytest 再构建。

### 8.2 NAS 侧 Compose

`/vol1/1000/docker/compose/media-organizer/docker-compose.yml` 已改为远程镜像：

```yaml
image: ${MEDIA_ORGANIZER_IMAGE:-ghcr.io/314432150/media-auto-organizer}:${IMAGE_TAG:-latest}
```

`.env` 中对应：

```dotenv
MEDIA_ORGANIZER_IMAGE=ghcr.io/314432150/media-auto-organizer
IMAGE_TAG=latest
```

### 8.3 拉取与部署

1. 首次发布后，到 GitHub 仓库的 Packages 设置把 `media-auto-organizer` 包改为 **Public**（或执行 `docker login ghcr.io`，使用有 `read:packages` 权限的 GitHub PAT）。
2. NAS 上执行：

```bash
cd /vol1/1000/docker/compose/media-organizer
docker compose pull
docker compose up -d
docker compose logs -f --tail=100
```

GitHub Actions 只负责测试并发布镜像，不能直接访问你的内网 NAS；如需自动部署，可后续增加 NAS 侧 Watchtower、自托管 Runner 或带 NAS SSH 凭据的部署 Job（涉及把 SSH 私钥保存为 GitHub Secrets，按需再加）。

持久化配置、数据库与日志在挂载卷中，升级镜像不会丢失。

## 9. 排障

| 现象 | 排查方向 |
|---|---|
| WebUI 无法访问 | 确认 `docker compose ps` 端口映射存在；检查 `.env` 的 `WEBUI_BIND_ADDR`/`WEBUI_HOST_PORT` 与 NAS 防火墙、反向代理配置 |
| WebUI 登录失败 / 一直 401 | 核对 `.env` 的 `WEBUI_USERNAME`/`WEBUI_PASSWORD`；修改后需 `docker compose up -d --force-recreate`；会话过期重新登录 |
| 容器启动报 `配置错误: 缺少环境变量 WEBUI_PASSWORD` | 在 `.env` 中设置 `WEBUI_PASSWORD` 后重启（compose 已用必填校验） |
| 启动即退出 | `docker compose logs`；检查 `appdata/.../config/config.yaml` 是否通过校验（缺字段/未知字段/路径非绝对路径会报 `配置错误`） |
| 日志无内容 | 确认 `/vol1/1000/docker/appdata/media-organizer/logs` 属主为 `PUID:PGID` 且容器能写；应用无法写文件时会降级输出到 stderr（`docker compose logs` 可见） |
| 扫描不到文件 | 检查 `.env` 的 `DOWNLOADS_DIR` 与 `DOWNLOADS_MODE`；确认下载文件已稳定超过 `scan.stable_seconds`（默认 300s）且扩展名在 `rules.yaml` 的 `video_extensions` 中 |
| 视频被 FFprobe 判定失败 | 确认下载完整（非临时文件）；临时文件后缀见 `rules.yaml` 的 `scan.ignore_extensions` |
| 条目停在 `ARCHIVING` | 查看 `logs/organizer.log` 的 `MOVE_ERROR` / `RECOVERY_*`；检查目标目录权限与磁盘空间；修复后下一周期自动恢复 |
| 目标目录已存在 / 同名冲突 | 自动阶段进入 `REVIEW_REQUIRED` 并生成审核任务；自动阶段不覆盖；`review approve` 人工确认后允许复用已有目标目录并覆盖同名目标文件（目录内其他文件保留，记录 `TARGET_OVERWRITE` 日志）；也可按需 `review reject` |
| 权限不足 | 调整 `.env` 的 `PUID/PGID` 与宿主机 `appdata/media-organizer`、媒体目录权限一致，通常为 `1000:1001` |
