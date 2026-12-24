"""SQLite 表结构、状态机与幂等性测试（仅临时目录）。"""

from __future__ import annotations

import sqlite3

import pytest

from app.database import (
    AnalysisFileRecord,
    InvalidTransitionError,
    ItemStatus,
    ReviewTaskInput,
    validate_transition,
)
from app.models import Cat3Recognition, ClassificationResult, Decision, MediaType


def test_schema_contains_required_tables_and_columns(env):
    conn = sqlite3.connect(env.config.paths.database)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {"media_items", "media_files", "review_tasks", "operation_logs"} <= tables

        expected = {
            "media_items": {
                "id",
                "source_path",
                "source_signature",
                "media_type",
                "original_name",
                "cleaned_title",
                "chinese_title",
                "english_title",
                "year",
                "media_code",
                "confidence",
                "status",
                "target_path",
                "created_at",
                "updated_at",
                "error_message",
            },
            "media_files": {
                "id",
                "media_item_id",
                "source_path",
                "target_path",
                "file_size",
                "sha256",
                "file_type",
                "is_primary",
            },
            "review_tasks": {
                "id",
                "media_item_id",
                "reason",
                "suggested_type",
                "suggested_title",
                "suggested_target",
                "status",
                "created_at",
                "resolved_at",
            },
            "operation_logs": {
                "id",
                "media_item_id",
                "operation",
                "source_path",
                "target_path",
                "result",
                "error_message",
                "created_at",
            },
        }
        for table, columns in expected.items():
            actual = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            assert columns <= actual, table
    finally:
        conn.close()


def test_create_item_and_logs(env):
    db = env.database
    item_id = db.create_item("/downloads/x", "sig-1", "2026-01-01T00:00:00+00:00")
    item = db.get_item(item_id)
    assert item["status"] == ItemStatus.STABILIZING.value
    assert item["source_signature"] == "sig-1"
    logs = db.list_operation_logs(item_id)
    assert [log["operation"] for log in logs] == ["DISCOVERED", "STATE_TRANSITION"]
    assert logs[1]["result"] == "DISCOVERED->STABILIZING"


def test_invalid_transition_raises(env):
    db = env.database
    item_id = db.create_item("/downloads/x", "sig-1", "t0")
    with pytest.raises(InvalidTransitionError):
        db.transition_status(item_id, ItemStatus.CLASSIFIED, "t1")
    with pytest.raises(InvalidTransitionError):
        validate_transition(ItemStatus.ARCHIVED, ItemStatus.STABILIZING)
    # 相同状态为幂等无操作
    assert db.transition_status(item_id, ItemStatus.STABILIZING, "t1") is False


def test_record_analysis_fields_files_and_review_task(env):
    db = env.database
    item_id = db.create_item("/downloads/x", "sig-1", "t0")
    db.transition_status(item_id, ItemStatus.READY, "t1")
    db.transition_status(item_id, ItemStatus.ANALYZING, "t2")

    recognition = Cat3Recognition(
        original_name="银饰.2005.1080p.mkv",
        chinese_title="银饰",
        english_title="Silver Ornaments",
        year=2005,
        release_tags=["1080p"],
        cleaned_title="银饰 (2005)",
        confidence=0.95,
        warnings=[],
        evidence=[],
    )
    classification = ClassificationResult(
        original_name="银饰.2005.1080p.mkv",
        media_type=MediaType.CAT3,
        confidence=0.95,
        decision=Decision.AUTO_CANDIDATE,
        suggested_name="银饰 (2005)",
        target_folder="CAT3",
        result=recognition,
    )
    files = [
        AnalysisFileRecord("/downloads/x/银饰.2005.1080p.mkv", 100, "video", True),
        AnalysisFileRecord("/downloads/x/poster.jpg", 20, "image", False),
    ]
    db.record_analysis(
        item_id,
        ItemStatus.CLASSIFIED,
        "t3",
        classification=classification,
        files=files,
    )

    item = db.get_item(item_id)
    assert item["status"] == ItemStatus.CLASSIFIED.value
    assert item["media_type"] == "CAT3"
    assert item["cleaned_title"] == "银饰 (2005)"
    assert item["chinese_title"] == "银饰"
    assert item["english_title"] == "Silver Ornaments"
    assert item["year"] == 2005
    assert item["confidence"] == 0.95
    assert item["original_name"] == "银饰.2005.1080p.mkv"

    rows = db.list_media_files(item_id)
    assert len(rows) == 2
    assert rows[0]["is_primary"] == 1 and rows[0]["file_type"] == "video"
    assert rows[1]["is_primary"] == 0 and rows[1]["file_type"] == "image"

    # 审阅任务 + 重分析时旧任务 SUPERSEDED、文件列表幂等替换
    db.update_signature_and_reset(item_id, "sig-2", "t4")
    item = db.get_item(item_id)
    assert item["status"] == ItemStatus.STABILIZING.value
    assert item["cleaned_title"] is None
    assert db.list_media_files(item_id) == []

    db.transition_status(item_id, ItemStatus.READY, "t5")
    db.transition_status(item_id, ItemStatus.ANALYZING, "t6")
    db.record_analysis(
        item_id,
        ItemStatus.REVIEW_REQUIRED,
        "t7",
        classification=classification,
        files=files[:1],
        review_task=ReviewTaskInput(
            reason="测试原因", suggested_type="CAT3", suggested_title="银饰 (2005)"
        ),
    )
    pending = db.list_review_tasks(item_id, status="PENDING")
    assert len(pending) == 1
    assert pending[0]["reason"] == "测试原因"
    assert len(db.list_media_files(item_id)) == 1


def test_update_signature_supersedes_pending_review_task(env):
    db = env.database
    item_id = db.create_item("/downloads/x", "sig-1", "t0")
    db.transition_status(item_id, ItemStatus.READY, "t1")
    db.transition_status(item_id, ItemStatus.ANALYZING, "t2")
    db.record_analysis(
        item_id,
        ItemStatus.REVIEW_REQUIRED,
        "t3",
        review_task=ReviewTaskInput(reason="缺少年份"),
    )
    assert len(db.list_review_tasks(item_id, status="PENDING")) == 1

    db.update_signature_and_reset(item_id, "sig-2", "t4")
    assert db.list_review_tasks(item_id, status="PENDING") == []
    superseded = db.list_review_tasks(item_id, status="SUPERSEDED")
    assert len(superseded) == 1
    assert superseded[0]["resolved_at"] == "t4"


def test_recover_incomplete_resets_analyzing_to_ready(env):
    db = env.database
    item_id = db.create_item("/downloads/x", "sig-1", "t0")
    db.transition_status(item_id, ItemStatus.READY, "t1")
    db.transition_status(item_id, ItemStatus.ANALYZING, "t2")

    assert db.recover_incomplete("t3") == 1
    item = db.get_item(item_id)
    assert item["status"] == ItemStatus.READY.value
    logs = db.list_operation_logs(item_id)
    assert any(log["operation"] == "RECOVERY" for log in logs)
    # 幂等：再次调用不重复处理
    assert db.recover_incomplete("t4") == 0


def test_protected_archived_item_cannot_be_reset(env):
    db = env.database
    item_id = db.create_item("/downloads/x", "sig-1", "t0")
    db.transition_status(item_id, ItemStatus.READY, "t1")
    db.transition_status(item_id, ItemStatus.ANALYZING, "t2")
    db.record_analysis(item_id, ItemStatus.CLASSIFIED, "t3")
    db.transition_status(item_id, ItemStatus.ARCHIVING, "t4")
    db.transition_status(item_id, ItemStatus.ARCHIVED, "t5")

    with pytest.raises(ValueError):
        db.update_signature_and_reset(item_id, "sig-2", "t6")
