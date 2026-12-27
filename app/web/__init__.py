"""Phase 6 Web 审核界面：FastAPI 后端、Cookie 会话认证与静态前端。"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from dataclasses import replace
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..archive import ArchiveEngine
from ..cli import _format_archive_summary, _format_scan_summary
from ..config import AppConfig, Rules
from ..database import Database
from ..logging_setup import configure_logging, get_logger
from ..metadata.tmdb import (
    TMDB_ACCESS_TOKEN_SETTING,
    TMDB_API_KEY_SETTING,
    TMDB_CACHE_DAYS_SETTING,
    TMDB_ENABLED_SETTING,
    TMDB_LANGUAGE_SETTING,
    TMDB_TIMEOUT_SETTING,
    TmdbClient,
    check_tmdb_credentials,
    enrich_with_tmdb,
    load_tmdb_settings,
    tmdb_status,
)
from ..models import MediaType
from ..recognizers.classifier import classify
from ..review import (
    ReviewError,
    approve_review_task,
    edit_review_task,
    get_review_detail,
    list_reviews,
    reject_review_task,
)
from ..runtime_settings import (
    RuntimeSettingError,
    advanced_rules_snapshot,
    apply_advanced_rules,
    build_draft_config_rules,
    effective_config_rules,
    reset_advanced_rules,
    reset_runtime_settings,
    save_advanced_rules,
    save_runtime_settings,
    settings_items,
    validate_runtime_setting,
)
from ..scanner import ScanError, Scanner
from .security import (
    MIN_PASSWORD_LENGTH,
    USERNAME_RULE_TEXT,
    hash_password,
    validate_username,
    verify_password,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
SESSION_COOKIE = "media_organizer_session"
REMEMBER_ME_HOURS = 24 * 30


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
    username: str,
    secret_key: str,
    *,
    now: Optional[float] = None,
    session_hours: int = 12,
    version: int = 1,
) -> str:
    issued = time.time() if now is None else now
    payload_data = {
        "u": username,
        "exp": issued + session_hours * 3600,
        "n": secrets.token_hex(8),
        "v": int(version),
    }
    raw = json.dumps(payload_data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    payload = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{payload}.{_sign(secret_key, payload)}"


def verify_session_token(
    token: Optional[str],
    secret_key: str,
    *,
    now: Optional[float] = None,
    expected_version: Optional[int] = None,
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
    if expected_version is not None and data.get("v") != int(expected_version):
        return None
    current = time.time() if now is None else now
    if expires <= current:
        return None
    return username


# ---------------------------------------------------------------- 请求模型


class LoginRequest(BaseModel):
    username: str
    password: str
    remember: bool = False


class ReviewEditRequest(BaseModel):
    media_type: Optional[str] = None
    chinese_title: Optional[str] = None
    english_title: Optional[str] = None
    year: Optional[int] = None
    media_code: Optional[str] = None
    name: Optional[str] = None


class RejectRequest(BaseModel):
    reason: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class ChangeUsernameRequest(BaseModel):
    new_username: str
    current_password: str


class DryRunRequest(BaseModel):
    dry_run: bool


class TmdbSettingsRequest(BaseModel):
    access_token: Optional[str] = None
    api_key: Optional[str] = None
    clear: bool = False
    language: Optional[str] = None
    timeout_seconds: Optional[int] = None
    cache_days: Optional[int] = None
    enabled: Optional[bool] = None


class TmdbTestRequest(BaseModel):
    access_token: Optional[str] = None
    api_key: Optional[str] = None


class RuntimeSettingsRequest(BaseModel):
    settings: dict[str, Any]


class RecognitionDraftRequest(BaseModel):
    settings: dict[str, Any] = Field(default_factory=dict)
    advanced_rules: Optional[dict[str, Any]] = None
    preview_samples: Optional[list[str]] = None


class RecognitionPreviewRequest(RecognitionDraftRequest):
    samples: Optional[list[str]] = None


DEFAULT_PREVIEW_SAMPLES = [
    "[戏梦巴黎].The.Dreamers.2003.UNCUT.BluRay.720p.x264.AC3-CMCT.mkv",
    "天蝎座之夜3ScorpioNights3（2022）高清中字98堂特供版.mp4",
    "SSNI-378-UC.mp4",
]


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

    def _current_tmdb() -> tuple[dict[str, object], Optional[TmdbClient]]:
        status = tmdb_status(database)
        settings = load_tmdb_settings(database)
        client = (
            TmdbClient(settings, database)
            if settings.enabled and settings.configured
            else None
        )
        return status, client

    if database.get_web_auth() is None:
        database.ensure_web_auth(
            web_settings.username, hash_password(web_settings.password), _now_iso()
        )

    def effective_dry_run() -> bool:
        override = database.get_setting("dry_run")
        if override is None:
            return bool(config.general.dry_run)
        return override.strip().lower() not in ("false", "0", "no", "off")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop_event = threading.Event()
        wake_event = threading.Event()
        worker_thread: Optional[threading.Thread] = None
        app.state.stop_event = stop_event
        app.state.wake_event = wake_event
        if start_worker:
            configure_logging(config.paths.logs)
            logger = get_logger()
            scanner = Scanner(config, rules, database)
            engine = ArchiveEngine(config, rules, database)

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
                    effective_config, _ = effective_config_rules(database, config, rules)
                    wake_event.wait(effective_config.scan.interval_seconds)
                    wake_event.clear()

            worker_thread = threading.Thread(
                target=worker, name="media-organizer-worker", daemon=True
            )
            worker_thread.start()
        try:
            yield
        finally:
            stop_event.set()
            wake_event.set()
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

    @app.middleware("http")
    async def _static_cache_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    def current_auth() -> dict:
        auth = database.get_web_auth()
        if auth is None:
            raise HTTPException(status_code=500, detail="Web 认证尚未初始化")
        return auth

    def set_session_cookie(
        response: JSONResponse, auth: dict, *, remember: bool = False
    ) -> None:
        session_hours = (
            max(web_settings.session_hours, REMEMBER_ME_HOURS)
            if remember
            else web_settings.session_hours
        )
        token = create_session_token(
            auth["username"],
            web_settings.secret_key,
            session_hours=session_hours,
            version=int(auth["session_version"]),
        )
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            max_age=session_hours * 3600,
            httponly=True,
            samesite="lax",
            secure=web_settings.cookie_secure,
            path="/",
        )

    def current_user(request: Request) -> str:
        token = request.cookies.get(SESSION_COOKIE)
        auth = database.get_web_auth()
        if auth is None:
            raise HTTPException(status_code=401, detail="未登录或会话已过期")
        username = verify_session_token(
            token,
            web_settings.secret_key,
            expected_version=int(auth["session_version"]),
        )
        if username is None or username != auth["username"]:
            raise HTTPException(status_code=401, detail="未登录或会话已过期")
        return username

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/login")
    def login(payload: LoginRequest) -> JSONResponse:
        auth = database.get_web_auth()
        username_ok = auth is not None and hmac.compare_digest(
            payload.username, auth["username"]
        )
        password_ok = auth is not None and verify_password(
            payload.password, auth["password_hash"]
        )
        if not (username_ok and password_ok):
            return JSONResponse(status_code=401, content={"detail": "用户名或密码错误"})
        response = JSONResponse(
            content={"username": auth["username"], "remember": bool(payload.remember)}
        )
        set_session_cookie(response, auth, remember=bool(payload.remember))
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
            "dry_run": effective_dry_run(),
        }

    def _classify_preview(
        name: str,
        cfg: AppConfig,
        rls: Rules,
        tmdb_client: Optional[TmdbClient] = None,
    ):
        result = classify(name, cfg, rls)
        if (
            tmdb_client is not None
            and result.media_type in (MediaType.CAT3, MediaType.UNKNOWN)
        ):
            try:
                result = enrich_with_tmdb(tmdb_client, name, cfg, rls, result)
            except Exception:
                pass
        return result

    def _summarize_classification(result) -> dict[str, Any]:
        return {
            "media_type": result.media_type.value,
            "suggested_name": result.suggested_name,
            "confidence": round(float(result.confidence), 4),
            "decision": result.decision.value,
            "warnings": list(result.warnings),
        }

    def _default_preview_samples() -> list[str]:
        samples = list(DEFAULT_PREVIEW_SAMPLES)
        for path in database.list_primary_file_names(limit=1):
            name = Path(path).name
            if name and name not in samples:
                samples.append(name)
        return samples

    @app.get("/api/settings")
    def get_settings(user: str = Depends(current_user)) -> dict[str, Any]:
        auth = current_auth()
        override_raw = database.get_setting("dry_run")
        download_path = config.paths.download
        _, effective_rules = effective_config_rules(database, config, rules)
        paths = [
            {
                "label": "扫描源目录（下载收件箱）",
                "container": config.paths.download,
                "env_var": "DOWNLOADS_DIR",
                "writable": os.access(config.paths.download, os.W_OK),
            },
            {
                "label": "CAT3 归档目录",
                "container": config.paths.cat3,
                "env_var": "CAT3_DIR",
                "writable": os.access(config.paths.cat3, os.W_OK),
            },
            {
                "label": "JAV 归档目录",
                "container": config.paths.jav,
                "env_var": "JAV_DIR",
                "writable": os.access(config.paths.jav, os.W_OK),
            },
            {
                "label": "数据库",
                "container": config.paths.database,
                "env_var": "APPDATA_DIR",
                "writable": os.access(config.paths.database, os.W_OK),
            },
            {
                "label": "日志目录",
                "container": config.paths.logs,
                "env_var": "APPDATA_DIR",
                "writable": os.access(config.paths.logs, os.W_OK),
            },
        ]
        return {
            "username": auth["username"],
            "dry_run": effective_dry_run(),
            "config_dry_run": bool(config.general.dry_run),
            "override": None
            if override_raw is None
            else override_raw.strip().lower() not in ("false", "0", "no", "off"),
            "download_path": download_path,
            "download_writable": os.access(download_path, os.W_OK),
            "min_password_length": MIN_PASSWORD_LENGTH,
            "username_rule": USERNAME_RULE_TEXT,
            "config_items": settings_items(database, config, rules),
            "advanced_rules": advanced_rules_snapshot(effective_rules),
            "advanced_defaults": advanced_rules_snapshot(rules),
            "tmdb": tmdb_status(database),
            "paths": paths,
            "rules_info": {
                "container_file": "/app/config/rules.yaml",
                "host_file": "/vol1/1000/docker/appdata/media-organizer/config/rules.yaml",
                "note": (
                    "识别规则与高级规则均可在此页编辑，保存前先展示分类预览；修改以 SQLite 运行时覆盖保存，"
                    "优先于 rules.yaml。rules.yaml 仍作为基础默认值，可直接编辑后重启生效；"
                    "在 WebUI 中恢复默认会重新读取 rules.yaml。"
                ),
            },
        }

    def wake_worker(request: Request) -> None:
        wake_event = getattr(request.app.state, "wake_event", None)
        if wake_event is not None:
            wake_event.set()

    @app.post("/api/settings/runtime")
    def update_runtime_settings(
        payload: RuntimeSettingsRequest,
        request: Request,
        user: str = Depends(current_user),
    ) -> dict[str, Any]:
        try:
            save_runtime_settings(database, payload.settings, _now_iso())
        except RuntimeSettingError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        wake_worker(request)
        return {
            "ok": True,
            "config_items": settings_items(database, config, rules),
            "dry_run": effective_dry_run(),
        }

    @app.post("/api/settings/runtime/reset")
    def reset_runtime_settings_endpoint(
        request: Request, user: str = Depends(current_user)
    ) -> dict[str, Any]:
        reset_runtime_settings(database)
        wake_worker(request)
        return {
            "ok": True,
            "config_items": settings_items(database, config, rules),
        }

    @app.post("/api/settings/recognition/preview")
    def preview_recognition(
        payload: RecognitionPreviewRequest, user: str = Depends(current_user)
    ) -> dict[str, Any]:
        try:
            draft_config, draft_rules = build_draft_config_rules(
                database,
                config,
                rules,
                payload.settings,
                payload.advanced_rules,
            )
        except RuntimeSettingError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        current_config, current_rules = effective_config_rules(database, config, rules)
        if payload.samples is not None:
            raw_samples = [
                Path(sample.strip()).name or sample.strip()
                for sample in payload.samples
                if isinstance(sample, str) and sample.strip()
            ]
            if not raw_samples:
                raise HTTPException(status_code=400, detail="请至少提供一个用于预览的文件名")
            if len(raw_samples) > 100:
                raise HTTPException(status_code=400, detail="预览样本最多 100 个")
            samples = raw_samples
        else:
            samples = _default_preview_samples()

        _, tmdb_client = _current_tmdb()
        comparison: list[dict[str, Any]] = []
        for sample in samples:
            before = _summarize_classification(
                _classify_preview(sample, current_config, current_rules, tmdb_client)
            )
            after = _summarize_classification(
                _classify_preview(sample, draft_config, draft_rules, tmdb_client)
            )
            comparison.append(
                {
                    "name": sample,
                    "before": before,
                    "after": after,
                    "changed": before != after,
                }
            )
        return {
            "samples": samples,
            "comparison": comparison,
            "changed_count": sum(1 for row in comparison if row["changed"]),
        }

    @app.post("/api/settings/recognition/apply")
    def apply_recognition(
        payload: RecognitionDraftRequest,
        request: Request,
        user: str = Depends(current_user),
    ) -> dict[str, Any]:
        now = _now_iso()
        try:
            validated_settings = {
                key: validate_runtime_setting(key, value)
                for key, value in payload.settings.items()
            }
            if payload.advanced_rules is not None:
                apply_advanced_rules(rules, payload.advanced_rules)
            draft_config, draft_rules = build_draft_config_rules(
                database,
                config,
                rules,
                validated_settings,
                payload.advanced_rules,
            )
        except RuntimeSettingError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        current_config, current_rules = effective_config_rules(database, config, rules)
        if payload.preview_samples:
            log_samples = [
                Path(sample.strip()).name or sample.strip()
                for sample in payload.preview_samples
                if isinstance(sample, str) and sample.strip()
            ][:100]
        else:
            log_samples = []
        if not log_samples:
            log_samples = _default_preview_samples()
        _, tmdb_client = _current_tmdb()
        changed_parts: list[str] = []
        for sample in log_samples:
            before = _summarize_classification(
                _classify_preview(sample, current_config, current_rules, tmdb_client)
            )
            after = _summarize_classification(
                _classify_preview(sample, draft_config, draft_rules, tmdb_client)
            )
            if before != after:
                changed_parts.append(
                    f"{sample}: {before['media_type']}/{before['suggested_name'] or '-'}"
                    f"→{after['media_type']}/{after['suggested_name'] or '-'}"
                    f" ({before['decision']}→{after['decision']})"
                )
        preview_summary = (
            f"样本 {len(log_samples)} 个，变化 {len(changed_parts)} 个"
        )
        if changed_parts:
            preview_summary += "；" + "；".join(changed_parts[:5])
            if len(changed_parts) > 5:
                preview_summary += f" 等 {len(changed_parts)} 项"

        if validated_settings:
            save_runtime_settings(database, validated_settings, now)
        if payload.advanced_rules is not None:
            save_advanced_rules(database, rules, payload.advanced_rules, now)
        database.add_operation_log(
            None,
            "RECOGNITION_RULES_APPLY",
            now,
            result=preview_summary[:1500],
        )
        wake_worker(request)
        _, effective_rules = effective_config_rules(database, config, rules)
        return {
            "ok": True,
            "config_items": settings_items(database, config, rules),
            "advanced_rules": advanced_rules_snapshot(effective_rules),
            "dry_run": effective_dry_run(),
        }

    @app.post("/api/settings/tmdb")
    def update_tmdb_settings(
        payload: TmdbSettingsRequest,
        request: Request,
        user: str = Depends(current_user),
    ) -> dict[str, Any]:
        now = _now_iso()
        if payload.clear:
            database.delete_settings(
                [TMDB_ACCESS_TOKEN_SETTING, TMDB_API_KEY_SETTING]
            )
            database.add_operation_log(
                None,
                "TMDB_SETTINGS_CHANGE",
                now,
                result="WebUI TMDB 凭据已清除",
            )
        else:
            token = (payload.access_token or "").strip()
            api_key = (payload.api_key or "").strip()
            if len(token) > 8192 or len(api_key) > 256:
                raise HTTPException(status_code=400, detail="TMDB 凭据长度异常")
            # 先完整校验所有字段，再一次性写入，避免部分字段生效造成半更新状态。
            language = None
            if payload.language is not None:
                language = payload.language.strip()
                if not re.fullmatch(
                    r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?", language
                ):
                    raise HTTPException(
                        status_code=400,
                        detail="TMDB 语言格式不合法（示例：zh-CN、en-US）",
                    )
            timeout_seconds = None
            if payload.timeout_seconds is not None:
                timeout_seconds = int(payload.timeout_seconds)
                if not (1 <= timeout_seconds <= 60):
                    raise HTTPException(
                        status_code=400, detail="TMDB 超时时间需在 1–60 秒之间"
                    )
            cache_days = None
            if payload.cache_days is not None:
                cache_days = int(payload.cache_days)
                if not (0 <= cache_days <= 3650):
                    raise HTTPException(
                        status_code=400, detail="TMDB 缓存天数需在 0–3650 天之间"
                    )

            updates: list[tuple[str, str, Optional[str]]] = []
            changed: list[str] = []
            if token:
                updates.append(
                    (
                        TMDB_ACCESS_TOKEN_SETTING,
                        token,
                        "已更新 WebUI TMDB Access Token",
                    )
                )
                changed.append("Access Token")
            if api_key:
                updates.append(
                    (TMDB_API_KEY_SETTING, api_key, "已更新 WebUI TMDB API Key")
                )
                changed.append("API Key")
            if language is not None:
                updates.append(
                    (
                        TMDB_LANGUAGE_SETTING,
                        language,
                        f"已更新 TMDB 语言: {language}",
                    )
                )
                changed.append("语言")
            if timeout_seconds is not None:
                updates.append(
                    (
                        TMDB_TIMEOUT_SETTING,
                        str(timeout_seconds),
                        "已更新 TMDB 超时时间",
                    )
                )
                changed.append("超时")
            if cache_days is not None:
                updates.append(
                    (
                        TMDB_CACHE_DAYS_SETTING,
                        str(cache_days),
                        "已更新 TMDB 缓存天数",
                    )
                )
                changed.append("缓存天数")
            if payload.enabled is not None:
                updates.append(
                    (
                        TMDB_ENABLED_SETTING,
                        "true" if payload.enabled else "false",
                        f"已{'启用' if payload.enabled else '关闭'} TMDB 元数据辅助",
                    )
                )
                changed.append("启用状态")
            database.set_settings(updates, now)
            database.add_operation_log(
                None,
                "TMDB_SETTINGS_CHANGE",
                now,
                result=(
                    "已更新 WebUI 设置: " + ", ".join(changed)
                    if changed
                    else "未修改 TMDB 设置"
                ),
            )
        wake_worker(request)
        new_status, _ = _current_tmdb()
        return {"ok": True, "tmdb": new_status}

    @app.post("/api/settings/tmdb/test")
    def test_tmdb_settings(
        payload: TmdbTestRequest,
        user: str = Depends(current_user),
    ) -> dict[str, Any]:
        token = (payload.access_token or "").strip()
        api_key = (payload.api_key or "").strip()
        base_settings = load_tmdb_settings(database)
        if token or api_key:
            settings = replace(
                base_settings,
                access_token=token,
                api_key=api_key,
                enabled=True,
            )
            source = "input"
        else:
            settings = base_settings
            source = "saved"
        if not settings.configured:
            return {
                "ok": False,
                "message": "尚未配置 TMDB 凭据，请填写 Access Token 或 API Key",
                "http_status": None,
                "source": source,
            }
        if len(settings.access_token) > 8192 or len(settings.api_key) > 256:
            raise HTTPException(status_code=400, detail="TMDB 凭据长度异常")
        result = check_tmdb_credentials(settings)
        database.add_operation_log(
            None,
            "TMDB_CREDENTIAL_TEST",
            _now_iso(),
            result=(
                "SUCCESS"
                if result.get("ok")
                else f"FAILED: {str(result.get('message') or '')[:160]}"
            ),
        )
        return {**result, "source": source}

    @app.post("/api/settings/advanced/reset")
    def reset_advanced_rules_endpoint(
        request: Request, user: str = Depends(current_user)
    ) -> dict[str, Any]:
        reset_advanced_rules(database)
        wake_worker(request)
        _, effective_rules = effective_config_rules(database, config, rules)
        return {
            "ok": True,
            "advanced_rules": advanced_rules_snapshot(effective_rules),
        }

    @app.post("/api/settings/dry-run")
    def set_dry_run(
        payload: DryRunRequest, request: Request, user: str = Depends(current_user)
    ) -> dict[str, Any]:
        if not payload.dry_run and not os.access(config.paths.download, os.W_OK):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"下载目录不可写（{config.paths.download}）："
                    "请确认 .env 的 DOWNLOADS_MODE=rw 且目录已挂载，再重建容器后重试"
                ),
            )
        database.set_setting("dry_run", "true" if payload.dry_run else "false", _now_iso())
        wake_worker(request)
        return {
            "dry_run": bool(payload.dry_run),
            "download_writable": os.access(config.paths.download, os.W_OK),
        }

    @app.post("/api/account/password")
    def change_password(
        payload: ChangePasswordRequest, user: str = Depends(current_user)
    ) -> JSONResponse:
        auth = current_auth()
        if not verify_password(payload.current_password, auth["password_hash"]):
            raise HTTPException(status_code=400, detail="当前密码不正确")
        if len(payload.new_password) < MIN_PASSWORD_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"新密码至少需要 {MIN_PASSWORD_LENGTH} 个字符",
            )
        if hmac.compare_digest(payload.new_password, payload.current_password):
            raise HTTPException(status_code=400, detail="新密码不能与当前密码相同")
        updated = database.update_web_password(hash_password(payload.new_password), _now_iso())
        response = JSONResponse(content={"ok": True, "username": updated["username"]})
        set_session_cookie(response, updated)
        return response

    @app.post("/api/account/username")
    def change_username(
        payload: ChangeUsernameRequest, user: str = Depends(current_user)
    ) -> JSONResponse:
        auth = current_auth()
        if not verify_password(payload.current_password, auth["password_hash"]):
            raise HTTPException(status_code=400, detail="当前密码不正确")
        new_username = payload.new_username.strip()
        if not validate_username(new_username):
            raise HTTPException(status_code=400, detail=USERNAME_RULE_TEXT)
        if new_username == auth["username"]:
            raise HTTPException(status_code=400, detail="新用户名不能与当前用户名相同")
        updated = database.update_web_username(new_username, _now_iso())
        response = JSONResponse(content={"ok": True, "username": updated["username"]})
        set_session_cookie(response, updated)
        return response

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
    def root_redirect() -> RedirectResponse:
        return RedirectResponse(url="/dashboard", status_code=307)

    @app.get("/dashboard")
    @app.get("/reviews")
    @app.get("/items")
    @app.get("/settings")
    @app.get("/login")
    def spa_view() -> FileResponse:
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
