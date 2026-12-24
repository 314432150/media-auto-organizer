"""归档引擎（Phase 3：安全移动、Dry Run、去重、冲突保护与恢复）。"""

from .engine import (
    ArchiveEngine,
    ArchiveEvent,
    ArchivePlanError,
    ArchiveSummary,
    GroupPlan,
    PlannedFile,
)
from .mover import MoveError, TargetExistsError, safe_move_file, sha256_file

__all__ = [
    "ArchiveEngine",
    "ArchiveEvent",
    "ArchivePlanError",
    "ArchiveSummary",
    "GroupPlan",
    "MoveError",
    "PlannedFile",
    "TargetExistsError",
    "safe_move_file",
    "sha256_file",
]
