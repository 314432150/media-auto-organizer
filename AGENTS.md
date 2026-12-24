# Media Auto Organizer — AGENTS.md

**项目名称：** Media Auto Organizer  
**项目类型：** Python Docker 媒体自动归档系统  
**部署环境：** fnOS / Docker Compose  
**Python：** 3.12+  
**时区：** Asia/Shanghai

本文档是 AI Agent 的项目开发规范。开发前必须完整阅读，并遵守其中的数据安全、架构和验收要求。

---

# 1. 项目目标

开发一个部署在 fnOS NAS 上的自动媒体归档程序。

程序监控统一下载目录，自动识别 CAT3 和 JAV 视频，清洗文件名，将视频及其相关文件整理到 Jellyfin 对应媒体库。

两种媒体的识别策略：

- CAT3：识别中文片名、英文片名、年份；有中文名时按 `中文片名 (年份)` 命名，没有中文名但英文名可靠时按 `English Title (Year)` 命名，英文名同时保留在识别结果中。
- JAV：识别番号，统一使用标准番号命名。

下载内容可能是：
- 单个视频文件。
- 包含一个视频及字幕、封面等文件的目录。
- 包含多个视频的目录。
- 同一影片的不同版本或分段。
- 多部不同影片混合的目录。

系统必须自动分析文件和目录结构，不能要求用户预先分类。

核心原则：**自动化优先，但文件安全优先于自动化。**

# 2. 实际 NAS 目录结构

根据用户现有目录组织，采用以下结构。

## 2.1 媒体目录

媒体根目录暂按 `/vol2/1000/media` 配置，实际部署前核实。

```text
media/
├── CAT3/
│   └── 各影片目录
│
├── JAV/
│   └── 各番号目录
│
└── downloads/
    └── 待归档下载内容
```

说明：

- `downloads` 是统一下载收件箱。
- 不在 downloads 下建立 CAT3、JAV 分类目录。
- CAT3、JAV 是 Jellyfin 独立媒体库。
- 归档程序不得修改 Jellyfin 媒体库以外的内容。

## 2.2 Docker 管理目录

用户现有 Docker 根目录：

`/vol1/1000/docker`

采用以下项目组织方式：

```text
/vol1/1000/docker/
│
├── compose/
│   └── media-organizer/
│       └── compose.yaml
│
└── appdata/
    └── media-organizer/
        ├── config/
        │   ├── config.yaml
        │   └── rules.yaml
        │
        ├── data/
        │   └── organizer.sqlite3
        │
        └── logs/
            └── organizer.log
```

约束：

- Compose 文件放在 `docker/compose/media-organizer/`。
- 配置、数据库、日志放在 `docker/appdata/media-organizer/`。
- 不允许将持久化数据写入容器内部临时目录。
- 不允许把媒体文件放入 appdata。
- 所有宿主机路径必须配置化。

# 3. CAT3 标准命名规范

这是项目的重要业务规则。

## 3.1 命名格式

有中文名时：

```text
中文片名 (年份)
```

没有中文名、但英文名可靠时：

```text
English Title (Year)
```

格式要求：

- 片名与年份之间使用一个半角空格，年份使用半角括号 `( )` 包裹。
- 英文标题内部保留正常空格，不得把所有空格替换为句点。
- 实际视频文件名为「基名 + 保持原始格式的扩展名」，影片目录名与视频文件基名一致。

示例：

```text
戏梦巴黎 (2003)
The Dreamers (2003)
银饰 (2005)
监禁姐妹教师 (2006)
```

## 3.2 中文名与英文名的处理

1. 同时识别到中文名和英文名时，最终名称只使用中文名；英文名仍保留在识别结果与数据库字段中。
2. 只有中文名时，仅使用中文名。
3. 没有中文名时，只有在英文名可靠且年份明确时才使用英文名作为最终名称。
4. 英文名内部的单词空格保留。
5. 不得为了统一格式而编造缺失的中文名或英文名。
6. 不得擅自翻译影片名称。

## 3.3 年份处理

- 年份放在名称末尾，使用半角括号包裹：`(年份)`。
- 只能使用文件名、目录名或可靠元数据中实际识别出的年份。
- 不得根据影片印象猜测年份。
- 无法确认年份时进入人工审核，不生成正式名称（`cleaned_title` 为空）。
- 不得生成 `年份待确认` 这样的虚构年份作为正式媒体目录名称。

## 3.4 CAT3 样本

输入：

```text
[戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT
```

预期：

```text
戏梦巴黎 (2003)/
└── 戏梦巴黎 (2003).mkv
```

输入：

```text
性愛三部曲~愛神 Eros [中文字幕]
```

预期：
- 识别中文名称：愛神。
- 识别英文名称：Eros。
- 年份未识别，不得猜测，不生成正式名称（`cleaned_title` 为空）。
- 进入人工审核，待补充年份。

输入：

```text
银饰[完整未删节]Silver.Ornaments.Uncut.2005
```

预期：

```text
银饰 (2005)
```

输入：

```text
监禁姐妹教师.Confinement.Sister.Teachers.2006.HD720P.H264.AAC.Japanese.CHS
```

预期：

```text
监禁姐妹教师 (2006)
```

输入（仅英文名）：

```text
The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT
```

预期：

```text
The Dreamers (2003)
```

## 3.5 CAT3 清洗算法要求

采用分阶段识别，不得简单删除所有英文或所有英文句点。

推荐流程：

1. 保存原始文件名。
2. 提取年份。
3. 识别中文片名候选。
4. 识别英文片名候选。
5. 识别中英文之间的分隔符。
6. 识别并清理明确的发行标签。
7. 清理分辨率、编码、字幕和发布组信息。
8. 生成标准名称。
9. 评估识别置信度。

常见发行标签：

```text
2160p
1080p
720p
480p
BluRay
BDRip
BRRip
WEB-DL
WEBRip
HDTV
UNCUT
H264
H265
X264
X265
HEVC
AV1
AAC
AC3
DTS
10bit
CMCT
CHS
CHT
Japanese
Chinese
中文字幕
完整未删节
```

必须注意：

- `UNCUT`、`HD` 等词有可能是片名组成部分。
- 不得使用无条件子字符串删除。
- 必须根据词边界、上下文和标题结构判断。
- 清洗失败时保留原始名称、不生成正式名称并进入人工审核。

识别结果必须包含：

```text
original_name
chinese_title
english_title
year
release_tags
cleaned_title
confidence
warnings
evidence
```

---

# 4. JAV 番号识别

## 4.1 识别样本

| 输入 | 标准番号 |
|---|---|
| SSNI-378-UC | SSNI-378 |
| hmn-204ch | HMN-204 |
| mide-832ch | MIDE-832 |
| JUY-723-C | JUY-723 |
| jn899.vip_SSNI-841 | SSNI-841 |

## 4.2 识别规则

- 不区分大小写。
- 标准番号统一大写。
- 支持番号前后存在无关文本。
- 支持常见连字符和下划线格式。
- 过滤 UC、CH、C 等附加标记。
- 优先识别番号，不以文件扩展名或普通字母数字组合推断类型。
- JAV 识别优先级高于 CAT3。

应使用可配置正则和多层校验，避免误识别。

识别结果包含：

```text
media_type
media_code
original_name
confidence
evidence
warnings
```

# 5. 统一归档目录

## 5.1 CAT3

```text
CAT3/
├── 戏梦巴黎 (2003)/
│   └── 戏梦巴黎 (2003).mkv
│
├── 银饰 (2005)/
│   └── 银饰 (2005).mp4
│
└── 监禁姐妹教师 (2006)/
    └── 监禁姐妹教师 (2006).mkv
```

## 5.2 JAV

```text
JAV/
├── SSNI-378/
│   └── SSNI-378.mp4
│
├── HMN-204/
│   ├── HMN-204.mp4
│   └── HMN-204.srt
│
└── MIDE-832/
    └── MIDE-832.mp4
```

原则：

- 一个影片对应一个独立目录。
- 目录名称与主视频名称一致。
- 视频扩展名保持原始格式。
- 伴随文件必须保留。
- 字幕与主视频同名时允许同步标准化。
- 不同版本不得互相覆盖。
- 无法确认影片身份时不允许自动合并。

# 6. 文件扫描和稳定性检测

采用定时扫描。

默认：

```yaml
scan:
  interval_seconds: 60
  stable_seconds: 300
```

流程：

1. 扫描 downloads 第一层。
2. 排除隐藏文件和临时文件。
3. 计算文件及目录递归签名。
4. 记录文件大小、修改时间。
5. 等待文件稳定。
6. 再次计算签名。
7. 确认稳定后开始识别。

默认忽略：

```text
.part
.!qB
.crdownload
.tmp
.torrent
.aria2
```

目录必须递归分析。

没有视频文件的目录不得归档。

视频扩展名必须可配置，并通过 FFprobe 确认真实视频流。

# 7. 视频目录分析

## 7.1 单视频文件

输入：

```text
downloads/SSNI-378-UC.mp4
```

输出：

```text
JAV/SSNI-378/SSNI-378.mp4
```

## 7.2 单视频目录

输入：

```text
downloads/hmn-204ch/
├── hmn-204ch.mp4
├── hmn-204ch.srt
└── poster.jpg
```

输出：

```text
JAV/HMN-204/
├── HMN-204.mp4
├── HMN-204.srt
└── poster.jpg
```

保留目录内其他伴随文件和相对结构。

## 7.3 多视频目录

分析：

- 同一影片不同画质。
- 同一影片不同版本。
- 同一影片多个分段。
- 多部不同影片。
- 无法确定的混合内容。

不能把多个视频简单合并。

只有在影片身份和文件关联明确时才能自动处理。

无法确认时进入人工审核。

# 8. 置信度和分类决策

默认自动归档阈值：

```yaml
classification:
  auto_archive_threshold: 0.85
```

规则：

| 置信度 | 操作 |
|---|---|
| ≥ 0.85 | 进入自动归档安全检查 |
| 0.60～0.84 | 人工审核 |
| < 0.60 | 人工审核 |

即使置信度达到阈值，以下情况也必须人工审核：

- 目标目录已存在。
- 文件身份冲突。
- 同一目录存在不同影片。
- 年份存在矛盾。
- 影片命名不完整。
- 伴随文件关系不明确。
- 文件操作校验失败。

置信度必须由实际识别证据计算，禁止人为统一赋高分。

# 9. 重复检测与文件安全

采用 SHA-256 检测内容重复。

归档前检查：

1. 目标目录是否存在。
2. 目标文件是否存在。
3. 文件大小是否相同。
4. 必要时计算 SHA-256。
5. 是否存在同名不同内容的冲突。

绝不允许静默覆盖。

文件移动：

- 同文件系统优先使用原子重命名。
- 跨文件系统采用复制、校验、删除源文件。
- SHA-256 校验失败时保留源文件。
- 操作失败时记录日志和异常状态。
- 支持进程中断后恢复。

任何情况下不得在目标内容尚未验证完整时删除源文件。

# 10. 数据库

使用 SQLite。

至少建立：

## media_items

```text
id
source_path
source_signature
media_type
original_name
cleaned_title
chinese_title
english_title
year
media_code
confidence
status
target_path
created_at
updated_at
error_message
```

## media_files

```text
id
media_item_id
source_path
target_path
file_size
sha256
file_type
is_primary
```

## review_tasks

```text
id
media_item_id
reason
suggested_type
suggested_title
suggested_target
status
created_at
resolved_at
```

## operation_logs

```text
id
media_item_id
operation
source_path
target_path
result
error_message
created_at
```

状态机：

```text
DISCOVERED
STABILIZING
READY
ANALYZING
CLASSIFIED
ARCHIVING
ARCHIVED
```

异常状态：

```text
REVIEW_REQUIRED
FAILED
DUPLICATE
DRY_RUN
```

状态转换必须可追踪、可恢复、幂等。

数据库更新和文件操作之间必须设计恢复机制，不能假设 SQLite 事务能够自动回滚文件系统操作。

# 11. 人工审核

第一阶段采用 CLI，不强制开发 Web UI。

命令接口：

```bash
python -m app.cli review list
python -m app.cli review show <id>
python -m app.cli review edit <id>
python -m app.cli review approve <id>
python -m app.cli review reject <id>
python -m app.cli scan
```

人工审核可以修改：

- 媒体类型。
- 中文片名。
- 英文片名。
- 年份。
- JAV 番号。
- 目标名称。

确认前重新检查源文件签名和目标目录，禁止因人工确认而绕过安全检查。

# 12. 配置文件

所有业务参数集中在 YAML 中。

示例：

```yaml
general:
  timezone: Asia/Shanghai
  dry_run: true

paths:
  download: /downloads
  cat3: /media/CAT3
  jav: /media/JAV
  database: /app/data/organizer.sqlite3
  logs: /app/logs

scan:
  interval_seconds: 60
  stable_seconds: 300

classification:
  auto_archive_threshold: 0.85
  jav_enabled: true
  cat3_enabled: true

archive:
  never_overwrite: true
  verify_sha256: true
  preserve_sidecars: true

review:
  enabled: true
```

配置启动时必须校验。

不能使用危险默认值掩盖配置错误。

# 13. 项目代码结构

```text
media-organizer/
├── compose.yaml
├── Dockerfile
├── requirements.txt
├── README.md
├── AGENTS.md
│
├── app/
│   ├── main.py
│   ├── cli.py
│   ├── scanner/
│   ├── recognizers/
│   │   ├── jav.py
│   │   ├── cat3.py
│   │   └── classifier.py
│   ├── analyzer/
│   ├── archive/
│   ├── database/
│   └── utils/
│
└── tests/
    ├── fixtures/
    ├── test_jav.py
    ├── test_cat3.py
    ├── test_classifier.py
    ├── test_grouping.py
    ├── test_archive.py
    └── test_recovery.py
```

代码模块必须职责单一。

识别器不得直接执行文件移动。

所有文件操作统一由归档模块执行。

# 14. Docker 部署

Compose 项目位置：

`/vol1/1000/docker/compose/media-organizer/compose.yaml`

持久化数据位置：

`/vol1/1000/docker/appdata/media-organizer/`

建议挂载：

```yaml
volumes:
  - /vol2/1000/media/downloads:/downloads:ro
  - /vol2/1000/media/CAT3:/media/CAT3
  - /vol2/1000/media/JAV:/media/JAV
  - /vol1/1000/docker/appdata/media-organizer/config:/app/config:ro
  - /vol1/1000/docker/appdata/media-organizer/data:/app/data
  - /vol1/1000/docker/appdata/media-organizer/logs:/app/logs
```

正式归档模式下，downloads 必须切换为可写挂载。

部署要求：

- 不使用 privileged。
- 不开放网络端口。
- 不需要连接 Jellyfin API。
- 不需要独立数据库容器。
- 配置、数据库和日志必须持久化。
- 支持容器自动重启。
- 默认 Dry Run。
- 预览模式应尽可能使用只读下载目录。

# 15. 自动化测试

必须使用 pytest。

JAV 测试样本：

```text
SSNI-378-UC
hmn-204ch
mide-832ch
JUY-723-C
jn899.vip_SSNI-841
```

CAT3 测试样本：

```text
[戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT

性愛三部曲~愛神 Eros [中文字幕]

银饰[完整未删节]Silver.Ornaments.Uncut.2005

监禁姐妹教师.Confinement.Sister.Teachers.2006.HD720P.H264.AAC.Japanese.CHS

The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT
```

CAT3 必须额外测试：

- 中英文标题同时存在（最终名称只使用中文名）。
- 只有中文标题。
- 只有英文标题（输出 `English Title (Year)`）。
- 缺少年份（不生成正式名称）。
- 年份提取错误。
- 英文标题内部空格。
- 片名包含发行关键词。
- 中英文标题顺序异常。
- 多个年份候选。
- 仅英文名不可靠时不生成正式名称。
- 名称格式为 `片名 (年份)`，名称与 `(` 之间恰好一个半角空格。

文件系统测试：

- 单个视频。
- 单视频目录。
- 字幕及封面保留。
- 多视频不同版本。
- 多部影片混合。
- 重名。
- 内容重复。
- 下载中断。
- 跨文件系统复制。
- 移动中程序退出。
- Docker 重启恢复。

测试必须使用临时目录，不得使用真实媒体库。

# 16. 开发阶段

## Phase 1：基础识别

- 项目骨架。
- 配置加载。
- JAV 番号识别。
- CAT3 中英文名称识别。
- 年份提取。
- 清洗算法。
- 置信度。
- 单元测试。

特别要求：先保证 CAT3 中英文标题正确保留，不能为了得到格式统一的名称而牺牲标题准确性。

## Phase 2：文件扫描

- 定时扫描。
- 文件稳定性检测。
- FFprobe。
- 目录分析。
- SQLite 状态记录。

## Phase 3：归档引擎

- 单视频归档。
- 单视频目录归档。
- 伴随文件处理。
- 多视频分组。
- 去重。
- 冲突保护。
- Dry Run。

## Phase 4：人工审核

- CLI 审核。
- 修改命名。
- 修改分类。
- 人工确认。
- 安全归档。

## Phase 5：Docker 部署

- Compose。
- 数据持久化。
- 日志。
- 异常恢复。
- 部署文档。

## Phase 6：扩展

- Web 审核界面。
- 外部元数据匹配。
- 下载器 API。
- 更完善的多视频拆分。
- Jellyfin 扫描通知。

# 17. AI Agent 开发约束

1. 开发前检查现有项目文件。
2. 不得无理由覆盖已有代码。
3. 严格遵循本规范。
4. 分阶段实现。
5. 每阶段完成必须运行测试。
6. 不得为了通过测试而降低识别准确性。
7. 不得强制归类低置信度内容。
8. 不得在识别模块中执行文件操作。
9. 不得静默覆盖或删除文件。
10. 文件操作必须可追踪、可恢复。
11. 所有重要规则尽量配置化。
12. 新增功能必须同步增加测试和文档。
13. 默认 Dry Run。
14. 不得直接对真实媒体目录执行未验证的批量操作。

# 18. 最终验收标准

- [ ] fnOS Docker 正常部署。
- [ ] 自动扫描 downloads。
- [ ] 正确判断下载完成。
- [ ] JAV 番号识别准确。
- [ ] CAT3 中文名称识别准确。
- [ ] CAT3 英文名称识别并保留在识别结果中。
- [ ] CAT3 名称按 `中文片名 (年份)` 或 `English Title (Year)` 生成。
- [ ] CAT3 年份正确提取。
- [ ] 单文件自动建立影片目录。
- [ ] 单视频目录正确归档。
- [ ] 字幕、封面和 NFO 保留。
- [ ] 多视频目录正确分析。
- [ ] 重名和重复文件检测。
- [ ] 低置信度人工审核。
- [ ] CLI 审核可用。
- [ ] Dry Run 可用。
- [ ] 跨文件系统安全移动。
- [ ] 不覆盖、不丢失原始文件。
- [ ] Docker 重启后能够恢复。
- [ ] SQLite 数据持久化。
- [ ] 自动化测试通过。
- [ ] 部署文档完整。

# 19. 首次开发任务

AI Agent 不得一次性实现全部功能。

首先：

1. 检查项目目录和现有文件。
2. 阅读本 AGENTS.md。
3. 输出整体技术架构。
4. 输出模块依赖关系。
5. 分析 CAT3 中英文标题识别的技术难点。
6. 制定分阶段开发计划。
7. 先实现 Phase 1。
8. 为全部给定样本建立自动化测试。
9. 展示原始文件名、识别出的中文名、英文名、年份、最终名称和置信度。
10. 提交测试结果及未解决问题。

Phase 1 完成后等待用户确认，再进入 Phase 2。

**最终目标：构建一个可靠、可恢复、可扩展的 NAS 媒体自动归档系统，而不是简单的批量重命名脚本。**
