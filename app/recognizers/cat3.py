"""CAT3 标题识别：中文片名、英文片名、年份提取与清洗。

输出命名规则（目录名与视频文件基名共用）：
- 有中文名：``中文片名 (年份)``
- 无中文名且英文名可靠：``English Title (Year)``
- 缺年份 / 年份有歧义 / 仅英文但存在未解决告警：不生成正式名称（None）

识别器只做纯文本处理，不做任何文件系统操作。
"""

from __future__ import annotations

import re
from typing import Optional

from ..config import Cat3Rules, Rules
from ..models import Cat3Recognition, MediaType
from ..utils.text import (
    HAN_RUN_RE,
    normalize_text,
    sanitize_filename_component,
    strip_known_extension,
    tokenize_segments,
)

_WORD_RE = re.compile(
    rf"{HAN_RUN_RE.pattern}(?:\d{{1,2}}(?![0-9]))?|[A-Za-z][A-Za-z0-9'&]*(?:-[A-Za-z0-9'&]+)*"
)
_YEAR_RE = re.compile(r"^\d{4}$")

# 内置标签与结构规则：属于识别器默认知识，不再作为 rules.yaml / WebUI 配置项暴露。
# 用户额外需要的站点名/特供版等噪声词统一通过运行时的“噪声/标签词”列表补充。
_BUILTIN_RELEASE_TAGS: tuple[str, ...] = (
    "2160p",
    "1080p",
    "1080i",
    "720p",
    "480p",
    "BluRay",
    "BDRip",
    "BRRip",
    "DVD",
    "DVDRip",
    "WEB-DL",
    "WEBRip",
    "HDTV",
    "UNCUT",
    "H264",
    "H265",
    "X264",
    "X265",
    "HEVC",
    "AV1",
    "AAC",
    "AC3",
    "DTS",
    "10bit",
    "CMCT",
    "CHS",
    "CHT",
    "Japanese",
    "Chinese",
    "Mandarin",
    "Cantonese",
    "French",
    "Korean",
    "English",
    "国语",
    "粤语",
    "中文字幕",
    "完整未删节",
)

_BUILTIN_TAG_PATTERNS: tuple[str, ...] = (
    r"^(?:hd|fhd|uhd)?(?:2160|1080|720|480)[pi]$",
    r"^[xh]26[45]$",
    r"^[0-9]{1,2}bit$",
    r"^(?:bluray|bdrip|brrip|webrip|web-dl|hdtv|remux|dvdrip)$",
)

_BUILTIN_AMBIGUOUS_TAGS: tuple[str, ...] = (
    "UNCUT",
    "HD",
    "UHD",
    "HDR",
    "Japanese",
    "Chinese",
    "Mandarin",
    "Cantonese",
    "French",
    "Korean",
    "English",
)

_BUILTIN_BRACKET_TAGS: tuple[str, ...] = (
    "中文字幕",
    "中文",
    "中字",
    "简繁字幕",
    "双语字幕",
    "完整未删节",
    "未删减",
    "完整版",
    "无码",
    "无修正",
    "高清",
    "蓝光",
    "纯净版",
)

_BUILTIN_SERIES_KEYWORDS: tuple[str, ...] = (
    "三部曲",
    "二部曲",
    "四部曲",
    "系列",
    "合集",
    "全集",
)

_BUILTIN_SERIES_SEPARATORS: tuple[str, ...] = ("~",)


class _TagMatcher:
    """基于内置规则 + 额外噪声词的标签匹配（整体匹配 + 词边界）。"""

    def __init__(self, rules: Cat3Rules) -> None:
        extra = tuple(getattr(rules, "extra_noise_words", ()) or ())
        normalized_extra = [
            normalize_text(tag).strip().lower() for tag in extra if normalize_text(tag).strip()
        ]
        self._tags = {
            normalize_text(tag).strip().lower()
            for tag in (*_BUILTIN_RELEASE_TAGS, *normalized_extra)
        }
        self._ambiguous = {
            normalize_text(tag).strip().lower() for tag in _BUILTIN_AMBIGUOUS_TAGS
        }
        self._bracket = {
            normalize_text(tag).strip().lower() for tag in _BUILTIN_BRACKET_TAGS
        } | self._tags
        self._patterns = [
            re.compile(pattern, re.IGNORECASE) for pattern in _BUILTIN_TAG_PATTERNS
        ]

    def is_ambiguous(self, token: str) -> bool:
        return normalize_text(token).strip().lower() in self._ambiguous

    def _is_single(self, token: str) -> bool:
        norm = normalize_text(token).strip().lower()
        if not norm:
            return False
        if norm in self._tags:
            return True
        return any(pattern.fullmatch(norm) for pattern in self._patterns)

    def match_token(self, token: str) -> Optional[list[str]]:
        norm = normalize_text(token).strip()
        if not norm:
            return None
        if self._is_single(norm):
            return [norm.lower()]
        parts = [part for part in re.split(r"[-/]", norm) if part]
        if len(parts) > 1 and all(
            self._is_single(part) and not self.is_ambiguous(part) for part in parts
        ):
            return [part.lower() for part in parts]
        return None

    def match_words(self, text: str) -> Optional[list[str]]:
        words = text.split()
        if not words:
            return None
        collected: list[str] = []
        for word in words:
            tags = self.match_token(word)
            if tags is None:
                return None
            collected.extend(tags)
        return collected

    def is_bracket_tag(self, content: str) -> bool:
        norm = normalize_text(content).strip().lower()
        if not norm:
            return False
        if norm in self._bracket:
            return True
        return self.match_token(content) is not None


def _is_year(text: str, rules: Cat3Rules) -> bool:
    if not _YEAR_RE.match(text):
        return False
    value = int(text)
    return rules.year_min <= value <= rules.year_max


def _extract_units(segment: str) -> list[tuple[str, str]]:
    """从片段中按出现顺序抽取 (zh|en, 文本) 单元。"""

    units: list[tuple[str, str]] = []
    for match in _WORD_RE.finditer(segment):
        piece = match.group(0)
        kind = "zh" if HAN_RUN_RE.match(piece) else "en"
        units.append((kind, piece))
    return units


def recognize_cat3(name: str, rules: Rules) -> Cat3Recognition:
    original_name = name
    cat3_rules = rules.cat3
    matcher = _TagMatcher(cat3_rules)
    weights = dict(cat3_rules.weights)

    normalized = normalize_text(name)
    stem = strip_known_extension(normalized, rules.video_extensions)
    raw_segments = tokenize_segments(stem)

    evidence: list[str] = []
    warnings: list[str] = []
    release_tags: list[str] = []
    series_prefix_stripped = False

    # 1. 系列前缀截断（如 `性愛三部曲~愛神` -> `愛神`）
    segments: list[tuple[str, bool]] = []
    for text, bracketed in raw_segments:
        new_text = text
        for sep in _BUILTIN_SERIES_SEPARATORS:
            if sep in new_text:
                left, _, right = new_text.rpartition(sep)
                right_clean = right.strip()
                if right_clean and any(
                    keyword in left for keyword in _BUILTIN_SERIES_KEYWORDS
                ):
                    warnings.append(f"已截断系列前缀: {left}{sep}")
                    evidence.append(f"系列前缀: {left}{sep} -> 保留 {right_clean}")
                    series_prefix_stripped = True
                    new_text = right_clean
                    break
        segments.append((new_text, bracketed))

    # 2. 片段分类：标题 / 年份 / 括号标签
    classified: list[tuple[str, str]] = []
    year_values: list[int] = []
    for text, bracketed in segments:
        if _is_year(text, cat3_rules):
            classified.append(("year", text))
            year_values.append(int(text))
            continue
        if bracketed and matcher.is_bracket_tag(text):
            tags = matcher.match_words(text) or [text.lower()]
            release_tags.extend(tags)
            evidence.append(f"括号标签: {text}")
            classified.append(("tag", text))
            continue
        classified.append(("title", text))

    # 3. 年份判定：唯一才采用，不猜年份
    distinct_years = sorted(set(year_values))
    year: Optional[int] = None
    year_ambiguous = False
    year_index: Optional[int] = None
    if not distinct_years:
        warnings.append("缺少年份，无法生成正式名称")
    elif len(distinct_years) > 1:
        year_ambiguous = True
        candidates_text = ", ".join(str(value) for value in distinct_years)
        warnings.append(f"存在多个年份候选: {candidates_text}")
        evidence.append(f"年份候选: {candidates_text}")
    else:
        year = distinct_years[0]
        year_index = max(
            index for index, (kind, _) in enumerate(classified) if kind == "year"
        )
        evidence.append(f"年份: {year}")

    before_items: list[tuple[str, str]]
    after_items: list[tuple[str, str]]
    if year is not None and year_index is not None:
        before_items = classified[:year_index]
        after_items = classified[year_index + 1 :]
    else:
        before_items = classified
        after_items = []

    # 4. 年份之后的内容只允许是标签
    unresolved_after: list[str] = []
    for kind, text in after_items:
        if kind == "tag":
            continue
        if kind == "year":
            evidence.append(f"忽略重复年份片段: {text}")
            continue
        tags = matcher.match_words(text)
        if tags is not None:
            release_tags.extend(tags)
            evidence.append(f"年份后标签: {text}")
        else:
            unresolved_after.append(text)

    # 5. 标题区域：剥离硬标签，抽取中英文单元
    units: list[tuple[str, str]] = []
    for kind, text in before_items:
        if kind != "title":
            continue
        if not matcher.is_ambiguous(text):
            tags = matcher.match_words(text)
            if tags is not None:
                release_tags.extend(tags)
                evidence.append(f"剥离标签段: {text}")
                continue
        segment_units = _extract_units(text)
        if not segment_units:
            warnings.append(f"无法解析的片段: {text}")
            continue
        units.extend(segment_units)

    # 6. 中英文标题抽取与尾部标签剥离
    zh_pieces = [piece for kind, piece in units if kind == "zh"]
    en_tokens = [piece for kind, piece in units if kind == "en"]

    first_zh = next((index for index, (kind, _) in enumerate(units) if kind == "zh"), None)
    first_en = next((index for index, (kind, _) in enumerate(units) if kind == "en"), None)
    order_reversed = (
        first_zh is not None and first_en is not None and first_en < first_zh
    )
    if order_reversed:
        warnings.append("中英文标题顺序异常（英文在前），已按中文优先输出")
        evidence.append("检测到英文标题早于中文标题出现")

    tag_retained_in_title = False
    while en_tokens:
        last = en_tokens[-1]
        tags = matcher.match_token(last)
        if tags is None:
            break
        if matcher.is_ambiguous(last) and len(en_tokens) <= 2:
            warnings.append(f"疑似发行标签保留在片名中: {last}")
            evidence.append(f"尾部词 {last!r} 可能属于片名，未剥离")
            tag_retained_in_title = True
            break
        if len(en_tokens) <= 1:
            warnings.append(f"片名仅剩标签词，未剥离: {last}")
            tag_retained_in_title = True
            break
        en_tokens.pop()
        release_tags.extend(tags)
        evidence.append(f"剥离尾部标签: {last}")

    chinese_title = "".join(zh_pieces).strip() or None
    english_title = " ".join(en_tokens).strip() or None

    if chinese_title is None and english_title is None:
        warnings.append("未识别出中文或英文片名")

    # 年份之后的未知内容按“噪声后缀”宽容处理（记录证据但不阻塞自动归档）；
    # 如果连片名都没识别出来，仍保留告警避免误归档。
    if unresolved_after:
        joined_suffix = ", ".join(unresolved_after)
        if chinese_title or english_title:
            evidence.append(f"忽略年份后未识别后缀: {joined_suffix}")
            # 已按噪声后缀宽容处理，不再作为未解决告警扣分
            unresolved_after = []
        else:
            warnings.append("年份之后存在无法识别的片段: " + joined_suffix)

    # 7. 文件名安全清理
    sanitized_changed = False
    if chinese_title is not None:
        cleaned_zh, changed = sanitize_filename_component(chinese_title)
        if not cleaned_zh:
            warnings.append(f"中文片名清理后为空: {chinese_title!r}")
            chinese_title = None
            sanitized_changed = sanitized_changed or changed
        else:
            if changed:
                warnings.append(
                    f"中文片名包含非法字符，已清理: {chinese_title!r} -> {cleaned_zh!r}"
                )
                sanitized_changed = True
            chinese_title = cleaned_zh
    if english_title is not None:
        cleaned_en, changed = sanitize_filename_component(english_title)
        if not cleaned_en:
            warnings.append(f"英文片名清理后为空: {english_title!r}")
            english_title = None
            sanitized_changed = sanitized_changed or changed
        else:
            if changed:
                warnings.append(
                    f"英文片名包含非法字符，已清理: {english_title!r} -> {cleaned_en!r}"
                )
                sanitized_changed = True
            english_title = cleaned_en

    if chinese_title is not None:
        evidence.append(f"中文片名: {chinese_title}")
    if english_title is not None:
        evidence.append(f"英文片名: {english_title}")

    # 8. 置信度：由证据累加/扣分，不统一赋高分
    clean_structure = not warnings
    score = 0.0
    if chinese_title or english_title:
        score += weights["title_found"]
    if chinese_title and english_title:
        score += weights["both_titles_corroborated"]
    if year is not None:
        score += weights["year_unique"]
    if clean_structure:
        score += weights["clean_structure"]
    if series_prefix_stripped:
        score -= weights["series_prefix_penalty"]
    if year_ambiguous:
        score -= weights["multiple_year_penalty"]
    if unresolved_after:
        score -= weights["unresolved_after_year_penalty"]
    if tag_retained_in_title:
        score -= weights["tag_retained_in_title_penalty"]
    if order_reversed:
        score -= weights["title_order_penalty"]
    if sanitized_changed:
        score -= weights["title_sanitized_penalty"]
    confidence = round(max(0.0, min(1.0, score)), 2)
    evidence.append(f"综合置信度: {confidence:.2f}")

    # 9. 标准名称
    cleaned_title: Optional[str] = None
    if year is not None and not year_ambiguous and (chinese_title or english_title):
        if chinese_title:
            cleaned_title = rules.naming.cat3_chinese.format(
                title=chinese_title, year=year
            )
            evidence.append("按中文名规则生成标准名称")
        elif not warnings:
            cleaned_title = rules.naming.cat3_english.format(
                title=english_title, year=year
            )
            evidence.append("仅英文名且无告警，按英文名规则生成标准名称")
        else:
            warnings.append("仅英文名且存在未解决告警，不生成正式名称")

    return Cat3Recognition(
        original_name=original_name,
        chinese_title=chinese_title,
        english_title=english_title,
        year=year,
        release_tags=list(dict.fromkeys(release_tags)),
        cleaned_title=cleaned_title,
        confidence=confidence,
        warnings=list(dict.fromkeys(warnings)),
        evidence=evidence,
        media_type=MediaType.CAT3,
    )
