"""FFprobe 封装测试：使用临时伪造可执行脚本，不依赖真实 ffprobe。"""

from __future__ import annotations

import pytest

from app.analyzer.ffprobe import FFprobeClient, FFprobeNotFoundError


def _client_with_script(tmp_path, body: str) -> FFprobeClient:
    script = tmp_path / "fake-ffprobe"
    script.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
    script.chmod(0o755)
    return FFprobeClient(str(script), timeout_seconds=5)


def test_probe_confirms_video_stream(tmp_path):
    client = _client_with_script(
        tmp_path,
        'print(\'{"streams": [{"codec_type": "video", "codec_name": "h264"}]}\')\n',
    )
    result = client.probe(tmp_path / "movie.mp4")
    assert result.is_video is True
    assert result.codec_name == "h264"
    assert result.error is None


def test_probe_audio_only_is_not_video(tmp_path):
    client = _client_with_script(
        tmp_path,
        'print(\'{"streams": [{"codec_type": "audio", "codec_name": "aac"}]}\')\n',
    )
    result = client.probe(tmp_path / "audio.mp4")
    assert result.is_video is False
    assert result.error is None


def test_probe_empty_streams_is_not_video(tmp_path):
    client = _client_with_script(tmp_path, 'print(\'{"streams": []}\')\n')
    result = client.probe(tmp_path / "empty.mp4")
    assert result.is_video is False
    assert result.error is None


def test_probe_nonzero_exit_returns_error(tmp_path):
    client = _client_with_script(
        tmp_path,
        'import sys\nsys.stderr.write("Invalid data found\\n")\nsys.exit(1)\n',
    )
    result = client.probe(tmp_path / "broken.mp4")
    assert result.is_video is False
    assert result.error is not None
    assert "Invalid data found" in result.error


def test_probe_invalid_json_returns_error(tmp_path):
    client = _client_with_script(tmp_path, 'print("not-json")\n')
    result = client.probe(tmp_path / "movie.mp4")
    assert result.is_video is False
    assert result.error is not None
    assert "JSON" in result.error


def test_missing_executable_raises(tmp_path):
    client = FFprobeClient("definitely-not-an-ffprobe-binary-xyz", timeout_seconds=2)
    with pytest.raises(FFprobeNotFoundError):
        client.probe(tmp_path / "movie.mp4")
