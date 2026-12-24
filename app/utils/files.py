"""文件收集与忽略规则（只读，不修改文件）。"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from pathlib import Path

from ..config import Rules, ScanRules


@dataclass(frozen=True)
class FileSnapshot:
    path: str
    relative_path: str
    size: int
    mtime_ns: int


def is_ignored_name(name: str, scan_rules: ScanRules) -> bool:
    if scan_rules.ignore_hidden and name.startswith("."):
        return True
    lowered = name.lower()
    return any(lowered.endswith(ext) for ext in scan_rules.ignore_extensions)


def is_ignored_directory(name: str, scan_rules: ScanRules) -> bool:
    lowered = name.casefold()
    return any(
        fnmatch.fnmatchcase(lowered, pattern.casefold())
        for pattern in scan_rules.ignore_directories
    )


def is_video_candidate(name: str, video_extensions: frozenset[str]) -> bool:
    _, dot, suffix = name.rpartition(".")
    return bool(dot) and suffix.lower() in video_extensions


def file_extension(name: str) -> str:
    _, dot, suffix = name.rpartition(".")
    return suffix.lower() if dot else ""


def collect_files(root: Path, rules: Rules) -> list[FileSnapshot]:
    """递归收集未被忽略的文件（跳过符号链接、隐藏项与临时后缀）。"""

    if root.is_symlink():
        return []
    if root.is_file():
        if is_ignored_name(root.name, rules.scan):
            return []
        stat = root.stat()
        return [FileSnapshot(str(root), root.name, stat.st_size, stat.st_mtime_ns)]
    if not root.is_dir():
        return []

    snapshots: list[FileSnapshot] = []

    def walk(directory: Path, prefix: str) -> None:
        for entry in sorted(directory.iterdir(), key=lambda p: p.name):
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if is_ignored_name(entry.name, rules.scan) or is_ignored_directory(
                    entry.name, rules.scan
                ):
                    continue
                walk(entry, f"{prefix}{entry.name}/")
            elif entry.is_file():
                if is_ignored_name(entry.name, rules.scan):
                    continue
                stat = entry.stat()
                snapshots.append(
                    FileSnapshot(
                        path=str(entry),
                        relative_path=f"{prefix}{entry.name}",
                        size=stat.st_size,
                        mtime_ns=stat.st_mtime_ns,
                    )
                )

    walk(root, "")
    return snapshots
