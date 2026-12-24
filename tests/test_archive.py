"""归档引擎测试：Dry Run、归档、伴随文件、冲突、去重、多视频分组、跨盘与恢复。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

import app.archive.engine as engine_module
from app import cli
from app.analyzer import Analyzer, ProbeResult
from app.archive import ArchiveEngine
from app.archive.mover import MoveError, safe_move_file
from app.database import ArchiveFileUpdate, ItemStatus
from app.scanner import Scanner

STABLE = 300


def _write(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _probe_ok(path: Path) -> ProbeResult:
    return ProbeResult(True, "h264", None)


def _config(env, dry_run: bool):
    return replace(env.config, general=replace(env.config.general, dry_run=dry_run))


def _engine(env, clock, dry_run: bool) -> ArchiveEngine:
    return ArchiveEngine(_config(env, dry_run), env.rules, env.database, clock=clock)


def _scan_to_classified(env, clock):
    analyzer = Analyzer(env.config, env.rules, probe=_probe_ok)
    scanner = Scanner(env.config, env.rules, env.database, clock=clock, analyzer=analyzer)
    scanner.scan_once()
    clock.advance(STABLE)
    summary = scanner.scan_once()
    assert summary.classified == 1
    return scanner


def test_dry_run_records_plan_without_moving_files(env, clock):
    source = _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    _scan_to_classified(env, clock)
    item = env.database.get_item_by_source_path(str(source))
    assert item["status"] == ItemStatus.CLASSIFIED.value

    summary = _engine(env, clock, dry_run=True).archive_once()
    assert summary.dry_run is True
    assert summary.dry_run_planned == 1
    assert summary.archived == 0

    assert source.exists()
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.DRY_RUN.value
    target_file = env.jav / "SSNI-378" / "SSNI-378.mp4"
    assert not (env.jav / "SSNI-378").exists()
    assert item["target_path"] == str(env.jav / "SSNI-378")

    rows = env.database.list_media_files(item["id"])
    assert rows[0]["target_path"] == str(target_file)
    assert rows[0]["sha256"] == engine_module.sha256_file(source)
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    assert "DRY_RUN" in ops


def test_actual_archive_single_jav_file_after_dry_run(env, clock):
    source = _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    _scan_to_classified(env, clock)
    _engine(env, clock, dry_run=True).archive_once()

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.archived == 1
    target = env.jav / "SSNI-378" / "SSNI-378.mp4"
    assert target.read_bytes() == b"video-data"
    assert not source.exists()
    assert not list(target.parent.glob(".tmp-archive-*"))

    item = env.database.get_item_by_source_path(str(source))
    assert item["status"] == ItemStatus.ARCHIVED.value
    assert item["target_path"] == str(env.jav / "SSNI-378")
    rows = env.database.list_media_files(item["id"])
    assert rows[0]["target_path"] == str(target)
    assert rows[0]["sha256"] == engine_module.sha256_file(target)
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    for expected in ("DRY_RUN", "ARCHIVE_START", "MOVE_FILE", "ARCHIVED"):
        assert expected in ops


def test_archive_cat3_directory_with_sidecars(env, clock):
    directory = env.download / "movie"
    primary_name = "银饰[完整未删节]Silver.Ornaments.Uncut.2005"
    primary = _write(directory / f"{primary_name}.mkv", b"main-video")
    matching_srt = _write(directory / f"{primary_name}.srt", b"srt")
    poster = _write(directory / "poster.jpg", b"jpg")
    nested_srt = _write(directory / "Subs" / f"{primary_name}.srt", b"nested-srt")
    _scan_to_classified(env, clock)

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.archived == 1

    folder = env.cat3 / "银饰 (2005)"
    assert (folder / "银饰 (2005).mkv").read_bytes() == b"main-video"
    assert (folder / "银饰 (2005).srt").read_bytes() == b"srt"
    assert (folder / "poster.jpg").read_bytes() == b"jpg"
    assert (folder / "Subs" / "银饰 (2005).srt").read_bytes() == b"nested-srt"
    assert not any(path.exists() for path in (primary, matching_srt, poster, nested_srt))
    assert not directory.exists()

    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.ARCHIVED.value
    assert item["target_path"] == str(folder)
    assert item["cleaned_title"] == "银饰 (2005)"
    rows = env.database.list_media_files(item["id"])
    assert len(rows) == 4
    for row in rows:
        assert Path(row["target_path"]).is_file()


def test_conflict_target_folder_exists_requires_review_without_moves(env, clock):
    source = _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    _scan_to_classified(env, clock)
    existing_folder = env.jav / "SSNI-378"
    existing_folder.mkdir()
    existing_note = _write(existing_folder / "keep.txt", b"existing")

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.review_required == 1
    assert summary.archived == 0
    assert source.read_bytes() == b"video-data"
    assert existing_note.read_bytes() == b"existing"
    assert not (existing_folder / "SSNI-378.mp4").exists()

    item = env.database.get_item_by_source_path(str(source))
    assert item["status"] == ItemStatus.REVIEW_REQUIRED.value
    tasks = env.database.list_review_tasks(item["id"], status="PENDING")
    assert len(tasks) == 1
    assert "目标目录已存在" in tasks[0]["reason"]
    assert tasks[0]["suggested_title"] == "SSNI-378"
    assert tasks[0]["suggested_target"] == str(existing_folder)


def test_duplicate_content_by_sha256_marks_duplicate(env, clock):
    first = _write(env.download / "SSNI-378.mp4", b"same-content")
    _scan_to_classified(env, clock)
    assert _engine(env, clock, dry_run=False).archive_once().archived == 1
    assert (env.jav / "SSNI-378" / "SSNI-378.mp4").read_bytes() == b"same-content"

    clock.advance(STABLE)
    second = _write(env.download / "HMN-204.mp4", b"same-content")
    scanner = Scanner(
        env.config,
        env.rules,
        env.database,
        clock=clock,
        analyzer=Analyzer(env.config, env.rules, probe=_probe_ok),
    )
    scanner.scan_once()  # 新发现
    clock.advance(STABLE)
    summary = scanner.scan_once()
    assert summary.classified == 1  # HMN-204 本身分类成功

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.duplicates == 1
    assert summary.archived == 0
    assert second.exists()
    assert not (env.jav / "HMN-204").exists()

    item = env.database.get_item_by_source_path(str(second))
    assert item["status"] == ItemStatus.DUPLICATE.value
    tasks = env.database.list_review_tasks(item["id"], status="PENDING")
    assert len(tasks) == 1
    assert "重复" in tasks[0]["reason"]
    assert "SSNI-378" in (tasks[0]["reason"] + str(tasks[0]["suggested_title"]))
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    assert "DUPLICATE_DETECTED" in ops


def test_multi_video_groups_archived_to_separate_folders(env, clock):
    directory = env.download / "mixed"
    _write(directory / "SSNI-378.mp4", b"aaa")
    _write(directory / "SSNI-378.srt", b"sub1")
    _write(directory / "HMN-204.mp4", b"bbbb")
    _write(directory / "HMN-204.srt", b"sub2")

    _scan_to_classified(env, clock)
    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.CLASSIFIED.value
    assert item["archive_plan"] is not None
    assert len(json.loads(item["archive_plan"])["groups"]) == 2

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.archived == 1

    assert (env.jav / "SSNI-378" / "SSNI-378.mp4").read_bytes() == b"aaa"
    assert (env.jav / "SSNI-378" / "SSNI-378.srt").read_bytes() == b"sub1"
    assert (env.jav / "HMN-204" / "HMN-204.mp4").read_bytes() == b"bbbb"
    assert (env.jav / "HMN-204" / "HMN-204.srt").read_bytes() == b"sub2"
    assert not directory.exists()

    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.ARCHIVED.value
    assert item["target_path"] is None
    rows = env.database.list_media_files(item["id"])
    assert len(rows) == 4
    assert all(Path(row["target_path"]).is_file() for row in rows)


def test_cross_device_archive(env, clock, monkeypatch):
    monkeypatch.setattr(engine_module, "safe_move_file", safe_move_file)
    import app.archive.mover as mover_module

    monkeypatch.setattr(mover_module, "_same_device", lambda source, target: False)
    source = _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    _scan_to_classified(env, clock)

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.archived == 1
    assert (env.jav / "SSNI-378" / "SSNI-378.mp4").read_bytes() == b"video-data"
    assert not source.exists()


def test_interrupted_archive_is_recovered_on_next_run(env, clock, monkeypatch):
    directory = env.download / "hmn-204ch"
    primary = _write(directory / "hmn-204ch.mp4", b"video")
    subtitle = _write(directory / "hmn-204ch.srt", b"srt")
    _scan_to_classified(env, clock)
    item = env.database.get_item_by_source_path(str(directory))
    assert item["status"] == ItemStatus.CLASSIFIED.value

    calls = {"count": 0}
    real_move = safe_move_file

    def flaky_move(src, dst, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise MoveError("simulated crash")
        return real_move(src, dst, **kwargs)

    monkeypatch.setattr(engine_module, "safe_move_file", flaky_move)
    engine = _engine(env, clock, dry_run=False)
    summary = engine.archive_once()
    assert summary.failed == 1
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.ARCHIVING.value
    assert not primary.exists()
    assert (env.jav / "HMN-204" / "HMN-204.mp4").is_file()
    assert subtitle.exists()
    assert not (env.jav / "HMN-204" / "HMN-204.srt").exists()
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    assert "MOVE_ERROR" in ops

    monkeypatch.undo()
    summary = engine.archive_once()
    assert summary.recovered == 1
    assert summary.failed == 0
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.ARCHIVED.value
    assert (env.jav / "HMN-204" / "HMN-204.srt").read_bytes() == b"srt"
    assert not subtitle.exists()
    assert not directory.exists()
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    assert "RECOVERY_MOVE" in ops
    assert "RECOVERY_ARCHIVED" in ops


def test_recovery_cleans_leftover_source_after_copy(env, clock):
    directory = env.download / "SSNI-378"
    source = _write(directory / "SSNI-378.mp4", b"video-data")
    _scan_to_classified(env, clock)
    item = env.database.get_item_by_source_path(str(directory))
    target = env.jav / "SSNI-378" / "SSNI-378.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"video-data")  # 模拟跨盘复制已完成但源文件未删
    digest = engine_module.sha256_file(target)
    env.database.store_planned_archive(
        item["id"],
        ItemStatus.ARCHIVING,
        str(env.jav / "SSNI-378"),
        [ArchiveFileUpdate(str(source), str(target), digest)],
        "2026-01-01T00:00:00+00:00",
        operation="ARCHIVE_START",
    )

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.recovered == 1
    assert not source.exists()
    assert not directory.exists()
    assert target.read_bytes() == b"video-data"
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.ARCHIVED.value


def test_recovery_hash_mismatch_marks_failed(env, clock):
    directory = env.download / "SSNI-378"
    source = _write(directory / "SSNI-378.mp4", b"video-data")
    _scan_to_classified(env, clock)
    item = env.database.get_item_by_source_path(str(directory))
    target = env.jav / "SSNI-378" / "SSNI-378.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"corrupted")  # 目标哈希与记录不一致
    env.database.store_planned_archive(
        item["id"],
        ItemStatus.ARCHIVING,
        str(env.jav / "SSNI-378"),
        [ArchiveFileUpdate(str(source), str(target), "expected-sha")],
        "2026-01-01T00:00:00+00:00",
        operation="ARCHIVE_START",
    )

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.failed == 1
    item = env.database.get_item(item["id"])
    assert item["status"] == ItemStatus.FAILED.value
    assert "哈希不一致" in item["error_message"]
    assert source.exists()
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    assert "RECOVERY_FAILED" in ops


def test_signature_changed_before_archive_resets_instead_of_moving(env, clock):
    source = _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    _scan_to_classified(env, clock)
    _write(source, b"changed-video-data")

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.reset == 1
    assert source.exists()
    assert not (env.jav / "SSNI-378").exists()
    item = env.database.get_item_by_source_path(str(source))
    assert item["status"] == ItemStatus.STABILIZING.value


def test_missing_source_before_archive_marks_failed(env, clock):
    source = _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    _scan_to_classified(env, clock)
    source.unlink()

    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.failed == 1
    item = env.database.get_item_by_source_path(str(source))
    assert item["status"] == ItemStatus.FAILED.value
    assert "源路径已不存在" in item["error_message"]


def test_runtime_dry_run_override_controls_archive_engine(env, clock):
    source = _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    _scan_to_classified(env, clock)

    # config 为 dry_run=True，但数据库运行时覆盖为 false -> 真实归档
    env.database.set_setting("dry_run", "false", "2026-01-01T00:00:00+00:00")
    summary = _engine(env, clock, dry_run=True).archive_once()
    assert summary.dry_run is False
    assert summary.archived == 1
    assert (env.jav / "SSNI-378" / "SSNI-378.mp4").is_file()
    assert not source.exists()


def test_runtime_dry_run_override_true_prevents_moves(env, clock):
    source = _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    _scan_to_classified(env, clock)

    env.database.set_setting("dry_run", "true", "2026-01-01T00:00:00+00:00")
    summary = _engine(env, clock, dry_run=False).archive_once()
    assert summary.dry_run is True
    assert summary.dry_run_planned == 1
    assert source.exists()
    assert not (env.jav / "SSNI-378").exists()


def test_cli_archive_dry_run_output(env, clock, capsys):
    source = _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    _scan_to_classified(env, clock)

    exit_code = cli.main(
        [
            "archive",
            "--config",
            str(env.config_path),
            "--rules",
            str(env.rules_path),
            "--json",
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True
    assert payload["dry_run_planned"] == 1
    assert source.exists()
    item = env.database.get_item_by_source_path(str(source))
    assert item["status"] == ItemStatus.DRY_RUN.value
