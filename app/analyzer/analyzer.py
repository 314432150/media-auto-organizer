"""目录/文件结构分析器：识别视频、伴随文件、多视频结构与分类结果。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

from ..config import AppConfig, Rules
from ..database import Database
from ..database.repository import AnalysisFileRecord
from ..metadata.tmdb import (
    TmdbClient,
    enrich_with_tmdb,
    load_tmdb_settings,
)
from ..models import ClassificationResult, Decision, MediaType
from ..recognizers.classifier import classify
from ..utils.files import (
    FileSnapshot,
    collect_files,
    file_extension,
    is_video_candidate,
)
from .ffprobe import FFprobeClient, ProbeResult

ProbeFn = Callable[[Path], ProbeResult]


class StructureKind(str, Enum):
    SINGLE_FILE = "SINGLE_FILE"
    SINGLE_VIDEO_DIR = "SINGLE_VIDEO_DIR"
    MULTI_VIDEO_GROUPS_CLEAR = "MULTI_VIDEO_GROUPS_CLEAR"
    MULTI_VIDEO_SAME_TITLE = "MULTI_VIDEO_SAME_TITLE"
    MULTI_VIDEO_MIXED = "MULTI_VIDEO_MIXED"
    NO_VALID_VIDEO = "NO_VALID_VIDEO"


@dataclass(frozen=True)
class VideoGroup:
    classification: ClassificationResult
    videos: list[str] = field(default_factory=list)
    sidecars: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AnalysisResult:
    structure: StructureKind
    files: list[AnalysisFileRecord] = field(default_factory=list)
    videos: list[str] = field(default_factory=list)
    sidecars: list[str] = field(default_factory=list)
    invalid_videos: list[str] = field(default_factory=list)
    classifications: list[ClassificationResult] = field(default_factory=list)
    primary: Optional[ClassificationResult] = None
    common_suggested_title: Optional[str] = None
    common_media_type: Optional[MediaType] = None
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    groups: list[VideoGroup] = field(default_factory=list)


class Analyzer:
    def __init__(
        self,
        config: AppConfig,
        rules: Rules,
        probe: Optional[ProbeFn] = None,
        *,
        database: Optional[Database] = None,
        tmdb_client: Optional[TmdbClient] = None,
    ) -> None:
        self._config = config
        self._rules = rules
        self._custom_probe = probe is not None
        self._probe = probe
        self._database = database
        self._custom_tmdb_client = tmdb_client

    def _current_tmdb_client(self) -> Optional[TmdbClient]:
        if self._custom_tmdb_client is not None:
            return self._custom_tmdb_client
        if self._database is None:
            return None
        settings = load_tmdb_settings(self._database)
        if settings.enabled and settings.configured:
            return TmdbClient(settings, self._database)
        return None

    def _classify_name(self, name: str, config: AppConfig, rules: Rules) -> ClassificationResult:
        result = classify(name, config, rules)
        tmdb_client = self._current_tmdb_client()
        if tmdb_client is None:
            return result
        if result.media_type not in (MediaType.CAT3, MediaType.UNKNOWN):
            return result
        try:
            return enrich_with_tmdb(tmdb_client, name, config, rules, result)
        except Exception:
            return result

    def _probe_fn(self, rules: Rules) -> ProbeFn:
        if self._custom_probe and self._probe is not None:
            return self._probe
        client = FFprobeClient(
            rules.scan.ffprobe_executable,
            rules.scan.ffprobe_timeout_seconds,
        )
        return client.probe

    def _sidecar_type(self, name: str, rules: Rules) -> str:
        extension = file_extension(name)
        scan_rules = rules.scan
        if extension in scan_rules.subtitle_extensions:
            return "subtitle"
        if extension in scan_rules.image_extensions:
            return "image"
        if extension in scan_rules.nfo_extensions:
            return "nfo"
        return "other"

    def analyze(
        self,
        entry: Path,
        *,
        config: Optional[AppConfig] = None,
        rules: Optional[Rules] = None,
    ) -> AnalysisResult:
        active_config = config or self._config
        active_rules = rules or self._rules
        probe = self._probe_fn(active_rules)
        is_directory = entry.is_dir()
        snapshots = collect_files(entry, active_rules)
        candidates = [
            snapshot
            for snapshot in snapshots
            if is_video_candidate(Path(snapshot.path).name, active_rules.video_extensions)
        ]

        warnings: list[str] = []
        errors: list[str] = []
        valid: list[FileSnapshot] = []
        invalid: list[FileSnapshot] = []

        for snapshot in candidates:
            result = probe(Path(snapshot.path))
            if result.error:
                errors.append(f"{snapshot.relative_path}: {result.error}")
            elif result.is_video:
                valid.append(snapshot)
            else:
                invalid.append(snapshot)

        valid_paths = {snapshot.path for snapshot in valid}
        invalid_paths = {snapshot.path for snapshot in invalid}
        file_records: list[AnalysisFileRecord] = []
        for snapshot in snapshots:
            if snapshot.path in valid_paths:
                file_type = "video"
                is_primary = True
            elif snapshot.path in invalid_paths:
                file_type = "video_unverified"
                is_primary = False
            else:
                file_type = self._sidecar_type(Path(snapshot.path).name, active_rules)
                is_primary = False
            file_records.append(
                AnalysisFileRecord(
                    source_path=snapshot.path,
                    file_size=snapshot.size,
                    file_type=file_type,
                    is_primary=is_primary,
                )
            )

        videos = [snapshot.path for snapshot in valid]
        invalid_videos = [snapshot.path for snapshot in invalid]
        sidecars = [
            snapshot.path
            for snapshot in snapshots
            if snapshot.path not in valid_paths
        ]

        if not valid:
            warnings.append("FFprobe 未确认到有效视频流")
            return AnalysisResult(
                structure=StructureKind.NO_VALID_VIDEO,
                files=file_records,
                videos=videos,
                sidecars=sidecars,
                invalid_videos=invalid_videos,
                warnings=warnings,
                errors=errors,
            )

        classifications = [
            self._classify_name(Path(snapshot.path).name, active_config, active_rules)
            for snapshot in valid
        ]

        if not is_directory:
            primary = classifications[0]
            return AnalysisResult(
                structure=StructureKind.SINGLE_FILE,
                files=file_records,
                videos=videos,
                sidecars=sidecars,
                invalid_videos=invalid_videos,
                classifications=classifications,
                primary=primary,
                common_suggested_title=primary.suggested_name,
                common_media_type=primary.media_type,
                warnings=warnings,
                errors=errors,
            )

        if len(valid) == 1:
            primary = classifications[0]
            return AnalysisResult(
                structure=StructureKind.SINGLE_VIDEO_DIR,
                files=file_records,
                videos=videos,
                sidecars=sidecars,
                invalid_videos=invalid_videos,
                classifications=classifications,
                primary=primary,
                common_suggested_title=primary.suggested_name,
                common_media_type=primary.media_type,
                warnings=warnings,
                errors=errors,
            )

        identities: set[Optional[tuple[str, str]]] = set()
        for result in classifications:
            if result.suggested_name is None:
                identities.add(None)
            else:
                identities.add((result.media_type.value, result.suggested_name))

        if None not in identities and len(identities) == len(classifications):
            groups = self._group_clear_mixed(
                valid, invalid, snapshots, valid_paths, classifications
            )
            if groups is not None:
                return AnalysisResult(
                    structure=StructureKind.MULTI_VIDEO_GROUPS_CLEAR,
                    files=file_records,
                    videos=videos,
                    sidecars=sidecars,
                    invalid_videos=invalid_videos,
                    classifications=classifications,
                    primary=None,
                    common_suggested_title=None,
                    common_media_type=None,
                    warnings=[f"已识别为多部独立影片并完成分组: {len(groups)} 组"],
                    errors=errors,
                    groups=groups,
                )

        if None in identities or len(identities) != 1:
            structure = StructureKind.MULTI_VIDEO_MIXED
            if None not in identities and len(identities) == len(classifications):
                warnings.append("目录包含多个视频且伴随文件无法明确归属，需人工审核")
            else:
                warnings.append("目录包含多个视频，影片身份不一致或无法确认")
            common_title = None
            common_type = None
        else:
            structure = StructureKind.MULTI_VIDEO_SAME_TITLE
            only_identity = next(iter(identities))
            assert only_identity is not None  # None 已在上方分支处理
            common_type = MediaType(only_identity[0])
            common_title = only_identity[1]
            warnings.append("目录包含多个视频且指向同一影片，需人工审核/后续分组")

        return AnalysisResult(
            structure=structure,
            files=file_records,
            videos=videos,
            sidecars=sidecars,
            invalid_videos=invalid_videos,
            classifications=classifications,
            primary=None,
            common_suggested_title=common_title,
            common_media_type=common_type,
            warnings=warnings,
            errors=errors,
        )

    def _group_clear_mixed(
        self,
        valid: list[FileSnapshot],
        invalid: list[FileSnapshot],
        snapshots: list[FileSnapshot],
        valid_paths: set[str],
        classifications: list[ClassificationResult],
    ) -> Optional[list[VideoGroup]]:
        """多视频目录：仅当每部影片分类可靠、身份互不相同且伴随文件可唯一归属时返回分组。"""

        if invalid:
            return None
        if any(
            result.decision is not Decision.AUTO_CANDIDATE
            or result.suggested_name is None
            for result in classifications
        ):
            return None

        video_stems = {snapshot.path: Path(snapshot.path).stem for snapshot in valid}
        assigned_sidecars: dict[str, list[str]] = {snapshot.path: [] for snapshot in valid}

        for snapshot in snapshots:
            if snapshot.path in valid_paths:
                continue
            sidecar_stem = Path(snapshot.path).stem
            matches = [
                video_path
                for video_path, video_stem in video_stems.items()
                if sidecar_stem == video_stem or sidecar_stem.startswith(video_stem + ".")
            ]
            if not matches:
                return None
            # 多个视频 stem 存在前缀关系时选择最长匹配，避免归属歧义
            best_length = max(len(video_stems[video_path]) for video_path in matches)
            longest = [
                video_path for video_path in matches if len(video_stems[video_path]) == best_length
            ]
            if len(longest) != 1:
                return None
            assigned_sidecars[longest[0]].append(snapshot.path)

        groups: list[VideoGroup] = []
        for result, snapshot in zip(classifications, valid):
            groups.append(
                VideoGroup(
                    classification=result,
                    videos=[snapshot.path],
                    sidecars=assigned_sidecars[snapshot.path],
                )
            )
        return groups
