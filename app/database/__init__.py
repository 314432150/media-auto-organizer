"""SQLite 持久层。"""

from .repository import (
    AnalysisFileRecord,
    ArchiveFileUpdate,
    Database,
    ReviewTaskInput,
)
from .schema import (
    ACTIVE_STATUSES,
    ALLOWED_TRANSITIONS,
    DONE_STATUSES,
    PROTECTED_STATUSES,
    InvalidTransitionError,
    ItemStatus,
    validate_transition,
)

__all__ = [
    "ACTIVE_STATUSES",
    "ALLOWED_TRANSITIONS",
    "AnalysisFileRecord",
    "ArchiveFileUpdate",
    "DONE_STATUSES",
    "Database",
    "InvalidTransitionError",
    "ItemStatus",
    "PROTECTED_STATUSES",
    "ReviewTaskInput",
    "validate_transition",
]
