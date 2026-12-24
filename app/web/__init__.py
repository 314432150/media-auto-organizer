"""Phase 6 Web 审核界面：FastAPI 后端、Cookie 会话认证与静态前端。"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..archive import ArchiveEngine
from ..cli import _format_archive_summary, _format_scan_summary
from ..config import AppConfig, Rules
from ..database import Database
from ..logging_setup import configure_logging, get_logger
from ..review import (
    ReviewError,
    approve_review_task,
    edit_review_task,
    get_review_detail,
    list_reviews,
    reject_review_task,
)
from ..scanner import ScanError, Scanner

STATIC_DIR = Path(__file__).resolve().parent / "static"
SESSION_COOKIE = "media_organizer_session"


class WebConfigError(ValueError):
    """Web 启动配置非法（如缺少认证凭据）。"""


@dataclass(frozen=True)
class WebSettings:
    username: str
    password: str
    secret_key: str
    host: str = "0.0.0.0"
    port: int = 8080
    session_hours: int = 12
    cookie_secure: bool = False


def _parse_int_env(env: dict[str, str], key: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise WebConfigError(f"{key} 必须是整数: {raw!r}") from exc
    if not (minimum <= value <= maximum):
        raise WebConfigError(f"{key} 超出范围 {minimum}-{maximum}: {value}")
    return value


def load_web_settings_from_env(env: Optional[dict[str, str]] = None) -> WebSettings:
    source = dict(os.environ) if env is None else env
    username = source.get("WEBUI_USERNAME", "admin").strip()
    if not username:
        raise WebConfigError("WEBUI_USERNAME 不能为空")
    password = source.get("WEBUI_PASSWORD", "")
    if not password:
        raise WebConfigError("缺少环境变量 WEBUI_PASSWORD（请在 .env 或部署环境中设置）")
    secret_key = source.get("WEBUI_SECRET_KEY", "").strip()
    if not secret_key:
        secret_key = hashlib.sha256(
            f"media-organizer:{username}:{password}".encode("utf-8")
        ).hexdigest()
    host = source.get("WEBUI_HOST", "0.0.0.0").strip() or "0.0.0.0"
    port = _parse_int_env(source, "WEBUI_PORT", 8080, minimum=1, maximum=65535)
    session_hours = _parse_int_env(source, "WEBUI_SESSION_HOURS", 12, minimum=1, maximum=720)
    cookie_secure = source.get("WEBUI_COOKIE_SECURE", "").strip().lower() in ("1", "true", "yes", "on")
    return WebSettings(
        username=username,
        password=password,
        secret_key=secret_key,
        host=host,
        port=port,
        session_hours=session_hours,
        cookie_secure=cookie_secure,
    )


# ---------------------------------------------------------------- 会话签名


def _sign(secret_key: str, payload: str) -> str:
    return hmac.new(secret_key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def create_session_token(
    username: str, secret_key: str, *, now: Optional[float] = None, session_hours: int = 12
) -> str:
    issued = time.time() if now is None else now
    payload_data = {
        "u": username,
        "exp": issued + session_hours * 3600,
        "n": secrets.token_hex(8),
    }
    raw = json.dumps(payload_data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    payload = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{payload}.{_sign(secret_key, payload)}"


def verify_session_token(
    token: Optional[str], secret_key: str, *, now: Optional[float] = None
) -> Optional[str]:
    if not token or "." not in token:
        return None
    payload, _, signature = token.rpartition(".")
    if not payload or not signature:
        return None
    if not hmac.compare_digest(signature, _sign(secret_key, payload)):
        return None
    try:
        padded = payload + "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    username = data.get("u")
    expires = data.get("exp")
    if not isinstance(username, str) or not isinstance(expires, (int, float)):
        return None
    current = time.time() if now is None else now
    if expires <= current:
        return None
    return username


# ---------------------------------------------------------------- 请求模型


class LoginRequest(BaseModel):
    username: str
    password: str


class ReviewEditRequest(BaseModel):
    media_type: Optional[str] = None
    chinese_title: Optional[str] = None
    english_title: Optional[str] = None
    year: Optional[int] = None
    media_code: Optional[str] = None
    name: Optional[str] = None


class RejectRequest(BaseModel):
    reason: Optional[str] = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_app(
    *,
    config: AppConfig,
    rules: Rules,
    database: Database,
    settings: Optional[WebSettings] = None,
    start_worker: bool = False,
) -> FastAPI:
    web_settings = settings or load_web_settings_from_env()
    database.init_schema()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop_event = threading.Event()
        worker_thread: Optional[threading.Thread] = None
        if start_worker:
            configure_logging(config.paths.logs)
            logger = get_logger()
            scanner = Scanner(config, rules, database)
            engine = ArchiveEngine(config, rules, database)
            interval = config.scan.interval_seconds

            def worker() -> None:
                while not stop_event.is_set():
                    try:
                        scan_summary = scanner.scan_once()
                        logger.info(_format_scan_summary(scan_summary))
                        archive_summary = engine.archive_once()
                        logger.info(_format_archive_summary(archive_summary))
                    except ScanError as exc:
                        logger.error("扫描错误: %s", exc)
                    except Exception:
                        logger.exception("后台扫描循环异常")
                    stop_event.wait(interval)

            worker_thread = threading.Thread(
                target=worker, name="media-organizer-worker", daemon=True
            )
            worker_thread.start()
        app.state.stop_event = stop_event
        try:
            yield
        finally:
            stop_event.set()
            if worker_thread is not None:
                worker_thread.join(timeout=10)

    app = FastAPI(
        title="Media Auto Organizer",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.exception_handler(ReviewError)
    async def _review_error_handler(request: Request, exc: ReviewError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    def current_user(request: Request) -> str:
        token = request.cookies.get(SESSION_COOKIE)
        username = verify_session_token(token, web_settings.secret_key)
        if username is None:
            raise HTTPException(status_code=401, detail="未登录或会话已过期")
        return username

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/login")
    def login(payload: LoginRequest) -> JSONResponse:
        username_ok = hmac.compare_digest(payload.username, web_settings.username)
        password_ok = hmac.compare_digest(payload.password, web_settings.password)
        if not (username_ok and password_ok):
            return JSONResponse(status_code=401, content={"detail": "用户名或密码错误"})
        token = create_session_token(
            web_settings.username,
            web_settings.secret_key,
            session_hours=web_settings.session_hours,
        )
        response = JSONResponse(content={"username": web_settings.username})
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            max_age=web_settings.session_hours * 3600,
            httponly=True,
            samesite="lax",
            secure=web_settings.cookie_secure,
            path="/",
        )
        return response

    @app.post("/api/logout")
    def logout(user: str = Depends(current_user)) -> JSONResponse:
        response = JSONResponse(content={"ok": True})
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @app.get("/api/me")
    def me(user: str = Depends(current_user)) -> dict[str, str]:
        return {"username": user}

    @app.get("/api/overview")
    def overview(user: str = Depends(current_user)) -> dict[str, Any]:
        counts = database.count_items_by_status()
        return {
            "status_counts": counts,
            "total_items": sum(counts.values()),
            "pending_reviews": database.count_pending_reviews(),
            "dry_run": config.general.dry_run,
        }

    @app.get("/api/reviews")
    def reviews(status: str = "PENDING", user: str = Depends(current_user)) -> dict[str, Any]:
        return {"items": list_reviews(database, status=status)}

    @app.get("/api/reviews/{task_id}")
    def review_detail(task_id: int, user: str = Depends(current_user)) -> dict[str, Any]:
        return get_review_detail(database, task_id)

    @app.patch("/api/reviews/{task_id}")
    def review_edit(
        task_id: int, payload: ReviewEditRequest, user: str = Depends(current_user)
    ) -> dict[str, Any]:
        overrides = {
            field: getattr(payload, field) for field in payload.model_fields_set
        }
        if not overrides:
            raise ReviewError("未提供任何修改项")
        item = edit_review_task(
            database, rules, task_id, now_iso=_now_iso(), **overrides
        )
        return {"item": item, "detail": get_review_detail(database, task_id)}

    @app.post("/api/reviews/{task_id}/approve")
    def review_approve(task_id: int, user: str = Depends(current_user)) -> dict[str, Any]:
        summary = approve_review_task(
            database, config, rules, task_id, now_iso=_now_iso()
        )
        task = database.get_review_task(task_id)
        item_id = int(task["media_item_id"]) if task else None
        item = database.get_item(item_id) if item_id is not None else None
        return {
            "task_id": task_id,
            "item_id": item_id,
            "item_status": item["status"] if item is not None else None,
            "summary": dataclasses.asdict(summary),
            "task": task,
            "item": item,
        }

    @app.post("/api/reviews/{task_id}/reject")
    def review_reject(
        task_id: int, payload: RejectRequest, user: str = Depends(current_user)
    ) -> dict[str, Any]:
        task = reject_review_task(
            database, task_id, now_iso=_now_iso(), reason=payload.reason
        )
        return {"task": task}

    @app.get("/api/items")
    def items(
        status: Optional[str] = None,
        limit: int = 200,
        offset: int = 0,
        user: str = Depends(current_user),
    ) -> dict[str, Any]:
        return {
            "items": database.list_items(status=status, limit=limit, offset=offset),
            "counts": database.count_items_by_status(),
        }

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app


__all__ = [
    "WebConfigError",
    "WebSettings",
    "create_app",
    "create_session_token",
    "load_web_settings_from_env",
    "verify_session_token",
]
