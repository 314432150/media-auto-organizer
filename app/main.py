"""常驻入口：按 scan.interval_seconds 定时执行扫描（Phase 2：不移动任何媒体文件）。"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

from .cli import _format_scan_summary
from .config import ConfigError, load_config
from .database import Database
from .scanner import ScanError, Scanner, ScanSummary

BASE_DIR = Path(__file__).resolve().parent.parent


def build_scanner(config_path: str | Path, rules_path: str | Path) -> tuple[Scanner, int]:
    config, rules = load_config(config_path, rules_path)
    database = Database(config.paths.database)
    database.init_schema()
    scanner = Scanner(config, rules, database)
    return scanner, config.scan.interval_seconds


def run_loop(
    scanner: Scanner,
    interval_seconds: int,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_cycles: Optional[int] = None,
    on_cycle: Optional[Callable[[ScanSummary], None]] = None,
) -> int:
    """执行扫描循环；max_cycles 仅用于测试/有限次运行。"""

    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        summary = scanner.scan_once()
        if on_cycle is not None:
            on_cycle(summary)
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            break
        sleep_fn(interval_seconds)
    return cycles


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.main",
        description="Media Auto Organizer 定时扫描（Phase 2：只写 SQLite，不移动文件）",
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
    args = parser.parse_args(argv)

    config_path = Path(args.config)
    rules_path = Path(args.rules) if args.rules else config_path.parent / "rules.yaml"

    try:
        scanner, interval_seconds = build_scanner(config_path, rules_path)
    except ConfigError as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"初始化失败: {exc}", file=sys.stderr)
        return 2

    def on_cycle(summary: ScanSummary) -> None:
        print(_format_scan_summary(summary), flush=True)

    try:
        run_loop(
            scanner,
            interval_seconds,
            max_cycles=args.cycles,
            on_cycle=on_cycle,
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
