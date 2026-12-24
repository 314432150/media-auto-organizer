"""递归签名：用于判断下载内容是否仍在变化。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..config import Rules
from ..utils.files import FileSnapshot, collect_files


@dataclass(frozen=True)
class EntrySignature:
    digest: str
    files: tuple[FileSnapshot, ...]
    latest_mtime: Optional[float]


def compute_entry_signature(entry: Path, rules: Rules) -> EntrySignature:
    files = collect_files(entry, rules)
    hasher = hashlib.sha256()
    latest_mtime_ns: Optional[int] = None
    for snapshot in files:
        record = f"{snapshot.relative_path}\0{snapshot.size}\0{snapshot.mtime_ns}\n"
        hasher.update(record.encode("utf-8"))
        if latest_mtime_ns is None or snapshot.mtime_ns > latest_mtime_ns:
            latest_mtime_ns = snapshot.mtime_ns
    latest_mtime = latest_mtime_ns / 1_000_000_000 if latest_mtime_ns is not None else None
    return EntrySignature(
        digest=hasher.hexdigest(),
        files=tuple(files),
        latest_mtime=latest_mtime,
    )
