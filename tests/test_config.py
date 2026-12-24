"""配置与规则加载、严格校验测试（仅使用临时目录）。"""

from __future__ import annotations

import copy

import pytest
import yaml

from app.config import ConfigError, load_config, load_rules


def _load_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _write_yaml(path, data):
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def test_valid_config_and_rules_load(config_path, rules_path):
    config, rules = load_config(config_path, rules_path)
    assert config.general.timezone == "Asia/Shanghai"
    assert config.general.dry_run is True
    assert config.paths.cat3 == "/media/CAT3"
    assert config.classification.auto_archive_threshold == pytest.approx(0.85)
    assert config.archive.never_overwrite is True
    assert rules.naming.cat3_chinese == "{title} ({year})"
    assert rules.naming.cat3_english == "{title} ({year})"
    assert "mkv" in rules.video_extensions
    jav_patterns = rules.jav.pattern
    assert "(?P<label>" in jav_patterns


def test_missing_config_file_raises(tmp_path, rules_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.yaml", rules_path)


def test_missing_rules_file_raises(tmp_path, config_path):
    with pytest.raises(ConfigError):
        load_config(config_path, tmp_path / "missing-rules.yaml")


def test_missing_config_field_raises(tmp_path, config_path, rules_path):
    data = copy.deepcopy(_load_yaml(config_path))
    del data["archive"]["verify_sha256"]
    broken = tmp_path / "config.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="verify_sha256"):
        load_config(broken, rules_path)


def test_unknown_config_field_raises(tmp_path, config_path, rules_path):
    data = copy.deepcopy(_load_yaml(config_path))
    data["general"]["unexpected"] = 1
    broken = tmp_path / "config.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="未知字段"):
        load_config(broken, rules_path)


@pytest.mark.parametrize("bad_threshold", [0, 0.0, -0.1, 1.01, "0.85", True])
def test_invalid_threshold_raises(tmp_path, config_path, rules_path, bad_threshold):
    data = copy.deepcopy(_load_yaml(config_path))
    data["classification"]["auto_archive_threshold"] = bad_threshold
    broken = tmp_path / "config.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError):
        load_config(broken, rules_path)


def test_never_overwrite_false_raises(tmp_path, config_path, rules_path):
    data = copy.deepcopy(_load_yaml(config_path))
    data["archive"]["never_overwrite"] = False
    broken = tmp_path / "config.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="never_overwrite"):
        load_config(broken, rules_path)


def test_relative_path_raises(tmp_path, config_path, rules_path):
    data = copy.deepcopy(_load_yaml(config_path))
    data["paths"]["download"] = "downloads"
    broken = tmp_path / "config.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="绝对路径"):
        load_config(broken, rules_path)


def test_scan_interval_must_be_positive_int(tmp_path, config_path, rules_path):
    data = copy.deepcopy(_load_yaml(config_path))
    data["scan"]["interval_seconds"] = 0
    broken = tmp_path / "config.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError):
        load_config(broken, rules_path)

    data = copy.deepcopy(_load_yaml(config_path))
    data["scan"]["stable_seconds"] = True
    _write_yaml(broken, data)
    with pytest.raises(ConfigError):
        load_config(broken, rules_path)


def test_invalid_yaml_raises(tmp_path, rules_path):
    bad = tmp_path / "config.yaml"
    bad.write_text("general: [\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad, rules_path)


def test_rules_missing_field_raises(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    del data["naming"]["cat3_chinese"]
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="cat3_chinese"):
        load_rules(broken)


def test_invalid_jav_regex_raises(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    data["jav"]["pattern"] = "(?P<label>[A-Za-z"
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError):
        load_rules(broken)


def test_jav_regex_missing_group_raises(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    data["jav"]["pattern"] = r"(?<![A-Za-z0-9])(?P<label>[A-Za-z]{2,6})(?![A-Za-z0-9])"
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="命名分组"):
        load_rules(broken)


def test_naming_template_missing_placeholder_raises(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    data["naming"]["cat3_chinese"] = "{title}"
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="占位符"):
        load_rules(broken)


def test_removed_cat3_tag_fields_are_rejected(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    data["cat3"]["tag_patterns"] = ["([0-9"]
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="未知字段"):
        load_rules(broken)


def test_year_range_order_raises(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    data["cat3"]["year_min"] = 2100
    data["cat3"]["year_max"] = 2000
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="year_min"):
        load_rules(broken)


def test_scan_rules_loaded(rules_path):
    rules = load_rules(rules_path)
    assert rules.scan.ignore_hidden is True
    assert "云盘缓存文件" in rules.scan.ignore_directories
    assert ".part" in rules.scan.ignore_extensions
    assert ".!qb" in rules.scan.ignore_extensions
    assert ".xltd" in rules.scan.ignore_extensions
    assert ".xltd.cfg" in rules.scan.ignore_extensions
    assert ".td" in rules.scan.ignore_extensions
    assert ".td.cfg" in rules.scan.ignore_extensions
    assert ".!ut" in rules.scan.ignore_extensions
    assert ".bc!" in rules.scan.ignore_extensions
    assert ".baiduyun.p.downloading" in rules.scan.ignore_extensions
    assert ".opdownload" in rules.scan.ignore_extensions
    assert ".partial" in rules.scan.ignore_extensions
    assert ".jc!" in rules.scan.ignore_extensions
    assert rules.scan.ffprobe_executable == "ffprobe"
    assert rules.scan.ffprobe_timeout_seconds == 30
    assert "srt" in rules.scan.subtitle_extensions
    assert "jpg" in rules.scan.image_extensions
    assert "nfo" in rules.scan.nfo_extensions


def test_missing_scan_section_raises(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    del data["scan"]
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="scan"):
        load_rules(broken)


def test_ignore_extension_without_dot_raises(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    data["scan"]["ignore_extensions"].append("part")
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="ignore_extensions"):
        load_rules(broken)


def test_ignore_directory_with_path_separator_raises(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    data["scan"]["ignore_directories"].append("foo/bar")
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError, match="ignore_directories"):
        load_rules(broken)


def test_ffprobe_timeout_must_be_positive(tmp_path, rules_path):
    data = copy.deepcopy(_load_yaml(rules_path))
    data["scan"]["ffprobe_timeout_seconds"] = 0
    broken = tmp_path / "rules.yaml"
    _write_yaml(broken, data)
    with pytest.raises(ConfigError):
        load_rules(broken)
