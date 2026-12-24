"""配置与规则加载、严格校验。

配置缺失、字段未知、类型错误或数值越界一律抛出 ConfigError，
不使用默认值掩盖配置错误。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml


class ConfigError(ValueError):
    """配置文件或规则文件缺失、格式非法时抛出。"""


# ---------------------------------------------------------------- 配置数据类


@dataclass(frozen=True)
class GeneralConfig:
    timezone: str
    dry_run: bool


@dataclass(frozen=True)
class PathsConfig:
    download: str
    cat3: str
    jav: str
    database: str
    logs: str


@dataclass(frozen=True)
class ScanConfig:
    interval_seconds: int
    stable_seconds: int


@dataclass(frozen=True)
class ClassificationConfig:
    auto_archive_threshold: float
    jav_enabled: bool
    cat3_enabled: bool


@dataclass(frozen=True)
class ArchiveConfig:
    never_overwrite: bool
    verify_sha256: bool
    preserve_sidecars: bool


@dataclass(frozen=True)
class ReviewConfig:
    enabled: bool


@dataclass(frozen=True)
class AppConfig:
    general: GeneralConfig
    paths: PathsConfig
    scan: ScanConfig
    classification: ClassificationConfig
    archive: ArchiveConfig
    review: ReviewConfig


# ---------------------------------------------------------------- 规则数据类


@dataclass(frozen=True)
class NamingTemplates:
    cat3_chinese: str
    cat3_english: str


@dataclass(frozen=True)
class JavRules:
    pattern: str
    suffix_markers: tuple[str, ...]
    exclude_labels: frozenset[str]
    domain_suffixes: frozenset[str]
    reject_number_ranges: tuple[tuple[int, int], ...]
    weights: Mapping[str, float]


@dataclass(frozen=True)
class Cat3Rules:
    year_min: int
    year_max: int
    release_tags: tuple[str, ...]
    tag_patterns: tuple[str, ...]
    ambiguous_tags: frozenset[str]
    bracket_tags: frozenset[str]
    series_keywords: tuple[str, ...]
    series_separators: tuple[str, ...]
    weights: Mapping[str, float]


@dataclass(frozen=True)
class ScanRules:
    ignore_hidden: bool
    ignore_extensions: tuple[str, ...]
    ignore_directories: tuple[str, ...]
    ffprobe_executable: str
    ffprobe_timeout_seconds: int
    subtitle_extensions: frozenset[str]
    image_extensions: frozenset[str]
    nfo_extensions: frozenset[str]


@dataclass(frozen=True)
class Rules:
    naming: NamingTemplates
    video_extensions: frozenset[str]
    jav: JavRules
    cat3: Cat3Rules
    scan: ScanRules


# ---------------------------------------------------------------- 基础校验助手


def _load_yaml_mapping(path: Path, label: str) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"{label} 文件不存在: {path}")
    if not path.is_file():
        raise ConfigError(f"{label} 路径不是文件: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"无法读取{label}文件 {path}: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{label} YAML 解析失败 {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{label}顶层必须是映射: {path}")
    return data


def _expect_mapping(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ConfigError(f"{where} 必须是映射")
    for key in value:
        if not isinstance(key, str):
            raise ConfigError(f"{where} 的键必须是字符串，实际为 {key!r}")
    return value


def _check_keys(
    mapping: Mapping[str, Any],
    required: Sequence[str],
    where: str,
) -> None:
    missing = [key for key in required if key not in mapping]
    if missing:
        raise ConfigError(f"{where} 缺少必填字段: {', '.join(missing)}")
    unknown = [key for key in mapping if key not in required]
    if unknown:
        raise ConfigError(f"{where} 包含未知字段: {', '.join(unknown)}")


def _req_str(mapping: Mapping[str, Any], key: str, where: str) -> str:
    value = mapping[key]
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}.{key} 必须是非空字符串")
    return value.strip()


def _req_bool(mapping: Mapping[str, Any], key: str, where: str) -> bool:
    value = mapping[key]
    if not isinstance(value, bool):
        raise ConfigError(f"{where}.{key} 必须是布尔值 true/false")
    return value


def _req_int(
    mapping: Mapping[str, Any],
    key: str,
    where: str,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where}.{key} 必须是整数")
    if min_value is not None and value < min_value:
        raise ConfigError(f"{where}.{key} 不能小于 {min_value}，实际为 {value}")
    if max_value is not None and value > max_value:
        raise ConfigError(f"{where}.{key} 不能大于 {max_value}，实际为 {value}")
    return value


def _req_number(
    mapping: Mapping[str, Any],
    key: str,
    where: str,
    min_value: float | None = None,
    max_value: float | None = None,
    exclusive_min: bool = False,
) -> float:
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}.{key} 必须是数字")
    number = float(value)
    if number != number:  # NaN
        raise ConfigError(f"{where}.{key} 不能是 NaN")
    if min_value is not None:
        if exclusive_min and number <= min_value:
            raise ConfigError(f"{where}.{key} 必须大于 {min_value}，实际为 {value}")
        if not exclusive_min and number < min_value:
            raise ConfigError(f"{where}.{key} 不能小于 {min_value}，实际为 {value}")
    if max_value is not None and number > max_value:
        raise ConfigError(f"{where}.{key} 不能大于 {max_value}，实际为 {value}")
    return number


def _req_str_list(
    mapping: Mapping[str, Any],
    key: str,
    where: str,
    allow_empty: bool = False,
) -> list[str]:
    value = mapping[key]
    if not isinstance(value, list):
        raise ConfigError(f"{where}.{key} 必须是列表")
    if not value and not allow_empty:
        raise ConfigError(f"{where}.{key} 不能为空列表")
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"{where}.{key}[{index}] 必须是非空字符串")
        result.append(item.strip())
    return result


def _req_weight_map(
    mapping: Mapping[str, Any],
    where: str,
    expected_keys: Sequence[str],
) -> dict[str, float]:
    value = _expect_mapping(mapping, where)
    _check_keys(value, expected_keys, where)
    weights: dict[str, float] = {}
    for key in expected_keys:
        weights[key] = _req_number(value, key, where, min_value=0.0)
    return weights


# ---------------------------------------------------------------- 主配置校验


_CONFIG_SECTION_KEYS = {
    "general": ("timezone", "dry_run"),
    "paths": ("download", "cat3", "jav", "database", "logs"),
    "scan": ("interval_seconds", "stable_seconds"),
    "classification": ("auto_archive_threshold", "jav_enabled", "cat3_enabled"),
    "archive": ("never_overwrite", "verify_sha256", "preserve_sidecars"),
    "review": ("enabled",),
}


def load_app_config(path: Path) -> AppConfig:
    data = _load_yaml_mapping(path, "config")
    _check_keys(data, tuple(_CONFIG_SECTION_KEYS.keys()), "config")

    sections = {
        name: _expect_mapping(data[name], f"config.{name}")
        for name in _CONFIG_SECTION_KEYS
    }
    for name, keys in _CONFIG_SECTION_KEYS.items():
        _check_keys(sections[name], keys, f"config.{name}")

    general_map = sections["general"]
    general = GeneralConfig(
        timezone=_req_str(general_map, "timezone", "config.general"),
        dry_run=_req_bool(general_map, "dry_run", "config.general"),
    )

    paths_map = sections["paths"]
    path_values: dict[str, str] = {}
    for key in _CONFIG_SECTION_KEYS["paths"]:
        raw = _req_str(paths_map, key, "config.paths")
        if not raw.startswith("/"):
            raise ConfigError(f"config.paths.{key} 必须是绝对路径，实际为 {raw!r}")
        path_values[key] = raw
    paths = PathsConfig(**path_values)

    scan_map = sections["scan"]
    scan = ScanConfig(
        interval_seconds=_req_int(scan_map, "interval_seconds", "config.scan", min_value=1),
        stable_seconds=_req_int(scan_map, "stable_seconds", "config.scan", min_value=1),
    )

    classification_map = sections["classification"]
    classification = ClassificationConfig(
        auto_archive_threshold=_req_number(
            classification_map,
            "auto_archive_threshold",
            "config.classification",
            min_value=0.0,
            max_value=1.0,
            exclusive_min=True,
        ),
        jav_enabled=_req_bool(classification_map, "jav_enabled", "config.classification"),
        cat3_enabled=_req_bool(classification_map, "cat3_enabled", "config.classification"),
    )

    archive_map = sections["archive"]
    archive = ArchiveConfig(
        never_overwrite=_req_bool(archive_map, "never_overwrite", "config.archive"),
        verify_sha256=_req_bool(archive_map, "verify_sha256", "config.archive"),
        preserve_sidecars=_req_bool(archive_map, "preserve_sidecars", "config.archive"),
    )
    if archive.never_overwrite is not True:
        raise ConfigError("config.archive.never_overwrite 必须为 true：禁止静默覆盖")

    review = ReviewConfig(
        enabled=_req_bool(sections["review"], "enabled", "config.review")
    )

    return AppConfig(
        general=general,
        paths=paths,
        scan=scan,
        classification=classification,
        archive=archive,
        review=review,
    )


# ---------------------------------------------------------------- 规则校验


_JAV_WEIGHT_KEYS = (
    "base",
    "separator_hyphen",
    "separator_underscore",
    "separator_space",
    "separator_none",
    "number_length_3_4",
    "number_length_other",
    "suffix_marker",
    "short_label_no_separator_penalty",
    "domain_penalty",
)

_CAT3_WEIGHT_KEYS = (
    "title_found",
    "both_titles_corroborated",
    "year_unique",
    "clean_structure",
    "series_prefix_penalty",
    "multiple_year_penalty",
    "unresolved_after_year_penalty",
    "tag_retained_in_title_penalty",
    "title_order_penalty",
    "title_sanitized_penalty",
)

JAV_WEIGHT_KEYS = _JAV_WEIGHT_KEYS
CAT3_WEIGHT_KEYS = _CAT3_WEIGHT_KEYS


def _parse_naming(data: Mapping[str, Any]) -> NamingTemplates:
    mapping = _expect_mapping(data, "rules.naming")
    _check_keys(mapping, ("cat3_chinese", "cat3_english"), "rules.naming")
    chinese = _req_str(mapping, "cat3_chinese", "rules.naming")
    english = _req_str(mapping, "cat3_english", "rules.naming")
    for label, template in (("cat3_chinese", chinese), ("cat3_english", english)):
        for placeholder in ("{title}", "{year}"):
            if placeholder not in template:
                raise ConfigError(f"rules.naming.{label} 必须包含占位符 {placeholder}")
        try:
            template.format(title="示例", year=2000)
        except (KeyError, IndexError, ValueError) as exc:
            raise ConfigError(f"rules.naming.{label} 模板非法: {exc}") from exc
    return NamingTemplates(cat3_chinese=chinese, cat3_english=english)


_MAX_REGEX_PATTERN_LENGTH = 1000
_NESTED_QUANTIFIER_RE = re.compile(r"\([^()]*[+*][^()]*\)\s*(?:[+*]|\{\d*,?\d*\})")


def _check_regex_safety(pattern: str, where: str) -> None:
    if len(pattern) > _MAX_REGEX_PATTERN_LENGTH:
        raise ConfigError(
            f"{where} 长度不能超过 {_MAX_REGEX_PATTERN_LENGTH} 个字符，当前 {len(pattern)}"
        )
    if _NESTED_QUANTIFIER_RE.search(pattern):
        raise ConfigError(
            f"{where} 疑似包含嵌套量词（如 (a+)+），可能导致回溯卡顿，请简化为更安全的正则"
        )


def _parse_jav_rules(data: Mapping[str, Any]) -> JavRules:
    mapping = _expect_mapping(data, "rules.jav")
    _check_keys(
        mapping,
        (
            "pattern",
            "suffix_markers",
            "exclude_labels",
            "domain_suffixes",
            "reject_number_ranges",
            "weights",
        ),
        "rules.jav",
    )

    pattern = _req_str(mapping, "pattern", "rules.jav")
    _check_regex_safety(pattern, "rules.jav.pattern")
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        raise ConfigError(f"rules.jav.pattern 不是合法正则: {exc}") from exc
    for group in ("label", "sep", "number", "marker"):
        if group not in compiled.groupindex:
            raise ConfigError(f"rules.jav.pattern 缺少命名分组 (?P<{group}>...)")

    suffix_markers = tuple(
        item.upper() for item in _req_str_list(mapping, "suffix_markers", "rules.jav")
    )
    exclude_labels = frozenset(
        item.upper() for item in _req_str_list(mapping, "exclude_labels", "rules.jav")
    )
    domain_suffixes = frozenset(
        item.lower() for item in _req_str_list(mapping, "domain_suffixes", "rules.jav")
    )

    ranges_raw = mapping["reject_number_ranges"]
    if not isinstance(ranges_raw, list):
        raise ConfigError("rules.jav.reject_number_ranges 必须是列表")
    ranges: list[tuple[int, int]] = []
    for index, item in enumerate(ranges_raw):
        where = f"rules.jav.reject_number_ranges[{index}]"
        if (
            not isinstance(item, list)
            or len(item) != 2
            or any(isinstance(n, bool) or not isinstance(n, int) for n in item)
        ):
            raise ConfigError(f"{where} 必须是 [最小, 最大] 两个整数")
        if item[0] > item[1]:
            raise ConfigError(f"{where} 的最小值不能大于最大值")
        ranges.append((item[0], item[1]))

    weights = _req_weight_map(mapping["weights"], "rules.jav.weights", _JAV_WEIGHT_KEYS)

    return JavRules(
        pattern=pattern,
        suffix_markers=suffix_markers,
        exclude_labels=exclude_labels,
        domain_suffixes=domain_suffixes,
        reject_number_ranges=tuple(ranges),
        weights=weights,
    )


def _parse_cat3_rules(data: Mapping[str, Any]) -> Cat3Rules:
    mapping = _expect_mapping(data, "rules.cat3")
    _check_keys(
        mapping,
        (
            "year_min",
            "year_max",
            "release_tags",
            "tag_patterns",
            "ambiguous_tags",
            "bracket_tags",
            "series_keywords",
            "series_separators",
            "weights",
        ),
        "rules.cat3",
    )

    year_min = _req_int(mapping, "year_min", "rules.cat3", min_value=1000, max_value=9999)
    year_max = _req_int(mapping, "year_max", "rules.cat3", min_value=1000, max_value=9999)
    if year_min > year_max:
        raise ConfigError("rules.cat3.year_min 不能大于 year_max")

    release_tags = tuple(_req_str_list(mapping, "release_tags", "rules.cat3"))
    tag_patterns = tuple(_req_str_list(mapping, "tag_patterns", "rules.cat3"))
    for index, pattern in enumerate(tag_patterns):
        where = f"rules.cat3.tag_patterns[{index}]"
        _check_regex_safety(pattern, where)
        try:
            re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise ConfigError(f"{where} 不是合法正则: {exc}") from exc

    ambiguous_tags = frozenset(
        item.lower()
        for item in _req_str_list(mapping, "ambiguous_tags", "rules.cat3", allow_empty=True)
    )
    bracket_tags = frozenset(
        _req_str_list(mapping, "bracket_tags", "rules.cat3", allow_empty=True)
    )
    series_keywords = tuple(_req_str_list(mapping, "series_keywords", "rules.cat3"))
    series_separators = tuple(_req_str_list(mapping, "series_separators", "rules.cat3"))
    weights = _req_weight_map(mapping["weights"], "rules.cat3.weights", _CAT3_WEIGHT_KEYS)

    # 所有标签比较前都会做 NFKC + lower，提前规范化避免配置与实现不一致
    return Cat3Rules(
        year_min=year_min,
        year_max=year_max,
        release_tags=release_tags,
        tag_patterns=tag_patterns,
        ambiguous_tags=ambiguous_tags,
        bracket_tags=bracket_tags,
        series_keywords=series_keywords,
        series_separators=series_separators,
        weights=weights,
    )


def _parse_extension_set(
    mapping: Mapping[str, Any], key: str, where: str
) -> frozenset[str]:
    return frozenset(
        item.lower().lstrip(".")
        for item in _req_str_list(mapping, key, where, allow_empty=True)
    )


def _parse_scan_rules(data: Mapping[str, Any]) -> ScanRules:
    mapping = _expect_mapping(data, "rules.scan")
    _check_keys(
        mapping,
        (
            "ignore_hidden",
            "ignore_extensions",
            "ignore_directories",
            "ffprobe_executable",
            "ffprobe_timeout_seconds",
            "subtitle_extensions",
            "image_extensions",
            "nfo_extensions",
        ),
        "rules.scan",
    )

    ignore_extensions: list[str] = []
    for index, item in enumerate(
        _req_str_list(mapping, "ignore_extensions", "rules.scan", allow_empty=True)
    ):
        normalized = item.lower()
        if not normalized.startswith(".") or len(normalized) < 2:
            raise ConfigError(
                f"rules.scan.ignore_extensions[{index}] 必须是以 '.' 开头的后缀，实际为 {item!r}"
            )
        ignore_extensions.append(normalized)

    ignore_directories: list[str] = []
    for index, item in enumerate(
        _req_str_list(mapping, "ignore_directories", "rules.scan", allow_empty=True)
    ):
        if "/" in item or "\\" in item:
            raise ConfigError(
                f"rules.scan.ignore_directories[{index}] 只填写目录名（可含 * 通配符），不能包含路径分隔符: {item!r}"
            )
        ignore_directories.append(item)

    return ScanRules(
        ignore_hidden=_req_bool(mapping, "ignore_hidden", "rules.scan"),
        ignore_extensions=tuple(ignore_extensions),
        ignore_directories=tuple(ignore_directories),
        ffprobe_executable=_req_str(mapping, "ffprobe_executable", "rules.scan"),
        ffprobe_timeout_seconds=_req_int(
            mapping, "ffprobe_timeout_seconds", "rules.scan", min_value=1
        ),
        subtitle_extensions=_parse_extension_set(mapping, "subtitle_extensions", "rules.scan"),
        image_extensions=_parse_extension_set(mapping, "image_extensions", "rules.scan"),
        nfo_extensions=_parse_extension_set(mapping, "nfo_extensions", "rules.scan"),
    )


def parse_rules_data(data: Mapping[str, Any]) -> Rules:
    """从已解析的规则映射构建并校验 Rules（供 rules.yaml 与 WebUI 覆盖共用）。"""

    mapping = _expect_mapping(data, "rules")
    _check_keys(mapping, ("naming", "video_extensions", "jav", "cat3", "scan"), "rules")

    naming = _parse_naming(mapping["naming"])
    extensions = frozenset(
        item.lower().lstrip(".")
        for item in _req_str_list(mapping, "video_extensions", "rules")
    )
    jav_rules = _parse_jav_rules(mapping["jav"])
    cat3_rules = _parse_cat3_rules(mapping["cat3"])
    scan_rules = _parse_scan_rules(mapping["scan"])

    return Rules(
        naming=naming,
        video_extensions=extensions,
        jav=jav_rules,
        cat3=cat3_rules,
        scan=scan_rules,
    )


def load_rules(path: Path) -> Rules:
    data = _load_yaml_mapping(path, "rules")
    return parse_rules_data(data)


def rules_to_data(rules: Rules) -> dict[str, Any]:
    """把 Rules 还原为与 rules.yaml 同结构的可校验映射。"""

    return {
        "naming": {
            "cat3_chinese": rules.naming.cat3_chinese,
            "cat3_english": rules.naming.cat3_english,
        },
        "video_extensions": sorted(rules.video_extensions),
        "jav": {
            "pattern": rules.jav.pattern,
            "suffix_markers": list(rules.jav.suffix_markers),
            "exclude_labels": sorted(rules.jav.exclude_labels),
            "domain_suffixes": sorted(rules.jav.domain_suffixes),
            "reject_number_ranges": [list(pair) for pair in rules.jav.reject_number_ranges],
            "weights": {key: rules.jav.weights[key] for key in JAV_WEIGHT_KEYS},
        },
        "cat3": {
            "year_min": rules.cat3.year_min,
            "year_max": rules.cat3.year_max,
            "release_tags": list(rules.cat3.release_tags),
            "tag_patterns": list(rules.cat3.tag_patterns),
            "ambiguous_tags": sorted(rules.cat3.ambiguous_tags),
            "bracket_tags": sorted(rules.cat3.bracket_tags),
            "series_keywords": list(rules.cat3.series_keywords),
            "series_separators": list(rules.cat3.series_separators),
            "weights": {key: rules.cat3.weights[key] for key in CAT3_WEIGHT_KEYS},
        },
        "scan": {
            "ignore_hidden": rules.scan.ignore_hidden,
            "ignore_extensions": list(rules.scan.ignore_extensions),
            "ignore_directories": list(rules.scan.ignore_directories),
            "ffprobe_executable": rules.scan.ffprobe_executable,
            "ffprobe_timeout_seconds": rules.scan.ffprobe_timeout_seconds,
            "subtitle_extensions": sorted(rules.scan.subtitle_extensions),
            "image_extensions": sorted(rules.scan.image_extensions),
            "nfo_extensions": sorted(rules.scan.nfo_extensions),
        },
    }


def load_config(config_path: str | Path, rules_path: str | Path) -> tuple[AppConfig, Rules]:
    """加载并校验主配置与规则，任何非法都抛出 ConfigError。"""

    return (
        load_app_config(Path(config_path)),
        load_rules(Path(rules_path)),
    )
