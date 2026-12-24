"""运行时设置：持久化覆盖 config.yaml / rules.yaml 中的可热更新项。

值保存在 SQLite `runtime_settings` 表，优先于启动时加载的配置；
WebUI 保存后立即对后台扫描线程与后续扫描/分析生效，重启仍保留。
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any

from .config import AppConfig, Rules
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
    "cat3_release_tags": {
        "label": "CAT3 发行/语言标签",
        "group": "rules",
        "type": "list",
        "help": "每行一个标签词；出现在年份之后或独立片段时按发行标签清理，避免误入片名。",
    },
}

_EXTENSION_PATTERN = re.compile(r"^[A-Za-z0-9]+$")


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
        "cat3_release_tags": list(rules.cat3.release_tags),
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
            if text not in seen:
                seen.add(text)
                result.append(text)
        if not result and key != "ignore_extensions":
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


def effective_config_rules(
    database: Database, config: AppConfig, rules: Rules
) -> tuple[AppConfig, Rules]:
    overrides = load_runtime_overrides(database, config, rules)
    if not overrides:
        return config, rules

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
        ),
        cat3=replace(
            rules.cat3,
            release_tags=tuple(
                overrides.get("cat3_release_tags", rules.cat3.release_tags)
            ),
        ),
    )
    return effective_config, effective_rules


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
