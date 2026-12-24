"""常驻入口：按 scan.interval_seconds 定时执行扫描，并按 general.dry_run 执行归档。"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

from .archive import ArchiveEngine, ArchiveSummary
from .cli import _format_archive_summary, _format_scan_summary
from .config import ConfigError, load_config
from .database import Database
from .scanner import ScanError, Scanner, ScanSummary

BASE_DIR = Path(__file__).resolve().parent.parent


def build_services(
    config_path: str | Path, rules_path: str | Path
) -> tuple[Scanner, ArchiveEngine, int]:
    config, rules = load_config(config_path, rules_path)
    database = Database(config.paths.database)
    database.init_schema()
    scanner = Scanner(config, rules, database)
    engine = ArchiveEngine(config, rules, database)
    return scanner, engine, config.scan.interval_seconds


def run_loop(
    scanner: Scanner,
    interval_seconds: int,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_cycles: Optional[int] = None,
    on_cycle: Optional[Callable[[ScanSummary], None]] = None,
    archive_engine: Optional[ArchiveEngine] = None,
    on_archive: Optional[Callable[[ArchiveSummary], None]] = None,
) -> int:
    """执行扫描（+可选归档）循环；max_cycles 仅用于测试/有限次运行。"""

    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        summary = scanner.scan_once()
        if on_cycle is not None:
            on_cycle(summary)
        if archive_engine is not None:
            archive_summary = archive_engine.archive_once()
            if on_archive is not None:
                on_archive(archive_summary)
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            break
        sleep_fn(interval_seconds)
    return cycles


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.main",
        description="Media Auto Organizer 定时扫描与归档（Dry Run 由 config.general.dry_run 控制）",
    )
    parser.add_argument(
        "--config", default=str(BASE_DIR / "config" / "config.yaml"), help="config.yaml 路径"
    )
    parser.add_argument("--rules", default=None, help="rules.yaml 路径（默认与 config 同目录）")
    parser.add_argument(
        "--cycles",
        type=int,
        default=None,
        help="最多执行多少次扫描后退出（默认持续运行）",
    )
    parser.add_argument(
        "--no-archive",
        action="store_true",
        help="只扫描，不执行归档（Dry Run 或正式）",
    )
    args = parser.parse_args(argv)

    config_path = Path(args.config)
    rules_path = Path(args.rules) if args.rules else config_path.parent / "rules.yaml"

    try:
        scanner, engine, interval_seconds = build_services(config_path, rules_path)
    except ConfigError as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"初始化失败: {exc}", file=sys.stderr)
        return 2

    def on_cycle(summary: ScanSummary) -> None:
        print(_format_scan_summary(summary), flush=True)

    def on_archive(summary: ArchiveSummary) -> None:
        print(_format_archive_summary(summary), flush=True)

    try:
        run_loop(
            scanner,
            interval_seconds,
            max_cycles=args.cycles,
            on_cycle=on_cycle,
            archive_engine=None if args.no_archive else engine,
            on_archive=None if args.no_archive else on_archive,
        )
    except ScanError as exc:
        print(f"扫描错误: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已停止", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
