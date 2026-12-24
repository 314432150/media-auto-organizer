"""目录与文件结构分析测试（使用注入的探测函数，不依赖真实 ffprobe）。"""

from __future__ import annotations

from pathlib import Path

from app.analyzer import Analyzer, ProbeResult, StructureKind
from app.models import Decision, MediaType


def _write(path: Path, content: bytes = b"data") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _video_probe(path: Path) -> ProbeResult:
    return ProbeResult(True, "h264", None)


def test_single_video_file(env):
    target = _write(env.download / "SSNI-378-UC.mp4")
    result = Analyzer(env.config, env.rules, probe=_video_probe).analyze(target)
    assert result.structure is StructureKind.SINGLE_FILE
    assert result.primary is not None
    assert result.primary.media_type is MediaType.JAV
    assert result.primary.suggested_name == "SSNI-378"
    assert result.primary.decision is Decision.AUTO_CANDIDATE
    assert len(result.files) == 1
    assert result.files[0].file_type == "video"
    assert result.files[0].is_primary is True
    assert result.files[0].file_size == 4
    assert result.sidecars == []


def test_single_video_dir_keeps_sidecars_and_ignores_temp(env):
    directory = env.download / "hmn-204ch"
    _write(directory / "hmn-204ch.mp4", b"1234")
    _write(directory / "hmn-204ch.srt", b"srt")
    _write(directory / "poster.jpg", b"jpg")
    _write(directory / "movie.nfo", b"nfo")
    _write(directory / "hmn-204ch.mp4.part", b"partial")
    _write(directory / ".hidden", b"hidden")

    result = Analyzer(env.config, env.rules, probe=_video_probe).analyze(directory)
    assert result.structure is StructureKind.SINGLE_VIDEO_DIR
    assert result.primary is not None
    assert result.primary.suggested_name == "HMN-204"

    by_name = {Path(record.source_path).name: record for record in result.files}
    assert set(by_name) == {"hmn-204ch.mp4", "hmn-204ch.srt", "poster.jpg", "movie.nfo"}
    assert by_name["hmn-204ch.mp4"].file_type == "video"
    assert by_name["hmn-204ch.mp4"].is_primary is True
    assert by_name["hmn-204ch.srt"].file_type == "subtitle"
    assert by_name["poster.jpg"].file_type == "image"
    assert by_name["movie.nfo"].file_type == "nfo"
    assert all(not record.is_primary for name, record in by_name.items() if name != "hmn-204ch.mp4")


def test_multi_video_same_title(env):
    directory = env.download / "film"
    _write(directory / "戏梦巴黎.2003.720p.mp4", b"a")
    _write(directory / "戏梦巴黎.2003.1080p.mp4", b"bb")
    result = Analyzer(env.config, env.rules, probe=_video_probe).analyze(directory)
    assert result.structure is StructureKind.MULTI_VIDEO_SAME_TITLE
    assert result.primary is None
    assert result.common_suggested_title == "戏梦巴黎 (2003)"
    assert result.common_media_type is MediaType.CAT3
    assert result.warnings


def test_multi_video_groups_clear(env):
    directory = env.download / "mixed"
    _write(directory / "SSNI-378.mp4", b"a")
    _write(directory / "SSNI-378.srt", b"srt")
    _write(directory / "HMN-204.mp4", b"bb")
    _write(directory / "HMN-204.chs.srt", b"srt2")
    result = Analyzer(env.config, env.rules, probe=_video_probe).analyze(directory)
    assert result.structure is StructureKind.MULTI_VIDEO_GROUPS_CLEAR
    assert result.primary is None
    assert len(result.groups) == 2
    by_title = {group.classification.suggested_name: group for group in result.groups}
    assert set(by_title) == {"SSNI-378", "HMN-204"}
    assert Path(by_title["SSNI-378"].videos[0]).name == "SSNI-378.mp4"
    assert [Path(p).name for p in by_title["SSNI-378"].sidecars] == ["SSNI-378.srt"]
    assert [Path(p).name for p in by_title["HMN-204"].sidecars] == ["HMN-204.chs.srt"]


def test_multi_video_mixed_with_unattributable_sidecar(env):
    directory = env.download / "mixed"
    _write(directory / "SSNI-378.mp4", b"a")
    _write(directory / "HMN-204.mp4", b"bb")
    _write(directory / "poster.jpg", b"jpg")
    result = Analyzer(env.config, env.rules, probe=_video_probe).analyze(directory)
    assert result.structure is StructureKind.MULTI_VIDEO_MIXED
    assert result.groups == []
    assert result.common_suggested_title is None
    assert result.common_media_type is None
    assert any("伴随文件" in warning for warning in result.warnings)


def test_non_video_candidate_reports_no_valid_video(env):
    directory = env.download / "fake"
    _write(directory / "movie.mp4", b"not really video")
    result = Analyzer(
        env.config,
        env.rules,
        probe=lambda path: ProbeResult(False, None, None),
    ).analyze(directory)
    assert result.structure is StructureKind.NO_VALID_VIDEO
    assert result.videos == []
    assert len(result.invalid_videos) == 1
    assert result.files[0].file_type == "video_unverified"
    assert result.files[0].is_primary is False
    assert result.warnings


def test_probe_error_is_reported(env):
    directory = env.download / "broken"
    _write(directory / "movie.mp4", b"data")
    result = Analyzer(
        env.config,
        env.rules,
        probe=lambda path: ProbeResult(False, None, "ffprobe crashed"),
    ).analyze(directory)
    assert result.structure is StructureKind.NO_VALID_VIDEO
    assert result.videos == []
    assert result.errors and "ffprobe crashed" in result.errors[0]


def test_partial_probe_error_keeps_valid_video(env):
    directory = env.download / "mixed_probe"
    _write(directory / "SSNI-378.mp4", b"valid")
    _write(directory / "broken.mp4", b"broken")

    def probe(path: Path) -> ProbeResult:
        if path.name == "broken.mp4":
            return ProbeResult(False, None, "ffprobe crashed")
        return ProbeResult(True, "h264", None)

    result = Analyzer(env.config, env.rules, probe=probe).analyze(directory)
    assert result.structure is StructureKind.SINGLE_VIDEO_DIR
    assert result.primary is not None
    assert result.primary.suggested_name == "SSNI-378"
    assert result.errors and "broken.mp4" in result.errors[0]
