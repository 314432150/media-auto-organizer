"""CAT3 标题识别、清洗与命名规则测试。"""

from __future__ import annotations

import re
from dataclasses import replace

import pytest

from app.models import Decision
from app.recognizers.cat3 import recognize_cat3
from app.recognizers.classifier import classify


@pytest.mark.parametrize(
    "name,zh,en,year,cleaned",
    [
        (
            "[戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT",
            "戏梦巴黎",
            "The Dreamers",
            2003,
            "戏梦巴黎 (2003)",
        ),
        (
            "银饰[完整未删节]Silver.Ornaments.Uncut.2005",
            "银饰",
            "Silver Ornaments Uncut",
            2005,
            "银饰 (2005)",
        ),
        (
            "监禁姐妹教师.Confinement.Sister.Teachers.2006.HD720P.H264.AAC.Japanese.CHS",
            "监禁姐妹教师",
            "Confinement Sister Teachers",
            2006,
            "监禁姐妹教师 (2006)",
        ),
        (
            "The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT",
            None,
            "The Dreamers",
            2003,
            "The Dreamers (2003)",
        ),
        (
            "机密重案之致命诱惑.Rock.on.Fire.1994.DVD.720P.H264.AAC.Mandarin",
            "机密重案之致命诱惑",
            "Rock on Fire",
            1994,
            "机密重案之致命诱惑 (1994)",
        ),
    ],
)
def test_given_samples_and_english_only(name, zh, en, year, cleaned, rules):
    result = recognize_cat3(name, rules)
    assert result.original_name == name
    assert result.chinese_title == zh
    assert result.english_title == en
    assert result.year == year
    assert result.cleaned_title == cleaned
    assert result.confidence >= 0.85
    assert result.warnings == []
    assert result.evidence


def test_missing_year_goes_to_review_without_fabricating(rules):
    result = recognize_cat3("性愛三部曲~愛神 Eros [中文字幕]", rules)
    assert result.chinese_title == "愛神"
    assert result.english_title == "Eros"
    assert result.year is None
    assert result.cleaned_title is None
    assert any("年份" in warning for warning in result.warnings)
    assert any("系列前缀" in warning for warning in result.warnings)
    assert result.confidence < 0.85


def test_chinese_title_used_alone_even_if_english_exists(rules):
    result = recognize_cat3(
        "[戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT", rules
    )
    assert result.cleaned_title == "戏梦巴黎 (2003)"
    assert "Dreamers" not in result.cleaned_title
    assert "The" not in result.cleaned_title


def test_single_space_and_halfwidth_year_parentheses(rules):
    result = recognize_cat3("银饰.2005.1080p", rules)
    assert result.cleaned_title == "银饰 (2005)"
    assert re.fullmatch(r"银饰 \(2005\)", result.cleaned_title)
    assert "  " not in result.cleaned_title


def test_chinese_only_title(rules):
    result = recognize_cat3("银饰.2005.1080p", rules)
    assert result.chinese_title == "银饰"
    assert result.english_title is None
    assert result.year == 2005
    assert result.warnings == []


def test_english_only_title_internal_spaces(rules):
    result = recognize_cat3("The.Grand.Budapest.Hotel.2014.1080p.BluRay", rules)
    assert result.chinese_title is None
    assert result.english_title == "The Grand Budapest Hotel"
    assert result.cleaned_title == "The Grand Budapest Hotel (2014)"
    assert result.confidence >= 0.85
    assert result.warnings == []


def test_english_only_missing_year(rules):
    result = recognize_cat3("The.Dreamers.1080p.BluRay", rules)
    assert result.year is None
    assert result.cleaned_title is None
    assert any("年份" in warning for warning in result.warnings)


@pytest.mark.parametrize(
    "name",
    [
        "Movie.Name.2160p.BluRay.x264",
        "Some.Movie.1920x1080.1080p",
        "[Movie].2160p",
        "Movie.10bit.HEVC",
    ],
)
def test_year_not_extracted_from_resolution_or_codec_numbers(name, rules):
    result = recognize_cat3(name, rules)
    assert result.year is None
    assert result.cleaned_title is None


def test_multiple_year_candidates_are_not_guessed(rules):
    result = recognize_cat3("Some.Movie.1999.2003.1080p", rules)
    assert result.year is None
    assert result.cleaned_title is None
    assert any("多个年份候选" in warning for warning in result.warnings)
    assert result.confidence < 0.85


def test_year_like_number_in_title_is_not_guessed(rules):
    # 片名开头含年份样式数字：存在两个年份候选，安全起见不猜
    result = recognize_cat3("2001.A.Space.Odyssey.1968.1080p", rules)
    assert result.year is None
    assert result.cleaned_title is None
    assert any("多个年份候选" in warning for warning in result.warnings)


def test_title_containing_release_keyword_is_not_cut(rules):
    # 发行关键词在片名开头：保留
    result = recognize_cat3("Uncut.Gems.2019.1080p", rules)
    assert result.english_title == "Uncut Gems"
    assert result.cleaned_title == "Uncut Gems (2019)"
    assert result.warnings == []

    # 无内置标签词典时不再猜测 Uncut 是否尾随标签：保留片名，交由 TMDB/预览校验
    result2 = recognize_cat3("The.Uncut.2008.1080p", rules)
    assert result2.english_title == "The Uncut"
    assert result2.cleaned_title == "The Uncut (2008)"
    assert result2.warnings == []


def test_trailing_noise_word_stripped_only_when_configured(rules):
    fallback = recognize_cat3("Silver.Ornaments.Uncut.2005", rules)
    assert fallback.english_title == "Silver Ornaments Uncut"
    assert fallback.year == 2005

    augmented = replace(
        rules,
        cat3=replace(rules.cat3, extra_noise_words=("Uncut",)),
    )
    result = recognize_cat3("Silver.Ornaments.Uncut.2005", augmented)
    assert result.english_title == "Silver Ornaments"
    assert result.year == 2005
    assert "uncut" in result.release_tags
    assert result.warnings == []


def test_title_order_abnormal_is_reported(rules, config):
    result = recognize_cat3("The.Dreamers.戏梦巴黎.2003", rules)
    assert result.chinese_title == "戏梦巴黎"
    assert result.english_title == "The Dreamers"
    assert result.year == 2003
    assert any("顺序异常" in warning for warning in result.warnings)
    assert result.confidence < 0.85
    assert result.cleaned_title == "戏梦巴黎 (2003)"

    verdict = classify("The.Dreamers.戏梦巴黎.2003", config, rules)
    assert verdict.decision is Decision.REVIEW_REQUIRED


def test_series_prefix_with_year_is_reviewed(rules):
    result = recognize_cat3("性愛三部曲~愛神.Eros.2006", rules)
    assert result.chinese_title == "愛神"
    assert result.english_title == "Eros"
    assert result.year == 2006
    assert any("系列前缀" in warning for warning in result.warnings)
    assert result.cleaned_title == "愛神 (2006)"
    assert result.confidence < 0.85


def test_unknown_suffix_after_year_is_tolerated_as_noise(rules, config):
    result = recognize_cat3("Movie.2003.ExtraStuff", rules)
    assert result.year == 2003
    assert result.english_title == "Movie"
    assert result.warnings == []
    assert result.cleaned_title == "Movie (2003)"
    assert result.confidence >= 0.85
    assert any("忽略年份后内容" in item for item in result.evidence)
    verdict = classify("Movie.2003.ExtraStuff", config, rules)
    assert verdict.decision is Decision.AUTO_CANDIDATE


def test_sequel_digit_and_noisy_suffix_tolerated(rules, config):
    result = recognize_cat3(
        "天蝎座之夜3ScorpioNights3（2022）高清中字98堂特供版.mp4", rules
    )
    assert result.chinese_title == "天蝎座之夜3"
    assert result.english_title == "ScorpioNights3"
    assert result.year == 2022
    assert result.warnings == []
    assert result.cleaned_title == "天蝎座之夜3 (2022)"
    assert result.confidence >= 0.85
    assert any("忽略年份后内容" in item for item in result.evidence)
    verdict = classify("天蝎座之夜3ScorpioNights3（2022）高清中字98堂特供版.mp4", config, rules)
    assert verdict.decision is Decision.AUTO_CANDIDATE
    assert verdict.suggested_name == "天蝎座之夜3 (2022)"


def test_release_tags_are_collected(rules):
    result = recognize_cat3(
        "[戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT", rules
    )
    joined = " ".join(result.release_tags)
    for tag in ("uncut", "bluray", "720p", "x264", "ac3", "cmct"):
        assert tag in joined


def test_temporary_video_extension_is_ignored(rules):
    result = recognize_cat3("银饰.2005.1080p.mkv", rules)
    assert result.cleaned_title == "银饰 (2005)"
