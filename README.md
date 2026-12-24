# Media Auto Organizer

部署在 fnOS NAS（Docker Compose）上的媒体自动归档系统：扫描统一下载目录，识别 CAT3 与 JAV 视频并清洗文件名，归档到 Jellyfin 对应的媒体库。

当前进度：**Phase 1（基础识别）已完成**。Phase 2+（扫描、FFprobe、SQLite、归档引擎、人工审核、Docker 部署）尚未实现。详细规范见 `AGENTS.md`。

## Phase 1 能力

- YAML 配置与规则加载、严格校验（缺字段/未知字段/越界值直接报错）。
- JAV 番号识别：忽略大小写、过滤 `UC/CH/C` 等附加标记、识别前后干扰文本，输出大写标准番号。
- CAT3 标题识别：分别抽取中文片名、英文片名、年份，清理发行标签与括号噪声，按证据计算置信度。
- 分类决策：JAV 优先于 CAT3；置信度 ≥ 阈值且字段完整为 `AUTO_CANDIDATE`，否则 `REVIEW_REQUIRED`。
- CLI `analyze`：展示原始名称、类型、中文名、英文名、年份、标准名称、置信度、决策与告警。**只做识别，不读写任何媒体文件。**

## CAT3 命名规则

| 情况 | 标准名称（目录名 = 视频文件基名） |
|---|---|
| 有中文名 + 年份 | `中文片名 (年份)`，例如 `戏梦巴黎 (2003)`；英文名保留在识别结果与数据库字段中，不进入名称 |
| 无中文名 + 英文名可靠 + 年份 | `English Title (Year)`，例如 `The Dreamers (2003)` |
| 缺年份 / 清洗有歧义 / 仅英文但不可靠 | 不生成正式名称（`cleaned_title` 为空），进入人工审核 |

实际文件名为基名加原始扩展名；目录名与基名一致。不得编造年份或翻译片名。

## 目录结构（Phase 1）

```text
.
├── AGENTS.md
├── README.md
├── requirements.txt / requirements-dev.txt
├── config/
│   ├── config.yaml          # 主配置
│   └── rules.yaml           # 识别规则与权重
├── app/
│   ├── cli.py               # python -m app.cli analyze ...
│   ├── config.py            # 配置加载与校验
│   ├── models.py            # 数据结构与枚举
│   ├── recognizers/
│   │   ├── jav.py
│   │   ├── cat3.py
│   │   └── classifier.py
│   └── utils/
│       └── text.py
└── tests/
    ├── conftest.py
    ├── test_jav.py
    ├── test_cat3.py
    ├── test_classifier.py
    └── test_config.py
```

## 本地运行

需要 Python 3.11+（部署目标为 3.12+）。

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt

# 运行测试
.venv/bin/python -m pytest -q

# 识别示例（仅纯文本识别，不触碰文件系统）
.venv/bin/python -m app.cli analyze \
  'SSNI-378-UC' \
  '[戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT' \
  '性愛三部曲~愛神 Eros [中文字幕]' \
  '银饰[完整未删节]Silver.Ornaments.Uncut.2005' \
  '监禁姐妹教师.Confinement.Sister.Teachers.2006.HD720P.H264.AAC.Japanese.CHS' \
  'The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT'
```

默认读取 `config/config.yaml` 与 `config/rules.yaml`，可用 `--config`、`--rules` 指定其他路径，`--json` 输出 JSON。
