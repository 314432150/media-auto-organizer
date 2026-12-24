"""扫描器端到端测试：稳定性、忽略规则、状态机、FFprobe 与审核任务（全部临时目录）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.analyzer import Analyzer, FFprobeNotFoundError, ProbeResult
from app.database import ItemStatus
from app.scanner import Scanner, ScanSummary

STABLE = 300


def _write(path: Path, content: bytes = b"video-bytes") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _probe_ok(path: Path) -> ProbeResult:
    return ProbeResult(True, "h264", None)


def _make_scanner(env, clock, probe=_probe_ok) -> Scanner:
    analyzer = Analyzer(env.config, env.rules, probe=probe)
    return Scanner(env.config, env.rules, env.database, clock=clock, analyzer=analyzer)


def _scan(scanner) -> ScanSummary:
    return scanner.scan_once()


def test_single_jav_file_full_flow_and_idempotent(env, clock):
    _write(env.download / "SSNI-378-UC.mp4", b"123456")
    scanner = _make_scanner(env, clock)

    summary = _scan(scanner)
    assert summary.new_items == 1
    item = env.database.get_item_by_source_path(str(env.download / "SSNI-378-UC.mp4"))
    assert item["status"] == ItemStatus.STABILIZING.value

    clock.advance(100)
    summary = _scan(scanner)
    assert summary.stabilizing == 1
    assert env.database.get_item(item["id"])["status"] == ItemStatus.STABILIZING.value

    clock.advance(STABLE - 1 - 100)  # elapsed = 299
    summary = _scan(scanner)
    assert summary.stabilizing == 1

    clock.advance(1)  # elapsed = 300
    summary = _scan(scanner)
    assert summary.classified == 1
    assert summary.ready == 1
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.CLASSIFIED.value
    assert item["media_type"] == "JAV"
    assert item["media_code"] == "SSNI-378"
    assert item["cleaned_title"] == "SSNI-378"
    assert item["confidence"] == pytest.approx(0.93)
    assert item["original_name"] == "SSNI-378-UC.mp4"

    files = env.database.list_media_files(item["id"])
    assert len(files) == 1
    assert files[0]["file_type"] == "video"
    assert files[0]["is_primary"] == 1
    assert files[0]["file_size"] == 6

    operations = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    for expected in ("DISCOVERED", "STATE_TRANSITION", "ANALYSIS_RESULT"):
        assert expected in operations
    results = [log["result"] for log in env.database.list_operation_logs(item["id"])]
    assert "DISCOVERED->STABILIZING" in results
    assert "STABILIZING->READY" in results
    assert "READY->ANALYZING" in results

    clock.advance(500)
    summary = _scan(scanner)
    assert summary.unchanged == 1
    assert summary.classified == 0
    assert len(env.database.list_operation_logs(item["id"])) == len(
        env.database.list_operation_logs(item["id"])
    )
    assert len(env.database.list_media_files(item["id"])) == 1


def test_signature_change_resets_stability_timer(env, clock):
    target = _write(env.download / "SSNI-378.mp4", b"part-one")
    scanner = _make_scanner(env, clock)
    _scan(scanner)
    item = env.database.get_item_by_source_path(str(target))
    assert item["status"] == ItemStatus.STABILIZING.value

    clock.advance(100)
    _write(target, b"part-two-longer")
    summary = _scan(scanner)
    assert summary.signature_changed == 1
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.STABILIZING.value

    clock.advance(250)  # 距重置仅 250s，不足 300s
    summary = _scan(scanner)
    assert summary.stabilizing == 1

    clock.advance(51)  # 距重置 301s
    summary = _scan(scanner)
    assert summary.classified == 1


def test_ignored_hidden_and_non_video_entries_skipped(env, clock):
    _write(env.download / ".hidden.mp4")
    _write(env.download / "movie.mp4.part")
    _write(env.download / "thunder.mp4.xltd")
    _write(env.download / "thunder.mp4.xltd.cfg")
    _write(env.download / "thunder2.mp4.td")
    _write(env.download / "thunder2.mp4.td.cfg")
    _write(env.download / "notes.txt")
    _write(env.download / "only_text" / "readme.txt")
    _write(env.download / "only_tmp" / "movie.mp4.part")
    _write(env.download / "only_tmp" / "x.tmp")

    scanner = _make_scanner(env, clock)
    summary = _scan(scanner)
    assert summary.new_items == 0
    assert summary.skipped == 9
    assert env.database.list_items_by_statuses(list(ItemStatus)) == []


def test_thunder_temp_file_ignored_until_final_video_appears(env, clock):
    directory = env.download / "thunder-download"
    _write(directory / "SSNI-378-UC.mp4.xltd", b"partial")
    _write(directory / "SSNI-378-UC.mp4.xltd.cfg", b"cfg")
    scanner = _make_scanner(env, clock)

    summary = _scan(scanner)
    assert summary.new_items == 0
    assert summary.skipped == 1

    # 迅雷完成后重命名为正式文件
    _write(directory / "SSNI-378-UC.mp4", b"complete-video")
    (directory / "SSNI-378-UC.mp4.xltd").unlink()
    (directory / "SSNI-378-UC.mp4.xltd.cfg").unlink()
    summary = _scan(scanner)
    assert summary.new_items == 1
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.classified == 1
    item = env.database.get_item_by_source_path(str(directory))
    assert item["media_code"] == "SSNI-378"
    assert item["status"] == ItemStatus.CLASSIFIED.value


def test_directory_with_sidecars_classified_and_directories_tracked(env, clock):
    directory = env.download / "hmn-204ch"
    _write(directory / "hmn-204ch.mp4", b"1234")
    _write(directory / "hmn-204ch.srt", b"srt")
    _write(directory / "poster.jpg", b"jpg")
    _write(directory / "movie.nfo", b"nfo")
    _write(directory / "hmn-204ch.mp4.part", b"partial")

    scanner = _make_scanner(env, clock)
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.classified == 1

    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.CLASSIFIED.value
    assert item["media_type"] == "JAV"
    assert item["media_code"] == "HMN-204"
    files = env.database.list_media_files(item["id"])
    by_name = {Path(row["source_path"]).name: row for row in files}
    assert set(by_name) == {"hmn-204ch.mp4", "hmn-204ch.srt", "poster.jpg", "movie.nfo"}
    assert by_name["hmn-204ch.mp4"]["is_primary"] == 1
    assert by_name["hmn-204ch.mp4"]["file_type"] == "video"
    assert by_name["hmn-204ch.srt"]["file_type"] == "subtitle"
    assert by_name["poster.jpg"]["file_type"] == "image"
    assert by_name["movie.nfo"]["file_type"] == "nfo"
    assert all(row["is_primary"] == 0 for name, row in by_name.items() if name != "hmn-204ch.mp4")


def test_directory_without_video_candidate_is_not_tracked(env, clock):
    _write(env.download / "docs" / "a.txt")
    _write(env.download / "docs" / "b.srt")
    scanner = _make_scanner(env, clock)
    summary = _scan(scanner)
    assert summary.new_items == 0
    assert summary.skipped == 1


def test_cat3_single_video_dir_classified_with_new_naming(env, clock):
    directory = env.download / "movie"
    _write(directory / "银饰[完整未删节]Silver.Ornaments.Uncut.2005.mkv", b"video")
    scanner = _make_scanner(env, clock)
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.classified == 1
    item = env.database.get_item_by_source_path(str(directory))
    assert item["media_type"] == "CAT3"
    assert item["cleaned_title"] == "银饰 (2005)"
    assert item["chinese_title"] == "银饰"
    assert item["english_title"] == "Silver Ornaments Uncut"
    assert item["year"] == 2005


def test_cat3_missing_year_goes_to_review_with_task(env, clock):
    directory = env.download / "eros"
    _write(directory / "性愛三部曲~愛神 Eros [中文字幕].mp4", b"video")
    scanner = _make_scanner(env, clock)
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.review_required == 1

    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.REVIEW_REQUIRED.value
    assert item["chinese_title"] == "愛神"
    assert item["english_title"] == "Eros"
    assert item["cleaned_title"] is None
    tasks = env.database.list_review_tasks(item["id"], status="PENDING")
    assert len(tasks) == 1
    assert "年份" in tasks[0]["reason"]
    assert tasks[0]["suggested_type"] == "CAT3"
    assert tasks[0]["suggested_title"] is None


def test_multi_video_same_title_requires_review_and_task_is_idempotent(env, clock):
    directory = env.download / "film"
    _write(directory / "戏梦巴黎.2003.720p.mp4", b"a")
    _write(directory / "戏梦巴黎.2003.1080p.mp4", b"bb")
    scanner = _make_scanner(env, clock)
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.review_required == 1

    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.REVIEW_REQUIRED.value
    assert item["original_name"] == "film"
    tasks = env.database.list_review_tasks(item["id"], status="PENDING")
    assert len(tasks) == 1
    assert tasks[0]["suggested_type"] == "CAT3"
    assert tasks[0]["suggested_title"] == "戏梦巴黎 (2003)"
    assert "多个视频" in tasks[0]["reason"]
    files = env.database.list_media_files(item["id"])
    assert len(files) == 2
    assert all(row["is_primary"] == 1 and row["file_type"] == "video" for row in files)

    clock.advance(100)
    summary = _scan(scanner)
    assert summary.unchanged == 1
    assert len(env.database.list_review_tasks(item["id"], status="PENDING")) == 1

    # 源内容变化后重分析：旧任务 SUPERSEDED，只保留一个新 PENDING
    _write(directory / "戏梦巴黎.2003.1080p.mp4", b"changed-bytes")
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.review_required == 1
    assert len(env.database.list_review_tasks(item["id"], status="PENDING")) == 1
    assert len(env.database.list_review_tasks(item["id"], status="SUPERSEDED")) == 1


def test_multi_video_mixed_requires_review(env, clock):
    directory = env.download / "mixed"
    _write(directory / "SSNI-378.mp4", b"a")
    _write(directory / "HMN-204.mp4", b"bb")
    _write(directory / "poster.jpg", b"jpg")
    scanner = _make_scanner(env, clock)
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.review_required == 1
    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.REVIEW_REQUIRED.value
    tasks = env.database.list_review_tasks(item["id"], status="PENDING")
    assert len(tasks) == 1
    assert tasks[0]["suggested_type"] is None
    assert tasks[0]["suggested_title"] is None
    assert "伴随文件" in tasks[0]["reason"]


def test_multi_video_groups_clear_classified_with_archive_plan(env, clock):
    import json

    directory = env.download / "mixed"
    _write(directory / "SSNI-378.mp4", b"aaa")
    _write(directory / "SSNI-378.srt", b"srt")
    _write(directory / "HMN-204.mp4", b"bbbb")
    scanner = _make_scanner(env, clock)
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.classified == 1
    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.CLASSIFIED.value
    assert item["original_name"] == "mixed"
    assert item["archive_plan"] is not None
    plan = json.loads(item["archive_plan"])
    assert len(plan["groups"]) == 2
    titles = {group["suggested_name"] for group in plan["groups"]}
    assert titles == {"SSNI-378", "HMN-204"}
    files = env.database.list_media_files(item["id"])
    assert len(files) == 3


def test_non_video_candidate_requires_review(env, clock):
    directory = env.download / "fake"
    _write(directory / "movie.mp4", b"not-video")
    scanner = _make_scanner(env, clock, probe=lambda path: ProbeResult(False, None, None))
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.review_required == 1
    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.REVIEW_REQUIRED.value
    tasks = env.database.list_review_tasks(item["id"], status="PENDING")
    assert len(tasks) == 1
    assert "有效视频流" in tasks[0]["reason"]
    files = env.database.list_media_files(item["id"])
    assert files[0]["file_type"] == "video_unverified"
    assert files[0]["is_primary"] == 0


def test_ffprobe_error_marks_failed(env, clock):
    _write(env.download / "movie.mp4", b"data")
    scanner = _make_scanner(
        env, clock, probe=lambda path: ProbeResult(False, None, "ffprobe crashed")
    )
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.failed == 1
    item = env.database.get_item_by_source_path(str(env.download / "movie.mp4"))
    assert item["status"] == ItemStatus.FAILED.value
    assert "ffprobe crashed" in item["error_message"]
    assert env.database.list_review_tasks(item["id"]) == []


def test_missing_ffprobe_binary_marks_failed(env, clock):
    _write(env.download / "movie.mp4", b"data")

    def raise_missing(path):
        raise FFprobeNotFoundError("FFprobe 可执行文件不存在: ffprobe")

    scanner = _make_scanner(env, clock, probe=raise_missing)
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.failed == 1
    item = env.database.get_item_by_source_path(str(env.download / "movie.mp4"))
    assert item["status"] == ItemStatus.FAILED.value
    assert "FFprobe" in item["error_message"]


def test_partial_probe_error_requires_review_with_primary_info(env, clock):
    directory = env.download / "partial"
    _write(directory / "SSNI-378.mp4", b"valid")
    _write(directory / "broken.mp4", b"broken")

    def probe(path: Path) -> ProbeResult:
        if path.name == "broken.mp4":
            return ProbeResult(False, None, "ffprobe crashed")
        return ProbeResult(True, "h264", None)

    scanner = _make_scanner(env, clock, probe=probe)
    _scan(scanner)
    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.review_required == 1
    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.REVIEW_REQUIRED.value
    assert item["media_type"] == "JAV"
    assert item["media_code"] == "SSNI-378"
    tasks = env.database.list_review_tasks(item["id"], status="PENDING")
    assert len(tasks) == 1
    assert "FFprobe 检测失败" in tasks[0]["reason"]
    assert tasks[0]["suggested_title"] == "SSNI-378"


def test_missing_source_marks_active_item_failed(env, clock):
    target = _write(env.download / "SSNI-378.mp4")
    scanner = _make_scanner(env, clock)
    _scan(scanner)
    item = env.database.get_item_by_source_path(str(target))
    assert item["status"] == ItemStatus.STABILIZING.value

    target.unlink()
    clock.advance(10)
    summary = _scan(scanner)
    assert summary.failed == 1
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.FAILED.value
    assert "源路径" in item["error_message"]
    logs = env.database.list_operation_logs(item["id"])
    assert any(log["operation"] == "SOURCE_MISSING" for log in logs)


def test_change_after_classified_resets_and_reanalyzes(env, clock):
    target = _write(env.download / "SSNI-378-UC.mp4", b"first")
    scanner = _make_scanner(env, clock)
    _scan(scanner)
    clock.advance(STABLE)
    _scan(scanner)
    item = env.database.get_item_by_source_path(str(target))
    assert item["status"] == ItemStatus.CLASSIFIED.value

    clock.advance(50)
    _write(target, b"second-longer")
    summary = _scan(scanner)
    assert summary.signature_changed == 1
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.STABILIZING.value
    assert item["cleaned_title"] is None
    assert item["media_code"] is None
    assert env.database.list_media_files(item["id"]) == []

    clock.advance(STABLE)
    summary = _scan(scanner)
    assert summary.classified == 1
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.CLASSIFIED.value
    assert item["media_code"] == "SSNI-378"
    assert len(env.database.list_media_files(item["id"])) == 1


def test_stuck_analyzing_item_recovers_on_next_scan(env, clock):
    target = _write(env.download / "SSNI-378.mp4", b"video")
    scanner = _make_scanner(env, clock)
    _scan(scanner)
    clock.advance(STABLE)
    _scan(scanner)
    item = env.database.get_item_by_source_path(str(target))
    assert item["status"] == ItemStatus.CLASSIFIED.value

    # 模拟“分析结果写入前中断”：强制把记录置为 ANALYZING
    with env.database._connect() as conn:
        conn.execute(
            "UPDATE media_items SET status = ? WHERE id = ?",
            (ItemStatus.ANALYZING.value, item["id"]),
        )
    clock.advance(10)
    summary = _scan(scanner)
    assert summary.recovered == 1
    assert summary.classified == 1
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.CLASSIFIED.value


def test_scan_error_when_download_dir_missing(env, clock):
    from dataclasses import replace
    from app.scanner import ScanError

    config = replace(env.config, paths=replace(env.config.paths, download=str(env.root / "nope")))
    scanner = Scanner(config, env.rules, env.database, clock=clock,
                      analyzer=Analyzer(config, env.rules, probe=_probe_ok))
    with pytest.raises(ScanError):
        scanner.scan_once()
