"""pytest 共享 fixture：仅使用临时目录，不触碰任何真实媒体目录。"""

from __future__ import annotations

import copy
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import AppConfig, Rules, load_app_config, load_config, load_rules  # noqa: E402
from app.database import Database  # noqa: E402

CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"
RULES_PATH = PROJECT_ROOT / "config" / "rules.yaml"


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class TempEnv:
    root: Path
    download: Path
    cat3: Path
    jav: Path
    config: AppConfig
    rules: Rules
    config_path: Path
    rules_path: Path
    database: Database


@pytest.fixture(scope="session")
def config_path() -> Path:
    return CONFIG_PATH


@pytest.fixture(scope="session")
def rules_path() -> Path:
    return RULES_PATH


@pytest.fixture(scope="session")
def config():
    return load_app_config(CONFIG_PATH)


@pytest.fixture(scope="session")
def rules():
    return load_rules(RULES_PATH)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def env(tmp_path, config_path, rules_path) -> TempEnv:
    data = copy.deepcopy(yaml.safe_load(config_path.read_text(encoding="utf-8")))
    download = tmp_path / "downloads"
    cat3 = tmp_path / "CAT3"
    jav = tmp_path / "JAV"
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"
    for directory in (download, cat3, jav, data_dir, logs_dir):
        directory.mkdir()
    data["paths"]["download"] = str(download)
    data["paths"]["cat3"] = str(cat3)
    data["paths"]["jav"] = str(jav)
    data["paths"]["database"] = str(data_dir / "organizer.sqlite3")
    data["paths"]["logs"] = str(logs_dir)
    data["scan"]["interval_seconds"] = 1
    data["scan"]["stable_seconds"] = 300

    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    config, rules = load_config(config_file, rules_path)
    database = Database(config.paths.database)
    database.init_schema()
    return TempEnv(
        root=tmp_path,
        download=download,
        cat3=cat3,
        jav=jav,
        config=config,
        rules=rules,
        config_path=config_file,
        rules_path=rules_path,
        database=database,
    )
