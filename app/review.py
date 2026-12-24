"""Phase 4 人工审核业务：查看、编辑、拒绝与审核通过后的安全归档。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from .archive import ArchiveEngine, ArchiveSummary
from .config import AppConfig, Rules
from .database import Database, ItemStatus
from .scanner.signature import compute_entry_signature
from .utils.text import sanitize_filename_component

UNSET = object()


class ReviewError(ValueError):
    """审核操作非法或无法继续。"""


def list_reviews(database: Database, status: str = "PENDING") -> list[dict]:
    filter_status = None if status.upper() == "ALL" else status
    return database.list_review_tasks_with_items(filter_status)


def get_review_detail(database: Database, task_id: int) -> dict[str, Any]:
    task = database.get_review_task(task_id)
    if task is None:
        raise ReviewError(f"审核任务不存在: {task_id}")
    item = database.get_item(int(task["media_item_id"]))
    if item is None:
        raise ReviewError(f"审核任务关联的媒体条目不存在: {task['media_item_id']}")
    return {
        "task": task,
        "item": item,
        "files": database.list_media_files(int(item["id"])),
        "logs": database.list_operation_logs(int(item["id"]))[-10:],
    }


def _clean_text(value: Optional[str], label: str) -> Optional[str]:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    cleaned, changed = sanitize_filename_component(text)
    if changed or not cleaned:
        raise ReviewError(f"{label}包含非法文件名或为空: {value!r}")
    return cleaned


def _validate_target_name(value: str) -> str:
    text = value.strip()
    if not text:
        raise ReviewError("目标名称不能为空")
    if any(separator in text for separator in ("/", "\\", "\x00")):
        raise ReviewError(f"目标名称不能包含路径分隔符: {value!r}")
    cleaned, changed = sanitize_filename_component(text)
    if changed or not cleaned:
        raise ReviewError(f"目标名称包含非法字符: {value!r}")
    return cleaned


def _require_pending_task(database: Database, task_id: int) -> dict:
    task = database.get_review_task(task_id)
    if task is None:
        raise ReviewError(f"审核任务不存在: {task_id}")
    if task["status"] != "PENDING":
        raise ReviewError(f"审核任务 #{task_id} 已处理（状态: {task['status']}）")
    return task


def edit_review_task(
    database: Database,
    rules: Rules,
    task_id: int,
    *,
    now_iso: str,
    media_type: Any = UNSET,
    chinese_title: Any = UNSET,
    english_title: Any = UNSET,
    year: Any = UNSET,
    media_code: Any = UNSET,
    name: Any = UNSET,
) -> dict:
    """修改类型、中文名、英文名、年份、JAV 番号或目标名称。"""

    task = _require_pending_task(database, task_id)
    item = database.get_item(int(task["media_item_id"]))
    if item is None:
        raise ReviewError(f"审核任务关联的媒体条目不存在: {task['media_item_id']}")
    if item["status"] != ItemStatus.REVIEW_REQUIRED.value:
        raise ReviewError(f"条目状态为 {item['status']}，仅 REVIEW_REQUIRED 条目可编辑")
    if item.get("archive_plan"):
        raise ReviewError("多视频分组条目暂不支持人工编辑")

    new_type = media_type if media_type is not UNSET else item["media_type"]
    if new_type not in ("JAV", "CAT3"):
        raise ReviewError("缺少媒体类型，请通过 --type 指定 JAV 或 CAT3")

    chinese_raw = chinese_title if chinese_title is not UNSET else item["chinese_title"]
    chinese = _clean_text(chinese_raw, "中文片名")
    english_raw = english_title if english_title is not UNSET else item["english_title"]
    english = _clean_text(english_raw, "英文片名")

    if year is not UNSET:
        if year is None:
            new_year = None
        else:
            if isinstance(year, bool) or not isinstance(year, int):
                raise ReviewError("年份必须是整数")
            if not (rules.cat3.year_min <= year <= rules.cat3.year_max):
                raise ReviewError(
                    f"年份超出范围 {rules.cat3.year_min}-{rules.cat3.year_max}: {year}"
                )
            new_year = year
    else:
        new_year = item["year"]

    if media_code is not UNSET:
        if media_code is None:
            new_code = None
        else:
            new_code = str(media_code).strip().upper() or None
    else:
        new_code = item["media_code"]

    explicit_name: Optional[str] = None
    if name is not UNSET:
        if name is None:
            raise ReviewError("目标名称不能为空")
        explicit_name = _validate_target_name(str(name))

    if explicit_name is not None:
        cleaned_title = explicit_name
    elif new_type == "JAV":
        if not new_code:
            raise ReviewError("JAV 类型需要番号，请通过 --code 指定")
        cleaned_title = _validate_target_name(new_code)
    else:
        if new_year is None:
            raise ReviewError("CAT3 缺少年份，请提供 --year 或使用 --name 指定目标名称")
        if chinese:
            cleaned_title = rules.naming.cat3_chinese.format(title=chinese, year=new_year)
        elif english:
            cleaned_title = rules.naming.cat3_english.format(title=english, year=new_year)
        else:
            raise ReviewError(
                "缺少片名，请提供 --chinese-title / --english-title 或 --name"
            )
        cleaned_title = _validate_target_name(cleaned_title)

    database.update_review_fields(
        int(item["id"]),
        media_type=new_type,
        chinese_title=chinese if new_type == "CAT3" else None,
        english_title=english if new_type == "CAT3" else None,
        year=new_year if new_type == "CAT3" else None,
        media_code=new_code if new_type == "JAV" else None,
        cleaned_title=cleaned_title,
        now_iso=now_iso,
        log_result=f"type={new_type}, title={cleaned_title}",
    )
    updated = database.get_item(int(item["id"]))
    if updated is None:
        raise ReviewError("更新后条目不存在")
    return updated


def reject_review_task(
    database: Database,
    task_id: int,
    *,
    now_iso: str,
    reason: Optional[str] = None,
) -> dict:
    task = _require_pending_task(database, task_id)
    item = database.get_item(int(task["media_item_id"]))
    if not database.resolve_review_task(task_id, "REJECTED", now_iso):
        raise ReviewError(f"审核任务 #{task_id} 已处理")
    if item is not None:
        message = "人工审核已拒绝" + (f": {reason}" if reason else "")
        database.set_item_error_message(int(item["id"]), message, now_iso)
        database.add_operation_log(
            int(item["id"]),
            "REVIEW_REJECTED",
            now_iso,
            source_path=item["source_path"],
            result=reason or "REJECTED",
        )
    updated = database.get_review_task(task_id)
    if updated is None:
        raise ReviewError(f"审核任务不存在: {task_id}")
    return updated


def approve_review_task(
    database: Database,
    config: AppConfig,
    rules: Rules,
    task_id: int,
    *,
    now_iso: str,
    clock: Optional[Any] = None,
) -> ArchiveSummary:
    """人工确认：重新校验源签名与目标安全，再走归档引擎（绝不绕过安全检查）。"""

    task = _require_pending_task(database, task_id)
    item = database.get_item(int(task["media_item_id"]))
    if item is None:
        raise ReviewError(f"审核任务关联的媒体条目不存在: {task['media_item_id']}")
    item_id = int(item["id"])

    if item["status"] == ItemStatus.DUPLICATE.value:
        raise ReviewError("内容重复条目不能通过审核强制归档，请使用 review reject")
    if item["status"] != ItemStatus.REVIEW_REQUIRED.value:
        raise ReviewError(f"条目状态为 {item['status']}，无法审核通过")
    if item.get("archive_plan"):
        raise ReviewError("多视频分组条目暂不支持直接审核归档，请整理目录后重新扫描")
    if item["media_type"] not in ("JAV", "CAT3"):
        raise ReviewError("缺少媒体类型，请先执行 review edit")
    if item["media_type"] == "JAV" and not item["media_code"]:
        raise ReviewError("JAV 类型缺少番号，请先执行 review edit")
    if not item["cleaned_title"]:
        raise ReviewError("缺少标准名称，请先执行 review edit 补充信息")

    source = Path(item["source_path"])
    if not source.exists():
        database.transition_status(
            item_id,
            ItemStatus.FAILED,
            now_iso,
            operation="REVIEW_SOURCE_MISSING",
            error_message="源路径已不存在",
        )
        database.resolve_review_task(task_id, "SUPERSEDED", now_iso)
        raise ReviewError("源路径已不存在，审核任务已失效")

    try:
        signature = compute_entry_signature(source, rules)
    except OSError as exc:
        raise ReviewError(f"无法校验源签名: {exc}") from exc
    if signature.digest != item["source_signature"]:
        database.update_signature_and_reset(item_id, signature.digest, now_iso)
        database.resolve_review_task(task_id, "SUPERSEDED", now_iso)
        database.add_operation_log(
            item_id,
            "REVIEW_INVALIDATED",
            now_iso,
            source_path=item["source_path"],
            result="SOURCE_CHANGED->STABILIZING",
        )
        raise ReviewError("源内容已变化，审核确认被拒绝：条目已重置为 STABILIZING")

    database.transition_status(
        item_id,
        ItemStatus.CLASSIFIED,
        now_iso,
        operation="REVIEW_APPROVED",
        result="REVIEW_REQUIRED->CLASSIFIED",
    )
    database.resolve_review_task(task_id, "APPROVED", now_iso)

    engine = ArchiveEngine(config, rules, database, clock=clock or _default_clock)
    return engine.archive_item(
        item_id,
        allow_existing_target_dir=True,
        overwrite_existing_target_files=True,
    )


def _default_clock() -> float:
    import time

    return time.time()
