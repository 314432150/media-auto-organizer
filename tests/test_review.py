"""人工审核 CLI 与安全归档测试（全部使用临时目录）。"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from app import cli
from app.analyzer import Analyzer, ProbeResult
from app.database import ItemStatus
from app.scanner import Scanner

STABLE = 300


def _write(path: Path, content: bytes = b"video-data") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _probe_ok(path: Path) -> ProbeResult:
    return ProbeResult(True, "h264", None)


def _config_file(env, dry_run: bool) -> Path:
    data = yaml.safe_load(env.config_path.read_text(encoding="utf-8"))
    data["general"]["dry_run"] = dry_run
    path = env.root / f"config-dryrun-{str(dry_run).lower()}.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _prepare_review_item(env, clock):
    directory = env.download / "eros"
    video = _write(directory / "性愛三部曲~愛神 Eros [中文字幕].mp4", b"video-data")
    scanner = Scanner(
        env.config,
        env.rules,
        env.database,
        clock=clock,
        analyzer=Analyzer(env.config, env.rules, probe=_probe_ok),
    )
    scanner.scan_once()
    clock.advance(STABLE)
    summary = scanner.scan_once()
    assert summary.review_required == 1
    item = env.database.get_item_by_source_path(str(directory))
    tasks = env.database.list_review_tasks(item["id"], status="PENDING")
    assert len(tasks) == 1
    return item, tasks[0], video


def _base_args(env) -> list[str]:
    return ["--config", str(env.config_path), "--rules", str(env.rules_path)]


def test_review_list_and_show(env, clock, capsys):
    item, task, _video = _prepare_review_item(env, clock)

    assert cli.main(["review", "list", *_base_args(env)]) == 0
    output = capsys.readouterr().out
    assert f"#{task['id']}" in output
    assert f"条目#{item['id']}" in output
    assert "愛神" in output or "年份" in output

    assert cli.main(["review", "list", *(_base_args(env) + ["--json"])]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1
    assert rows[0]["id"] == task["id"]
    assert rows[0]["status"] == "PENDING"
    assert rows[0]["item_source_path"] == item["source_path"]

    assert cli.main(["review", "show", str(task["id"]), *_base_args(env)]) == 0
    detail = capsys.readouterr().out
    assert "中文片名: 愛神" in detail
    assert "英文片名: Eros" in detail
    assert "主视频" in detail
    assert "PENDING" in detail

    assert (
        cli.main(
            ["review", "show", str(task["id"]), *(_base_args(env) + ["--json"])]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["task"]["id"] == task["id"]
    assert payload["item"]["id"] == item["id"]
    assert len(payload["files"]) == 1


def test_edit_year_then_approve_in_dry_run(env, clock, capsys):
    item, task, video = _prepare_review_item(env, clock)

    assert (
        cli.main(
            ["review", "edit", str(task["id"]), "--year", "2006", *_base_args(env)]
        )
        == 0
    )
    capsys.readouterr()
    updated = env.database.get_item(item["id"])
    assert updated["year"] == 2006
    assert updated["cleaned_title"] == "愛神 (2006)"
    assert updated["status"] == ItemStatus.REVIEW_REQUIRED.value
    task_after = env.database.get_review_task(task["id"])
    assert task_after["suggested_title"] == "愛神 (2006)"

    assert (
        cli.main(
            ["review", "approve", str(task["id"]), *(_base_args(env) + ["--json"])]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["item_id"] == item["id"]
    assert payload["item_status"] == ItemStatus.DRY_RUN.value
    assert payload["summary"]["dry_run"] is True
    assert payload["summary"]["dry_run_planned"] == 1
    assert video.exists()
    assert not (env.cat3 / "愛神 (2006)").exists()

    task_after = env.database.get_review_task(task["id"])
    assert task_after["status"] == "APPROVED"
    assert task_after["resolved_at"] is not None
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    assert "REVIEW_EDIT" in ops
    assert "REVIEW_APPROVED" in ops
    assert "DRY_RUN" in ops


def test_edit_then_approve_actually_archives_when_dry_run_false(env, clock, capsys):
    item, task, _video = _prepare_review_item(env, clock)
    directory = env.download / "eros"

    assert (
        cli.main(
            ["review", "edit", str(task["id"]), "--year", "2006", *_base_args(env)]
        )
        == 0
    )
    capsys.readouterr()
    config_file = _config_file(env, dry_run=False)
    assert (
        cli.main(
            [
                "review",
                "approve",
                str(task["id"]),
                "--config",
                str(config_file),
                "--rules",
                str(env.rules_path),
                "--json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["item_status"] == ItemStatus.ARCHIVED.value
    assert payload["summary"]["archived"] == 1

    target_folder = env.cat3 / "愛神 (2006)"
    assert (target_folder / "愛神 (2006).mp4").read_bytes() == b"video-data"
    assert not directory.exists()
    updated = env.database.get_item(item["id"])
    assert updated["status"] == ItemStatus.ARCHIVED.value
    assert updated["target_path"] == str(target_folder)
    assert env.database.get_review_task(task["id"])["status"] == "APPROVED"


def test_edit_type_to_jav_code_and_archive(env, clock, capsys):
    item, task, _video = _prepare_review_item(env, clock)
    assert (
        cli.main(
            [
                "review",
                "edit",
                str(task["id"]),
                "--type",
                "JAV",
                "--code",
                "ssnj-999",
                *_base_args(env),
            ]
        )
        == 0
    )
    capsys.readouterr()
    updated = env.database.get_item(item["id"])
    assert updated["media_type"] == "JAV"
    assert updated["media_code"] == "SSNJ-999"
    assert updated["cleaned_title"] == "SSNJ-999"
    assert updated["chinese_title"] is None

    config_file = _config_file(env, dry_run=False)
    assert (
        cli.main(
            [
                "review",
                "approve",
                str(task["id"]),
                "--config",
                str(config_file),
                "--rules",
                str(env.rules_path),
            ]
        )
        == 0
    )
    capsys.readouterr()
    target = env.jav / "SSNJ-999" / "SSNJ-999.mp4"
    assert target.read_bytes() == b"video-data"
    assert env.database.get_item(item["id"])["status"] == ItemStatus.ARCHIVED.value


def test_edit_explicit_name_override(env, clock, capsys):
    item, task, _video = _prepare_review_item(env, clock)
    assert (
        cli.main(
            [
                "review",
                "edit",
                str(task["id"]),
                "--name",
                "自定义名称",
                *_base_args(env),
            ]
        )
        == 0
    )
    capsys.readouterr()
    updated = env.database.get_item(item["id"])
    assert updated["cleaned_title"] == "自定义名称"

    assert (
        cli.main(
            [
                "review",
                "edit",
                str(task["id"]),
                "--name",
                "bad/name",
                *_base_args(env),
            ]
        )
        == 1
    )
    assert "路径分隔符" in capsys.readouterr().err
    assert env.database.get_item(item["id"])["cleaned_title"] == "自定义名称"


def test_approve_without_required_fields_fails(env, clock, capsys):
    item, task, video = _prepare_review_item(env, clock)
    assert cli.main(["review", "approve", str(task["id"]), *_base_args(env)]) == 1
    assert "缺少标准名称" in capsys.readouterr().err
    assert env.database.get_item(item["id"])["status"] == ItemStatus.REVIEW_REQUIRED.value
    assert env.database.get_review_task(task["id"])["status"] == "PENDING"
    assert video.exists()


def test_reject_review_task(env, clock, capsys):
    item, task, _video = _prepare_review_item(env, clock)
    assert (
        cli.main(
            [
                "review",
                "reject",
                str(task["id"]),
                "--reason",
                "不需要",
                *_base_args(env),
            ]
        )
        == 0
    )
    capsys.readouterr()
    task_after = env.database.get_review_task(task["id"])
    assert task_after["status"] == "REJECTED"
    assert task_after["resolved_at"] is not None
    updated = env.database.get_item(item["id"])
    assert updated["status"] == ItemStatus.REVIEW_REQUIRED.value
    assert "人工审核已拒绝" in updated["error_message"]
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    assert "REVIEW_REJECTED" in ops

    # 已处理任务不能再次通过
    assert cli.main(["review", "approve", str(task["id"]), *_base_args(env)]) == 1
    assert "已处理" in capsys.readouterr().err
    assert (
        cli.main(["review", "list", *_base_args(env)])
        == 0
    )
    assert "没有匹配的审核任务" in capsys.readouterr().out
    assert cli.main(["review", "list", *_base_args(env), "--status", "ALL"]) == 0
    assert "REJECTED" in capsys.readouterr().out


def test_approve_denied_when_source_changed(env, clock, capsys):
    item, task, video = _prepare_review_item(env, clock)
    assert (
        cli.main(
            ["review", "edit", str(task["id"]), "--year", "2006", *_base_args(env)]
        )
        == 0
    )
    capsys.readouterr()
    _write(video, b"changed-content-longer")

    assert cli.main(["review", "approve", str(task["id"]), *_base_args(env)]) == 1
    assert "源内容已变化" in capsys.readouterr().err
    updated = env.database.get_item(item["id"])
    assert updated["status"] == ItemStatus.STABILIZING.value
    assert video.exists()
    assert not (env.cat3 / "愛神 (2006)").exists()
    assert env.database.get_review_task(task["id"])["status"] == "SUPERSEDED"
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    assert "REVIEW_INVALIDATED" in ops


def test_approve_reuses_existing_target_directory_without_overwriting(env, clock, capsys):
    item, task, video = _prepare_review_item(env, clock)
    assert (
        cli.main(
            ["review", "edit", str(task["id"]), "--year", "2006", *_base_args(env)]
        )
        == 0
    )
    capsys.readouterr()
    existing_folder = env.cat3 / "愛神 (2006)"
    existing_folder.mkdir()
    existing_note = _write(existing_folder / "keep.txt", b"keep")

    config_file = _config_file(env, dry_run=False)
    assert (
        cli.main(
            [
                "review",
                "approve",
                str(task["id"]),
                "--config",
                str(config_file),
                "--rules",
                str(env.rules_path),
                "--json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["item_status"] == ItemStatus.ARCHIVED.value
    assert payload["summary"]["archived"] == 1
    assert not video.exists()
    assert existing_note.read_bytes() == b"keep"
    assert (existing_folder / "愛神 (2006).mp4").is_file()
    assert env.database.get_review_task(task["id"])["status"] == "APPROVED"
    assert not env.database.list_review_tasks(item["id"], status="PENDING")


def test_approve_overwrites_existing_target_file(env, clock, capsys):
    item, task, video = _prepare_review_item(env, clock)
    assert (
        cli.main(
            ["review", "edit", str(task["id"]), "--year", "2006", *_base_args(env)]
        )
        == 0
    )
    capsys.readouterr()
    existing_folder = env.cat3 / "愛神 (2006)"
    existing_folder.mkdir()
    existing_target = _write(existing_folder / "愛神 (2006).mp4", b"old-target")
    keep_note = _write(existing_folder / "keep.txt", b"keep")

    config_file = _config_file(env, dry_run=False)
    assert (
        cli.main(
            [
                "review",
                "approve",
                str(task["id"]),
                "--config",
                str(config_file),
                "--rules",
                str(env.rules_path),
                "--json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["item_status"] == ItemStatus.ARCHIVED.value
    assert payload["summary"]["archived"] == 1
    assert not video.exists()
    assert existing_target.read_bytes() == b"video-data"
    assert keep_note.read_bytes() == b"keep"
    assert env.database.get_review_task(task["id"])["status"] == "APPROVED"
    assert not env.database.list_review_tasks(item["id"], status="PENDING")
    ops = [log["operation"] for log in env.database.list_operation_logs(item["id"])]
    assert "TARGET_OVERWRITE" in ops


def test_edit_invalid_year_and_clear_year_errors(env, clock, capsys):
    item, task, _video = _prepare_review_item(env, clock)
    assert (
        cli.main(
            ["review", "edit", str(task["id"]), "--year", "9999", *_base_args(env)]
        )
        == 1
    )
    assert "年份超出范围" in capsys.readouterr().err
    assert (
        cli.main(
            ["review", "edit", str(task["id"]), "--year", "abc", *_base_args(env)]
        )
        == 2
    )
    assert "整数" in capsys.readouterr().err
    assert env.database.get_item(item["id"])["cleaned_title"] is None
