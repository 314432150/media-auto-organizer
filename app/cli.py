"""Phase 1/2 CLI：analyze 只读识别；scan 只扫描并写 SQLite，不移动/删除任何媒体文件。"""

from __future__ import annotations

import argparse
import dataclasses
import json
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from .archive import ArchiveEngine, ArchiveSummary
from .config import ConfigError, load_config
from .database import Database
from .models import (
    Cat3Recognition,
    ClassificationResult,
    JavRecognition,
)
from .recognizers.classifier import classify
from .review import (
    ReviewError,
    approve_review_task,
    edit_review_task,
    get_review_detail,
    list_reviews,
    reject_review_task,
)
from .scanner import ScanError, Scanner, ScanSummary

BASE_DIR = Path(__file__).resolve().parent.parent


def _add_config_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        default=str(BASE_DIR / "config" / "config.yaml"),
        help="config.yaml 路径",
    )
    parser.add_argument(
        "--rules",
        default=None,
        help="rules.yaml 路径（默认与 config.yaml 同目录）",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Media Auto Organizer CLI（Phase 2：只扫描/识别与写数据库，不移动或删除媒体文件）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze = subparsers.add_parser("analyze", help="识别文件名/目录名并展示结果")
    analyze.add_argument("names", nargs="+", help="待识别的文件名或目录名（纯文本）")
    _add_config_arguments(analyze)

    scan = subparsers.add_parser(
        "scan", help="执行一次下载目录扫描、稳定性检测、目录分析与分类（不移动文件）"
    )
    _add_config_arguments(scan)

    archive = subparsers.add_parser(
        "archive", help="对已分类条目执行 Dry Run 或正式归档（遵循 general.dry_run）"
    )
    _add_config_arguments(archive)

    review = subparsers.add_parser("review", help="人工审核：list / show / edit / approve / reject")
    review_sub = review.add_subparsers(dest="review_command", required=True)

    review_list = review_sub.add_parser("list", help="列出审核任务（默认仅 PENDING）")
    _add_config_arguments(review_list)
    review_list.add_argument(
        "--status",
        default="PENDING",
        help="按状态过滤：PENDING / APPROVED / REJECTED / SUPERSEDED / ALL",
    )

    review_show = review_sub.add_parser("show", help="查看审核任务与媒体条目详情")
    _add_config_arguments(review_show)
    review_show.add_argument("task_id", type=int, help="审核任务 ID")

    review_edit = review_sub.add_parser("edit", help="修改媒体类型、片名、年份、番号或目标名称")
    _add_config_arguments(review_edit)
    review_edit.add_argument("task_id", type=int, help="审核任务 ID")
    review_edit.add_argument("--type", dest="media_type", choices=("JAV", "CAT3"), default=None)
    review_edit.add_argument("--chinese-title", dest="chinese_title", default=None)
    review_edit.add_argument("--english-title", dest="english_title", default=None)
    review_edit.add_argument("--year", default=None, help="四位年份；传空字符串表示清空")
    review_edit.add_argument("--code", dest="media_code", default=None, help="JAV 番号")
    review_edit.add_argument("--name", default=None, help="直接指定目标名称（覆盖自动生成的名称）")

    review_approve = review_sub.add_parser("approve", help="审核通过并触发安全归档（遵循 dry_run）")
    _add_config_arguments(review_approve)
    review_approve.add_argument("task_id", type=int, help="审核任务 ID")

    review_reject = review_sub.add_parser("reject", help="拒绝审核任务")
    _add_config_arguments(review_reject)
    review_reject.add_argument("task_id", type=int, help="审核任务 ID")
    review_reject.add_argument("--reason", default=None, help="拒绝原因")

    reset_pw = subparsers.add_parser(
        "web-reset-password",
        help="在容器内重置 WebUI 登录密码（无需旧密码；会使所有旧会话失效）",
    )
    _add_config_arguments(reset_pw)
    reset_pw.add_argument("--username", default=None, help="同时修改登录用户名（可选）")
    reset_pw.add_argument(
        "--password",
        default=None,
        help="指定新密码（至少 8 位）；不指定则自动生成随机密码并只显示一次",
    )
    return parser


def _resolve_paths(args: argparse.Namespace) -> tuple[Path, Path]:
    config_path = Path(args.config)
    rules_path = Path(args.rules) if args.rules else config_path.parent / "rules.yaml"
    return config_path, rules_path


def _format_result(index: int, result: ClassificationResult) -> str:
    lines: list[str] = []
    lines.append(f"[{index}] 原始名称: {result.original_name}")
    lines.append(f"    媒体类型: {result.media_type.value}")

    chinese = "-"
    english = "-"
    year = "-"
    tags: list[str] = []
    if isinstance(result.result, Cat3Recognition):
        chinese = result.result.chinese_title or "-"
        english = result.result.english_title or "-"
        year = str(result.result.year) if result.result.year is not None else "-"
        tags = result.result.release_tags
    if isinstance(result.result, JavRecognition):
        lines.append(f"    JAV 番号: {result.result.media_code}")

    lines.append(f"    中文片名: {chinese}")
    lines.append(f"    英文片名: {english}")
    lines.append(f"    年份: {year}")
    if tags:
        lines.append(f"    发行标签: {', '.join(tags)}")

    standard = (
        result.suggested_name
        if result.suggested_name is not None
        else "（无，需人工审核）"
    )
    lines.append(f"    标准名称: {standard}")
    lines.append(f"    置信度: {result.confidence:.2f}")
    lines.append(f"    决策: {result.decision.value}")
    if result.reasons:
        lines.append("    原因: " + "；".join(result.reasons))
    lines.append("    告警: " + ("；".join(result.warnings) if result.warnings else "无"))
    if result.result is not None and result.result.evidence:
        lines.append("    证据: " + "；".join(result.result.evidence))
    return "\n".join(lines)


def _format_scan_summary(summary: ScanSummary) -> str:
    lines = [
        "扫描完成: "
        f"新增 {summary.new_items}, "
        f"签名变化 {summary.signature_changed}, "
        f"稳定中 {summary.stabilizing}, "
        f"就绪 {summary.ready}, "
        f"已分类 {summary.classified}, "
        f"需审核 {summary.review_required}, "
        f"失败 {summary.failed}, "
        f"未变化 {summary.unchanged}, "
        f"跳过 {summary.skipped}, "
        f"恢复 {summary.recovered}"
    ]
    for event in summary.events:
        detail = f" ({event.message})" if event.message else ""
        lines.append(f"  [{event.action}] {event.source_path} -> {event.status}{detail}")
    return "\n".join(lines)


def _format_archive_summary(summary: ArchiveSummary) -> str:
    mode = "Dry Run" if summary.dry_run else "正式归档"
    lines = [
        f"归档完成 ({mode}): "
        f"已归档 {summary.archived}, "
        f"演练 {summary.dry_run_planned}, "
        f"重复 {summary.duplicates}, "
        f"需审核 {summary.review_required}, "
        f"失败 {summary.failed}, "
        f"重置 {summary.reset}, "
        f"恢复 {summary.recovered}"
    ]
    for event in summary.events:
        detail = f" ({event.message})" if event.message else ""
        lines.append(f"  [{event.action}] {event.source_path} -> {event.status}{detail}")
    return "\n".join(lines)


def _format_review_list(rows: list[dict]) -> str:
    if not rows:
        return "没有匹配的审核任务"
    lines = [f"审核任务 ({len(rows)}):"]
    for row in rows:
        media_type = row.get("suggested_type") or row.get("item_media_type") or "-"
        suggested = row.get("suggested_title") or "-"
        lines.append(
            f"  #{row['id']} [{row['status']}] 条目#{row['media_item_id']} "
            f"类型={media_type} 建议名称={suggested}"
        )
        lines.append(f"      源: {row['item_source_path']}")
        lines.append(f"      原因: {row['reason']}")
    return "\n".join(lines)


def _format_review_detail(detail: dict[str, Any]) -> str:
    task = detail["task"]
    item = detail["item"]
    lines = [
        f"审核任务 #{task['id']} 状态: {task['status']}",
        f"  原因: {task['reason']}",
        f"  建议: 类型={task['suggested_type'] or '-'} "
        f"名称={task['suggested_title'] or '-'} "
        f"目标={task['suggested_target'] or '-'}",
        f"  创建时间: {task['created_at']}  处理时间: {task['resolved_at'] or '-'}",
        "",
        f"媒体条目 #{item['id']} 状态: {item['status']}",
        f"  源路径: {item['source_path']}",
        f"  原始名称: {item['original_name'] or '-'}",
        f"  媒体类型: {item['media_type'] or '-'}",
        f"  中文片名: {item['chinese_title'] or '-'}",
        f"  英文片名: {item['english_title'] or '-'}",
        f"  年份: {item['year'] if item['year'] is not None else '-'}",
        f"  JAV 番号: {item['media_code'] or '-'}",
        f"  标准名称: {item['cleaned_title'] or '（无，需人工补充）'}",
        f"  置信度: {item['confidence'] if item['confidence'] is not None else '-'}",
        f"  错误信息: {item['error_message'] or '-'}",
        "  文件:",
    ]
    for file_row in detail["files"]:
        role = "主视频" if file_row["is_primary"] else file_row["file_type"]
        sha = (file_row["sha256"] or "-")[:16]
        lines.append(
            f"    - [{role}] {file_row['source_path']} "
            f"({file_row['file_size']} bytes, sha256={sha})"
        )
    if detail["logs"]:
        lines.append("  最近日志:")
        for log in detail["logs"]:
            lines.append(
                f"    - {log['created_at']} {log['operation']} "
                f"result={log['result'] or '-'} error={log['error_message'] or '-'}"
            )
    return "\n".join(lines)


def _format_edit_result(item: dict) -> str:
    return (
        f"已保存审核修改: 条目 #{item['id']}\n"
        f"  媒体类型: {item['media_type'] or '-'}\n"
        f"  中文片名: {item['chinese_title'] or '-'}\n"
        f"  英文片名: {item['english_title'] or '-'}\n"
        f"  年份: {item['year'] if item['year'] is not None else '-'}\n"
        f"  JAV 番号: {item['media_code'] or '-'}\n"
        f"  标准名称: {item['cleaned_title'] or '（无）'}"
    )


def _handle_review(
    args: argparse.Namespace,
    config,
    rules,
    database: Database,
) -> int:
    now_iso = datetime.now(timezone.utc).isoformat()
    command = args.review_command
    try:
        if command == "list":
            rows = list_reviews(database, status=args.status)
            if args.as_json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                print(_format_review_list(rows))
            return 0

        if command == "show":
            detail = get_review_detail(database, args.task_id)
            if args.as_json:
                print(json.dumps(detail, ensure_ascii=False, indent=2))
            else:
                print(_format_review_detail(detail))
            return 0

        if command == "edit":
            overrides: dict[str, Any] = {}
            if args.media_type is not None:
                overrides["media_type"] = args.media_type
            if args.chinese_title is not None:
                overrides["chinese_title"] = args.chinese_title
            if args.english_title is not None:
                overrides["english_title"] = args.english_title
            if args.year is not None:
                if args.year.strip() == "":
                    overrides["year"] = None
                else:
                    try:
                        overrides["year"] = int(args.year)
                    except ValueError:
                        print(f"年份必须是整数: {args.year!r}", file=sys.stderr)
                        return 2
            if args.media_code is not None:
                overrides["media_code"] = args.media_code
            if args.name is not None:
                overrides["name"] = args.name
            if not overrides:
                print(
                    "未提供修改项，可用的参数: --type/--chinese-title/--english-title/"
                    "--year/--code/--name",
                    file=sys.stderr,
                )
                return 2
            item = edit_review_task(
                database, rules, args.task_id, now_iso=now_iso, **overrides
            )
            if args.as_json:
                print(json.dumps(item, ensure_ascii=False, indent=2))
            else:
                print(_format_edit_result(item))
            return 0

        if command == "approve":
            summary = approve_review_task(
                database, config, rules, args.task_id, now_iso=now_iso
            )
            task = database.get_review_task(args.task_id)
            item_id = int(task["media_item_id"]) if task else None
            item = database.get_item(item_id) if item_id is not None else None
            final_status = item["status"] if item is not None else "-"
            if args.as_json:
                payload = {
                    "task_id": args.task_id,
                    "item_id": item_id,
                    "item_status": final_status,
                    "summary": dataclasses.asdict(summary),
                }
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(
                    f"审核通过: 任务 #{args.task_id}，条目 #{item_id} 当前状态: {final_status}"
                )
                print(_format_archive_summary(summary))
            return 0

        if command == "reject":
            task = reject_review_task(
                database, args.task_id, now_iso=now_iso, reason=args.reason
            )
            if args.as_json:
                print(json.dumps(task, ensure_ascii=False, indent=2))
            else:
                print(
                    f"已拒绝审核任务 #{args.task_id}（条目 #{task['media_item_id']}）"
                )
            return 0
    except ReviewError as exc:
        print(f"审核失败: {exc}", file=sys.stderr)
        return 1

    return 2


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    config_path, rules_path = _resolve_paths(args)
    try:
        config, rules = load_config(config_path, rules_path)
    except ConfigError as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2

    if args.command == "analyze":
        results = [classify(name, config, rules) for name in args.names]
        if args.as_json:
            payload = [result.to_dict() for result in results]
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        blocks = [
            _format_result(index, result)
            for index, result in enumerate(results, start=1)
        ]
        print("\n\n".join(blocks))
        return 0

    if args.command == "web-reset-password":
        from .web.security import MIN_PASSWORD_LENGTH, hash_password, validate_username

        username = args.username.strip() if args.username else None
        if username is not None and not validate_username(username):
            print(
                "用户名格式错误：需为 3-32 位字母、数字、下划线、点或连字符",
                file=sys.stderr,
            )
            return 2
        password = args.password
        generated = False
        if password is None or password == "":
            password = secrets.token_urlsafe(9)
            generated = True
        if len(password) < MIN_PASSWORD_LENGTH:
            print(f"新密码至少需要 {MIN_PASSWORD_LENGTH} 个字符", file=sys.stderr)
            return 2
        database = Database(config.paths.database)
        try:
            database.init_schema()
            now_iso = datetime.now(timezone.utc).isoformat()
            auth = database.get_web_auth()
            if auth is None:
                initial_username = username or "admin"
                auth = database.ensure_web_auth(
                    initial_username, hash_password(password), now_iso
                )
                database.add_operation_log(
                    None,
                    "WEB_PASSWORD_RESET",
                    now_iso,
                    result="WebUI 认证已初始化并设置登录密码",
                )
            else:
                auth = database.reset_web_credentials(
                    hash_password(password), now_iso, username=username
                )
                if auth is None:
                    print("WebUI 认证状态异常，重置失败", file=sys.stderr)
                    return 2
        except OSError as exc:
            print(f"重置失败: {exc}", file=sys.stderr)
            return 2
        if args.as_json:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "username": auth["username"],
                        "generated_password": password if generated else None,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"WebUI 密码已重置；用户名: {auth['username']}")
            if generated:
                print(f"新密码（仅本次显示，请立即保存）: {password}")
            print("所有已登录会话已失效，请返回登录页使用新密码登录。")
        return 0

    if args.command == "scan":
        database = Database(config.paths.database)
        try:
            database.init_schema()
            scanner = Scanner(config, rules, database)
            summary = scanner.scan_once()
        except ScanError as exc:
            print(f"扫描错误: {exc}", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"扫描失败: {exc}", file=sys.stderr)
            return 2

        if args.as_json:
            print(json.dumps(dataclasses.asdict(summary), ensure_ascii=False, indent=2))
        else:
            print(_format_scan_summary(summary))
        return 0

    if args.command == "archive":
        database = Database(config.paths.database)
        try:
            database.init_schema()
            engine = ArchiveEngine(config, rules, database)
            summary = engine.archive_once()
        except OSError as exc:
            print(f"归档失败: {exc}", file=sys.stderr)
            return 2

        if args.as_json:
            print(json.dumps(dataclasses.asdict(summary), ensure_ascii=False, indent=2))
        else:
            print(_format_archive_summary(summary))
        return 0

    if args.command == "review":
        database = Database(config.paths.database)
        try:
            database.init_schema()
        except OSError as exc:
            print(f"初始化数据库失败: {exc}", file=sys.stderr)
            return 2
        return _handle_review(args, config, rules, database)

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
