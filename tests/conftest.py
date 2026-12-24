"""pytest 共享 fixture：仅从仓库配置加载，不触碰任何真实媒体目录。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import load_app_config, load_rules  # noqa: E402

CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"
RULES_PATH = PROJECT_ROOT / "config" / "rules.yaml"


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
