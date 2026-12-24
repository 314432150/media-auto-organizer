"""FFprobe 封装：确认文件真实包含视频流。"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


class FFprobeNotFoundError(RuntimeError):
    """ffprobe 可执行文件不存在（配置/环境错误）。"""


@dataclass(frozen=True)
class ProbeResult:
    is_video: bool
    codec_name: Optional[str] = None
    error: Optional[str] = None


class FFprobeClient:
    def __init__(self, executable: str, timeout_seconds: int) -> None:
        self.executable = executable
        self.timeout_seconds = timeout_seconds

    def probe(self, path: Path) -> ProbeResult:
        command = [
            self.executable,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_type,codec_name",
            "-of",
            "json",
            str(path),
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
        except FileNotFoundError as exc:
            raise FFprobeNotFoundError(
                f"FFprobe 可执行文件不存在: {self.executable}"
            ) from exc
        except subprocess.TimeoutExpired:
            return ProbeResult(
                False, None, f"FFprobe 超时 ({self.timeout_seconds}s): {path.name}"
            )
        except OSError as exc:
            return ProbeResult(False, None, f"FFprobe 执行失败: {exc}")

        if completed.returncode != 0:
            stderr_lines = (completed.stderr or completed.stdout or "").strip().splitlines()
            detail = stderr_lines[-1] if stderr_lines else ""
            message = f"FFprobe 返回非零状态 {completed.returncode}"
            if detail:
                message += f": {detail}"
            return ProbeResult(False, None, f"{message} ({path.name})")

        try:
            data = json.loads(completed.stdout or "{}")
        except json.JSONDecodeError:
            return ProbeResult(False, None, f"FFprobe 输出不是合法 JSON: {path.name}")

        streams = data.get("streams") if isinstance(data, dict) else None
        if not isinstance(streams, list):
            return ProbeResult(False, None, None)
        for stream in streams:
            if isinstance(stream, dict) and stream.get("codec_type") == "video":
                codec = stream.get("codec_name")
                return ProbeResult(True, codec if isinstance(codec, str) else None, None)
        return ProbeResult(False, None, None)
