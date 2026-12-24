# Media Auto Organizer

部署在 fnOS NAS（Docker Compose）上的媒体自动归档系统：扫描统一下载目录，识别 CAT3 与 JAV 视频并清洗文件名，归档到 Jellyfin 对应的媒体库。

当前进度：**Phase 1（基础识别）与 Phase 2（扫描 / 稳定性检测 / FFprobe / 目录分析 / SQLite 状态记录）已完成**。Phase 3+（文件移动归档、人工审核 CLI、Docker 部署等）尚未实现。详细规范见 `AGENTS.md`。

> Phase 2 仍然**只读文件系统**：只扫描、识别并写入 SQLite，不移动、重命名或删除任何媒体文件。

## 已实现能力

- 配置与规则加载、严格校验（缺字段/未知字段/越界值直接报错）。
- JAV 番号识别、CAT3 中英文标题/年份识别、发行标签清理、证据化置信度。
- 分类决策：JAV 优先于 CAT3；置信度 ≥ 阈值且字段完整为 `AUTO_CANDIDATE`，否则 `REVIEW_REQUIRED`。
- **定时扫描**：扫描 `paths.download` 第一层；忽略隐藏项与临时后缀（`rules.yaml` 的 `scan` 段可配置）。
- **稳定性检测**：对文件/目录计算递归签名（相对路径 + 大小 + mtime），签名在 `scan.stable_seconds` 内不变并再次复核后才进入分析；源内容变化会重置等待。
- **FFprobe**：确认真实视频流；未安装/执行失败会记录 `FAILED`，无有效视频流的目录进入人工审核。
- **目录分析**：区分单视频文件、单视频目录（保留 srt/ass/图片/nfo 等伴随文件）、多视频目录（同一片名或多片混合，均进入人工审核，不做合并）。
- **SQLite 状态记录**：`media_items` / `media_files` / `review_tasks` / `operation_logs` 四张表；含状态机校验、操作日志、`ANALYZING` 中断恢复与重分析幂等。
- CLI `analyze`：展示识别结果；CLI `scan`：执行一次完整扫描流程；`python -m app.main`：按 `scan.interval_seconds` 定时循环扫描。

## CAT3 命名规则

| 情况 | 标准名称（目录名 = 视频文件基名） |
|---|---|
| 有中文名 + 年份 | `中文片名 (年份)`，例如 `戏梦巴黎 (2003)`；英文名保留在识别结果与数据库字段中，不进入名称 |
| 无中文名 + 英文名可靠 + 年份 | `English Title (Year)`，例如 `The Dreamers (2003)` |
| 缺年份 / 清洗有歧义 / 仅英文但不可靠 | 不生成正式名称（`cleaned_title` 为空），进入人工审核 |

实际文件名为基名加原始扩展名；目录名与基名一致。不得编造年份或翻译片名。

## 扫描与状态机（Phase 2）

流程：`下载目录第一层条目 → 忽略隐藏/临时文件 → 递归签名 → 等待稳定并复核 → FFprobe 确认视频流 → 目录分析 + 分类 → 写入 SQLite`。

状态：`DISCOVERED → STABILIZING → READY → ANALYZING → CLASSIFIED`，异常分支为 `REVIEW_REQUIRED` / `FAILED`（Phase 3 才会进入 `ARCHIVING → ARCHIVED` / `DRY_RUN` / `DUPLICATE`）。

- `CLASSIFIED`：单视频且分类置信度达标、无未解决告警（`media_files` 已记录主视频与伴随文件）。
- `REVIEW_REQUIRED`：低置信、缺年份/告警、多视频目录、无有效视频流、FFprobe 部分失败等；同时在 `review_tasks` 写入 `PENDING` 任务。
- `FAILED`：源路径消失、FFprobe 不可用或计算/分析异常。
- 数据库已建表但 Phase 2 不写入 `target_path` / `sha256`（待 Phase 3 归档时填充）。

## 目录结构

```text
.
├── AGENTS.md
├── README.md
├── requirements.txt / requirements-dev.txt
├── config/
│   ├── config.yaml          # 主配置
│   └── rules.yaml           # 识别规则、扫描忽略项、ffprobe、命名模板
├── app/
│   ├── cli.py               # python -m app.cli analyze|scan
│   ├── main.py              # python -m app.main 常驻定时扫描
│   ├── config.py / models.py
│   ├── recognizers/{jav,cat3,classifier}.py
│   ├── scanner/{signature,scanner}.py
│   ├── analyzer/{ffprobe,analyzer}.py
│   ├── database/{schema,repository}.py
│   └── utils/{text,files}.py
└── tests/
    ├── conftest.py
    ├── test_jav.py / test_cat3.py / test_classifier.py / test_config.py
    ├── test_ffprobe.py / test_analyzer.py / test_database.py
    ├── test_scanner.py / test_cli_scan.py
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

# 执行一次扫描（写 SQLite，不移动文件）
.venv/bin/python -m app.cli scan --config config/config.yaml --rules config/rules.yaml

# 常驻定时扫描（按 scan.interval_seconds 循环）
.venv/bin/python -m app.main --config config/config.yaml --rules config/rules.yaml
# 仅运行若干轮后退出（便于调试）
.venv/bin/python -m app.main --config config/config.yaml --rules config/rules.yaml --cycles 2
```

说明：默认 `config.yaml` 中路径是容器内路径（`/downloads`、`/app/data/...`），本机调试时请复制一份配置并改为本地绝对路径；`analyze`/`scan` 均支持 `--json`。
