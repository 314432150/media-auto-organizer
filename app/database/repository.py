"""SQLite 数据访问层：状态转换、分析结果、审核任务与操作日志。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional, Sequence

from ..models import Cat3Recognition, ClassificationResult, JavRecognition
from .schema import (
    ACTIVE_STATUSES,
    ItemStatus,
    SCHEMA_SQL,
    validate_transition,
)


@dataclass(frozen=True)
class AnalysisFileRecord:
    source_path: str
    file_size: int
    file_type: str
    is_primary: bool


@dataclass(frozen=True)
class ReviewTaskInput:
    reason: str
    suggested_type: Optional[str] = None
    suggested_title: Optional[str] = None
    suggested_target: Optional[str] = None


@dataclass(frozen=True)
class ArchiveFileUpdate:
    source_path: str
    target_path: str
    sha256: Optional[str] = None


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 15000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            try:
                conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.DatabaseError:
                pass
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(media_items)").fetchall()
            }
            if "archive_plan" not in columns:
                conn.execute("ALTER TABLE media_items ADD COLUMN archive_plan TEXT")

    # ------------------------------------------------------------ 日志

    @staticmethod
    def _log(
        conn: sqlite3.Connection,
        item_id: Optional[int],
        operation: str,
        now_iso: str,
        *,
        source_path: Optional[str] = None,
        target_path: Optional[str] = None,
        result: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO operation_logs
                (media_item_id, operation, source_path, target_path, result, error_message, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (item_id, operation, source_path, target_path, result, error_message, now_iso),
        )

    # ------------------------------------------------------------ 查询

    def get_item(self, item_id: int) -> Optional[dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
            return dict(row) if row is not None else None

    def get_item_by_source_path(self, source_path: str) -> Optional[dict]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM media_items WHERE source_path = ?", (source_path,)
            ).fetchone()
            return dict(row) if row is not None else None

    def list_items_by_statuses(self, statuses: Sequence[ItemStatus]) -> list[dict]:
        values = [status.value for status in statuses]
        if not values:
            return []
        placeholders = ",".join("?" for _ in values)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM media_items WHERE status IN ({placeholders}) ORDER BY id",
                values,
            ).fetchall()
            return [dict(row) for row in rows]

    def list_media_files(self, item_id: int) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM media_files WHERE media_item_id = ? ORDER BY id", (item_id,)
            ).fetchall()
            return [dict(row) for row in rows]

    def list_review_tasks(
        self, item_id: Optional[int] = None, status: Optional[str] = None
    ) -> list[dict]:
        query = "SELECT * FROM review_tasks"
        clauses: list[str] = []
        params: list[object] = []
        if item_id is not None:
            clauses.append("media_item_id = ?")
            params.append(item_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY id"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def list_operation_logs(self, item_id: Optional[int] = None) -> list[dict]:
        with self._connect() as conn:
            if item_id is None:
                rows = conn.execute("SELECT * FROM operation_logs ORDER BY id").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM operation_logs WHERE media_item_id = ? ORDER BY id",
                    (item_id,),
                ).fetchall()
            return [dict(row) for row in rows]

    # ------------------------------------------------------------ 状态流转

    def create_item(self, source_path: str, signature: str, now_iso: str) -> int:
        """新发现条目：DISCOVERED -> STABILIZING。"""

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO media_items
                    (source_path, source_signature, status, created_at, updated_at, signature_since)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    source_path,
                    signature,
                    ItemStatus.DISCOVERED.value,
                    now_iso,
                    now_iso,
                    now_iso,
                ),
            )
            item_id = int(cursor.lastrowid)
            self._log(
                conn,
                item_id,
                "DISCOVERED",
                now_iso,
                source_path=source_path,
                result=ItemStatus.DISCOVERED.value,
            )
            conn.execute(
                "UPDATE media_items SET status = ?, updated_at = ? WHERE id = ?",
                (ItemStatus.STABILIZING.value, now_iso, item_id),
            )
            self._log(
                conn,
                item_id,
                "STATE_TRANSITION",
                now_iso,
                source_path=source_path,
                result="DISCOVERED->STABILIZING",
            )
            return item_id

    def transition_status(
        self,
        item_id: int,
        new_status: ItemStatus | str,
        now_iso: str,
        *,
        operation: str = "STATE_TRANSITION",
        result: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> bool:
        """受状态机校验的状态变化；相同状态为幂等无操作。"""

        target = ItemStatus(new_status) if not isinstance(new_status, ItemStatus) else new_status
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                raise KeyError(f"media_item 不存在: {item_id}")
            current = ItemStatus(row["status"])
            if current == target:
                return False
            validate_transition(current, target)
            conn.execute(
                "UPDATE media_items SET status = ?, updated_at = ?, error_message = ? WHERE id = ?",
                (target.value, now_iso, error_message, item_id),
            )
            self._log(
                conn,
                item_id,
                operation,
                now_iso,
                source_path=row["source_path"],
                result=result if result is not None else f"{current.value}->{target.value}",
                error_message=error_message,
            )
            return True

    def update_signature_and_reset(
        self, item_id: int, signature: str, now_iso: str
    ) -> None:
        """源内容签名变化：清空旧分析结果，回到 STABILIZING 重新等待稳定。"""

        with self._connect() as conn:
            row = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                raise KeyError(f"media_item 不存在: {item_id}")
            current = ItemStatus(row["status"])
            if current in (ItemStatus.ARCHIVING, ItemStatus.ARCHIVED):
                raise ValueError(f"已归档/归档中的条目不能自动重置: {row['source_path']}")
            conn.execute(
                """
                UPDATE media_items SET
                    source_signature = ?, signature_since = ?, status = ?,
                    updated_at = ?, error_message = NULL,
                    media_type = NULL, original_name = NULL, cleaned_title = NULL,
                    chinese_title = NULL, english_title = NULL, year = NULL,
                    media_code = NULL, confidence = NULL, target_path = NULL,
                    archive_plan = NULL
                WHERE id = ?
                """,
                (signature, now_iso, ItemStatus.STABILIZING.value, now_iso, item_id),
            )
            conn.execute("DELETE FROM media_files WHERE media_item_id = ?", (item_id,))
            conn.execute(
                """
                UPDATE review_tasks
                SET status = 'SUPERSEDED', resolved_at = ?
                WHERE media_item_id = ? AND status = 'PENDING'
                """,
                (now_iso, item_id),
            )
            self._log(
                conn,
                item_id,
                "SIGNATURE_CHANGED",
                now_iso,
                source_path=row["source_path"],
                result=f"{current.value}->STABILIZING",
            )

    def recover_incomplete(self, now_iso: str) -> int:
        """恢复中断的分析：ANALYZING -> READY，可被重新分析（幂等）。"""

        recovered = 0
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, source_path FROM media_items WHERE status = ?",
                (ItemStatus.ANALYZING.value,),
            ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE media_items SET status = ?, updated_at = ? WHERE id = ?",
                    (ItemStatus.READY.value, now_iso, row["id"]),
                )
                self._log(
                    conn,
                    int(row["id"]),
                    "RECOVERY",
                    now_iso,
                    source_path=row["source_path"],
                    result="ANALYZING->READY",
                )
                recovered += 1
        return recovered

    def list_active_source_paths(self) -> list[str]:
        rows = self.list_items_by_statuses(list(ACTIVE_STATUSES))
        return [row["source_path"] for row in rows]

    # ------------------------------------------------------------ 分析结果

    def record_analysis(
        self,
        item_id: int,
        new_status: ItemStatus | str,
        now_iso: str,
        *,
        classification: Optional[ClassificationResult] = None,
        original_name: Optional[str] = None,
        files: Sequence[AnalysisFileRecord] = (),
        review_task: Optional[ReviewTaskInput] = None,
        archive_plan: Optional[str] = None,
    ) -> None:
        """保存 ANALYZING 的结果（CLASSIFIED / REVIEW_REQUIRED），幂等覆盖旧结果。"""

        target = ItemStatus(new_status) if not isinstance(new_status, ItemStatus) else new_status
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                raise KeyError(f"media_item 不存在: {item_id}")
            current = ItemStatus(row["status"])
            validate_transition(current, target)

            media_type = None
            result_name = original_name
            cleaned_title = None
            chinese_title = None
            english_title = None
            year = None
            media_code = None
            confidence = None
            if classification is not None:
                media_type = classification.media_type.value
                result_name = classification.original_name
                cleaned_title = classification.suggested_name
                confidence = classification.confidence
                if isinstance(classification.result, Cat3Recognition):
                    chinese_title = classification.result.chinese_title
                    english_title = classification.result.english_title
                    year = classification.result.year
                elif isinstance(classification.result, JavRecognition):
                    media_code = classification.result.media_code

            conn.execute(
                """
                UPDATE media_items SET
                    media_type = ?, original_name = ?, cleaned_title = ?,
                    chinese_title = ?, english_title = ?, year = ?, media_code = ?,
                    confidence = ?, status = ?, error_message = NULL, updated_at = ?,
                    archive_plan = ?
                WHERE id = ?
                """,
                (
                    media_type,
                    result_name,
                    cleaned_title,
                    chinese_title,
                    english_title,
                    year,
                    media_code,
                    confidence,
                    target.value,
                    now_iso,
                    archive_plan,
                    item_id,
                ),
            )

            conn.execute("DELETE FROM media_files WHERE media_item_id = ?", (item_id,))
            for record in files:
                conn.execute(
                    """
                    INSERT INTO media_files
                        (media_item_id, source_path, target_path, file_size, sha256, file_type, is_primary)
                    VALUES (?, ?, NULL, ?, NULL, ?, ?)
                    """,
                    (
                        item_id,
                        record.source_path,
                        record.file_size,
                        record.file_type,
                        1 if record.is_primary else 0,
                    ),
                )

            conn.execute(
                """
                UPDATE review_tasks
                SET status = 'SUPERSEDED', resolved_at = ?
                WHERE media_item_id = ? AND status = 'PENDING'
                """,
                (now_iso, item_id),
            )
            if review_task is not None:
                conn.execute(
                    """
                    INSERT INTO review_tasks
                        (media_item_id, reason, suggested_type, suggested_title, suggested_target,
                         status, created_at, resolved_at)
                    VALUES (?, ?, ?, ?, ?, 'PENDING', ?, NULL)
                    """,
                    (
                        item_id,
                        review_task.reason,
                        review_task.suggested_type,
                        review_task.suggested_title,
                        review_task.suggested_target,
                        now_iso,
                    ),
                )

            self._log(
                conn,
                item_id,
                "ANALYSIS_RESULT",
                now_iso,
                source_path=row["source_path"],
                result=target.value,
            )

    # ------------------------------------------------------------ 归档支持

    def get_metadata_cache(self, cache_key: str) -> Optional[tuple[str, float]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload, fetched_at FROM metadata_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if row is None:
                return None
            return str(row["payload"]), float(row["fetched_at"])

    def set_metadata_cache(self, cache_key: str, payload: str, fetched_at: float) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO metadata_cache (cache_key, payload, fetched_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload = excluded.payload, fetched_at = excluded.fetched_at
                """,
                (cache_key, payload, fetched_at),
            )

    def add_operation_log(
        self,
        item_id: Optional[int],
        operation: str,
        now_iso: str,
        *,
        source_path: Optional[str] = None,
        target_path: Optional[str] = None,
        result: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> None:
        with self._connect() as conn:
            self._log(
                conn,
                item_id,
                operation,
                now_iso,
                source_path=source_path,
                target_path=target_path,
                result=result,
                error_message=error_message,
            )

    def add_review_task(
        self, item_id: int, now_iso: str, review_task: ReviewTaskInput
    ) -> None:
        """为条目追加 PENDING 审核任务，旧 PENDING 任务标记为 SUPERSEDED。"""

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE review_tasks
                SET status = 'SUPERSEDED', resolved_at = ?
                WHERE media_item_id = ? AND status = 'PENDING'
                """,
                (now_iso, item_id),
            )
            conn.execute(
                """
                INSERT INTO review_tasks
                    (media_item_id, reason, suggested_type, suggested_title,
                     suggested_target, status, created_at, resolved_at)
                VALUES (?, ?, ?, ?, ?, 'PENDING', ?, NULL)
                """,
                (
                    item_id,
                    review_task.reason,
                    review_task.suggested_type,
                    review_task.suggested_title,
                    review_task.suggested_target,
                    now_iso,
                ),
            )

    def find_archived_primary_by_sha256(
        self, sha256: str, exclude_item_id: Optional[int] = None
    ) -> Optional[dict]:
        """查找已归档条目中内容相同的视频文件（重复检测）。"""

        query = """
            SELECT mf.*, mi.id AS item_id, mi.source_path AS item_source_path,
                   mi.target_path AS item_target_path
            FROM media_files mf
            JOIN media_items mi ON mi.id = mf.media_item_id
            WHERE mi.status = ? AND mf.is_primary = 1 AND mf.sha256 = ?
        """
        params: list[object] = [ItemStatus.ARCHIVED.value, sha256]
        if exclude_item_id is not None:
            query += " AND mi.id != ?"
            params.append(exclude_item_id)
        query += " ORDER BY mf.id LIMIT 1"
        with self._connect() as conn:
            row = conn.execute(query, params).fetchone()
            return dict(row) if row is not None else None

    def store_planned_archive(
        self,
        item_id: int,
        new_status: ItemStatus | str,
        target_path: Optional[str],
        files: Sequence[ArchiveFileUpdate],
        now_iso: str,
        *,
        operation: str,
        result: Optional[str] = None,
    ) -> None:
        """记录归档/演练计划：更新状态、目标路径与 SHA-256（单事务）。"""

        target = ItemStatus(new_status) if not isinstance(new_status, ItemStatus) else new_status
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                raise KeyError(f"media_item 不存在: {item_id}")
            current = ItemStatus(row["status"])
            validate_transition(current, target)
            conn.execute(
                """
                UPDATE media_items
                SET status = ?, target_path = ?, updated_at = ?, error_message = NULL
                WHERE id = ?
                """,
                (target.value, target_path, now_iso, item_id),
            )
            for update in files:
                conn.execute(
                    """
                    UPDATE media_files
                    SET target_path = ?, sha256 = ?
                    WHERE media_item_id = ? AND source_path = ?
                    """,
                    (update.target_path, update.sha256, item_id, update.source_path),
                )
            self._log(
                conn,
                item_id,
                operation,
                now_iso,
                source_path=row["source_path"],
                target_path=target_path,
                result=result if result is not None else f"{current.value}->{target.value}",
            )

    def list_media_files_with_item(self, item_id: int) -> list[dict]:
        return self.list_media_files(item_id)

    # ------------------------------------------------------------ 人工审核

    def get_review_task(self, task_id: int) -> Optional[dict]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM review_tasks WHERE id = ?", (task_id,)
            ).fetchone()
            return dict(row) if row is not None else None

    def list_review_tasks_with_items(
        self, status: Optional[str] = None
    ) -> list[dict]:
        query = """
            SELECT rt.*,
                   mi.source_path AS item_source_path,
                   mi.status AS item_status,
                   mi.media_type AS item_media_type,
                   mi.cleaned_title AS item_cleaned_title,
                   mi.original_name AS item_original_name,
                   mi.confidence AS item_confidence,
                   mi.error_message AS item_error_message
            FROM review_tasks rt
            JOIN media_items mi ON mi.id = rt.media_item_id
        """
        params: list[object] = []
        if status is not None:
            query += " WHERE rt.status = ?"
            params.append(status)
        query += " ORDER BY rt.id"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def resolve_review_task(
        self, task_id: int, status: str, now_iso: str
    ) -> bool:
        """把一个 PENDING 审核任务置为 APPROVED/REJECTED/SUPERSEDED。"""

        if status not in ("APPROVED", "REJECTED", "SUPERSEDED"):
            raise ValueError(f"非法审核任务状态: {status}")
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE review_tasks
                SET status = ?, resolved_at = ?
                WHERE id = ? AND status = 'PENDING'
                """,
                (status, now_iso, task_id),
            )
            return cursor.rowcount > 0

    def update_review_fields(
        self,
        item_id: int,
        *,
        media_type: Optional[str],
        chinese_title: Optional[str],
        english_title: Optional[str],
        year: Optional[int],
        media_code: Optional[str],
        cleaned_title: Optional[str],
        now_iso: str,
        log_result: Optional[str] = None,
    ) -> None:
        """人工修改识别字段与目标名称，并同步待审核任务的建议值。"""

        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM media_items WHERE id = ?", (item_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"media_item 不存在: {item_id}")
            conn.execute(
                """
                UPDATE media_items SET
                    media_type = ?, chinese_title = ?, english_title = ?,
                    year = ?, media_code = ?, cleaned_title = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    media_type,
                    chinese_title,
                    english_title,
                    year,
                    media_code,
                    cleaned_title,
                    now_iso,
                    item_id,
                ),
            )
            conn.execute(
                """
                UPDATE review_tasks SET suggested_type = ?, suggested_title = ?
                WHERE media_item_id = ? AND status = 'PENDING'
                """,
                (media_type, cleaned_title, item_id),
            )
            self._log(
                conn,
                item_id,
                "REVIEW_EDIT",
                now_iso,
                source_path=row["source_path"],
                result=log_result,
            )

    def set_item_error_message(self, item_id: int, message: str, now_iso: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE media_items SET error_message = ?, updated_at = ? WHERE id = ?",
                (message, now_iso, item_id),
            )

    # ------------------------------------------------------------ Web 查询

    def list_items(
        self, status: Optional[str] = None, limit: int = 200, offset: int = 0
    ) -> list[dict]:
        query = """
            SELECT id, source_path, status, media_type, original_name,
                   cleaned_title, chinese_title, english_title, year,
                   media_code, confidence, target_path, error_message,
                   created_at, updated_at
            FROM media_items
        """
        params: list[object] = []
        if status and status.upper() != "ALL":
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?"
        params.extend([max(1, min(int(limit), 500)), max(0, int(offset))])
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def list_primary_file_names(self, limit: int = 12) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT source_path FROM media_files
                WHERE is_primary = 1
                ORDER BY id DESC LIMIT ?
                """,
                (max(1, min(int(limit), 50)),),
            ).fetchall()
            return [str(row["source_path"]) for row in rows]

    def count_items_by_status(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS total FROM media_items GROUP BY status"
            ).fetchall()
            return {row["status"]: int(row["total"]) for row in rows}

    def count_pending_reviews(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM review_tasks WHERE status = 'PENDING'"
            ).fetchone()
            return int(row["total"]) if row is not None else 0

    # ------------------------------------------------------------ 运行时设置与 Web 认证

    def get_setting(self, key: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM runtime_settings WHERE key = ?", (key,)
            ).fetchone()
            return str(row["value"]) if row is not None else None

    def set_setting(
        self, key: str, value: str, now_iso: str, *, log_result: Optional[str] = None
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runtime_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now_iso),
            )
            self._log(
                conn,
                None,
                "SETTING_CHANGE",
                now_iso,
                result=log_result if log_result is not None else f"{key}={value}",
            )

    def set_settings(
        self,
        updates: Sequence[tuple[str, str, Optional[str]]],
        now_iso: str,
    ) -> None:
        """在同一事务内写入多组设置及操作日志；任一步失败会整体回滚。"""
        if not updates:
            return
        with self._connect() as conn:
            for key, value, log_result in updates:
                conn.execute(
                    """
                    INSERT INTO runtime_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (key, value, now_iso),
                )
                self._log(
                    conn,
                    None,
                    "SETTING_CHANGE",
                    now_iso,
                    result=(
                        log_result
                        if log_result is not None
                        else f"{key}={value}"
                    ),
                )

    def delete_settings(self, keys: Sequence[str]) -> None:
        if not keys:
            return
        placeholders = ",".join("?" for _ in keys)
        with self._connect() as conn:
            conn.execute(
                f"DELETE FROM runtime_settings WHERE key IN ({placeholders})",
                list(keys),
            )

    def get_web_auth(self) -> Optional[dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM web_auth WHERE id = 1").fetchone()
            return dict(row) if row is not None else None

    def ensure_web_auth(self, username: str, password_hash: str, now_iso: str) -> dict:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO web_auth
                    (id, username, password_hash, session_version, updated_at)
                VALUES (1, ?, ?, 1, ?)
                """,
                (username, password_hash, now_iso),
            )
            row = conn.execute("SELECT * FROM web_auth WHERE id = 1").fetchone()
            return dict(row)

    def update_web_password(self, password_hash: str, now_iso: str) -> dict:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE web_auth
                SET password_hash = ?, session_version = session_version + 1, updated_at = ?
                WHERE id = 1
                """,
                (password_hash, now_iso),
            )
            if cursor.rowcount == 0:
                raise KeyError("web_auth 尚未初始化")
            row = conn.execute("SELECT * FROM web_auth WHERE id = 1").fetchone()
            self._log(
                conn,
                None,
                "WEB_PASSWORD_CHANGE",
                now_iso,
                result="会话版本已递增，旧会话失效",
            )
            return dict(row)

    def reset_web_credentials(
        self,
        password_hash: str,
        now_iso: str,
        *,
        username: Optional[str] = None,
        operation: str = "WEB_PASSWORD_RESET",
    ) -> Optional[dict]:
        with self._connect() as conn:
            if username is not None:
                cursor = conn.execute(
                    """
                    UPDATE web_auth
                    SET username = ?, password_hash = ?,
                        session_version = session_version + 1, updated_at = ?
                    WHERE id = 1
                    """,
                    (username, password_hash, now_iso),
                )
            else:
                cursor = conn.execute(
                    """
                    UPDATE web_auth
                    SET password_hash = ?, session_version = session_version + 1,
                        updated_at = ?
                    WHERE id = 1
                    """,
                    (password_hash, now_iso),
                )
            if cursor.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM web_auth WHERE id = 1").fetchone()
            self._log(
                conn,
                None,
                operation,
                now_iso,
                result=(
                    "密码已重置，所有旧会话失效"
                    + ("，用户名已更新" if username is not None else "")
                ),
            )
            return dict(row)

    def update_web_username(self, username: str, now_iso: str) -> dict:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE web_auth
                SET username = ?, session_version = session_version + 1, updated_at = ?
                WHERE id = 1
                """,
                (username, now_iso),
            )
            if cursor.rowcount == 0:
                raise KeyError("web_auth 尚未初始化")
            row = conn.execute("SELECT * FROM web_auth WHERE id = 1").fetchone()
            self._log(
                conn,
                None,
                "WEB_USERNAME_CHANGE",
                now_iso,
                result="用户名已变更，会话版本已递增",
            )
            return dict(row)
