"""JAV 番号识别：可配置正则 + 多层校验 + 证据化置信度。"""

from __future__ import annotations

import re
from typing import Optional

from ..config import Rules
from ..models import JavRecognition, MediaType
from ..utils.text import normalize_text, strip_known_extension

_DOMAIN_AFTER_RE = re.compile(r"^\.(?P<domain>[A-Za-z]{2,10})(?![A-Za-z0-9])")


def _separator_bonus(sep: str, weights: dict[str, float]) -> tuple[float, str]:
    if sep == "-":
        return weights["separator_hyphen"], "-"
    if sep == "_":
        return weights["separator_underscore"], "_"
    if sep == " ":
        return weights["separator_space"], "空格"
    return weights["separator_none"], "无"


def recognize_jav(name: str, rules: Rules) -> Optional[JavRecognition]:
    """识别文件名/目录名中的 JAV 番号；未命中返回 None。

    标准番号统一为 ``LABEL-NUMBER`` 大写形式。候选按证据打分，
    低置信度候选仍返回结果，由分类器转人工审核。
    """

    original_name = name
    jav_rules = rules.jav
    weights = dict(jav_rules.weights)

    text = normalize_text(strip_known_extension(normalize_text(name), rules.video_extensions))
    compiled = re.compile(jav_rules.pattern, re.IGNORECASE)

    exclude_labels = set(jav_rules.exclude_labels)
    suffix_markers = set(jav_rules.suffix_markers)
    domain_suffixes = set(jav_rules.domain_suffixes)

    candidates: list[tuple[float, int, str, list[str], list[str]]] = []
    for match in compiled.finditer(text):
        label = match.group("label").upper()
        if not label or label in exclude_labels:
            continue

        number_raw = match.group("number")
        if not number_raw:
            continue
        number = int(number_raw)
        if any(low <= number <= high for low, high in jav_rules.reject_number_ranges):
            continue

        marker = match.group("marker")
        if marker is not None and marker.upper() not in suffix_markers:
            continue

        sep = match.group("sep") or ""
        evidence: list[str] = [f"匹配片段: {match.group(0)!r}"]
        warnings: list[str] = []

        sep_bonus, sep_desc = _separator_bonus(sep, weights)
        score = weights["base"] + sep_bonus
        evidence.append(f"标签={label}, 数字={number_raw}, 分隔符={sep_desc}")

        if len(number_raw) in (3, 4):
            score += weights["number_length_3_4"]
        else:
            score += weights["number_length_other"]

        if len(label) == 2 and sep == "":
            score -= weights["short_label_no_separator_penalty"]
            evidence.append("两字母标签且无分隔符，降低评分")

        if marker:
            score += weights["suffix_marker"]
            evidence.append(f"过滤附加标记: {marker.upper()}")

        domain_match = _DOMAIN_AFTER_RE.match(text[match.end():])
        if domain_match and domain_match.group("domain").lower() in domain_suffixes:
            score -= weights["domain_penalty"]
            warnings.append(f"候选 {label}-{number_raw} 后紧跟域名样式后缀，已降低评分")
            evidence.append(f"检测到域名后缀: .{domain_match.group('domain')}")

        score = max(0.0, min(1.0, score))
        code = f"{label}-{number_raw}"
        candidates.append((round(score, 2), match.start(), code, evidence, warnings))

    if not candidates:
        return None

    candidates.sort(key=lambda item: (item[0], item[2]), reverse=True)
    best_score, _start, best_code, best_evidence, best_warnings = candidates[0]

    evidence = list(best_evidence)
    warnings = list(best_warnings)
    for score, _pos, code, _ev, _warn in candidates[1:]:
        evidence.append(f"其他候选: {code} (评分 {score:.2f})")
        if best_score - score < 0.05:
            warnings.append(f"存在评分接近的番号候选: {best_code} / {code}")

    warnings_deduped = list(dict.fromkeys(warnings))
    evidence.append(f"综合置信度: {best_score:.2f}")

    return JavRecognition(
        media_type=MediaType.JAV,
        media_code=best_code,
        original_name=original_name,
        confidence=best_score,
        evidence=evidence,
        warnings=warnings_deduped,
    )
