"""CLI scan 与常驻循环测试。"""

from __future__ import annotations

import json
from pathlib import Path

from app import cli, main as main_module
from app.analyzer import Analyzer, ProbeResult
from app.scanner import Scanner


def _write(path: Path, content: bytes = b"video") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_cli_scan_once_discovers_and_outputs_json(env, capsys):
    _write(env.download / "SSNI-378-UC.mp4")
    exit_code = cli.main(
        [
            "scan",
            "--config",
            str(env.config_path),
            "--rules",
            str(env.rules_path),
            "--json",
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["new_items"] == 1
    assert payload["events"][0]["action"] == "discovered"
    item = env.database.get_item_by_source_path(str(env.download / "SSNI-378-UC.mp4"))
    assert item["status"] == "STABILIZING"


def test_cli_scan_missing_download_dir_returns_2(env, capsys):
    from dataclasses import replace
    import yaml

    data = yaml.safe_load(env.config_path.read_text(encoding="utf-8"))
    data["paths"]["download"] = str(env.root / "missing-downloads")
    broken = env.root / "broken-config.yaml"
    broken.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    exit_code = cli.main(
        ["scan", "--config", str(broken), "--rules", str(env.rules_path)]
    )
    assert exit_code == 2
    assert "下载目录不存在" in capsys.readouterr().err


def test_run_loop_honors_interval_and_max_cycles(env, clock):
    _write(env.download / "SSNI-378.mp4", b"video")
    analyzer = Analyzer(env.config, env.rules, probe=lambda path: ProbeResult(True, "h264", None))
    scanner = Scanner(env.config, env.rules, env.database, clock=clock, analyzer=analyzer)
    sleeps: list[float] = []
    seen_summaries = []

    cycles = main_module.run_loop(
        scanner,
        60,
        sleep_fn=sleeps.append,
        max_cycles=2,
        on_cycle=seen_summaries.append,
    )
    assert cycles == 2
    assert sleeps == [60]
    assert len(seen_summaries) == 2
    item = env.database.get_item_by_source_path(str(env.download / "SSNI-378.mp4"))
    assert item["status"] == "STABILIZING"


def test_main_cycles_once_prints_summary(env, capsys):
    _write(env.download / "SSNI-378.mp4", b"video")
    exit_code = main_module.main(
        ["--config", str(env.config_path), "--rules", str(env.rules_path), "--cycles", "1"]
    )
    assert exit_code == 0
    output = capsys.readouterr().out
    assert "扫描完成" in output
    assert "discovered" in output
    item = env.database.get_item_by_source_path(str(env.download / "SSNI-378.mp4"))
    assert item["status"] == "STABILIZING"


def test_main_writes_persistent_log_file(env, capsys):
    _write(env.download / "SSNI-378.mp4", b"video")
    exit_code = main_module.main(
        ["--config", str(env.config_path), "--rules", str(env.rules_path), "--cycles", "1"]
    )
    assert exit_code == 0
    capsys.readouterr()
    log_path = Path(env.config.paths.logs) / "organizer.log"
    assert log_path.is_file()
    content = log_path.read_text(encoding="utf-8")
    assert "扫描完成" in content
    assert "归档完成" in content
    assert "discovered" in content


def test_run_loop_respects_stop_event(env, clock):
    import threading

    _write(env.download / "SSNI-378.mp4", b"video")
    analyzer = Analyzer(env.config, env.rules, probe=lambda path: ProbeResult(True, "h264", None))
    scanner = Scanner(env.config, env.rules, env.database, clock=clock, analyzer=analyzer)
    stop_event = threading.Event()
    cycles_seen = []

    def on_cycle(summary):
        cycles_seen.append(summary)
        stop_event.set()

    def forbidden_sleep(seconds):
        raise AssertionError("stop_event 已设置时不应继续等待")

    cycles = main_module.run_loop(
        scanner,
        60,
        sleep_fn=forbidden_sleep,
        on_cycle=on_cycle,
        stop_event=stop_event,
    )
    assert cycles == 1
    assert len(cycles_seen) == 1
