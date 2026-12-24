"""Phase 1 CLI：只做识别结果展示，不读写任何媒体文件。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .config import ConfigError, load_config
from .models import (
    Cat3Recognition,
    ClassificationResult,
    JavRecognition,
    MediaType,
)
from .recognizers.classifier import classify

BASE_DIR = Path(__file__).resolve().parent.parent


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Media Auto Organizer Phase 1 识别工具（只读，不修改任何文件）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze = subparsers.add_parser("analyze", help="识别文件名/目录名并展示结果")
    analyze.add_argument("names", nargs="+", help="待识别的文件名或目录名（纯文本）")
    analyze.add_argument(
        "--config",
        default=str(BASE_DIR / "config" / "config.yaml"),
        help="config.yaml 路径",
    )
    analyze.add_argument(
        "--rules",
        default=None,
        help="rules.yaml 路径（默认与 config.yaml 同目录）",
    )
    analyze.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON")
    return parser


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


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command != "analyze":
        parser.print_help()
        return 2

    config_path = Path(args.config)
    rules_path = Path(args.rules) if args.rules else config_path.parent / "rules.yaml"

    try:
        config, rules = load_config(config_path, rules_path)
    except ConfigError as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2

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


if __name__ == "__main__":
    raise SystemExit(main())
