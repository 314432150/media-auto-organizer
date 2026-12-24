"""领域模型与枚举。识别器只返回这里的纯数据结构，不做任何文件操作。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Union


class MediaType(str, Enum):
    JAV = "JAV"
    CAT3 = "CAT3"
    UNKNOWN = "UNKNOWN"


class Decision(str, Enum):
    AUTO_CANDIDATE = "AUTO_CANDIDATE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


@dataclass(frozen=True)
class JavRecognition:
    media_type: MediaType
    media_code: str
    original_name: str
    confidence: float
    evidence: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "media_type": self.media_type.value,
            "media_code": self.media_code,
            "original_name": self.original_name,
            "confidence": self.confidence,
            "evidence": list(self.evidence),
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class Cat3Recognition:
    original_name: str
    chinese_title: Optional[str]
    english_title: Optional[str]
    year: Optional[int]
    release_tags: list[str] = field(default_factory=list)
    cleaned_title: Optional[str] = None
    confidence: float = 0.0
    warnings: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    media_type: MediaType = MediaType.CAT3

    def to_dict(self) -> dict[str, Any]:
        return {
            "media_type": self.media_type.value,
            "original_name": self.original_name,
            "chinese_title": self.chinese_title,
            "english_title": self.english_title,
            "year": self.year,
            "release_tags": list(self.release_tags),
            "cleaned_title": self.cleaned_title,
            "confidence": self.confidence,
            "warnings": list(self.warnings),
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True)
class ClassificationResult:
    original_name: str
    media_type: MediaType
    confidence: float
    decision: Decision
    suggested_name: Optional[str]
    target_folder: Optional[str]
    result: Optional[Union[JavRecognition, Cat3Recognition]] = None
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "original_name": self.original_name,
            "media_type": self.media_type.value,
            "confidence": self.confidence,
            "decision": self.decision.value,
            "suggested_name": self.suggested_name,
            "target_folder": self.target_folder,
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
        }
        data["result"] = self.result.to_dict() if self.result is not None else None
        return data
