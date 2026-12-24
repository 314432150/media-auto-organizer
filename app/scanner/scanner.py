"""下载目录扫描与状态机推进（只读文件系统，不移动/删除任何文件）。"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from ..analyzer.analyzer import AnalysisResult, Analyzer
from ..analyzer.ffprobe import FFprobeNotFoundError
from ..config import AppConfig, Rules
from ..database.repository import Database, ReviewTaskInput
from ..database.schema import (
    DONE_STATUSES,
    PROTECTED_STATUSES,
    InvalidTransitionError,
    ItemStatus,
)
from ..models import Decision
from ..runtime_settings import effective_config_rules
from ..utils.files import (
    collect_files,
    is_ignored_directory,
    is_ignored_name,
    is_video_candidate,
)
from .signature import compute_entry_signature


class ScanError(RuntimeError):
    """扫描无法进行（如下载目录不存在）。"""


@dataclass(frozen=True)
class ScanEvent:
    source_path: str
    action: str
    status: str
    message: str = ""


@dataclass
class ScanSummary:
    new_items: int = 0
    signature_changed: int = 0
    stabilizing: int = 0
    ready: int = 0
    classified: int = 0
    review_required: int = 0
    failed: int = 0
    unchanged: int = 0
    skipped: int = 0
    recovered: int = 0
    events: list[ScanEvent] = field(default_factory=list)


def _to_iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _from_iso(value: str) -> float:
    return datetime.fromisoformat(value).timestamp()


class Scanner:
    def __init__(
        self,
        config: AppConfig,
        rules: Rules,
        database: Database,
        *,
        clock: Callable[[], float] = time.time,
        analyzer: Optional[Analyzer] = None,
    ) -> None:
        self._config = config
        self._rules = rules
        self._db = database
        self._clock = clock
        self._analyzer = analyzer or Analyzer(config, rules, database=database)

    def runtime_interval_override(self) -> Optional[int]:
        raw = self._db.get_setting("scan_interval_seconds")
        if raw is None:
            return None
        try:
            value = int(raw)
        except ValueError:
            return None
        return value if value >= 1 else None

    def scan_once(self) -> ScanSummary:
        summary = ScanSummary()
        now = float(self._clock())
        now_iso = _to_iso(now)
        config, rules = effective_config_rules(self._db, self._config, self._rules)

        summary.recovered = self._db.recover_incomplete(now_iso)

        download_root = Path(config.paths.download)
        if not download_root.exists() or not download_root.is_dir():
            raise ScanError(f"下载目录不存在或不是目录: {download_root}")

        seen: set[str] = set()
        entries = sorted(download_root.iterdir(), key=lambda path: path.name)
        for entry in entries:
            if entry.is_symlink():
                summary.skipped += 1
                continue
            if is_ignored_name(entry.name, rules.scan):
                summary.skipped += 1
                continue
            if entry.is_dir() and is_ignored_directory(entry.name, rules.scan):
                summary.skipped += 1
                continue
            if entry.is_dir():
                try:
                    snapshots = collect_files(entry, rules)
                except OSError as exc:
                    summary.skipped += 1
                    summary.events.append(
                        ScanEvent(str(entry), "skipped", "SKIPPED", f"无法遍历目录: {exc}")
                    )
                    continue
                if not any(
                    is_video_candidate(Path(snapshot.path).name, rules.video_extensions)
                    for snapshot in snapshots
                ):
                    summary.skipped += 1
                    continue
            elif entry.is_file():
                if not is_video_candidate(entry.name, rules.video_extensions):
                    summary.skipped += 1
                    continue
            else:
                summary.skipped += 1
                continue

            source_path = str(entry)
            seen.add(source_path)
            try:
                signature = compute_entry_signature(entry, rules)
            except OSError as exc:
                summary.skipped += 1
                summary.events.append(
                    ScanEvent(source_path, "skipped", "SKIPPED", f"无法计算签名: {exc}")
                )
                continue
            self._process_entry(
                entry, source_path, signature, now, now_iso, summary, config, rules
            )

        self._fail_missing_active_items(seen, now_iso, summary)
        return summary

    def _fail_missing_active_items(
        self, seen: set[str], now_iso: str, summary: ScanSummary
    ) -> None:
        for source_path in self._db.list_active_source_paths():
            if source_path in seen:
                continue
            if Path(source_path).exists():
                continue
            item = self._db.get_item_by_source_path(source_path)
            if item is None:
                continue
            try:
                self._db.transition_status(
                    item["id"],
                    ItemStatus.FAILED,
                    now_iso,
                    operation="SOURCE_MISSING",
                    error_message="源路径已不存在",
                )
            except (InvalidTransitionError, KeyError):
                continue
            summary.failed += 1
            summary.events.append(
                ScanEvent(source_path, "failed", ItemStatus.FAILED.value, "源路径已不存在")
            )

    def _process_entry(
        self,
        entry: Path,
        source_path: str,
        signature,
        now: float,
        now_iso: str,
        summary: ScanSummary,
        config: AppConfig,
        rules: Rules,
    ) -> None:
        db = self._db
        item = db.get_item_by_source_path(source_path)
        if item is None:
            db.create_item(source_path, signature.digest, now_iso)
            summary.new_items += 1
            summary.events.append(
                ScanEvent(
                    source_path,
                    "discovered",
                    ItemStatus.STABILIZING.value,
                    "新发现条目，等待稳定",
                )
            )
            return

        status = ItemStatus(item["status"])

        if signature.digest != item["source_signature"]:
            if status in PROTECTED_STATUSES:
                summary.unchanged += 1
                summary.events.append(
                    ScanEvent(
                        source_path,
                        "protected",
                        status.value,
                        "条目处于归档阶段，忽略源变化",
                    )
                )
                return
            db.update_signature_and_reset(item["id"], signature.digest, now_iso)
            summary.signature_changed += 1
            summary.events.append(
                ScanEvent(
                    source_path,
                    "signature_changed",
                    ItemStatus.STABILIZING.value,
                    "源内容变化，重新等待稳定",
                )
            )
            return

        if status == ItemStatus.STABILIZING:
            since_raw = item["signature_since"] or item["updated_at"]
            elapsed = now - _from_iso(since_raw)
            stable_seconds = config.scan.stable_seconds
            if elapsed < stable_seconds:
                summary.stabilizing += 1
                summary.events.append(
                    ScanEvent(
                        source_path,
                        "stabilizing",
                        status.value,
                        f"等待稳定 ({elapsed:.0f}/{stable_seconds}s)",
                    )
                )
                return

            # 再次计算签名，确认等待期间没有变化
            try:
                recheck = compute_entry_signature(entry, rules)
            except OSError as exc:
                self._fail_item(item["id"], source_path, str(exc), now_iso, summary)
                return
            if recheck.digest != signature.digest:
                db.update_signature_and_reset(item["id"], recheck.digest, now_iso)
                summary.signature_changed += 1
                summary.events.append(
                    ScanEvent(
                        source_path,
                        "signature_changed",
                        ItemStatus.STABILIZING.value,
                        "稳定确认时签名再次变化，重新等待",
                    )
                )
                return

            db.transition_status(item["id"], ItemStatus.READY, now_iso)
            status = ItemStatus.READY
            summary.ready += 1
            summary.events.append(
                ScanEvent(source_path, "ready", status.value, "签名稳定，确认就绪")
            )

        if status == ItemStatus.READY:
            self._analyze_ready(entry, item, now_iso, summary, config, rules)
            return

        if status in DONE_STATUSES:
            summary.unchanged += 1
            return

        summary.unchanged += 1

    def _fail_item(
        self,
        item_id: int,
        source_path: str,
        message: str,
        now_iso: str,
        summary: ScanSummary,
        *,
        operation: str = "FAILED",
    ) -> None:
        try:
            self._db.transition_status(
                item_id,
                ItemStatus.FAILED,
                now_iso,
                operation=operation,
                error_message=message,
            )
        except (InvalidTransitionError, KeyError):
            pass
        summary.failed += 1
        summary.events.append(
            ScanEvent(source_path, "failed", ItemStatus.FAILED.value, message)
        )

    def _analyze_ready(
        self,
        entry: Path,
        item: dict,
        now_iso: str,
        summary: ScanSummary,
        config: AppConfig,
        rules: Rules,
    ) -> None:
        db = self._db
        item_id = int(item["id"])
        source_path = item["source_path"]
        db.transition_status(item_id, ItemStatus.ANALYZING, now_iso)

        try:
            analysis = self._analyzer.analyze(entry, config=config, rules=rules)
        except FFprobeNotFoundError as exc:
            self._fail_item(
                item_id, source_path, str(exc), now_iso, summary, operation="ANALYSIS_FAILED"
            )
            return
        except OSError as exc:
            self._fail_item(
                item_id, source_path, f"分析失败: {exc}", now_iso, summary, operation="ANALYSIS_FAILED"
            )
            return

        self._record_analysis_result(item_id, source_path, entry, analysis, now_iso, summary)

    def _record_analysis_result(
        self,
        item_id: int,
        source_path: str,
        entry: Path,
        analysis: AnalysisResult,
        now_iso: str,
        summary: ScanSummary,
    ) -> None:
        db = self._db

        if analysis.errors and not analysis.videos:
            self._fail_item(
                item_id,
                source_path,
                "; ".join(analysis.errors),
                now_iso,
                summary,
                operation="ANALYSIS_FAILED",
            )
            return

        classification_for_db = None
        review_task: Optional[ReviewTaskInput] = None
        archive_plan_json: Optional[str] = None

        if analysis.errors:
            status_to_set = ItemStatus.REVIEW_REQUIRED
            classification_for_db = analysis.primary
            original_name = (
                analysis.primary.original_name if analysis.primary is not None else entry.name
            )
            suggested_type = (
                analysis.primary.media_type.value
                if analysis.primary is not None
                else (
                    analysis.common_media_type.value
                    if analysis.common_media_type is not None
                    else None
                )
            )
            review_task = ReviewTaskInput(
                reason="部分视频文件 FFprobe 检测失败: " + "; ".join(analysis.errors),
                suggested_type=suggested_type,
                suggested_title=analysis.common_suggested_title,
            )
        elif analysis.primary is not None and analysis.structure.value in (
            "SINGLE_FILE",
            "SINGLE_VIDEO_DIR",
        ):
            classification = analysis.primary
            classification_for_db = classification
            original_name = classification.original_name
            if (
                classification.decision is Decision.AUTO_CANDIDATE
                and classification.suggested_name is not None
            ):
                status_to_set = ItemStatus.CLASSIFIED
            else:
                status_to_set = ItemStatus.REVIEW_REQUIRED
                reasons = list(classification.warnings) or list(classification.reasons)
                review_task = ReviewTaskInput(
                    reason="；".join(reasons) if reasons else "分类需要人工审核",
                    suggested_type=classification.media_type.value,
                    suggested_title=classification.suggested_name,
                )
        elif analysis.structure.value == "MULTI_VIDEO_GROUPS_CLEAR" and analysis.groups:
            status_to_set = ItemStatus.CLASSIFIED
            original_name = entry.name
            archive_plan_json = json.dumps(
                {
                    "groups": [
                        {
                            "media_type": group.classification.media_type.value,
                            "original_name": group.classification.original_name,
                            "suggested_name": group.classification.suggested_name,
                            "confidence": group.classification.confidence,
                            "decision": group.classification.decision.value,
                            "videos": list(group.videos),
                            "sidecars": list(group.sidecars),
                        }
                        for group in analysis.groups
                    ]
                },
                ensure_ascii=False,
            )
        elif analysis.structure.value in ("MULTI_VIDEO_SAME_TITLE", "MULTI_VIDEO_MIXED"):
            status_to_set = ItemStatus.REVIEW_REQUIRED
            original_name = entry.name
            review_task = ReviewTaskInput(
                reason="；".join(analysis.warnings) or "目录包含多个视频，需人工审核",
                suggested_type=(
                    analysis.common_media_type.value
                    if analysis.common_media_type is not None
                    else None
                ),
                suggested_title=analysis.common_suggested_title,
            )
        elif analysis.structure.value == "NO_VALID_VIDEO":
            status_to_set = ItemStatus.REVIEW_REQUIRED
            original_name = entry.name
            review_task = ReviewTaskInput(reason="FFprobe 未确认到有效视频流")
        else:
            status_to_set = ItemStatus.REVIEW_REQUIRED
            original_name = entry.name
            review_task = ReviewTaskInput(reason="无法识别的目录结构")

        db.record_analysis(
            item_id,
            status_to_set,
            now_iso,
            classification=classification_for_db,
            original_name=original_name,
            files=analysis.files,
            review_task=review_task,
            archive_plan=archive_plan_json,
        )

        if status_to_set is ItemStatus.CLASSIFIED:
            summary.classified += 1
            if analysis.structure.value == "MULTI_VIDEO_GROUPS_CLEAR":
                message = f"多视频分组完成: {len(analysis.groups)} 组"
            elif analysis.primary is not None and analysis.primary.suggested_name:
                message = f"分类完成: {analysis.primary.suggested_name}"
            else:
                message = "分类完成"
            summary.events.append(
                ScanEvent(source_path, "classified", status_to_set.value, message)
            )
        else:
            summary.review_required += 1
            message = review_task.reason if review_task is not None else "需要人工审核"
            summary.events.append(
                ScanEvent(source_path, "review_required", status_to_set.value, message)
            )
