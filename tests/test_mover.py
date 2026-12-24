"""安全移动模块测试（同盘与模拟跨盘、校验失败保留源文件）。"""

from __future__ import annotations

import pytest

from app.archive import mover
from app.archive.mover import (
    MoveError,
    TargetExistsError,
    safe_move_file,
    sha256_file,
)


def test_sha256_file(tmp_path):
    target = tmp_path / "a.bin"
    target.write_bytes(b"hello")
    assert sha256_file(target) == (
        "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    )


def test_same_device_move(tmp_path):
    source = tmp_path / "src" / "movie.mp4"
    source.parent.mkdir()
    source.write_bytes(b"video-data")
    expected = sha256_file(source)
    target = tmp_path / "dst" / "movie.mp4"

    safe_move_file(source, target)

    assert not source.exists()
    assert target.read_bytes() == b"video-data"
    assert sha256_file(target) == expected
    assert not list(target.parent.glob(".tmp-archive-*"))


def test_target_exists_refuses_overwrite_and_keeps_source(tmp_path):
    source = tmp_path / "movie.mp4"
    source.write_bytes(b"new")
    target = tmp_path / "out" / "movie.mp4"
    target.parent.mkdir()
    target.write_bytes(b"old")

    with pytest.raises(TargetExistsError):
        safe_move_file(source, target)

    assert source.read_bytes() == b"new"
    assert target.read_bytes() == b"old"


def test_cross_device_copy_verify_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(mover, "_same_device", lambda source, target: False)
    source = tmp_path / "src" / "movie.mp4"
    source.parent.mkdir()
    source.write_bytes(b"cross-device-video")
    expected = sha256_file(source)
    target = tmp_path / "other" / "movie.mp4"

    safe_move_file(source, target)

    assert not source.exists()
    assert target.read_bytes() == b"cross-device-video"
    assert sha256_file(target) == expected
    assert not list(target.parent.glob(".tmp-archive-*"))


def test_cross_device_verify_failure_keeps_source(tmp_path, monkeypatch):
    monkeypatch.setattr(mover, "_same_device", lambda source, target: False)

    def fake_sha256(path):
        if path.name == "movie.mp4" and "src" in path.parts:
            return "source-hash"
        return "different-hash"

    monkeypatch.setattr(mover, "sha256_file", fake_sha256)
    source = tmp_path / "src" / "movie.mp4"
    source.parent.mkdir()
    source.write_bytes(b"data")
    target = tmp_path / "dst" / "movie.mp4"

    with pytest.raises(MoveError, match="SHA-256"):
        safe_move_file(source, target)

    assert source.exists()
    assert not target.exists()
    assert not list(target.parent.glob(".tmp-archive-*"))


def test_missing_source_raises(tmp_path):
    with pytest.raises(MoveError):
        safe_move_file(tmp_path / "missing.mp4", tmp_path / "dst" / "missing.mp4")
