"""运行日志配置：写入持久化目录 logs/organizer.log（滚动文件）。"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

LOGGER_NAME = "media_organizer"


def configure_logging(logs_dir: str, level: int = logging.INFO) -> Optional[Path]:
    """配置日志；无法写入文件时降级到 stderr，不阻塞主流程。"""

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    log_path = Path(logs_dir) / "organizer.log"
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
    except OSError as exc:
        fallback = logging.StreamHandler(sys.stderr)
        fallback.setFormatter(formatter)
        logger.addHandler(fallback)
        logger.warning("无法写入日志文件 %s，改用 stderr: %s", log_path, exc)
        return None

    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return log_path


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)
