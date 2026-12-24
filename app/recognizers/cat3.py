"""CAT3 标题识别：结构提取中文片名、英文片名与年份。

输出命名规则（目录名与视频文件基名共用）：
- 有中文名：``中文片名 (年份)``
- 无中文名且英文名可靠：``English Title (Year)``
- 缺年份 / 年份有歧义 / 仅英文但存在未解决告警：不生成正式名称（None）

本模块不维护内置标签/噪声词典：年份之后统一视为元数据噪声；
用户额外噪声词通过 ``rules.cat3.extra_noise_words`` 提供；
TMDB 元数据辅助在分析层按需校正标题与年份。

识别器只做纯文本处理，不做任何文件系统或网络操作。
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
_SERIES_SEPARATORS = ("~", "～")


class _TagMatcher:
    """仅匹配用户额外噪声词；不再携带任何内置标签词典。"""

    def __init__(self, rules: Cat3Rules) -> None:
        self._tags = {
            normalize_text(tag).strip().lower()
            for tag in rules.extra_noise_words
            if normalize_text(tag).strip()
        }

    def match_token(self, token: str) -> Optional[list[str]]:
        norm = normalize_text(token).strip()
        if not norm:
            return None
        lowered = norm.lower()
        if lowered in self._tags:
            return [lowered]
        parts = [part for part in re.split(r"[-/]", norm) if part]
        if len(parts) > 1:
            lowered_parts = [part.lower() for part in parts]
            if all(part in self._tags for part in lowered_parts):
                return lowered_parts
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
        if kind == "en":
            # 避免把 1080p / 720p / 10bit 中的短尾缀误当英文片名；
            # 同时保留紧邻续集数字后的英文标题（如 天蝎座之夜3ScorpioNights3）
            if (
                match.start() > 0
                and segment[match.start() - 1].isdigit()
                and len(piece) < 4
            ):
                continue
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

    # 1. 系列前缀结构处理：中文片段中出现 "~" 且两侧都有中文时保留右侧
    segments: list[tuple[str, bool]] = []
    for text, bracketed in raw_segments:
        new_text = text
        for sep in _SERIES_SEPARATORS:
            if sep not in new_text:
                continue
            left, _, right = new_text.rpartition(sep)
            right_clean = right.strip()
            if (
                right_clean
                and HAN_RUN_RE.search(left)
                and HAN_RUN_RE.search(right_clean)
            ):
                warnings.append(f"已截断系列前缀: {left}{sep}")
                evidence.append(f"系列前缀: {left}{sep} -> 保留 {right_clean}")
                series_prefix_stripped = True
                new_text = right_clean
            break
        segments.append((new_text, bracketed))

    # 2. 片段分类：标题 / 年份 / 用户额外噪声括号
    classified: list[tuple[str, str, bool]] = []
    year_values: list[int] = []
    for text, bracketed in segments:
        if _is_year(text, cat3_rules):
            classified.append(("year", text, bracketed))
            year_values.append(int(text))
            continue
        if bracketed and matcher.is_bracket_tag(text):
            tags = matcher.match_words(text) or [normalize_text(text).strip().lower()]
            release_tags.extend(tags)
            evidence.append(f"括号噪声: {text}")
            classified.append(("tag", text, bracketed))
            continue
        classified.append(("title", text, bracketed))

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
            index for index, (kind, _, _) in enumerate(classified) if kind == "year"
        )
        evidence.append(f"年份: {year}")

    before_items: list[tuple[str, str, bool]]
    after_items: list[tuple[str, str, bool]]
    if year is not None and year_index is not None:
        before_items = classified[:year_index]
        after_items = classified[year_index + 1 :]
    else:
        before_items = classified
        after_items = []

    # 4. 年份之后的一切内容都是元数据/噪声，结构化忽略，无需词典覆盖
    for kind, text, _bracketed in after_items:
        if kind == "tag":
            continue
        if kind == "year":
            evidence.append(f"忽略重复年份片段: {text}")
            continue
        normalized_text = normalize_text(text).strip().lower()
        if normalized_text:
            release_tags.append(normalized_text)
        evidence.append(f"忽略年份后内容: {text}")

    # 5. 标题区域：仅按结构提取中英文单元，不依赖内置标签词表
    has_plain_han = any(
        kind == "title" and not bracketed and HAN_RUN_RE.search(text)
        for kind, text, bracketed in before_items
    )
    units: list[tuple[str, str]] = []
    for kind, text, bracketed in before_items:
        if kind != "title":
            continue
        # 括号内中文且已有括号外中文标题时，优先保留括号外中文标题
        if bracketed and has_plain_han and HAN_RUN_RE.search(text):
            normalized_text = normalize_text(text).strip().lower()
            if normalized_text:
                release_tags.append(normalized_text)
            evidence.append(f"忽略括号内噪声: {text}")
            continue
        tags = matcher.match_words(text)
        if tags is not None:
            release_tags.extend(tags)
            evidence.append(f"剥离噪声片段: {text}")
            continue
        segment_units = _extract_units(text)
        if not segment_units:
            warnings.append(f"无法解析的片段: {text}")
            continue
        units.extend(segment_units)

    # 6. 中英文标题抽取与额外噪声尾部剥离
    zh_pieces = [piece for kind, piece in units if kind == "zh"]
    en_tokens = [piece for kind, piece in units if kind == "en"]

    first_zh = next((index for index, (kind, _) in enumerate(units) if kind == "zh"), None)
    first_en = next((index for index, (kind, _) in enumerate(units) if kind == "en"), None)
    order_reversed = first_zh is not None and first_en is not None and first_en < first_zh
    if order_reversed:
        warnings.append("中英文标题顺序异常（英文在前），已按中文优先输出")
        evidence.append("检测到英文标题早于中文标题出现")

    tag_retained_in_title = False
    while en_tokens:
        last = en_tokens[-1]
        tags = matcher.match_token(last)
        if tags is None:
            break
        if len(en_tokens) <= 1:
            warnings.append(f"片名仅剩标签词，未剥离: {last}")
            tag_retained_in_title = True
            break
        en_tokens.pop()
        release_tags.extend(tags)
        evidence.append(f"剥离尾部噪声: {last}")

    chinese_title = "".join(zh_pieces).strip() or None
    english_title = " ".join(en_tokens).strip() or None

    if chinese_title is None and english_title is None:
        warnings.append("未识别出中文或英文片名")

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

    # 8. 置信度：由实际证据累加/扣分，不统一赋高分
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
