"""分类决策与阈值测试。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.models import Cat3Recognition, Decision, JavRecognition, MediaType
from app.recognizers.classifier import classify


def test_jav_takes_priority_and_is_auto_candidate(config, rules):
    result = classify("SSNI-378-UC", config, rules)
    assert result.media_type is MediaType.JAV
    assert isinstance(result.result, JavRecognition)
    assert result.result.media_code == "SSNI-378"
    assert result.suggested_name == "SSNI-378"
    assert result.target_folder == "JAV"
    assert result.decision is Decision.AUTO_CANDIDATE
    assert result.confidence >= config.classification.auto_archive_threshold


def test_cat3_complete_sample_is_auto_candidate(config, rules):
    result = classify(
        "[戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT", config, rules
    )
    assert result.media_type is MediaType.CAT3
    assert isinstance(result.result, Cat3Recognition)
    assert result.suggested_name == "戏梦巴黎 (2003)"
    assert result.target_folder == "CAT3"
    assert result.decision is Decision.AUTO_CANDIDATE
    assert result.warnings == []


def test_english_only_complete_sample_is_auto_candidate(config, rules):
    result = classify(
        "The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT", config, rules
    )
    assert result.media_type is MediaType.CAT3
    assert result.suggested_name == "The Dreamers (2003)"
    assert result.decision is Decision.AUTO_CANDIDATE


def test_missing_year_requires_review(config, rules):
    result = classify("性愛三部曲~愛神 Eros [中文字幕]", config, rules)
    assert result.media_type is MediaType.CAT3
    assert result.suggested_name is None
    assert result.decision is Decision.REVIEW_REQUIRED
    assert result.warnings


def test_unrecognized_name_is_unknown_and_review(config, rules):
    result = classify("1080p", config, rules)
    assert result.media_type is MediaType.UNKNOWN
    assert result.suggested_name is None
    assert result.decision is Decision.REVIEW_REQUIRED


def test_threshold_boundary_accepts_equal_confidence(config, rules):
    # 仅英文干净样本置信度为 0.85，正好等于默认阈值
    result = classify(
        "The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT", config, rules
    )
    assert result.confidence == pytest.approx(0.85)
    assert result.decision is Decision.AUTO_CANDIDATE


def test_threshold_above_confidence_requires_review(config, rules):
    strict_config = replace(
        config,
        classification=replace(config.classification, auto_archive_threshold=0.90),
    )
    result = classify(
        "The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT", strict_config, rules
    )
    assert result.confidence == pytest.approx(0.85)
    assert result.decision is Decision.REVIEW_REQUIRED
    assert result.suggested_name == "The Dreamers (2003)"


def test_warnings_block_auto_even_if_confidence_reaches_strict_threshold(config, rules):
    lenient_config = replace(
        config,
        classification=replace(config.classification, auto_archive_threshold=0.80),
    )
    result = classify("性愛三部曲~愛神.Eros.2006", lenient_config, rules)
    assert result.confidence == pytest.approx(0.80)
    assert result.suggested_name == "愛神 (2006)"
    assert result.warnings
    assert result.decision is Decision.REVIEW_REQUIRED


def test_disabled_cat3_returns_unknown(config, rules):
    disabled = replace(
        config,
        classification=replace(
            config.classification, jav_enabled=False, cat3_enabled=False
        ),
    )
    result = classify("SSNI-378", disabled, rules)
    assert result.media_type is MediaType.UNKNOWN
    assert result.decision is Decision.REVIEW_REQUIRED
