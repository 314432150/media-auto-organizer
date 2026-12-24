"""Web 入口：启动 FastAPI 审核 UI，并在后台线程运行扫描/归档。"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path
from typing import Optional, Sequence

from ..config import ConfigError, load_config
from ..database import Database
from . import WebConfigError, create_app, load_web_settings_from_env

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.web",
        description="Media Auto Organizer Web 审核界面（含后台扫描/归档线程）",
    )
    parser.add_argument(
        "--config", default=str(BASE_DIR / "config" / "config.yaml"), help="config.yaml 路径"
    )
    parser.add_argument("--rules", default=None, help="rules.yaml 路径（默认与 config 同目录）")
    parser.add_argument("--host", default=None, help="监听地址（默认取 WEBUI_HOST 或 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认取 WEBUI_PORT 或 8080）")
    parser.add_argument(
        "--no-worker", action="store_true", help="只启动 Web，不启动后台扫描/归档线程"
    )
    args = parser.parse_args(argv)

    config_path = Path(args.config)
    rules_path = Path(args.rules) if args.rules else config_path.parent / "rules.yaml"

    try:
        config, rules = load_config(config_path, rules_path)
        settings = load_web_settings_from_env()
        if args.host:
            settings = dataclasses.replace(settings, host=args.host)
        if args.port is not None:
            if not (1 <= args.port <= 65535):
                raise WebConfigError(f"端口超出范围: {args.port}")
            settings = dataclasses.replace(settings, port=args.port)
        database = Database(config.paths.database)
        database.init_schema()
    except (ConfigError, WebConfigError) as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"初始化失败: {exc}", file=sys.stderr)
        return 2

    import uvicorn

    app = create_app(
        config=config,
        rules=rules,
        database=database,
        settings=settings,
        start_worker=not args.no_worker,
    )
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
