"""SQLite 状态机与表结构。"""

from __future__ import annotations

from enum import Enum


class ItemStatus(str, Enum):
    DISCOVERED = "DISCOVERED"
    STABILIZING = "STABILIZING"
    READY = "READY"
    ANALYZING = "ANALYZING"
    CLASSIFIED = "CLASSIFIED"
    ARCHIVING = "ARCHIVING"
    ARCHIVED = "ARCHIVED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    FAILED = "FAILED"
    DUPLICATE = "DUPLICATE"
    DRY_RUN = "DRY_RUN"


class InvalidTransitionError(ValueError):
    """非法的状态转换。"""


ALLOWED_TRANSITIONS: dict[ItemStatus, frozenset[ItemStatus]] = {
    ItemStatus.DISCOVERED: frozenset({ItemStatus.STABILIZING, ItemStatus.FAILED}),
    ItemStatus.STABILIZING: frozenset({ItemStatus.READY, ItemStatus.FAILED}),
    ItemStatus.READY: frozenset(
        {ItemStatus.ANALYZING, ItemStatus.STABILIZING, ItemStatus.FAILED}
    ),
    ItemStatus.ANALYZING: frozenset(
        {
            ItemStatus.CLASSIFIED,
            ItemStatus.REVIEW_REQUIRED,
            ItemStatus.READY,
            ItemStatus.STABILIZING,
            ItemStatus.FAILED,
        }
    ),
    ItemStatus.CLASSIFIED: frozenset(
        {
            ItemStatus.ARCHIVING,
            ItemStatus.REVIEW_REQUIRED,
            ItemStatus.STABILIZING,
            ItemStatus.FAILED,
            ItemStatus.DRY_RUN,
            ItemStatus.DUPLICATE,
        }
    ),
    ItemStatus.ARCHIVING: frozenset(
        {ItemStatus.ARCHIVED, ItemStatus.FAILED, ItemStatus.CLASSIFIED}
    ),
    ItemStatus.ARCHIVED: frozenset(),
    ItemStatus.REVIEW_REQUIRED: frozenset(
        {
            ItemStatus.CLASSIFIED,
            ItemStatus.ARCHIVING,
            ItemStatus.STABILIZING,
            ItemStatus.FAILED,
            ItemStatus.DRY_RUN,
        }
    ),
    ItemStatus.FAILED: frozenset({ItemStatus.STABILIZING}),
    ItemStatus.DUPLICATE: frozenset({ItemStatus.STABILIZING}),
    ItemStatus.DRY_RUN: frozenset(
        {
            ItemStatus.STABILIZING,
            ItemStatus.CLASSIFIED,
            ItemStatus.ARCHIVING,
            ItemStatus.DUPLICATE,
            ItemStatus.REVIEW_REQUIRED,
            ItemStatus.FAILED,
        }
    ),
}

# 已进入归档/终态、在被扫描到变化时不自动回退的状态
PROTECTED_STATUSES = frozenset({ItemStatus.ARCHIVING, ItemStatus.ARCHIVED})

# 完成分析后的终态（Phase 2 视角），稳定且未变化时不重复分析
DONE_STATUSES = frozenset(
    {
        ItemStatus.CLASSIFIED,
        ItemStatus.REVIEW_REQUIRED,
        ItemStatus.FAILED,
        ItemStatus.DUPLICATE,
        ItemStatus.DRY_RUN,
        ItemStatus.ARCHIVING,
        ItemStatus.ARCHIVED,
    }
)

# 需要源路径依然存在的活跃状态
ACTIVE_STATUSES = frozenset(
    {
        ItemStatus.DISCOVERED,
        ItemStatus.STABILIZING,
        ItemStatus.READY,
        ItemStatus.ANALYZING,
    }
)


def validate_transition(current: ItemStatus, new: ItemStatus) -> None:
    if current == new:
        return
    if new not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransitionError(
            f"不允许的状态转换: {current.value} -> {new.value}"
        )


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS media_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_path TEXT NOT NULL UNIQUE,
    source_signature TEXT,
    media_type TEXT,
    original_name TEXT,
    cleaned_title TEXT,
    chinese_title TEXT,
    english_title TEXT,
    year INTEGER,
    media_code TEXT,
    confidence REAL,
    status TEXT NOT NULL,
    target_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_message TEXT,
    signature_since TEXT,
    archive_plan TEXT
);

CREATE TABLE IF NOT EXISTS media_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_item_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    source_path TEXT NOT NULL,
    target_path TEXT,
    file_size INTEGER NOT NULL,
    sha256 TEXT,
    file_type TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS review_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_item_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    suggested_type TEXT,
    suggested_title TEXT,
    suggested_target TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS operation_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_item_id INTEGER,
    operation TEXT NOT NULL,
    source_path TEXT,
    target_path TEXT,
    result TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS web_auth (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    session_version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS metadata_cache (
    cache_key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    fetched_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_media_items_status ON media_items(status);
CREATE INDEX IF NOT EXISTS idx_media_files_item ON media_files(media_item_id);
CREATE INDEX IF NOT EXISTS idx_review_tasks_item ON review_tasks(media_item_id);
CREATE INDEX IF NOT EXISTS idx_operation_logs_item ON operation_logs(media_item_id);
"""
