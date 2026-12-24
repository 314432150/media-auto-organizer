"""文本归一化、扩展名剥离、分段与文件名安全清理。"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

_OPEN_BRACKETS = set("([{【〔〖《「『〈")
_CLOSE_BRACKETS = set(")]}】〕〗》」』〉")
_ILLEGAL_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MULTI_SPACE_RE = re.compile(r"\s+")

HAN_RUN_PATTERN = r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+"
HAN_RUN_RE = re.compile(HAN_RUN_PATTERN)


def normalize_text(text: str) -> str:
    """NFKC 归一，并把各类括号统一为半角 ``[ ]``。"""

    normalized = unicodedata.normalize("NFKC", text)
    chars: list[str] = []
    for ch in normalized:
        if ch in _OPEN_BRACKETS:
            chars.append("[")
        elif ch in _CLOSE_BRACKETS:
            chars.append("]")
        else:
            chars.append(ch)
    return "".join(chars)


def strip_known_extension(name: str, extensions: Iterable[str]) -> str:
    """仅当末尾扩展名在已知视频扩展名列表中时才剥离。"""

    base, dot, suffix = name.rpartition(".")
    if dot and base and suffix.lower() in {ext.lower().lstrip(".") for ext in extensions}:
        return base
    return name


def tokenize_segments(text: str) -> list[tuple[str, bool]]:
    """按 ``.`` / ``_`` 与括号拆分为 (片段, 是否括号内) 列表。

    空格保留在片段内部，用于保留英文标题内部空格或分隔中英文。
    """

    segments: list[tuple[str, bool]] = []
    buffer: list[str] = []
    bracket_buffer: list[str] = []
    in_bracket = False
    depth = 0

    def flush_plain() -> None:
        if buffer:
            segment = "".join(buffer).strip()
            if segment:
                segments.append((segment, False))
            buffer.clear()

    def flush_bracket() -> None:
        if bracket_buffer:
            segment = "".join(bracket_buffer).strip()
            if segment:
                segments.append((segment, True))
            bracket_buffer.clear()

    for ch in text:
        if ch == "[":
            if not in_bracket:
                flush_plain()
                in_bracket = True
                depth = 1
            else:
                depth += 1
                bracket_buffer.append(ch)
        elif ch == "]":
            if in_bracket:
                depth -= 1
                if depth == 0:
                    flush_bracket()
                    in_bracket = False
                else:
                    bracket_buffer.append(ch)
            # 孤立的右括号直接忽略
        elif ch in "._":
            if in_bracket:
                bracket_buffer.append(ch)
            else:
                flush_plain()
        else:
            if in_bracket:
                bracket_buffer.append(ch)
            else:
                buffer.append(ch)

    if in_bracket:
        flush_bracket()
    else:
        flush_plain()
    return segments


def sanitize_filename_component(title: str) -> tuple[str, bool]:
    """清理文件名非法字符与多余空白，返回 (清理结果, 是否发生变化)。"""

    cleaned = _ILLEGAL_FILENAME_CHARS_RE.sub(" ", title)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    cleaned = cleaned.strip(". ")
    return cleaned, cleaned != title
