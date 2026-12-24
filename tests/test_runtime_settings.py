"""运行时设置测试：校验、有效配置覆盖、Scanner/Analyzer 热更新。"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from app.analyzer import Analyzer, ProbeResult
from app.database import ItemStatus
from app.models import Decision, MediaType
from app.recognizers.classifier import classify
from app.runtime_settings import (
    RuntimeSettingError,
    advanced_rules_snapshot,
    apply_advanced_rules,
    build_draft_config_rules,
    effective_config_rules,
    reset_advanced_rules,
    reset_runtime_settings,
    save_advanced_rules,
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
            "ignore_directories": ["云盘缓存文件", "temp-*"],
            "cat3_noise_words": ["CustomTag"],
        },
        "2026-01-01T00:00:00+00:00",
    )
    assert saved["video_extensions"] == ["mp4", "mkv"]
    assert saved["ignore_extensions"] == [".part", ".mycache"]
    assert saved["ignore_directories"] == ["云盘缓存文件", "temp-*"]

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
    assert effective_rules.scan.ignore_directories == ("云盘缓存文件", "temp-*")
    assert "CustomTag" in effective_rules.cat3.release_tags
    assert "CustomTag" in effective_rules.cat3.bracket_tags
    assert "DVD" in effective_rules.cat3.release_tags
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
        ("ignore_directories", ["foo/bar"]),
        ("cat3_noise_words", [123]),
    ]:
        with pytest.raises(RuntimeSettingError):
            validate_runtime_setting(key, bad_value)

    # ignore_extensions / ignore_directories 允许为空
    assert validate_runtime_setting("ignore_extensions", []) == []
    assert validate_runtime_setting("ignore_directories", []) == []
    assert validate_runtime_setting("cat3_noise_words", []) == []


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


def test_scanner_ignores_configured_directories(env, clock):
    _write(env.download / "云盘缓存文件" / "nested" / "cache.mp4", b"not-real-video")
    _write(env.download / "SSNI-378-UC.mp4", b"video")
    scanner = Scanner(
        env.config,
        env.rules,
        env.database,
        clock=clock,
        analyzer=Analyzer(env.config, env.rules, probe=_probe_ok),
    )
    summary = scanner.scan_once()
    assert summary.new_items == 1
    assert summary.skipped >= 1
    assert (
        env.database.get_item_by_source_path(str(env.download / "云盘缓存文件")) is None
    )
    assert (
        env.database.get_item_by_source_path(str(env.download / "SSNI-378-UC.mp4"))
        is not None
    )


def test_scanner_honors_runtime_release_tags_and_video_extensions(env, clock):
    _write(env.download / "The.Movie.2001.CustomTag.mkv", b"video")
    _write(env.download / "Other.Movie.2002.xyz", b"video")

    save_runtime_settings(
        env.database,
        {
            "scan_stable_seconds": 1,
            "video_extensions": sorted(env.rules.video_extensions | {"xyz"}),
            "cat3_noise_words": ["CustomTag"],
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


def test_advanced_rules_override_validation_effective_and_reset(env):
    snapshot = advanced_rules_snapshot(env.rules)
    assert set(snapshot) == {"naming", "jav", "cat3", "scan"}
    assert snapshot["naming"]["cat3_chinese"] == env.rules.naming.cat3_chinese
    assert set(snapshot["jav"]["weights"]) == set(env.rules.jav.weights)
    assert set(snapshot["cat3"]["weights"]) == set(env.rules.cat3.weights)
    assert snapshot["scan"]["ffprobe_executable"] == env.rules.scan.ffprobe_executable

    draft = deepcopy(snapshot)
    draft["naming"]["cat3_chinese"] = "{title} [{year}]"
    draft["jav"]["weights"]["base"] = 0.5
    draft["cat3"]["year_min"] = 1950
    draft["scan"]["nfo_extensions"] = ["nfo", "xml"]

    validated = save_advanced_rules(
        env.database, env.rules, draft, "2026-01-01T00:00:00+00:00"
    )
    assert validated.naming.cat3_chinese == "{title} [{year}]"
    effective_config, effective_rules = effective_config_rules(
        env.database, env.config, env.rules
    )
    assert effective_rules.naming.cat3_chinese == "{title} [{year}]"
    assert effective_rules.jav.weights["base"] == 0.5
    assert effective_rules.cat3.year_min == 1950
    assert effective_rules.scan.nfo_extensions == frozenset({"nfo", "xml"})
    # 未覆盖的高级字段保持默认
    assert effective_rules.naming.cat3_english == env.rules.naming.cat3_english
    assert effective_rules.scan.ffprobe_executable == env.rules.scan.ffprobe_executable

    roundtrip = advanced_rules_snapshot(effective_rules)
    assert roundtrip["naming"]["cat3_chinese"] == "{title} [{year}]"
    assert roundtrip["jav"]["weights"]["base"] == 0.5

    for bad in [
        {"naming": {"cat3_chinese": "{title} 缺少年份"}},
        {"jav": {"pattern": "("}},
        {"jav": {"pattern": "(a+)+"}},
        {"jav": {"pattern": "a" * 1001}},
        {"jav": {"weights": {"base": 0.5}}},
        {"cat3": {"tag_patterns": ["(a*)*"]}},
        {"cat3": {"tag_patterns": ["b" * 1001]}},
        {"cat3": {"year_min": 2020, "year_max": 2000}},
        {"unknown": {}},
        {"jav": {"unknown_field": []}},
    ]:
        with pytest.raises(RuntimeSettingError):
            apply_advanced_rules(env.rules, bad)

    with pytest.raises(RuntimeSettingError):
        build_draft_config_rules(
            env.database,
            env.config,
            env.rules,
            {},
            {"jav": {"pattern": "missing_groups"}},
        )

    reset_advanced_rules(env.database)
    effective_config, effective_rules = effective_config_rules(
        env.database, env.config, env.rules
    )
    assert effective_rules.naming.cat3_chinese == env.rules.naming.cat3_chinese
    assert env.database.get_setting("advanced_rules") is None


def test_advanced_naming_template_applies_to_scanner(env, clock):
    _write(env.download / "戏梦巴黎.2003.mkv", b"video")
    draft = advanced_rules_snapshot(env.rules)
    draft["naming"]["cat3_chinese"] = "{title} [{year}]"
    save_advanced_rules(env.database, env.rules, draft, "2026-01-01T00:00:00+00:00")
    save_runtime_settings(
        env.database,
        {"scan_stable_seconds": 1},
        "2026-01-01T00:00:00+00:00",
    )
    scanner = Scanner(
        env.config,
        env.rules,
        env.database,
        clock=clock,
        analyzer=Analyzer(env.config, env.rules, probe=_probe_ok),
    )
    assert scanner.scan_once().new_items == 1
    clock.advance(2)
    summary = scanner.scan_once()
    assert summary.classified == 1
    item = env.database.get_item_by_source_path(str(env.download / "戏梦巴黎.2003.mkv"))
    assert item["cleaned_title"] == "戏梦巴黎 [2003]"
