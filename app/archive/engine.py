"""归档引擎：Dry Run、去重、冲突保护、安全移动与中断恢复。"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from ..config import AppConfig, Rules
from ..database import (
    ArchiveFileUpdate,
    Database,
    InvalidTransitionError,
    ItemStatus,
    ReviewTaskInput,
)
from ..scanner.signature import compute_entry_signature
from ..utils.files import file_extension
from .mover import MoveError, safe_move_file, sha256_file


class ArchivePlanError(RuntimeError):
    """无法为条目构建安全的归档计划。"""


@dataclass(frozen=True)
class PlannedFile:
    source_path: str
    target_path: str
    file_type: str
    is_primary: bool


@dataclass
class GroupPlan:
    media_type: str
    suggested_name: str
    original_name: str
    target_folder: Path
    files: list[PlannedFile] = field(default_factory=list)


@dataclass(frozen=True)
class ArchiveEvent:
    source_path: str
    action: str
    status: str
    message: str = ""


@dataclass
class ArchiveSummary:
    dry_run: bool
    archived: int = 0
    dry_run_planned: int = 0
    duplicates: int = 0
    review_required: int = 0
    failed: int = 0
    reset: int = 0
    recovered: int = 0
    events: list[ArchiveEvent] = field(default_factory=list)


def _to_iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


class ArchiveEngine:
    def __init__(
        self,
        config: AppConfig,
        rules: Rules,
        database: Database,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._config = config
        self._rules = rules
        self._db = database
        self._clock = clock

    # ------------------------------------------------------------ 入口

    def _effective_dry_run(self) -> bool:
        override = self._db.get_setting("dry_run")
        if override is None:
            return bool(self._config.general.dry_run)
        return override.strip().lower() not in ("false", "0", "no", "off")

    def archive_once(self) -> ArchiveSummary:
        now_iso = _to_iso(float(self._clock()))
        dry_run = self._effective_dry_run()
        summary = ArchiveSummary(dry_run=dry_run)

        summary.recovered = self._recover_archiving(now_iso, summary)

        statuses = (
            [ItemStatus.CLASSIFIED]
            if dry_run
            else [ItemStatus.CLASSIFIED, ItemStatus.DRY_RUN]
        )
        for item in self._db.list_items_by_statuses(statuses):
            self._process_item(item, now_iso, summary)
        return summary

    def archive_item(
        self,
        item_id: int,
        *,
        allow_existing_target_dir: bool = False,
        overwrite_existing_target_files: bool = False,
    ) -> ArchiveSummary:
        """只处理指定条目的归档/Dry Run（用于人工审核通过后的安全归档）。

        allow_existing_target_dir=True / overwrite_existing_target_files=True
        仅用于人工审核明确通过：允许复用已存在目标目录，并覆盖同名目标文件；
        自动归档阶段绝不会启用覆盖。
        """

        now_iso = _to_iso(float(self._clock()))
        dry_run = self._effective_dry_run()
        summary = ArchiveSummary(dry_run=dry_run)
        item = self._db.get_item(item_id)
        if item is None:
            return summary
        allowed = (
            {ItemStatus.CLASSIFIED}
            if dry_run
            else {ItemStatus.CLASSIFIED, ItemStatus.DRY_RUN}
        )
        if ItemStatus(item["status"]) not in allowed:
            return summary
        self._process_item(
            item,
            now_iso,
            summary,
            allow_existing_target_dir=allow_existing_target_dir,
            overwrite_existing_target_files=overwrite_existing_target_files,
        )
        return summary

    # ------------------------------------------------------------ 单条处理

    def _process_item(
        self,
        item: dict,
        now_iso: str,
        summary: ArchiveSummary,
        *,
        allow_existing_target_dir: bool = False,
        overwrite_existing_target_files: bool = False,
    ) -> None:
        db = self._db
        item_id = int(item["id"])
        source = Path(item["source_path"])

        if not source.exists():
            self._failed(item, now_iso, summary, "源路径已不存在", operation="SOURCE_MISSING")
            return

        try:
            signature = compute_entry_signature(source, self._rules)
        except OSError as exc:
            self._failed(item, now_iso, summary, f"无法计算源签名: {exc}", operation="SOURCE_CHECK_FAILED")
            return
        if signature.digest != item["source_signature"]:
            db.update_signature_and_reset(item_id, signature.digest, now_iso)
            summary.reset += 1
            summary.events.append(
                ArchiveEvent(item["source_path"], "reset", ItemStatus.STABILIZING.value, "分类后源内容变化，重新等待稳定")
            )
            return

        try:
            plans = self._build_plans(item)
        except ArchivePlanError as exc:
            self._review(item, now_iso, summary, str(exc))
            return

        # 1. 目标冲突保护：目标目录已存在默认转人工审核；
        # 人工审核明确通过后允许复用已有目录（保留其中现有文件），
        # 但下方目标文件已存在检查仍严格执行，绝不覆盖任何文件。
        for plan in plans:
            if plan.target_folder.exists():
                if allow_existing_target_dir and plan.target_folder.is_dir():
                    continue
                self._review(
                    item,
                    now_iso,
                    summary,
                    f"目标目录已存在: {plan.target_folder}",
                    planned=plan,
                )
                return
        for plan in plans:
            for planned_file in plan.files:
                if Path(planned_file.target_path).exists():
                    if overwrite_existing_target_files:
                        continue
                    self._review(
                        item,
                        now_iso,
                        summary,
                        f"目标文件已存在，拒绝覆盖: {planned_file.target_path}",
                        planned=plan,
                    )
                    return

        # 2. 源文件完整性检查与 SHA-256 计算
        rows = db.list_media_files(item_id)
        recorded_sizes = {row["source_path"]: row["file_size"] for row in rows}
        file_updates: list[ArchiveFileUpdate] = []
        primary_hashes: list[tuple[str, str]] = []
        hash_by_target: dict[str, str] = {}

        for plan in plans:
            for planned_file in plan.files:
                src = Path(planned_file.source_path)
                if not src.is_file():
                    self._failed(
                        item,
                        now_iso,
                        summary,
                        f"源文件不存在: {planned_file.source_path}",
                        operation="SOURCE_MISSING",
                    )
                    return
                try:
                    size = src.stat().st_size
                except OSError as exc:
                    self._failed(item, now_iso, summary, f"读取源文件失败: {exc}")
                    return
                if (
                    planned_file.source_path in recorded_sizes
                    and int(recorded_sizes[planned_file.source_path]) != size
                ):
                    self._failed(
                        item,
                        now_iso,
                        summary,
                        f"源文件大小与记录不一致: {planned_file.source_path}",
                        operation="SOURCE_CHANGED",
                    )
                    return
                try:
                    digest = sha256_file(src)
                except OSError as exc:
                    self._failed(item, now_iso, summary, f"计算 SHA-256 失败: {exc}")
                    return
                file_updates.append(
                    ArchiveFileUpdate(
                        source_path=planned_file.source_path,
                        target_path=planned_file.target_path,
                        sha256=digest,
                    )
                )
                hash_by_target[planned_file.target_path] = digest
                if planned_file.is_primary:
                    primary_hashes.append((planned_file.source_path, digest))

        # 3. 同一目录内的主视频内容重复
        seen_hashes: dict[str, str] = {}
        for src_path, digest in primary_hashes:
            if digest in seen_hashes:
                self._review(
                    item,
                    now_iso,
                    summary,
                    f"同一目录存在内容重复的视频文件: {seen_hashes[digest]} / {src_path}",
                    planned=plans[0],
                )
                return
            seen_hashes[digest] = src_path

        # 4. 与已归档内容重复（SHA-256）
        for src_path, digest in primary_hashes:
            existing = db.find_archived_primary_by_sha256(digest, exclude_item_id=item_id)
            if existing is not None:
                existing_target = existing.get("target_path") or existing.get("source_path")
                reason = (
                    f"内容与已归档文件重复 (sha256={digest[:16]}…): "
                    f"{src_path} 与 {existing_target}"
                )
                self._duplicate(item, now_iso, summary, reason, planned=plans[0])
                return

        total_files = len(file_updates)
        target_folder_field = str(plans[0].target_folder) if len(plans) == 1 else None

        # 5. Dry Run：只记录计划与哈希，不移动任何文件
        if self._effective_dry_run():
            db.store_planned_archive(
                item_id,
                ItemStatus.DRY_RUN,
                target_folder_field,
                file_updates,
                now_iso,
                operation="DRY_RUN",
                result=f"计划归档 {len(plans)} 组 / {total_files} 个文件",
            )
            summary.dry_run_planned += 1
            summary.events.append(
                ArchiveEvent(
                    item["source_path"],
                    "dry_run",
                    ItemStatus.DRY_RUN.value,
                    f"计划归档 {len(plans)} 组 / {total_files} 个文件",
                )
            )
            return

        # 6. 正式归档：先落盘状态与目标哈希，再执行移动（可恢复）
        db.store_planned_archive(
            item_id,
            ItemStatus.ARCHIVING,
            target_folder_field,
            file_updates,
            now_iso,
            operation="ARCHIVE_START",
            result=f"{len(plans)} 组 / {total_files} 个文件",
        )

        for plan in plans:
            for planned_file in plan.files:
                target_path = Path(planned_file.target_path)
                target_existed = target_path.exists()
                try:
                    safe_move_file(
                        Path(planned_file.source_path),
                        target_path,
                        verify_sha256=self._config.archive.verify_sha256,
                        overwrite=overwrite_existing_target_files,
                    )
                except (MoveError, OSError) as exc:
                    db.add_operation_log(
                        item_id,
                        "MOVE_ERROR",
                        now_iso,
                        source_path=planned_file.source_path,
                        target_path=planned_file.target_path,
                        result="ERROR",
                        error_message=str(exc),
                    )
                    summary.failed += 1
                    summary.events.append(
                        ArchiveEvent(
                            item["source_path"],
                            "failed",
                            ItemStatus.ARCHIVING.value,
                            f"移动失败，保持 ARCHIVING 待恢复: {exc}",
                        )
                    )
                    return
                if target_existed and overwrite_existing_target_files:
                    db.add_operation_log(
                        item_id,
                        "TARGET_OVERWRITE",
                        now_iso,
                        source_path=planned_file.source_path,
                        target_path=planned_file.target_path,
                        result="APPROVED_REVIEW_OVERWRITE",
                    )
                db.add_operation_log(
                    item_id,
                    "MOVE_FILE",
                    now_iso,
                    source_path=planned_file.source_path,
                    target_path=planned_file.target_path,
                    result="OK",
                )

        # 7. 校验目标完整性后再标记 ARCHIVED
        for expected_target, expected_hash in hash_by_target.items():
            target_path = Path(expected_target)
            try:
                if not target_path.is_file() or sha256_file(target_path) != expected_hash:
                    db.add_operation_log(
                        item_id,
                        "VERIFY_ERROR",
                        now_iso,
                        target_path=expected_target,
                        result="ERROR",
                        error_message="目标文件缺失或 SHA-256 不一致",
                    )
                    summary.failed += 1
                    summary.events.append(
                        ArchiveEvent(
                            item["source_path"],
                            "failed",
                            ItemStatus.ARCHIVING.value,
                            f"归档校验失败，保持 ARCHIVING 待恢复: {expected_target}",
                        )
                    )
                    return
            except OSError as exc:
                db.add_operation_log(
                    item_id,
                    "VERIFY_ERROR",
                    now_iso,
                    target_path=expected_target,
                    result="ERROR",
                    error_message=str(exc),
                )
                summary.failed += 1
                summary.events.append(
                    ArchiveEvent(
                        item["source_path"],
                        "failed",
                        ItemStatus.ARCHIVING.value,
                        f"归档校验失败，保持 ARCHIVING 待恢复: {exc}",
                    )
                )
                return

        self._cleanup_empty_source_dirs(source)
        db.transition_status(
            item_id,
            ItemStatus.ARCHIVED,
            now_iso,
            operation="ARCHIVED",
            result=f"ARCHIVED ({len(plans)} 组 / {total_files} 个文件)",
        )
        summary.archived += 1
        summary.events.append(
            ArchiveEvent(
                item["source_path"],
                "archived",
                ItemStatus.ARCHIVED.value,
                f"已归档 {len(plans)} 组 / {total_files} 个文件",
            )
        )

    # ------------------------------------------------------------ 计划构建

    def _build_plans(self, item: dict) -> list[GroupPlan]:
        item_id = int(item["id"])
        source = Path(item["source_path"])
        entry_is_dir = source.is_dir()
        rows = self._db.list_media_files(item_id)

        raw_groups: list[tuple[str, str, str, list[str], list[str]]] = []
        if item.get("archive_plan"):
            try:
                payload = json.loads(item["archive_plan"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise ArchivePlanError(f"归档计划 JSON 非法: {exc}") from exc
            groups = payload.get("groups") if isinstance(payload, dict) else None
            if not isinstance(groups, list) or not groups:
                raise ArchivePlanError("归档计划缺少分组")
            for group in groups:
                if not isinstance(group, dict):
                    raise ArchivePlanError("归档计划分组格式非法")
                media_type = group.get("media_type")
                suggested_name = group.get("suggested_name")
                original_name = group.get("original_name") or source.name
                videos = group.get("videos")
                sidecars = group.get("sidecars")
                if not isinstance(media_type, str) or not isinstance(suggested_name, str):
                    raise ArchivePlanError("归档计划分组缺少媒体类型或标准名称")
                if not isinstance(videos, list) or not videos or not all(
                    isinstance(value, str) for value in videos
                ):
                    raise ArchivePlanError("归档计划分组的视频列表非法")
                if not isinstance(sidecars, list) or not all(
                    isinstance(value, str) for value in sidecars
                ):
                    raise ArchivePlanError("归档计划分组的伴随文件列表非法")
                raw_groups.append(
                    (media_type, suggested_name, str(original_name), list(videos), list(sidecars))
                )
        else:
            media_type = item.get("media_type")
            suggested_name = item.get("cleaned_title")
            if not isinstance(media_type, str) or not isinstance(suggested_name, str):
                raise ArchivePlanError("缺少媒体类型或标准名称")
            primary_rows = [row for row in rows if row["is_primary"]]
            if len(primary_rows) != 1:
                raise ArchivePlanError("缺少唯一的主视频文件记录")
            videos = [primary_rows[0]["source_path"]]
            sidecars = [row["source_path"] for row in rows if not row["is_primary"]]
            raw_groups.append(
                (
                    media_type,
                    suggested_name,
                    str(item.get("original_name") or source.name),
                    videos,
                    sidecars,
                )
            )

        plans: list[GroupPlan] = []
        seen_targets: dict[str, str] = {}
        for media_type, suggested_name, original_name, videos, sidecars in raw_groups:
            if media_type not in ("JAV", "CAT3"):
                raise ArchivePlanError(f"不支持的媒体类型: {media_type!r}")
            self._validate_target_name(suggested_name)
            if len(videos) != 1:
                raise ArchivePlanError(
                    f"分组必须且只能包含一个主视频文件（当前 {len(videos)} 个）"
                )
            root = Path(
                self._config.paths.jav if media_type == "JAV" else self._config.paths.cat3
            )
            target_folder = root / suggested_name
            primary_video = Path(videos[0])
            primary_stem = primary_video.stem

            plan = GroupPlan(
                media_type=media_type,
                suggested_name=suggested_name,
                original_name=original_name,
                target_folder=target_folder,
            )

            for video_path in videos:
                rel = self._relative_to_entry(source, entry_is_dir, video_path)
                suffix = Path(video_path).suffix
                target = target_folder / f"{suggested_name}{suffix}"
                planned = PlannedFile(
                    source_path=str(video_path),
                    target_path=str(target),
                    file_type="video",
                    is_primary=True,
                )
                self._register_target(planned, seen_targets)
                plan.files.append(planned)

            for sidecar_path in sidecars:
                rel = self._relative_to_entry(source, entry_is_dir, sidecar_path)
                name = rel.name
                stem = Path(name).stem
                suffix = Path(name).suffix
                new_name = f"{suggested_name}{suffix}" if stem == primary_stem else name
                target = target_folder / rel.parent / new_name
                planned = PlannedFile(
                    source_path=str(sidecar_path),
                    target_path=str(target),
                    file_type=self._sidecar_type(name),
                    is_primary=False,
                )
                self._register_target(planned, seen_targets)
                plan.files.append(planned)

            plans.append(plan)
        return plans

    @staticmethod
    def _validate_target_name(name: str) -> None:
        if not name or name in (".", ".."):
            raise ArchivePlanError("目标名称为空或非法")
        if any(separator in name for separator in ("/", "\\", "\x00")):
            raise ArchivePlanError(f"目标名称包含路径分隔符: {name!r}")

    @staticmethod
    def _relative_to_entry(source: Path, entry_is_dir: bool, file_path: str) -> Path:
        if entry_is_dir:
            try:
                rel = Path(file_path).relative_to(source)
            except ValueError as exc:
                raise ArchivePlanError(
                    f"文件不在源目录内: {file_path}"
                ) from exc
        else:
            rel = Path(Path(file_path).name)
        if ".." in rel.parts:
            raise ArchivePlanError(f"非法相对路径: {rel}")
        return rel

    @staticmethod
    def _register_target(
        planned: PlannedFile, seen_targets: dict[str, str]
    ) -> None:
        if ".." in Path(planned.target_path).parts:
            raise ArchivePlanError(f"非法目标路径: {planned.target_path}")
        if planned.target_path in seen_targets:
            raise ArchivePlanError(
                f"多个源文件映射到同一目标: {seen_targets[planned.target_path]} / "
                f"{planned.source_path} -> {planned.target_path}"
            )
        seen_targets[planned.target_path] = planned.source_path

    def _sidecar_type(self, name: str) -> str:
        extension = file_extension(name)
        scan_rules = self._rules.scan
        if extension in scan_rules.subtitle_extensions:
            return "subtitle"
        if extension in scan_rules.image_extensions:
            return "image"
        if extension in scan_rules.nfo_extensions:
            return "nfo"
        return "other"

    # ------------------------------------------------------------ 状态处理

    def _review(
        self,
        item: dict,
        now_iso: str,
        summary: ArchiveSummary,
        reason: str,
        *,
        planned: Optional[GroupPlan] = None,
    ) -> None:
        item_id = int(item["id"])
        db = self._db
        db.transition_status(
            item_id,
            ItemStatus.REVIEW_REQUIRED,
            now_iso,
            operation="ARCHIVE_REVIEW",
            result="ARCHIVE_BLOCKED",
            error_message=reason,
        )
        db.add_review_task(
            item_id,
            now_iso,
            ReviewTaskInput(
                reason=reason,
                suggested_type=planned.media_type if planned else None,
                suggested_title=planned.suggested_name if planned else None,
                suggested_target=str(planned.target_folder) if planned else None,
            ),
        )
        summary.review_required += 1
        summary.events.append(
            ArchiveEvent(item["source_path"], "review_required", ItemStatus.REVIEW_REQUIRED.value, reason)
        )

    def _duplicate(
        self,
        item: dict,
        now_iso: str,
        summary: ArchiveSummary,
        reason: str,
        *,
        planned: Optional[GroupPlan] = None,
    ) -> None:
        item_id = int(item["id"])
        db = self._db
        db.transition_status(
            item_id,
            ItemStatus.DUPLICATE,
            now_iso,
            operation="DUPLICATE_DETECTED",
            result="DUPLICATE",
            error_message=reason,
        )
        db.add_review_task(
            item_id,
            now_iso,
            ReviewTaskInput(
                reason=reason,
                suggested_type=planned.media_type if planned else None,
                suggested_title=planned.suggested_name if planned else None,
            ),
        )
        summary.duplicates += 1
        summary.events.append(
            ArchiveEvent(item["source_path"], "duplicate", ItemStatus.DUPLICATE.value, reason)
        )

    def _failed(
        self,
        item: dict,
        now_iso: str,
        summary: ArchiveSummary,
        reason: str,
        *,
        operation: str = "ARCHIVE_FAILED",
    ) -> None:
        item_id = int(item["id"])
        try:
            self._db.transition_status(
                item_id,
                ItemStatus.FAILED,
                now_iso,
                operation=operation,
                error_message=reason,
            )
        except (InvalidTransitionError, KeyError):
            pass
        summary.failed += 1
        summary.events.append(
            ArchiveEvent(item["source_path"], "failed", ItemStatus.FAILED.value, reason)
        )

    # ------------------------------------------------------------ 恢复

    def _recover_archiving(self, now_iso: str, summary: ArchiveSummary) -> int:
        recovered = 0
        for item in self._db.list_items_by_statuses([ItemStatus.ARCHIVING]):
            ok, message = self._recover_item(item, now_iso)
            if ok:
                recovered += 1
                summary.events.append(
                    ArchiveEvent(item["source_path"], "recovered", ItemStatus.ARCHIVED.value, message)
                )
            else:
                summary.failed += 1
                summary.events.append(
                    ArchiveEvent(item["source_path"], "failed", ItemStatus.FAILED.value, message)
                )
        return recovered

    def _recover_item(self, item: dict, now_iso: str) -> tuple[bool, str]:
        db = self._db
        item_id = int(item["id"])
        rows = db.list_media_files(item_id)

        def fail(message: str, *, source: Optional[str] = None, target: Optional[str] = None) -> tuple[bool, str]:
            db.add_operation_log(
                item_id,
                "RECOVERY_FAILED",
                now_iso,
                source_path=source,
                target_path=target,
                result="ERROR",
                error_message=message,
            )
            try:
                db.transition_status(
                    item_id,
                    ItemStatus.FAILED,
                    now_iso,
                    operation="RECOVERY_FAILED",
                    error_message=message,
                )
            except (InvalidTransitionError, KeyError):
                pass
            return False, message

        if not rows:
            return fail("恢复失败：缺少媒体文件记录")

        for row in rows:
            src = Path(row["source_path"])
            raw_target = row["target_path"]
            expected_hash = row["sha256"]
            if not raw_target:
                return fail(
                    f"恢复失败：文件缺少目标路径: {row['source_path']}",
                    source=row["source_path"],
                )
            if not expected_hash:
                return fail(
                    f"恢复失败：缺少 SHA-256 记录: {row['source_path']}",
                    source=row["source_path"],
                    target=raw_target,
                )
            dst = Path(raw_target)

            if dst.exists():
                try:
                    if sha256_file(dst) != expected_hash:
                        return fail(
                            f"恢复校验失败：目标文件哈希不一致: {dst}",
                            source=str(src),
                            target=str(dst),
                        )
                except OSError as exc:
                    return fail(
                        f"恢复校验失败：{exc}", source=str(src), target=str(dst)
                    )
                if src.exists():
                    try:
                        source_matches = sha256_file(src) == expected_hash
                    except OSError as exc:
                        return fail(
                            f"恢复校验源文件失败：{exc}", source=str(src), target=str(dst)
                        )
                    if not source_matches:
                        return fail(
                            f"恢复失败：源文件与已存在目标内容不一致: {src}",
                            source=str(src),
                            target=str(dst),
                        )
                    try:
                        src.unlink()
                    except OSError as exc:
                        return fail(
                            f"恢复失败：无法清理已复制源文件: {exc}",
                            source=str(src),
                            target=str(dst),
                        )
                    db.add_operation_log(
                        item_id,
                        "RECOVERY_CLEANUP_SOURCE",
                        now_iso,
                        source_path=str(src),
                        target_path=str(dst),
                        result="REMOVED",
                    )
            else:
                if not src.exists():
                    return fail(
                        f"恢复失败：源与目标文件均不存在: {src}",
                        source=str(src),
                        target=str(dst),
                    )
                try:
                    if sha256_file(src) != expected_hash:
                        return fail(
                            f"恢复失败：源文件在中断后发生变化: {src}",
                            source=str(src),
                            target=str(dst),
                        )
                except OSError as exc:
                    return fail(
                        f"恢复校验源文件失败：{exc}", source=str(src), target=str(dst)
                    )
                try:
                    safe_move_file(src, dst)
                except (MoveError, OSError) as exc:
                    return fail(
                        f"恢复移动失败：{exc}", source=str(src), target=str(dst)
                    )
                try:
                    if not dst.is_file() or sha256_file(dst) != expected_hash:
                        return fail(
                            f"恢复校验失败：目标文件哈希不一致: {dst}",
                            source=str(src),
                            target=str(dst),
                        )
                except OSError as exc:
                    return fail(
                        f"恢复校验失败：{exc}", source=str(src), target=str(dst)
                    )
                db.add_operation_log(
                    item_id,
                    "RECOVERY_MOVE",
                    now_iso,
                    source_path=str(src),
                    target_path=str(dst),
                    result="MOVED",
                )

        self._cleanup_empty_source_dirs(Path(item["source_path"]))
        try:
            db.transition_status(
                item_id,
                ItemStatus.ARCHIVED,
                now_iso,
                operation="RECOVERY_ARCHIVED",
                result="ARCHIVING->ARCHIVED",
            )
        except (InvalidTransitionError, KeyError) as exc:
            return fail(f"恢复状态转换失败：{exc}")
        return True, "恢复归档完成"

    # ------------------------------------------------------------ 清理

    @staticmethod
    def _cleanup_empty_source_dirs(source: Path) -> None:
        if not source.is_dir():
            return
        for current_root, _dirs, _files in os.walk(source, topdown=False):
            try:
                Path(current_root).rmdir()
            except OSError:
                continue
