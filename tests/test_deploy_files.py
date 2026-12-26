"""Phase 5 部署文件静态检查（仅读取仓库内文本，不需要 Docker daemon）。"""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_dockerfile_best_practices():
    text = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in text
    assert "ffmpeg" in text
    assert "USER 1000:1001" in text
    assert "chmod -R a+rX /app" in text
    assert "EXPOSE 8080" in text
    assert "privileged" not in text.lower()
    assert "app.web" in text
    assert "/app/config/config.yaml" in text
    assert "/app/config/rules.yaml" in text


def test_dockerignore_excludes_dev_artifacts():
    lines = {
        line.strip()
        for line in (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert {".git", ".venv", "__pycache__", "tests", "logs"} <= lines


def test_deploy_guide_covers_required_topics():
    text = (PROJECT_ROOT / "DEPLOY.md").read_text(encoding="utf-8")
    for keyword in (
        "/vol1/1000/docker/compose/media-organizer",
        "/vol1/1000/docker/appdata/media-organizer",
        "docker compose config",
        "docker compose pull",
        "ghcr.io/314432150/media-auto-organizer",
        ".github/workflows/docker.yml",
        "docker compose up -d",
        "dry_run",
        "DOWNLOADS_MODE",
        "review list",
        "organizer.log",
        "Web 审核界面",
        "WEBUI_PASSWORD",
        "WEBUI_HOST_PORT",
        "TMDB 元数据辅助",
        "web-reset-password",
        "保持登录",
        "忘记密码",
    ):
        assert keyword in text


def test_github_actions_publishes_remote_image_on_push():
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "docker.yml").read_text(
        encoding="utf-8"
    )
    assert "name: Test and Publish Docker Image" in workflow
    assert "push:" in workflow
    assert "main" in workflow
    assert "workflow_dispatch" in workflow
    assert "ghcr.io/314432150/media-auto-organizer" in workflow
    assert "packages: write" in workflow
    assert "docker/build-push-action" in workflow
    assert "pytest" in workflow
