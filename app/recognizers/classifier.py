"""分类器：JAV 优先 → CAT3 → 阈值与完整性决策。"""

from __future__ import annotations

from ..config import AppConfig, Rules
from ..models import (
    Cat3Recognition,
    ClassificationResult,
    Decision,
    JavRecognition,
    MediaType,
)
from .cat3 import recognize_cat3
from .jav import recognize_jav


def classify(name: str, config: AppConfig, rules: Rules) -> ClassificationResult:
    threshold = config.classification.auto_archive_threshold

    # 1. JAV 优先
    if config.classification.jav_enabled:
        jav_result = recognize_jav(name, rules)
        if jav_result is not None:
            auto = jav_result.confidence >= threshold and not jav_result.warnings
            decision = Decision.AUTO_CANDIDATE if auto else Decision.REVIEW_REQUIRED
            reasons = [
                f"识别为 JAV 番号 {jav_result.media_code}（置信度 {jav_result.confidence:.2f}，阈值 {threshold:.2f}）"
            ]
            if auto:
                reasons.append("置信度达到阈值且无未解决告警")
            else:
                reasons.append("置信度不足或存在未解决告警，需人工审核")
            return ClassificationResult(
                original_name=name,
                media_type=MediaType.JAV,
                confidence=jav_result.confidence,
                decision=decision,
                suggested_name=jav_result.media_code,
                target_folder="JAV",
                result=jav_result,
                reasons=reasons,
                warnings=list(jav_result.warnings),
            )

    # 2. CAT3
    if not config.classification.cat3_enabled:
        reasons = ["JAV 未命中，且 CAT3 识别已禁用"]
        return ClassificationResult(
            original_name=name,
            media_type=MediaType.UNKNOWN,
            confidence=0.0,
            decision=Decision.REVIEW_REQUIRED,
            suggested_name=None,
            target_folder=None,
            result=None,
            reasons=reasons,
            warnings=[],
        )

    cat3_result: Cat3Recognition = recognize_cat3(name, rules)
    if (
        cat3_result.chinese_title is None
        and cat3_result.english_title is None
        and cat3_result.year is None
    ):
        reasons = ["未识别为 JAV，也未识别出 CAT3 标题与年份"]
        reasons.extend(cat3_result.warnings)
        return ClassificationResult(
            original_name=name,
            media_type=MediaType.UNKNOWN,
            confidence=0.0,
            decision=Decision.REVIEW_REQUIRED,
            suggested_name=None,
            target_folder=None,
            result=cat3_result,
            reasons=reasons,
            warnings=list(cat3_result.warnings),
        )

    auto = (
        cat3_result.cleaned_title is not None
        and cat3_result.confidence >= threshold
        and not cat3_result.warnings
    )
    decision = Decision.AUTO_CANDIDATE if auto else Decision.REVIEW_REQUIRED

    reasons = [
        f"识别为 CAT3（置信度 {cat3_result.confidence:.2f}，阈值 {threshold:.2f}）"
    ]
    if cat3_result.cleaned_title is None:
        reasons.append("无正式标准名称（缺年份/年份歧义/仅英文不可靠或未识别出片名）")
    if cat3_result.warnings:
        reasons.append("存在未解决告警，需人工审核")
    if auto:
        reasons.append("字段完整且无未解决告警")

    return ClassificationResult(
        original_name=name,
        media_type=MediaType.CAT3,
        confidence=cat3_result.confidence,
        decision=decision,
        suggested_name=cat3_result.cleaned_title,
        target_folder="CAT3",
        result=cat3_result,
        reasons=reasons,
        warnings=list(cat3_result.warnings),
    )


__all__ = ["classify", "JavRecognition", "Cat3Recognition"]
