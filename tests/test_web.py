"""Web 审核界面测试：登录认证、审核 API、Dry Run/正式归档、后台线程与配置校验。"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.analyzer import Analyzer, ProbeResult
from app.database import ItemStatus
from app.scanner import Scanner
from app.web import (
    SESSION_COOKIE,
    WebConfigError,
    WebSettings,
    create_app,
    create_session_token,
    load_web_settings_from_env,
    verify_session_token,
)

STABLE = 300


def _write(path: Path, content: bytes = b"video-data") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _probe_ok(path: Path) -> ProbeResult:
    return ProbeResult(True, "h264", None)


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


def _make_app(env, *, dry_run=None, start_worker=False):
    config = env.config
    if dry_run is not None:
        config = replace(config, general=replace(config.general, dry_run=dry_run))
    settings = WebSettings(
        username="admin", password="secret-pass", secret_key="unit-test-secret-key"
    )
    return create_app(
        config=config,
        rules=env.rules,
        database=env.database,
        settings=settings,
        start_worker=start_worker,
    )


def _login(client: TestClient) -> None:
    response = client.post("/api/login", json={"username": "admin", "password": "secret-pass"})
    assert response.status_code == 200
    assert response.json()["username"] == "admin"


def test_web_settings_from_env_validation():
    with pytest.raises(WebConfigError, match="WEBUI_PASSWORD"):
        load_web_settings_from_env({})
    with pytest.raises(WebConfigError, match="WEBUI_USERNAME"):
        load_web_settings_from_env({"WEBUI_USERNAME": "  ", "WEBUI_PASSWORD": "x"})
    with pytest.raises(WebConfigError, match="WEBUI_PORT"):
        load_web_settings_from_env({"WEBUI_PASSWORD": "x", "WEBUI_PORT": "abc"})
    with pytest.raises(WebConfigError, match="WEBUI_PORT"):
        load_web_settings_from_env({"WEBUI_PASSWORD": "x", "WEBUI_PORT": "70000"})

    settings = load_web_settings_from_env(
        {
            "WEBUI_USERNAME": "fishme",
            "WEBUI_PASSWORD": "pass123",
            "WEBUI_HOST": "127.0.0.1",
            "WEBUI_PORT": "9090",
            "WEBUI_SESSION_HOURS": "6",
            "WEBUI_COOKIE_SECURE": "true",
        }
    )
    assert settings.username == "fishme"
    assert settings.password == "pass123"
    assert settings.secret_key
    assert settings.host == "127.0.0.1"
    assert settings.port == 9090
    assert settings.session_hours == 6
    assert settings.cookie_secure is True


def test_session_token_sign_expiry_and_tamper():
    token = create_session_token("admin", "key", now=1000.0, session_hours=12)
    assert verify_session_token(token, "key", now=1100.0) == "admin"
    assert verify_session_token(token, "key", now=1000.0 + 12 * 3600 + 1) is None
    assert verify_session_token(token, "wrong-key", now=1100.0) is None
    payload, _, signature = token.rpartition(".")
    tampered = payload + "." + ("0" * len(signature))
    assert verify_session_token(tampered, "key", now=1100.0) is None
    assert verify_session_token("garbage", "key", now=1100.0) is None
    assert verify_session_token(None, "key", now=1100.0) is None


def test_static_ui_and_unauthenticated_access(env):
    app = _make_app(env)
    client = TestClient(app)

    redirect = client.get("/", follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers["location"] == "/dashboard"

    index = client.get("/dashboard")
    assert index.status_code == 200
    html = index.text
    assert "Media Auto Organizer" in html
    assert 'name="viewport"' in html
    assert "/static/app.js" in html
    assert "/static/styles.css" in html
    assert 'id="login-remember"' in html
    assert "保持登录" in html
    assert 'id="forgot-password-btn"' in html
    assert 'id="forgot-password-panel"' in html
    assert "web-reset-password" in html

    for route in ("/reviews", "/items", "/settings", "/login"):
        page = client.get(route)
        assert page.status_code == 200
        assert "Media Auto Organizer" in page.text
        assert 'id="app-view"' in page.text
    assert client.get("/api/does-not-exist").status_code == 404

    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert css.headers.get("cache-control") == "no-cache"
    assert "@media" in css.text
    assert "prefers-color-scheme" in css.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert js.headers.get("cache-control") == "no-cache"
    assert "/api/login" in js.text
    assert "无法连接服务" in js.text
    assert "enhancePasswordInputs" in js.text
    assert "password-toggle" in js.text
    assert "显示密码" in js.text
    assert "隐藏密码" in js.text
    assert "pushState" in js.text
    assert "popstate" in js.text
    assert "buildUrl" in js.text
    assert "/dashboard" in js.text
    assert "/login" in js.text
    assert "normalizeNext" in js.text
    assert "SETTINGS_TABS" in js.text
    assert "data-settings-tab" in js.text
    assert "识别与规则" in js.text
    assert "data-feature-body" in js.text
    assert "feature-card" in js.text
    assert "data-feature-toggle" in js.text
    assert "syncFeatureVisibility" in js.text
    assert "预览并应用" in js.text
    assert "加分项" in js.text
    assert "当前仅支持" in js.text
    assert "噪声/标签词" in js.text
    assert "cat3_noise_words" in js.text
    assert "weight-preset" in js.text
    assert "快捷测试" not in js.text
    assert "quick-test-name" in js.text
    assert "正在查询 TMDB" in js.text
    assert "tmdb-access-token" in js.text
    assert "tmdb-save-btn" in js.text
    assert "tmdb-test-btn" in js.text
    assert "tmdb-language" in js.text
    assert "tmdb-timeout-seconds" in js.text
    assert "tmdb-cache-days" in js.text
    assert "tmdb-enabled" in js.text
    assert "initializeCollapsible" not in js.text
    assert "enhanceCollapsibleSections" in js.text
    assert "collapse-toggle" in js.text
    assert "data-default-collapsed" in js.text
    assert "section-head-title" in js.text
    assert "login-remember" in js.text
    assert "forgot-password-panel" in js.text
    assert "/api/settings/tmdb/test" in js.text
    assert "/api/settings/tmdb" in js.text
    assert "快速离线测试" not in js.text
    assert "quick-test-offline-btn" not in js.text
    assert "QUICK_TEST_DEBOUNCE_MS" in js.text
    assert "AbortController" in js.text
    assert "data-reset-group" in js.text
    assert "dual-disabled-warning" in js.text
    assert ".settings-tabs" in css.text
    assert ".rule-group" in css.text
    assert ".preview-row" in css.text
    assert ".weight-control" in css.text
    assert ".weight-details" in css.text
    assert ".feature-toggle" in css.text
    assert ".password-toggle" in css.text
    assert ".icon-eye-off" in css.text
    assert ".collapse-toggle" in css.text
    assert ".is-collapsed" in css.text
    assert ".section-head-title" in css.text
    assert ".forgot-password-panel" in css.text
    assert ".login-remember" in css.text

    assert client.get("/api/health").json() == {"status": "ok"}
    for path in ("/api/me", "/api/overview", "/api/reviews", "/api/items"):
        response = client.get(path)
        assert response.status_code == 401
        assert "未登录" in response.json()["detail"]


def test_login_cookie_tamper_and_logout(env):
    app = _make_app(env)
    client = TestClient(app)

    assert client.post("/api/login", json={"username": "admin", "password": "bad"}).status_code == 401
    assert client.post("/api/login", json={"username": "root", "password": "secret-pass"}).status_code == 401

    _login(client)
    assert SESSION_COOKIE in client.cookies
    assert client.get("/api/me").json() == {"username": "admin"}

    overview = client.get("/api/overview")
    assert overview.status_code == 200
    assert overview.json()["dry_run"] is True
    assert overview.json()["pending_reviews"] == 0

    # 伪造 cookie
    client.cookies.set(SESSION_COOKIE, "tampered.token")
    assert client.get("/api/me").status_code == 401

    # 重新登录后登出
    client.cookies.clear()
    _login(client)
    logout = client.post("/api/logout")
    assert logout.status_code == 200
    assert client.get("/api/me").status_code == 401


def test_review_api_edit_and_approve_dry_run(env, clock):
    item, task, video = _prepare_review_item(env, clock)
    app = _make_app(env)
    client = TestClient(app)
    _login(client)

    overview = client.get("/api/overview").json()
    assert overview["pending_reviews"] == 1
    assert overview["total_items"] == 1

    listings = client.get("/api/reviews?status=PENDING").json()["items"]
    assert len(listings) == 1
    assert listings[0]["id"] == task["id"]
    assert listings[0]["item_source_path"] == item["source_path"]

    detail_response = client.get(f"/api/reviews/{task['id']}")
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["task"]["id"] == task["id"]
    assert detail["item"]["chinese_title"] == "愛神"
    assert len(detail["files"]) == 1

    items = client.get("/api/items?status=REVIEW_REQUIRED").json()
    assert len(items["items"]) == 1
    assert items["counts"]["REVIEW_REQUIRED"] == 1

    assert client.patch(f"/api/reviews/{task['id']}", json={}).status_code == 400

    edit = client.patch(f"/api/reviews/{task['id']}", json={"year": 2006})
    assert edit.status_code == 200
    updated = edit.json()["item"]
    assert updated["year"] == 2006
    assert updated["cleaned_title"] == "愛神 (2006)"
    assert edit.json()["detail"]["task"]["suggested_title"] == "愛神 (2006)"

    bad_edit = client.patch(f"/api/reviews/{task['id']}", json={"year": 9999})
    assert bad_edit.status_code == 400
    assert "年份超出范围" in bad_edit.json()["detail"]

    approve = client.post(f"/api/reviews/{task['id']}/approve")
    assert approve.status_code == 200
    result = approve.json()
    assert result["item_status"] == ItemStatus.DRY_RUN.value
    assert result["summary"]["dry_run"] is True
    assert result["summary"]["dry_run_planned"] == 1
    assert result["task"]["status"] == "APPROVED"
    assert video.exists()
    assert not (env.cat3 / "愛神 (2006)").exists()

    # 已处理任务不能重复操作
    again = client.post(f"/api/reviews/{task['id']}/approve")
    assert again.status_code == 400
    assert "已处理" in again.json()["detail"]


def test_review_api_approve_archives_when_dry_run_false(env, clock):
    item, task, _video = _prepare_review_item(env, clock)
    app = _make_app(env, dry_run=False)
    client = TestClient(app)
    _login(client)

    assert client.patch(f"/api/reviews/{task['id']}", json={"year": 2006}).status_code == 200
    approve = client.post(f"/api/reviews/{task['id']}/approve")
    assert approve.status_code == 200
    result = approve.json()
    assert result["item_status"] == ItemStatus.ARCHIVED.value
    assert result["summary"]["archived"] == 1
    target = env.cat3 / "愛神 (2006)" / "愛神 (2006).mp4"
    assert target.read_bytes() == b"video-data"
    assert not (env.download / "eros").exists()


def test_review_api_reject_flow(env, clock):
    item, task, _video = _prepare_review_item(env, clock)
    client = TestClient(_make_app(env))
    _login(client)

    reject = client.post(
        f"/api/reviews/{task['id']}/reject", json={"reason": "不需要"}
    )
    assert reject.status_code == 200
    assert reject.json()["task"]["status"] == "REJECTED"
    updated = env.database.get_item(item["id"])
    assert updated["status"] == ItemStatus.REVIEW_REQUIRED.value
    assert "人工审核已拒绝" in updated["error_message"]

    again = client.post(f"/api/reviews/{task['id']}/approve")
    assert again.status_code == 400
    assert "已处理" in again.json()["detail"]


def test_background_worker_runs_and_stops(env):
    _write(env.download / "SSNI-378-UC.mp4", b"video-data")
    app = _make_app(env, start_worker=True)
    with TestClient(app) as client:
        deadline = time.time() + 3
        item = None
        while time.time() < deadline:
            item = env.database.get_item_by_source_path(str(env.download / "SSNI-378-UC.mp4"))
            if item is not None:
                break
            time.sleep(0.05)
        assert item is not None
        assert item["status"] == ItemStatus.STABILIZING.value
    assert app.state.stop_event.is_set()
    assert (Path(env.config.paths.logs) / "organizer.log").exists()


def test_settings_endpoint_and_password_change(env):
    app = _make_app(env)
    client_a = TestClient(app)
    client_b = TestClient(app)
    _login(client_a)
    _login(client_b)

    settings = client_a.get("/api/settings")
    assert settings.status_code == 200
    data = settings.json()
    assert data["username"] == "admin"
    assert data["dry_run"] is True
    assert data["config_dry_run"] is True
    assert data["download_writable"] is True
    assert data["min_password_length"] == 8

    bad_current = client_a.post(
        "/api/account/password",
        json={"current_password": "wrong", "new_password": "new-secret-123"},
    )
    assert bad_current.status_code == 400
    assert "当前密码不正确" in bad_current.json()["detail"]

    too_short = client_a.post(
        "/api/account/password",
        json={"current_password": "secret-pass", "new_password": "short"},
    )
    assert too_short.status_code == 400
    assert "至少需要" in too_short.json()["detail"]

    same_password = client_a.post(
        "/api/account/password",
        json={"current_password": "secret-pass", "new_password": "secret-pass"},
    )
    assert same_password.status_code == 400
    assert "不能与当前密码相同" in same_password.json()["detail"]

    changed = client_a.post(
        "/api/account/password",
        json={"current_password": "secret-pass", "new_password": "new-secret-123"},
    )
    assert changed.status_code == 200
    assert changed.json()["ok"] is True
    # 当前客户端拿到新会话 Cookie，仍然有效
    assert client_a.get("/api/me").status_code == 200
    # 其他已登录会话立即失效
    assert client_b.get("/api/me").status_code == 401

    # 密码以 PBKDF2 哈希存储，不保存明文
    auth = env.database.get_web_auth()
    assert auth["password_hash"].startswith("pbkdf2_sha256$")
    assert "new-secret-123" not in auth["password_hash"]
    assert "secret-pass" not in auth["password_hash"]
    assert auth["session_version"] == 2

    # 旧密码失效、新密码可登录
    old_login = TestClient(app).post(
        "/api/login", json={"username": "admin", "password": "secret-pass"}
    )
    assert old_login.status_code == 401
    new_login = TestClient(app).post(
        "/api/login", json={"username": "admin", "password": "new-secret-123"}
    )
    assert new_login.status_code == 200

    # 重建应用后仍以数据库密码为准（环境变量只负责首次初始化）
    app2 = _make_app(env)
    client2 = TestClient(app2)
    assert (
        client2.post(
            "/api/login", json={"username": "admin", "password": "secret-pass"}
        ).status_code
        == 401
    )
    assert (
        client2.post(
            "/api/login", json={"username": "admin", "password": "new-secret-123"}
        ).status_code
        == 200
    )


def test_change_username_persists_and_invalidates_sessions(env):
    app = _make_app(env)
    client_a = TestClient(app)
    client_b = TestClient(app)
    _login(client_a)
    _login(client_b)

    wrong_password = client_a.post(
        "/api/account/username",
        json={"new_username": "new_admin", "current_password": "wrong"},
    )
    assert wrong_password.status_code == 400
    assert "当前密码不正确" in wrong_password.json()["detail"]

    too_short = client_a.post(
        "/api/account/username",
        json={"new_username": "ab", "current_password": "secret-pass"},
    )
    assert too_short.status_code == 400
    assert "用户名需为" in too_short.json()["detail"]

    invalid_chars = client_a.post(
        "/api/account/username",
        json={"new_username": "bad name!", "current_password": "secret-pass"},
    )
    assert invalid_chars.status_code == 400

    same_name = client_a.post(
        "/api/account/username",
        json={"new_username": "admin", "current_password": "secret-pass"},
    )
    assert same_name.status_code == 400
    assert "不能与当前用户名相同" in same_name.json()["detail"]

    changed = client_a.post(
        "/api/account/username",
        json={"new_username": "new_admin", "current_password": "secret-pass"},
    )
    assert changed.status_code == 200
    assert changed.json()["username"] == "new_admin"

    assert client_a.get("/api/me").json() == {"username": "new_admin"}
    assert client_b.get("/api/me").status_code == 401

    auth = env.database.get_web_auth()
    assert auth["username"] == "new_admin"
    assert auth["session_version"] == 2

    # 旧用户名失效、新用户名可登录
    assert (
        TestClient(app)
        .post("/api/login", json={"username": "admin", "password": "secret-pass"})
        .status_code
        == 401
    )
    assert (
        TestClient(app)
        .post("/api/login", json={"username": "new_admin", "password": "secret-pass"})
        .status_code
        == 200
    )

    # 重建应用后以数据库用户名/密码为准（环境变量仅首次初始化）
    app2 = _make_app(env)
    assert (
        TestClient(app2)
        .post("/api/login", json={"username": "admin", "password": "secret-pass"})
        .status_code
        == 401
    )
    client2 = TestClient(app2)
    assert (
        client2.post(
            "/api/login", json={"username": "new_admin", "password": "secret-pass"}
        ).status_code
        == 200
    )
    assert client2.get("/api/settings").json()["username"] == "new_admin"


def test_settings_endpoint_exposes_runtime_items_paths_and_rules_info(env):
    app = _make_app(env)
    client = TestClient(app)
    _login(client)

    data = client.get("/api/settings").json()
    items = {item["key"]: item for item in data["config_items"]}
    assert {
        "scan_interval_seconds",
        "scan_stable_seconds",
        "ffprobe_timeout_seconds",
        "ignore_hidden",
        "auto_archive_threshold",
        "jav_enabled",
        "cat3_enabled",
        "video_extensions",
        "ignore_extensions",
        "cat3_noise_words",
    } <= set(items)
    assert items["scan_interval_seconds"]["value"] == env.config.scan.interval_seconds
    assert items["scan_interval_seconds"]["type"] == "int"
    assert items["video_extensions"]["type"] == "list"
    assert items["video_extensions"]["value"] == sorted(env.rules.video_extensions)
    assert items["scan_stable_seconds"]["override"] is False

    paths = {entry["label"]: entry for entry in data["paths"]}
    assert len(paths) >= 5
    assert any(entry["container"] == env.config.paths.download for entry in data["paths"])
    assert any(entry["env_var"] == "DOWNLOADS_DIR" for entry in data["paths"])
    assert "rules.yaml" in data["rules_info"]["note"]
    assert data["rules_info"]["container_file"].endswith("rules.yaml")


def test_settings_runtime_update_validation_reset_and_persistence(env):
    app = _make_app(env)
    client = TestClient(app)
    _login(client)

    update = client.post(
        "/api/settings/runtime",
        json={
            "settings": {
                "scan_interval_seconds": 30,
                "scan_stable_seconds": 45,
                "auto_archive_threshold": 0.9,
                "jav_enabled": False,
                "video_extensions": ["mp4", ".mkv"],
                "ignore_extensions": [".part", ".custom"],
                "cat3_noise_words": ["CustomTag"],
            }
        },
    )
    assert update.status_code == 200
    updated_items = {item["key"]: item for item in update.json()["config_items"]}
    assert updated_items["scan_interval_seconds"]["value"] == 30
    assert updated_items["scan_interval_seconds"]["override"] is True
    assert updated_items["scan_stable_seconds"]["value"] == 45
    assert updated_items["auto_archive_threshold"]["value"] == 0.9
    assert updated_items["jav_enabled"]["value"] is False
    assert updated_items["video_extensions"]["value"] == ["mp4", "mkv"]
    assert updated_items["cat3_noise_words"]["value"] == ["CustomTag"]
    assert env.database.get_setting("scan_stable_seconds") == "45"
    assert env.database.get_setting("jav_enabled") == "false"

    # 重建应用后覆盖仍保留
    app2 = _make_app(env)
    client2 = TestClient(app2)
    _login(client2)
    persisted = {
        item["key"]: item for item in client2.get("/api/settings").json()["config_items"]
    }
    assert persisted["scan_interval_seconds"]["value"] == 30
    assert persisted["scan_interval_seconds"]["override"] is True

    bad_range = client2.post(
        "/api/settings/runtime", json={"settings": {"scan_stable_seconds": 0}}
    )
    assert bad_range.status_code == 400
    assert "超出范围" in bad_range.json()["detail"]

    bad_empty = client2.post(
        "/api/settings/runtime", json={"settings": {"video_extensions": []}}
    )
    assert bad_empty.status_code == 400
    assert "不能为空" in bad_empty.json()["detail"]

    bad_key = client2.post(
        "/api/settings/runtime", json={"settings": {"unknown_key": 1}}
    )
    assert bad_key.status_code == 400
    assert "未知的设置项" in bad_key.json()["detail"]

    reset = client2.post("/api/settings/runtime/reset")
    assert reset.status_code == 200
    reset_items = {item["key"]: item for item in reset.json()["config_items"]}
    assert reset_items["scan_interval_seconds"]["value"] == env.config.scan.interval_seconds
    assert reset_items["scan_interval_seconds"]["override"] is False
    assert env.database.get_setting("scan_stable_seconds") is None
    # 不影响 dry_run 等其他运行时设置
    client2.post("/api/settings/dry-run", json={"dry_run": False})
    client2.post("/api/settings/runtime/reset")
    assert env.database.get_setting("dry_run") == "false"


def test_recognition_preview_and_advanced_rules_apply_reset(env):
    from copy import deepcopy

    app = _make_app(env)
    client = TestClient(app)
    _login(client)

    settings = client.get("/api/settings").json()
    advanced = settings["advanced_rules"]
    assert set(advanced) == {"naming", "jav", "cat3", "scan"}
    assert settings["advanced_defaults"]["naming"]["cat3_chinese"] == env.rules.naming.cat3_chinese
    assert advanced["naming"]["cat3_chinese"] == env.rules.naming.cat3_chinese
    assert set(advanced["jav"]["weights"]) == set(env.rules.jav.weights)

    draft = deepcopy(advanced)
    draft["naming"]["cat3_chinese"] = "{title} [{year}]"
    draft["naming"]["cat3_english"] = "{title} [{year}]"
    draft_settings = {"cat3_noise_words": ["PreviewTag"]}

    preview = client.post(
        "/api/settings/recognition/preview",
        json={
            "settings": draft_settings,
            "advanced_rules": draft,
            "samples": ["戏梦巴黎.2003.mkv", "SSNI-378-UC.mp4", "bad/path/Other.2001.mkv"],
        },
    )
    assert preview.status_code == 200
    payload = preview.json()
    assert payload["samples"] == ["戏梦巴黎.2003.mkv", "SSNI-378-UC.mp4", "Other.2001.mkv"]
    comparison = {row["name"]: row for row in payload["comparison"]}
    assert comparison["戏梦巴黎.2003.mkv"]["changed"] is True
    assert comparison["戏梦巴黎.2003.mkv"]["before"]["suggested_name"] == "戏梦巴黎 (2003)"
    assert comparison["戏梦巴黎.2003.mkv"]["after"]["suggested_name"] == "戏梦巴黎 [2003]"
    assert comparison["SSNI-378-UC.mp4"]["changed"] is False
    assert payload["changed_count"] == 2
    # 预览不写库
    assert env.database.get_setting("advanced_rules") is None
    assert env.database.get_setting("cat3_noise_words") is None

    default_preview = client.post(
        "/api/settings/recognition/preview", json={"settings": {}, "advanced_rules": draft}
    )
    assert default_preview.status_code == 200
    assert len(default_preview.json()["samples"]) <= 4
    assert any("戏梦巴黎" in name for name in default_preview.json()["samples"])

    empty_samples = client.post(
        "/api/settings/recognition/preview",
        json={"settings": {}, "advanced_rules": draft, "samples": []},
    )
    assert empty_samples.status_code == 400
    assert "至少" in empty_samples.json()["detail"]

    bad_regex = deepcopy(draft)
    bad_regex["jav"]["pattern"] = "("
    bad = client.post(
        "/api/settings/recognition/preview",
        json={"settings": {}, "advanced_rules": bad_regex},
    )
    assert bad.status_code == 400

    missing_weight = deepcopy(draft)
    missing_weight["jav"]["weights"] = {"base": 0.5}
    bad_weight = client.post(
        "/api/settings/recognition/preview",
        json={"settings": {}, "advanced_rules": missing_weight},
    )
    assert bad_weight.status_code == 400

    # 应用校验失败的草稿不应写入任何设置
    applied_bad = client.post(
        "/api/settings/recognition/apply",
        json={"settings": draft_settings, "advanced_rules": bad_regex},
    )
    assert applied_bad.status_code == 400
    assert env.database.get_setting("advanced_rules") is None
    assert env.database.get_setting("cat3_noise_words") is None

    applied = client.post(
        "/api/settings/recognition/apply",
        json={
            "settings": draft_settings,
            "advanced_rules": draft,
            "preview_samples": ["戏梦巴黎.2003.mkv"],
        },
    )
    assert applied.status_code == 200
    result = applied.json()
    assert result["ok"] is True
    assert result["advanced_rules"]["naming"]["cat3_chinese"] == "{title} [{year}]"
    assert env.database.get_setting("advanced_rules") is not None
    assert "PreviewTag" in env.database.get_setting("cat3_noise_words")
    logs = [
        log
        for log in env.database.list_operation_logs()
        if log["operation"] == "RECOGNITION_RULES_APPLY"
    ]
    assert logs
    assert "样本 1 个" in logs[-1]["result"]
    assert "变化 1 个" in logs[-1]["result"]
    assert "戏梦巴黎.2003.mkv" in logs[-1]["result"]

    # 再次读取设置反映最新高级规则与基础列表
    refreshed = client.get("/api/settings").json()
    assert refreshed["advanced_rules"]["naming"]["cat3_chinese"] == "{title} [{year}]"
    items = {item["key"]: item for item in refreshed["config_items"]}
    assert "PreviewTag" in items["cat3_noise_words"]["value"]
    assert items["cat3_noise_words"]["override"] is True

    # 恢复高级默认只清除高级规则，不影响基础列表设置
    reset_advanced = client.post("/api/settings/advanced/reset")
    assert reset_advanced.status_code == 200
    assert reset_advanced.json()["advanced_rules"]["naming"]["cat3_chinese"] == env.rules.naming.cat3_chinese
    assert env.database.get_setting("advanced_rules") is None
    assert "PreviewTag" in env.database.get_setting("cat3_noise_words")


def test_tmdb_settings_webui_save_clear_and_preview_uses_credentials(env, monkeypatch):
    monkeypatch.delenv("TMDB_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    monkeypatch.delenv("TMDB_ENABLED", raising=False)
    app = _make_app(env)
    client = TestClient(app)
    _login(client)

    initial = client.get("/api/settings").json()
    assert initial["tmdb"]["configured"] is False
    assert initial["tmdb"]["source"] == "none"

    secret_token = "tmdb-secret-token-value"
    saved = client.post("/api/settings/tmdb", json={"access_token": secret_token})
    assert saved.status_code == 200
    saved_text = saved.text
    assert secret_token not in saved_text
    body = saved.json()
    assert body["ok"] is True
    assert body["tmdb"]["configured"] is True
    assert body["tmdb"]["enabled"] is True
    assert body["tmdb"]["source"] == "web"
    assert body["tmdb"]["web_access_token_configured"] is True
    assert body["tmdb"]["web_api_key_configured"] is False

    settings_after = client.get("/api/settings")
    assert secret_token not in settings_after.text
    assert settings_after.json()["tmdb"]["access_token_configured"] is True
    logs = env.database.list_operation_logs()
    assert any(log["operation"] == "TMDB_SETTINGS_CHANGE" for log in logs)
    assert all(secret_token not in (log.get("result") or "") for log in logs)
    assert env.database.get_setting("tmdb_access_token") == secret_token

    # 保存后预览立即使用新的 TMDB 凭据（通过 fake enrich 验证）
    calls: list[str] = []

    def fake_enrich(tmdb_client, name, cfg, rls, classification):
        calls.append(name)
        return classification

    monkeypatch.setattr("app.web.enrich_with_tmdb", fake_enrich)
    sample = "天蝎座之夜3ScorpioNights3（2022）高清中字98堂特供版.mp4"
    preview = client.post(
        "/api/settings/recognition/preview",
        json={"settings": {}, "advanced_rules": None, "samples": [sample]},
    )
    assert preview.status_code == 200
    assert len(calls) == 2  # 当前规则 + 草稿规则各一次

    cleared = client.post("/api/settings/tmdb", json={"clear": True})
    assert cleared.status_code == 200
    assert cleared.json()["tmdb"]["configured"] is False
    assert cleared.json()["tmdb"]["source"] == "none"
    assert env.database.get_setting("tmdb_access_token") is None

    api_key_saved = client.post("/api/settings/tmdb", json={"api_key": "web-api-key"})
    assert api_key_saved.status_code == 200
    assert api_key_saved.json()["tmdb"]["web_api_key_configured"] is True
    assert api_key_saved.json()["tmdb"]["source"] == "web"

    params_saved = client.post(
        "/api/settings/tmdb",
        json={
            "language": "zh-TW",
            "timeout_seconds": 25,
            "cache_days": 7,
            "enabled": False,
        },
    )
    assert params_saved.status_code == 200
    tmdb = params_saved.json()["tmdb"]
    assert tmdb["language"] == "zh-TW"
    assert tmdb["timeout_seconds"] == 25
    assert tmdb["cache_days"] == 7
    assert tmdb["enabled"] is False
    assert tmdb["enabled_preference"] is False
    assert tmdb["configured"] is True
    assert env.database.get_setting("tmdb_timeout_seconds") == "25"
    assert env.database.get_setting("tmdb_cache_days") == "7"

    invalid_lang = client.post("/api/settings/tmdb", json={"language": "bad lang"})
    assert invalid_lang.status_code == 400
    invalid_timeout = client.post("/api/settings/tmdb", json={"timeout_seconds": 0})
    assert invalid_timeout.status_code == 400
    invalid_cache = client.post("/api/settings/tmdb", json={"cache_days": -1})
    assert invalid_cache.status_code == 400

    empty = client.post("/api/settings/tmdb", json={})
    assert empty.status_code == 200


def test_tmdb_settings_validation_is_atomic(env, monkeypatch):
    monkeypatch.delenv("TMDB_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    monkeypatch.delenv("TMDB_ENABLED", raising=False)
    app = _make_app(env)
    client = TestClient(app)
    _login(client)

    initial = client.post(
        "/api/settings/tmdb",
        json={
            "access_token": "old-token",
            "language": "en-US",
            "timeout_seconds": 15,
            "cache_days": 10,
        },
    )
    assert initial.status_code == 200
    assert env.database.get_setting("tmdb_access_token") == "old-token"
    assert env.database.get_setting("tmdb_language") == "en-US"

    bad_language = client.post(
        "/api/settings/tmdb",
        json={
            "access_token": "new-token",
            "language": "bad lang",
            "timeout_seconds": 30,
            "cache_days": 0,
        },
    )
    assert bad_language.status_code == 400
    assert env.database.get_setting("tmdb_access_token") == "old-token"
    assert env.database.get_setting("tmdb_language") == "en-US"
    assert env.database.get_setting("tmdb_timeout_seconds") == "15"
    assert env.database.get_setting("tmdb_cache_days") == "10"

    bad_timeout = client.post(
        "/api/settings/tmdb",
        json={
            "access_token": "new-token",
            "language": "zh-TW",
            "timeout_seconds": 61,
            "cache_days": 5,
        },
    )
    assert bad_timeout.status_code == 400
    assert env.database.get_setting("tmdb_access_token") == "old-token"
    assert env.database.get_setting("tmdb_language") == "en-US"
    assert env.database.get_setting("tmdb_cache_days") == "10"

    bad_cache = client.post(
        "/api/settings/tmdb",
        json={
            "access_token": "new-token",
            "timeout_seconds": 30,
            "cache_days": 3651,
        },
    )
    assert bad_cache.status_code == 400
    assert env.database.get_setting("tmdb_access_token") == "old-token"
    assert env.database.get_setting("tmdb_timeout_seconds") == "15"

    valid = client.post(
        "/api/settings/tmdb",
        json={
            "access_token": "new-token",
            "language": "zh-TW",
            "timeout_seconds": 30,
            "cache_days": 0,
        },
    )
    assert valid.status_code == 200
    assert env.database.get_setting("tmdb_access_token") == "new-token"
    assert env.database.get_setting("tmdb_language") == "zh-TW"
    assert env.database.get_setting("tmdb_timeout_seconds") == "30"
    assert env.database.get_setting("tmdb_cache_days") == "0"


def test_login_remember_me_sets_longer_session_cookie(env):
    app = _make_app(env)
    remembered = TestClient(app)
    response = remembered.post(
        "/api/login",
        json={"username": "admin", "password": "secret-pass", "remember": True},
    )
    assert response.status_code == 200
    assert response.json()["remember"] is True
    assert "Max-Age=2592000" in response.headers.get("set-cookie", "")
    assert remembered.get("/api/me").status_code == 200

    normal = TestClient(app)
    response2 = normal.post(
        "/api/login",
        json={"username": "admin", "password": "secret-pass", "remember": False},
    )
    assert response2.status_code == 200
    assert "Max-Age=43200" in response2.headers.get("set-cookie", "")


def test_web_reset_password_cli(env, capsys):
    app = _make_app(env)
    client = TestClient(app)
    _login(client)
    assert client.get("/api/me").status_code == 200

    rc = cli.main(
        [
            "web-reset-password",
            "--config",
            str(env.config_path),
            "--rules",
            str(env.rules_path),
            "--password",
            "new-pass-123",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "密码已重置" in out
    assert "new-pass-123" not in out
    assert client.get("/api/me").status_code == 401

    old_login = TestClient(app).post(
        "/api/login", json={"username": "admin", "password": "secret-pass"}
    )
    assert old_login.status_code == 401
    new_login = TestClient(app).post(
        "/api/login", json={"username": "admin", "password": "new-pass-123"}
    )
    assert new_login.status_code == 200
    logs = env.database.list_operation_logs()
    assert any(log["operation"] == "WEB_PASSWORD_RESET" for log in logs)

    rc = cli.main(
        [
            "web-reset-password",
            "--config",
            str(env.config_path),
            "--rules",
            str(env.rules_path),
            "--username",
            "operator",
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["username"] == "operator"
    generated = payload["generated_password"]
    assert isinstance(generated, str) and len(generated) >= 8
    assert TestClient(app).post(
        "/api/login", json={"username": "operator", "password": generated}
    ).status_code == 200

    rc = cli.main(
        [
            "web-reset-password",
            "--config",
            str(env.config_path),
            "--rules",
            str(env.rules_path),
            "--password",
            "short",
        ]
    )
    assert rc == 2
    assert "至少" in capsys.readouterr().err


def test_tmdb_credentials_test_endpoint(env, monkeypatch):
    monkeypatch.delenv("TMDB_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    monkeypatch.delenv("TMDB_ENABLED", raising=False)
    app = _make_app(env)
    client = TestClient(app)
    _login(client)

    no_creds = client.post("/api/settings/tmdb/test", json={})
    assert no_creds.status_code == 200
    assert no_creds.json()["ok"] is False

    saved = client.post("/api/settings/tmdb", json={"api_key": "test-key"})
    assert saved.status_code == 200

    seen: list[object] = []

    def fake_check(settings):
        seen.append(settings.api_key)
        return {"ok": True, "message": "TMDB 凭据可用（鉴权成功）", "http_status": 200}

    monkeypatch.setattr("app.web.check_tmdb_credentials", fake_check)
    result = client.post("/api/settings/tmdb/test", json={})
    assert result.status_code == 200
    payload = result.json()
    assert payload["ok"] is True
    assert payload["source"] == "saved"
    assert "TMDB 凭据可用" in payload["message"]
    assert seen == ["test-key"]
    assert "test-key" not in result.text
    logs = env.database.list_operation_logs()
    assert any(log["operation"] == "TMDB_CREDENTIAL_TEST" for log in logs)

    unsaved = client.post("/api/settings/tmdb/test", json={"access_token": "draft-token"})
    assert unsaved.status_code == 200
    assert unsaved.json()["source"] == "input"
    assert "draft-token" not in unsaved.text


def test_toggle_dry_run_mode_override_and_approve_archives(env, clock):
    item, task, _video = _prepare_review_item(env, clock)
    app = _make_app(env)  # config.general.dry_run = True
    client = TestClient(app)
    _login(client)

    assert client.get("/api/settings").json()["dry_run"] is True
    assert client.get("/api/overview").json()["dry_run"] is True
    assert client.patch(f"/api/reviews/{task['id']}", json={"year": 2006}).status_code == 200

    toggle = client.post("/api/settings/dry-run", json={"dry_run": False})
    assert toggle.status_code == 200
    assert toggle.json()["dry_run"] is False
    assert client.get("/api/overview").json()["dry_run"] is False
    assert env.database.get_setting("dry_run") == "false"

    # 即使 config 仍是 dry_run: true，运行时覆盖使审核通过后真实归档
    approve = client.post(f"/api/reviews/{task['id']}/approve")
    assert approve.status_code == 200
    result = approve.json()
    assert result["item_status"] == ItemStatus.ARCHIVED.value
    assert result["summary"]["dry_run"] is False
    assert result["summary"]["archived"] == 1
    assert (env.cat3 / "愛神 (2006)" / "愛神 (2006).mp4").is_file()

    # 重建应用后覆盖设置仍保留
    app2 = _make_app(env)
    client2 = TestClient(app2)
    _login(client2)
    assert client2.get("/api/settings").json()["dry_run"] is False

    # 切回 Dry Run
    back = client2.post("/api/settings/dry-run", json={"dry_run": True})
    assert back.status_code == 200
    assert back.json()["dry_run"] is True
    assert client2.get("/api/overview").json()["dry_run"] is True


def test_toggle_formal_mode_rejected_when_downloads_not_writable(env):
    config = replace(
        env.config,
        paths=replace(env.config.paths, download=str(env.root / "missing-downloads")),
    )
    app = create_app(
        config=config,
        rules=env.rules,
        database=env.database,
        settings=WebSettings(
            username="admin", password="secret-pass", secret_key="unit-test-secret-key"
        ),
    )
    client = TestClient(app)
    _login(client)

    settings = client.get("/api/settings").json()
    assert settings["download_writable"] is False
    assert settings["dry_run"] is True

    response = client.post("/api/settings/dry-run", json={"dry_run": False})
    assert response.status_code == 400
    assert "下载目录不可写" in response.json()["detail"]
    assert env.database.get_setting("dry_run") is None
    assert client.get("/api/overview").json()["dry_run"] is True
