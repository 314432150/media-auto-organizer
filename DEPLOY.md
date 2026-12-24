# Deployment Guide — Media Auto Organizer

本文件说明在 fnOS / Docker Compose 环境下的部署、运行、Dry Run 切换、升级、备份与排障流程。业务规范见 `AGENTS.md`。

## 1. 目录规划

```text
/vol1/1000/docker/
├── compose/media-organizer/
│   ├── docker-compose.yml     # 编排文件
│   └── .env                   # 编排变量（路径、UID/GID、下载目录挂载模式）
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
| `DOWNLOADS_MODE` | `ro` | 下载目录挂载模式：预览/Dry Run 保持 `ro`；正式归档前改为 `rw` |

## 3. 首次部署

```bash
cd /vol1/1000/docker/compose/media-organizer

# 1) 校验编排与变量
docker compose config

# 2) 构建镜像（Python 3.12 + ffmpeg/ffprobe）
docker compose build

# 3) 启动（默认 Dry Run，下载目录只读）
docker compose up -d

# 4) 查看状态与日志
docker compose ps
docker compose logs -f --tail=100
```

验证持久化文件：

```bash
ls -l /vol1/1000/docker/appdata/media-organizer/data/organizer.sqlite3
tail -n 50 /vol1/1000/docker/appdata/media-organizer/logs/organizer.log
```

容器安全设置（编排已固定）：

- 不使用 `privileged`，不开放任何端口，不连接 Jellyfin API。
- 根文件系统 `read_only: true`，仅 `/tmp` 为 tmpfs。
- `no-new-privileges:true`，以非 root（`PUID:PGID`）运行。
- `restart: unless-stopped`，`init: true`，`stop_grace_period: 60s`（收到 SIGTERM 会完成当前周期后退出）。
- 配置目录 `/app/config` 只读挂载，数据与日志目录可写挂载。

## 4. Dry Run 与正式归档切换

初始配置 `general.dry_run: true` + `.env` 中 `DOWNLOADS_MODE=ro`：只扫描、识别并写入计划路径与 SHA-256，**不移动文件**，条目状态为 `DRY_RUN`。

确认 Dry Run 结果（`media_items`、`review_tasks`、日志）无误后切换到正式归档：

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

- 只改 `dry_run: false` 但下载目录仍是 `ro` 时，移动会失败并保留源文件、记录 `MOVE_ERROR`，条目停在 `ARCHIVING` 待恢复；恢复挂载后会自动续传或按校验结果处理。
- 切回预览：`dry_run: true` 且 `DOWNLOADS_MODE=ro` 后 `docker compose up -d --force-recreate`。
- 正式归档前建议先做一次**备份**（见第 6 节）。

## 5. 容器内使用审核与归档 CLI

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

## 6. 备份与恢复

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

## 7. 升级代码/镜像

```bash
cd /vol1/1000/home/fishme/projects/media-auto-organizer
git pull

cd /vol1/1000/docker/compose/media-organizer
docker compose build
docker compose up -d
docker compose logs -f --tail=100
```

持久化配置、数据库与日志在挂载卷中，升级不会丢失。

## 8. 排障

| 现象 | 排查方向 |
|---|---|
| 启动即退出 | `docker compose logs`；检查 `appdata/.../config/config.yaml` 是否通过校验（缺字段/未知字段/路径非绝对路径会报 `配置错误`） |
| 日志无内容 | 确认 `/vol1/1000/docker/appdata/media-organizer/logs` 属主为 `PUID:PGID` 且容器能写；应用无法写文件时会降级输出到 stderr（`docker compose logs` 可见） |
| 扫描不到文件 | 检查 `.env` 的 `DOWNLOADS_DIR` 与 `DOWNLOADS_MODE`；确认下载文件已稳定超过 `scan.stable_seconds`（默认 300s）且扩展名在 `rules.yaml` 的 `video_extensions` 中 |
| 视频被 FFprobe 判定失败 | 确认下载完整（非临时文件）；临时文件后缀见 `rules.yaml` 的 `scan.ignore_extensions` |
| 条目停在 `ARCHIVING` | 查看 `logs/organizer.log` 的 `MOVE_ERROR` / `RECOVERY_*`；检查目标目录权限与磁盘空间；修复后下一周期自动恢复 |
| 目标目录已存在 / 同名冲突 | 条目进入 `REVIEW_REQUIRED` 并生成审核任务；不会覆盖，按需人工处理后用 `review approve` 或 `review reject` |
| 权限不足 | 调整 `.env` 的 `PUID/PGID` 与宿主机 `appdata/media-organizer`、媒体目录权限一致，通常为 `1000:1001` |
