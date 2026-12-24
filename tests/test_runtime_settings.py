"""运行时设置测试：校验、有效配置覆盖、Scanner/Analyzer 热更新。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.analyzer import Analyzer, ProbeResult
from app.database import ItemStatus
from app.models import Decision, MediaType
from app.recognizers.classifier import classify
from app.runtime_settings import (
    RuntimeSettingError,
    effective_config_rules,
    reset_runtime_settings,
    save_runtime_settings,
    settings_items,
    validate_runtime_setting,
)
from app.scanner import Scanner

STABLE = 300


def _write(path: Path, content: bytes = b"video") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _probe_ok(path: Path) -> ProbeResult:
    return ProbeResult(True, "h264", None)


def test_runtime_settings_defaults_overrides_and_validation(env):
    defaults_config, defaults_rules = effective_config_rules(
        env.database, env.config, env.rules
    )
    assert defaults_config == env.config
    assert defaults_rules == env.rules

    saved = save_runtime_settings(
        env.database,
        {
            "scan_interval_seconds": 15,
            "scan_stable_seconds": 20,
            "ffprobe_timeout_seconds": 5,
            "ignore_hidden": False,
            "auto_archive_threshold": 0.9,
            "jav_enabled": False,
            "cat3_enabled": True,
            "video_extensions": ["mp4", ".mkv", "mp4"],
            "ignore_extensions": [".part", ".mycache"],
            "cat3_release_tags": ["DVD", "Mandarin", "CustomTag"],
        },
        "2026-01-01T00:00:00+00:00",
    )
    assert saved["video_extensions"] == ["mp4", "mkv"]
    assert saved["ignore_extensions"] == [".part", ".mycache"]

    effective_config, effective_rules = effective_config_rules(
        env.database, env.config, env.rules
    )
    assert effective_config.scan.interval_seconds == 15
    assert effective_config.scan.stable_seconds == 20
    assert effective_config.classification.auto_archive_threshold == 0.9
    assert effective_config.classification.jav_enabled is False
    assert effective_config.classification.cat3_enabled is True
    assert effective_rules.scan.ffprobe_timeout_seconds == 5
    assert effective_rules.scan.ignore_hidden is False
    assert effective_rules.video_extensions == frozenset({"mp4", "mkv"})
    assert effective_rules.scan.ignore_extensions == (".part", ".mycache")
    assert effective_rules.cat3.release_tags == ("DVD", "Mandarin", "CustomTag")
    # 未覆盖字段保持原值
    assert effective_rules.scan.ffprobe_executable == env.rules.scan.ffprobe_executable

    items = {item["key"]: item for item in settings_items(env.database, env.config, env.rules)}
    assert items["scan_stable_seconds"]["value"] == 20
    assert items["scan_stable_seconds"]["default"] == env.config.scan.stable_seconds
    assert items["scan_stable_seconds"]["override"] is True
    assert items["ignore_hidden"]["value"] is False
    assert items["ignore_hidden"]["override"] is True
    assert items["video_extensions"]["value"] == ["mp4", "mkv"]

    reset_runtime_settings(env.database)
    effective_config, effective_rules = effective_config_rules(
        env.database, env.config, env.rules
    )
    assert effective_config.scan.stable_seconds == env.config.scan.stable_seconds
    assert effective_rules.video_extensions == env.rules.video_extensions
    items = {item["key"]: item for item in settings_items(env.database, env.config, env.rules)}
    assert items["scan_stable_seconds"]["override"] is False

    for key, bad_value in [
        ("unknown_key", 1),
        ("scan_stable_seconds", 0),
        ("scan_interval_seconds", True),
        ("auto_archive_threshold", 1.5),
        ("jav_enabled", "yes"),
        ("video_extensions", []),
        ("video_extensions", ["bad ext"]),
        ("ignore_extensions", ["part"]),
        ("cat3_release_tags", []),
    ]:
        with pytest.raises(RuntimeSettingError):
            validate_runtime_setting(key, bad_value)

    # ignore_extensions 允许为空
    assert validate_runtime_setting("ignore_extensions", []) == []


def test_scanner_honors_runtime_stable_seconds(env, clock):
    _write(env.download / "SSNI-378-UC.mp4", b"video")
    save_runtime_settings(
        env.database,
        {"scan_stable_seconds": 10},
        "2026-01-01T00:00:00+00:00",
    )
    scanner = Scanner(
        env.config,
        env.rules,
        env.database,
        clock=clock,
        analyzer=Analyzer(env.config, env.rules, probe=_probe_ok),
    )
    first = scanner.scan_once()
    assert first.new_items == 1
    clock.advance(15)
    second = scanner.scan_once()
    assert second.classified == 1
    item = env.database.get_item_by_source_path(str(env.download / "SSNI-378-UC.mp4"))
    assert item["status"] == ItemStatus.CLASSIFIED.value


def test_scanner_honors_runtime_release_tags_and_video_extensions(env, clock):
    _write(env.download / "The.Movie.2001.CustomTag.mkv", b"video")
    _write(env.download / "Other.Movie.2002.xyz", b"video")

    save_runtime_settings(
        env.database,
        {
            "scan_stable_seconds": 1,
            "video_extensions": sorted(env.rules.video_extensions | {"xyz"}),
            "cat3_release_tags": list(env.rules.cat3.release_tags) + ["CustomTag"],
        },
        "2026-01-01T00:00:00+00:00",
    )
    scanner = Scanner(
        env.config,
        env.rules,
        env.database,
        clock=clock,
        analyzer=Analyzer(env.config, env.rules, probe=_probe_ok),
    )
    first = scanner.scan_once()
    assert first.new_items == 2
    clock.advance(2)
    second = scanner.scan_once()
    assert second.classified == 2

    first_item = env.database.get_item_by_source_path(
        str(env.download / "The.Movie.2001.CustomTag.mkv")
    )
    assert first_item["cleaned_title"] == "The Movie (2001)"
    second_item = env.database.get_item_by_source_path(
        str(env.download / "Other.Movie.2002.xyz")
    )
    assert second_item["cleaned_title"] == "Other Movie (2002)"


def test_classification_runtime_overrides(env):
    save_runtime_settings(
        env.database,
        {"jav_enabled": False, "auto_archive_threshold": 0.99},
        "2026-01-01T00:00:00+00:00",
    )
    effective_config, effective_rules = effective_config_rules(
        env.database, env.config, env.rules
    )
    jav_disabled = classify("SSNI-378.mp4", effective_config, effective_rules)
    assert jav_disabled.media_type is not MediaType.JAV
    assert jav_disabled.decision is Decision.REVIEW_REQUIRED

    # 阈值提高后低置信度结果进入审核
    save_runtime_settings(
        env.database,
        {"jav_enabled": True, "auto_archive_threshold": 0.99},
        "2026-01-01T00:00:00+00:00",
    )
    effective_config, effective_rules = effective_config_rules(
        env.database, env.config, env.rules
    )
    strict = classify("SSNI-378-UC.mp4", effective_config, effective_rules)
    assert strict.decision is Decision.REVIEW_REQUIRED
