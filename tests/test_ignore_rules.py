"""下载工具临时文件忽略规则测试。"""

from __future__ import annotations

import pytest

from app.utils.files import is_ignored_name


@pytest.mark.parametrize(
    "filename",
    [
        # 浏览器 / 通用
        "movie.mp4.part",
        "movie.mp4.partial",
        "movie.mp4.crdownload",
        "movie.mp4.download",
        "movie.mp4.opdownload",
        "movie.mp4.tmp",
        # 网盘
        "movie.mp4.downloading",
        "movie.mp4.baiduyun.downloading",
        "movie.mp4.baiduyun.p.downloading",
        "movie.mp4.baiduyun.downloading.cfg",
        "movie.mp4.baiduyun.p.downloading.cfg",
        # BT / P2P
        "movie.mp4.!qB",
        "movie.mp4.!qb",
        "movie.mp4.!ut",
        "movie.mp4.bc!",
        "movie.mp4.aria2",
        "movie.mp4.part.met",
        "movie.mp4.torrent",
        # 迅雷
        "movie.mp4.xltd",
        "movie.mp4.xltd.cfg",
        "movie.mp4.td",
        "movie.mp4.td.cfg",
        "movie.mp4.xlinfo",
        # FlashGet
        "movie.mp4.jc!",
        "movie.mp4.jcd",
        # 隐藏文件
        ".movie.mp4",
    ],
)
def test_downloader_temp_files_are_ignored(filename, rules):
    assert is_ignored_name(filename, rules.scan) is True


@pytest.mark.parametrize(
    "filename",
    [
        "movie.mp4",
        "movie.mkv",
        "The.Dreamers.2003.UNCUT.BluRay.720p.x264.mkv",
        "poster.jpg",
        "movie.srt",
        "movie.nfo",
        "notes.txt",
        "folder",
    ],
)
def test_regular_files_are_not_ignored_by_name(filename, rules):
    assert is_ignored_name(filename, rules.scan) is False
