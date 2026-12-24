"""运行时设置：持久化覆盖 config.yaml / rules.yaml 中的可热更新项。

值保存在 SQLite `runtime_settings` 表，优先于启动时加载的配置；
WebUI 保存后立即对后台扫描线程与后续扫描/分析生效，重启仍保留。
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any

from .config import (
    CAT3_WEIGHT_KEYS,
    JAV_WEIGHT_KEYS,
    AppConfig,
    ConfigError,
    Rules,
    parse_rules_data,
    rules_to_data,
)
from .database import Database


class RuntimeSettingError(ValueError):
    """运行时设置键未知或值非法。"""


RUNTIME_SETTING_DEFS: dict[str, dict[str, Any]] = {
    "scan_interval_seconds": {
        "label": "扫描间隔",
        "group": "scan",
        "type": "int",
        "min": 1,
        "max": 86400,
        "step": 1,
        "unit": "秒",
        "help": "后台扫描下载目录的周期；修改后立即生效。",
    },
    "scan_stable_seconds": {
        "label": "等待稳定",
        "group": "scan",
        "type": "int",
        "min": 1,
        "max": 86400,
        "step": 1,
        "unit": "秒",
        "help": "文件/目录签名保持不变多久后才进入分析与归档；调小可加快处理但降低对未完成下载的保护。",
    },
    "ffprobe_timeout_seconds": {
        "label": "FFprobe 超时",
        "group": "scan",
        "type": "int",
        "min": 1,
        "max": 3600,
        "step": 1,
        "unit": "秒",
        "help": "单个视频 FFprobe 检测的最长等待时间。",
    },
    "ignore_hidden": {
        "label": "忽略隐藏文件/目录",
        "group": "scan",
        "type": "bool",
        "help": "跳过以 . 开头的文件与目录。",
    },
    "auto_archive_threshold": {
        "label": "自动归档置信度阈值",
        "group": "classification",
        "type": "float",
        "min": 0.01,
        "max": 1.0,
        "step": 0.01,
        "help": "置信度达到该值且无未解决告警才自动进入归档；低于阈值会进入人工审核。",
    },
    "jav_enabled": {
        "label": "启用 JAV 识别",
        "group": "classification",
        "type": "bool",
        "help": "关闭后不再尝试识别 JAV 番号。",
    },
    "cat3_enabled": {
        "label": "启用 CAT3 识别",
        "group": "classification",
        "type": "bool",
        "help": "关闭后 CAT3 类型的影片会进入人工审核。",
    },
    "video_extensions": {
        "label": "视频扩展名",
        "group": "rules",
        "type": "list",
        "help": "每行一个扩展名（可带或不带点），用于识别候选视频文件。",
    },
    "ignore_extensions": {
        "label": "忽略的临时文件后缀",
        "group": "rules",
        "type": "list",
        "help": "每行一个以 . 开头的后缀（如 .part、.xltd），扫描时忽略。",
    },
    "ignore_directories": {
        "label": "忽略的目录名",
        "group": "rules",
        "type": "list",
        "help": "每行一个目录名，不递归进入该目录；支持 * 通配符（如 云盘缓存文件）。",
    },
    "cat3_noise_words": {
        "label": "噪声/标签词",
        "group": "rules",
        "type": "list",
        "help": "只填写额外需要忽略的噪声词（如站点名、特供版、特殊后缀），每行一个；内置画质/字幕/语言等标签无需维护。",
    },
}

_EXTENSION_PATTERN = re.compile(r"^[A-Za-z0-9]+$")

ADVANCED_RULES_SETTING = "advanced_rules"

ADVANCED_RULE_FIELDS: dict[str, tuple[str, ...]] = {
    "naming": ("cat3_chinese", "cat3_english"),
    "jav": (
        "pattern",
        "suffix_markers",
        "exclude_labels",
        "domain_suffixes",
        "reject_number_ranges",
        "weights",
    ),
    "cat3": (
        "year_min",
        "year_max",
        "tag_patterns",
        "ambiguous_tags",
        "bracket_tags",
        "series_keywords",
        "series_separators",
        "weights",
    ),
    "scan": (
        "ffprobe_executable",
        "subtitle_extensions",
        "image_extensions",
        "nfo_extensions",
    ),
}


def _defaults(config: AppConfig, rules: Rules) -> dict[str, Any]:
    return {
        "scan_interval_seconds": config.scan.interval_seconds,
        "scan_stable_seconds": config.scan.stable_seconds,
        "ffprobe_timeout_seconds": rules.scan.ffprobe_timeout_seconds,
        "ignore_hidden": rules.scan.ignore_hidden,
        "auto_archive_threshold": config.classification.auto_archive_threshold,
        "jav_enabled": config.classification.jav_enabled,
        "cat3_enabled": config.classification.cat3_enabled,
        "video_extensions": sorted(rules.video_extensions),
        "ignore_extensions": list(rules.scan.ignore_extensions),
        "ignore_directories": list(rules.scan.ignore_directories),
        "cat3_noise_words": [],
    }


def validate_runtime_setting(key: str, value: Any) -> Any:
    if key not in RUNTIME_SETTING_DEFS:
        raise RuntimeSettingError(f"未知的设置项: {key}")
    definition = RUNTIME_SETTING_DEFS[key]
    value_type = definition["type"]

    if value_type == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise RuntimeSettingError(f"{definition['label']} 必须是整数")
        if not (definition["min"] <= value <= definition["max"]):
            raise RuntimeSettingError(
                f"{definition['label']} 超出范围 {definition['min']}-{definition['max']}: {value}"
            )
        return int(value)

    if value_type == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RuntimeSettingError(f"{definition['label']} 必须是数字")
        number = float(value)
        if not (definition["min"] <= number <= definition["max"]):
            raise RuntimeSettingError(
                f"{definition['label']} 超出范围 {definition['min']}-{definition['max']}: {value}"
            )
        return round(number, 4)

    if value_type == "bool":
        if not isinstance(value, bool):
            raise RuntimeSettingError(f"{definition['label']} 必须是布尔值 true/false")
        return bool(value)

    if value_type == "list":
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise RuntimeSettingError(f"{definition['label']} 必须是字符串列表")
        result: list[str] = []
        seen: set[str] = set()
        for raw in value:
            text = raw.strip()
            if not text:
                continue
            if key == "video_extensions":
                text = text.lstrip(".").lower()
                if not _EXTENSION_PATTERN.fullmatch(text):
                    raise RuntimeSettingError(
                        f"{definition['label']} 含非法扩展名: {raw!r}（仅允许字母数字）"
                    )
            elif key == "ignore_extensions":
                text = text.lower()
                if not text.startswith(".") or len(text) < 2:
                    raise RuntimeSettingError(
                        f"{definition['label']} 的每一项必须以 '.' 开头且至少 2 个字符: {raw!r}"
                    )
            elif key == "ignore_directories":
                if "/" in text or "\\" in text:
                    raise RuntimeSettingError(
                        f"{definition['label']} 只能填写目录名（可含 * 通配符），不能包含路径分隔符: {raw!r}"
                    )
            if text not in seen:
                seen.add(text)
                result.append(text)
        if not result and key not in (
            "ignore_extensions",
            "ignore_directories",
            "cat3_noise_words",
        ):
            raise RuntimeSettingError(f"{definition['label']} 不能为空")
        return result

    raise RuntimeSettingError(f"不支持的设置类型: {value_type}")


def _encode(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _decode(key: str, raw: str, default: Any) -> Any:
    definition = RUNTIME_SETTING_DEFS[key]
    value_type = definition["type"]
    try:
        if value_type == "bool":
            lowered = raw.strip().lower()
            if lowered in ("true", "1", "yes", "on"):
                return True
            if lowered in ("false", "0", "no", "off"):
                return False
            return default
        if value_type == "int":
            return validate_runtime_setting(key, int(raw))
        if value_type == "float":
            return validate_runtime_setting(key, float(raw))
        if value_type == "list":
            data = json.loads(raw)
            if not isinstance(data, list):
                return default
            return validate_runtime_setting(key, data)
    except (ValueError, json.JSONDecodeError, RuntimeSettingError):
        return default
    return default


def load_runtime_overrides(database: Database, config: AppConfig, rules: Rules) -> dict[str, Any]:
    defaults = _defaults(config, rules)
    overrides: dict[str, Any] = {}
    for key in RUNTIME_SETTING_DEFS:
        raw = database.get_setting(key)
        if raw is None:
            continue
        overrides[key] = _decode(key, raw, defaults[key])
    return overrides


def settings_items(database: Database, config: AppConfig, rules: Rules) -> list[dict[str, Any]]:
    defaults = _defaults(config, rules)
    overrides = load_runtime_overrides(database, config, rules)
    items: list[dict[str, Any]] = []
    for key, definition in RUNTIME_SETTING_DEFS.items():
        item: dict[str, Any] = {
            "key": key,
            "label": definition["label"],
            "group": definition["group"],
            "type": definition["type"],
            "help": definition.get("help", ""),
            "value": overrides.get(key, defaults[key]),
            "default": defaults[key],
            "override": key in overrides,
        }
        for extra in ("min", "max", "step", "unit"):
            if extra in definition:
                item[extra] = definition[extra]
        items.append(item)
    return items


def _apply_runtime_values(
    config: AppConfig, rules: Rules, overrides: dict[str, Any]
) -> tuple[AppConfig, Rules]:
    effective_config = replace(
        config,
        scan=replace(
            config.scan,
            interval_seconds=overrides.get("scan_interval_seconds", config.scan.interval_seconds),
            stable_seconds=overrides.get("scan_stable_seconds", config.scan.stable_seconds),
        ),
        classification=replace(
            config.classification,
            auto_archive_threshold=overrides.get(
                "auto_archive_threshold", config.classification.auto_archive_threshold
            ),
            jav_enabled=overrides.get("jav_enabled", config.classification.jav_enabled),
            cat3_enabled=overrides.get("cat3_enabled", config.classification.cat3_enabled),
        ),
    )
    cat3_rules = rules.cat3
    extra_noise = tuple(overrides.get("cat3_noise_words", ()))
    if extra_noise:
        release_tags = list(cat3_rules.release_tags)
        for word in extra_noise:
            if word not in release_tags:
                release_tags.append(word)
        bracket_tags = frozenset(cat3_rules.bracket_tags) | frozenset(extra_noise)
        cat3_rules = replace(
            cat3_rules,
            release_tags=tuple(release_tags),
            bracket_tags=bracket_tags,
        )
    effective_rules = replace(
        rules,
        video_extensions=frozenset(
            overrides.get("video_extensions", rules.video_extensions)
        ),
        scan=replace(
            rules.scan,
            ffprobe_timeout_seconds=overrides.get(
                "ffprobe_timeout_seconds", rules.scan.ffprobe_timeout_seconds
            ),
            ignore_hidden=overrides.get("ignore_hidden", rules.scan.ignore_hidden),
            ignore_extensions=tuple(
                overrides.get("ignore_extensions", rules.scan.ignore_extensions)
            ),
            ignore_directories=tuple(
                overrides.get("ignore_directories", rules.scan.ignore_directories)
            ),
        ),
        cat3=cat3_rules,
    )
    return effective_config, effective_rules


def advanced_rules_snapshot(rules: Rules) -> dict[str, Any]:
    return {
        "naming": {
            "cat3_chinese": rules.naming.cat3_chinese,
            "cat3_english": rules.naming.cat3_english,
        },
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
            "tag_patterns": list(rules.cat3.tag_patterns),
            "ambiguous_tags": sorted(rules.cat3.ambiguous_tags),
            "bracket_tags": sorted(rules.cat3.bracket_tags),
            "series_keywords": list(rules.cat3.series_keywords),
            "series_separators": list(rules.cat3.series_separators),
            "weights": {key: rules.cat3.weights[key] for key in CAT3_WEIGHT_KEYS},
        },
        "scan": {
            "ffprobe_executable": rules.scan.ffprobe_executable,
            "subtitle_extensions": sorted(rules.scan.subtitle_extensions),
            "image_extensions": sorted(rules.scan.image_extensions),
            "nfo_extensions": sorted(rules.scan.nfo_extensions),
        },
    }


def apply_advanced_rules(base_rules: Rules, advanced: dict[str, Any]) -> Rules:
    """把高级规则覆盖合并进基础 Rules 并通过完整规则校验。"""

    if not isinstance(advanced, dict):
        raise RuntimeSettingError("高级规则必须是对象")
    unknown_sections = [section for section in advanced if section not in ADVANCED_RULE_FIELDS]
    if unknown_sections:
        raise RuntimeSettingError(f"高级规则包含未知分组: {', '.join(unknown_sections)}")
    candidate = rules_to_data(base_rules)
    for section, allowed_keys in ADVANCED_RULE_FIELDS.items():
        if section not in advanced:
            continue
        section_values = advanced[section]
        if not isinstance(section_values, dict):
            raise RuntimeSettingError(f"高级规则分组 {section} 必须是对象")
        unknown_keys = [key for key in section_values if key not in allowed_keys]
        if unknown_keys:
            raise RuntimeSettingError(
                f"高级规则 {section} 包含未知字段: {', '.join(unknown_keys)}"
            )
        for key, value in section_values.items():
            candidate[section][key] = value
    try:
        return parse_rules_data(candidate)
    except ConfigError as exc:
        raise RuntimeSettingError(str(exc)) from exc


def _load_advanced_override(database: Database) -> dict[str, Any] | None:
    raw = database.get_setting(ADVANCED_RULES_SETTING)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def effective_config_rules(
    database: Database, config: AppConfig, rules: Rules
) -> tuple[AppConfig, Rules]:
    overrides = load_runtime_overrides(database, config, rules)
    advanced = _load_advanced_override(database)
    base_rules = rules
    if advanced is not None:
        try:
            base_rules = apply_advanced_rules(rules, advanced)
        except RuntimeSettingError:
            base_rules = rules
    if not overrides:
        return config, base_rules
    return _apply_runtime_values(config, base_rules, overrides)


def build_draft_config_rules(
    database: Database,
    config: AppConfig,
    rules: Rules,
    settings_draft: dict[str, Any] | None = None,
    advanced_draft: dict[str, Any] | None = None,
) -> tuple[AppConfig, Rules]:
    """构建用于预览/应用校验的草稿有效配置与规则（不写数据库）。"""

    defaults = _defaults(config, rules)
    existing = load_runtime_overrides(database, config, rules)
    merged: dict[str, Any] = {**defaults, **existing}
    for key, value in (settings_draft or {}).items():
        merged[key] = validate_runtime_setting(key, value)

    if advanced_draft is None:
        stored_advanced = _load_advanced_override(database)
        base_rules = (
            apply_advanced_rules(rules, stored_advanced)
            if stored_advanced is not None
            else rules
        )
    else:
        base_rules = apply_advanced_rules(rules, advanced_draft)
    return _apply_runtime_values(config, base_rules, merged)


def save_advanced_rules(
    database: Database,
    base_rules: Rules,
    advanced: dict[str, Any],
    now_iso: str,
) -> Rules:
    validated = apply_advanced_rules(base_rules, advanced)
    database.set_setting(
        ADVANCED_RULES_SETTING,
        json.dumps(advanced, ensure_ascii=False),
        now_iso,
        log_result="advanced_rules=<updated>",
    )
    return validated


def reset_advanced_rules(database: Database) -> None:
    database.delete_settings([ADVANCED_RULES_SETTING])


def save_runtime_settings(
    database: Database, values: dict[str, Any], now_iso: str
) -> dict[str, Any]:
    if not isinstance(values, dict) or not values:
        raise RuntimeSettingError("没有提供要保存的设置项")
    validated: dict[str, Any] = {}
    for key, value in values.items():
        validated[key] = validate_runtime_setting(key, value)
    for key, value in validated.items():
        database.set_setting(key, _encode(value), now_iso)
    return validated


def reset_runtime_settings(database: Database) -> None:
    database.delete_settings(list(RUNTIME_SETTING_DEFS.keys()))
