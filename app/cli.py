"""Phase 1/2 CLI：analyze 只读识别；scan 只扫描并写 SQLite，不移动/删除任何媒体文件。"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .archive import ArchiveEngine, ArchiveSummary
from .config import ConfigError, load_config
from .database import Database
from .models import (
    Cat3Recognition,
    ClassificationResult,
    JavRecognition,
)
from .recognizers.classifier import classify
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

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
