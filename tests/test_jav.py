"""JAV 番号识别测试。"""

from __future__ import annotations

import pytest

from app.models import MediaType
from app.recognizers.jav import recognize_jav

GIVEN_SAMPLES = [
    ("SSNI-378-UC", "SSNI-378"),
    ("hmn-204ch", "HMN-204"),
    ("mide-832ch", "MIDE-832"),
    ("JUY-723-C", "JUY-723"),
    ("jn899.vip_SSNI-841", "SSNI-841"),
]


@pytest.mark.parametrize("name,expected", GIVEN_SAMPLES)
def test_given_samples(name, expected, rules):
    result = recognize_jav(name, rules)
    assert result is not None
    assert result.media_type is MediaType.JAV
    assert result.media_code == expected
    assert result.original_name == name
    assert result.confidence >= 0.85
    assert result.warnings == []
    assert result.evidence


@pytest.mark.parametrize(
    "name,expected",
    [
        ("SSNI-378-UC.mp4", "SSNI-378"),
        ("SSNI-378.mkv", "SSNI-378"),
        ("ssni_378", "SSNI-378"),
        ("ssni 378", "SSNI-378"),
        ("prefix-text_SSNI-378_中文", "SSNI-378"),
        ("JUY-723-c", "JUY-723"),
    ],
)
def test_extension_separators_and_surrounding_text(name, expected, rules):
    result = recognize_jav(name, rules)
    assert result is not None
    assert result.media_code == expected


@pytest.mark.parametrize(
    "name",
    [
        "H264",
        "x265",
        "1080p",
        "10bit",
        "HEVC",
        "DTS5.1",
        "HDR10",
        "The.Dreamers.2003.1080p.x264.BluRay",
        "Movie.Name.2020",
        "AC3-CMCT",
    ],
)
def test_no_false_positive(name, rules):
    assert recognize_jav(name, rules) is None


def test_domain_like_candidate_gets_low_confidence(rules):
    result = recognize_jav("jn899.vip", rules)
    if result is not None:
        assert result.confidence < 0.60
        assert result.warnings
