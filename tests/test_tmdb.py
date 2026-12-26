"""TMDB 元数据辅助测试：凭据、请求、缓存与 CAT3 校正（全部使用本地 mock）。"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
from dataclasses import dataclass

from app.analyzer import Analyzer, ProbeResult
from app.metadata.tmdb import (
    TMDB_ACCESS_TOKEN_SETTING,
    TMDB_API_KEY_SETTING,
    TmdbClient,
    TmdbMovie,
    TmdbSettings,
    check_tmdb_credentials,
    enrich_with_tmdb,
    load_tmdb_settings,
    load_tmdb_settings_from_env,
    tmdb_status,
)
from app.recognizers.classifier import classify


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def close(self) -> None:
        return None


def _response(title="天蝎座之夜3", original_title="Scorpio Nights 3", year=2022):
    return {
        "results": [
            {
                "id": 123,
                "title": title,
                "original_title": original_title,
                "release_date": f"{year}-05-01",
                "popularity": 12.5,
                "vote_count": 88,
                "original_language": "zh",
            }
        ]
    }


def _probe_ok(path):
    return ProbeResult(True, "h264", None)


def test_tmdb_settings_from_env():
    settings = load_tmdb_settings_from_env(
        {"TMDB_ACCESS_TOKEN": "token-1", "TMDB_API_KEY": "key-1"}
    )
    assert settings.enabled is True
    assert settings.configured is True
    assert settings.access_token == "token-1"
    assert settings.api_key == "key-1"
    assert settings.language == "zh-CN"

    key_only = load_tmdb_settings_from_env({"TMDB_API_KEY": "key-1"})
    assert key_only.enabled is True
    assert key_only.configured is True

    disabled = load_tmdb_settings_from_env(
        {"TMDB_ACCESS_TOKEN": "token-1", "TMDB_ENABLED": "0"}
    )
    assert disabled.enabled is False

    missing = load_tmdb_settings_from_env({})
    assert missing.enabled is False
    assert missing.configured is False


def test_database_tmdb_credentials_override_env_and_fallback(env):
    env.database.set_setting(TMDB_API_KEY_SETTING, "web-key", "2026-01-01T00:00:00+00:00")
    settings = load_tmdb_settings(
        env.database, {"TMDB_ACCESS_TOKEN": "env-token", "TMDB_API_KEY": "env-key"}
    )
    # WebUI 保存了凭据时只使用 WebUI 凭据（避免被 .env 的 token 抢先）
    assert settings.enabled is True
    assert settings.access_token == ""
    assert settings.api_key == "web-key"

    status = tmdb_status(
        env.database, {"TMDB_ACCESS_TOKEN": "env-token", "TMDB_API_KEY": "env-key"}
    )
    assert status["source"] == "web"
    assert status["web_api_key_configured"] is True
    assert status["env_access_token_configured"] is True

    env.database.delete_settings([TMDB_API_KEY_SETTING])
    fallback = load_tmdb_settings(env.database, {"TMDB_ACCESS_TOKEN": "env-token"})
    assert fallback.enabled is True
    assert fallback.access_token == "env-token"
    assert fallback.api_key == ""


def test_check_tmdb_credentials_success_and_errors():
    class OkResponse:
        status = 200

        def read(self):
            return b"{}"

        def close(self):
            return None

    calls = []

    def ok_urlopen(request, timeout=None):
        calls.append(request)
        return OkResponse()

    token_result = check_tmdb_credentials(
        TmdbSettings(enabled=True, access_token="secret-token"), urlopen=ok_urlopen
    )
    assert token_result["ok"] is True
    assert "401" not in token_result["message"]
    assert token_result["message"] and "secret-token" not in token_result["message"]
    assert calls[0].full_url.endswith("/configuration")
    assert calls[0].get_header("Authorization") == "Bearer secret-token"

    key_result = check_tmdb_credentials(
        TmdbSettings(enabled=True, api_key="secret-key"), urlopen=ok_urlopen
    )
    assert key_result["ok"] is True
    assert "api_key=secret-key" in calls[1].full_url

    def unauthorized(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", None, None)

    bad = check_tmdb_credentials(
        TmdbSettings(enabled=True, access_token="bad-token"), urlopen=unauthorized
    )
    assert bad["ok"] is False
    assert "401" in bad["message"]
    assert "bad-token" not in bad["message"]

    def network_error(request, timeout=None):
        raise OSError("network down")

    offline = check_tmdb_credentials(
        TmdbSettings(enabled=True, api_key="secret-key"), urlopen=network_error
    )
    assert offline["ok"] is False
    assert "secret-key" not in offline["message"]

    missing = check_tmdb_credentials(TmdbSettings(enabled=False))
    assert missing["ok"] is False


def test_database_tmdb_parameters_and_enabled_toggle(env):
    env.database.set_setting(TMDB_API_KEY_SETTING, "web-key", "2026-01-01T00:00:00+00:00")
    env.database.set_setting("tmdb_language", "zh-TW", "2026-01-01T00:00:00+00:00")
    env.database.set_setting("tmdb_timeout_seconds", "25", "2026-01-01T00:00:00+00:00")
    env.database.set_setting("tmdb_cache_days", "7", "2026-01-01T00:00:00+00:00")
    env.database.set_setting("tmdb_enabled", "false", "2026-01-01T00:00:00+00:00")

    settings = load_tmdb_settings(env.database, {})
    assert settings.configured is True
    assert settings.enabled is False
    assert settings.language == "zh-TW"
    assert settings.timeout_seconds == 25
    assert settings.cache_days == 7
    status = tmdb_status(env.database, {})
    assert status["enabled"] is False
    assert status["enabled_preference"] is False
    assert status["timeout_seconds"] == 25
    assert status["cache_days"] == 7

    env.database.set_setting("tmdb_enabled", "true", "2026-01-01T00:00:00+00:00")
    settings2 = load_tmdb_settings(env.database, {})
    assert settings2.enabled is True
    assert tmdb_status(env.database, {})["enabled_preference"] is True


def test_tmdb_client_bearer_auth_parsing_and_cache(env):
    calls = []

    def urlopen(request, timeout=None):
        calls.append((request.full_url, dict(request.headers), timeout))
        return FakeResponse(_response())

    settings = TmdbSettings(enabled=True, access_token="token-1", cache_days=30)
    client = TmdbClient(settings, env.database, now=lambda: 1000.0, urlopen=urlopen)
    movies = client.search_movie("天蝎座之夜3", 2022)
    assert len(movies) == 1
    assert movies[0].title == "天蝎座之夜3"
    assert movies[0].original_title == "Scorpio Nights 3"
    assert movies[0].release_year == 2022
    assert movies[0].popularity == 12.5

    url, headers, timeout = calls[0]
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert query["query"] == ["天蝎座之夜3"]
    assert query["year"] == ["2022"]
    assert query["language"] == ["zh-CN"]
    assert "api_key" not in query
    assert headers.get("Authorization") == "Bearer token-1"
    assert timeout == 10

    # 第二次命中缓存，不再发起 HTTP 请求
    movies_again = client.search_movie("天蝎座之夜3", 2022)
    assert len(movies_again) == 1
    assert len(calls) == 1


def test_tmdb_client_api_key_and_failure(env):
    calls = []

    def urlopen(request, timeout=None):
        calls.append(request.full_url)
        return FakeResponse(_response())

    settings = TmdbSettings(enabled=True, api_key="key-1")
    client = TmdbClient(settings, env.database, urlopen=urlopen)
    assert len(client.search_movie("银饰", 2005)) == 1
    query = urllib.parse.parse_qs(urllib.parse.urlparse(calls[0]).query)
    assert query["api_key"] == ["key-1"]

    def failing_urlopen(request, timeout=None):
        raise TimeoutError("network down")

    broken = TmdbClient(settings, env.database, urlopen=failing_urlopen)
    assert broken.search_movie("另一部电影", 2006) == []


def test_enrich_with_tmdb_fixes_prefix_noise(env):
    name = "98堂特供版.天蝎座之夜3.ScorpioNights3.2022.mp4"
    baseline = classify(name, env.config, env.rules)
    assert baseline.media_type.value == "CAT3"
    assert baseline.suggested_name != "天蝎座之夜3 (2022)"

    class StubClient:
        settings = TmdbSettings(enabled=True, access_token="token")

        def search_movie(self, query, year=None):
            if query in ("ScorpioNights3", "天蝎座之夜3"):
                return [TmdbMovie(123, "天蝎座之夜3", "Scorpio Nights 3", 2022)]
            return []

    enriched = enrich_with_tmdb(StubClient(), name, env.config, env.rules, baseline)
    assert enriched.media_type.value == "CAT3"
    assert enriched.suggested_name == "天蝎座之夜3 (2022)"
    assert enriched.decision.value == "AUTO_CANDIDATE"
    assert enriched.confidence >= 0.85
    assert enriched.warnings == []
    assert any("TMDB 匹配" in item for item in enriched.result.evidence)


def test_enrich_with_tmdb_drops_tail_noise_and_keeps_english(env):
    name = "Silver.Ornaments.Uncut.2005.mp4"
    baseline = classify(name, env.config, env.rules)
    assert baseline.suggested_name == "Silver Ornaments Uncut (2005)"
    queried: list[tuple[str, int | None]] = []

    class StubClient:
        settings = TmdbSettings(enabled=True, access_token="token")

        def search_movie(self, query, year=None):
            queried.append((query, year))
            if query == "Silver Ornaments" and year == 2005:
                # 模拟 zh-CN 返回中文标题 + 英文原名
                return [TmdbMovie(456, "银饰", "Silver Ornaments", 2005)]
            return []

    enriched = enrich_with_tmdb(StubClient(), name, env.config, env.rules, baseline)
    assert ("Silver Ornaments", 2005) in queried
    assert enriched.suggested_name == "Silver Ornaments (2005)"
    assert enriched.result.english_title == "Silver Ornaments"
    assert enriched.result.chinese_title is None
    assert enriched.decision.value == "AUTO_CANDIDATE"


def test_tmdb_real_client_latin_query_uses_en_us_and_fixes_silver(env):
    calls: list[str] = []

    def urlopen(request, timeout=None):
        calls.append(request.full_url)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(request.full_url).query)
        if query.get("query") == ["Silver Ornaments"]:
            return FakeResponse(
                {
                    "results": [
                        {
                            "id": 456,
                            "title": "Silver Ornaments",
                            "original_title": "银饰",
                            "release_date": "2005-05-13",
                            "popularity": 5.0,
                            "vote_count": 10,
                            "original_language": "zh",
                        }
                    ]
                }
            )
        return FakeResponse({"results": []})

    client = TmdbClient(
        TmdbSettings(enabled=True, access_token="token", language="zh-CN"),
        env.database,
        urlopen=urlopen,
    )
    name = "Silver.Ornaments.Uncut.2005.mp4"
    baseline = classify(name, env.config, env.rules)
    assert baseline.suggested_name == "Silver Ornaments Uncut (2005)"

    enriched = enrich_with_tmdb(client, name, env.config, env.rules, baseline)
    assert enriched.suggested_name == "Silver Ornaments (2005)"
    assert enriched.result.chinese_title is None
    assert enriched.result.english_title == "Silver Ornaments"
    parsed_calls = [
        urllib.parse.parse_qs(urllib.parse.urlparse(url).query) for url in calls
    ]
    matched = [
        params
        for params in parsed_calls
        if params.get("query") == ["Silver Ornaments"]
    ]
    assert matched
    assert matched[0]["language"] == ["en-US"]
    assert matched[0]["year"] == ["2005"]


def test_enrich_with_tmdb_no_match_returns_original(env):
    name = "某电影.2020.mp4"
    baseline = classify(name, env.config, env.rules)

    class NoMatchClient:
        settings = TmdbSettings(enabled=True, access_token="token")

        def search_movie(self, query, year=None):
            return []

    enriched = enrich_with_tmdb(NoMatchClient(), name, env.config, env.rules, baseline)
    assert enriched is baseline


def test_analyzer_uses_tmdb_client(env):
    video = env.download / "98堂特供版.天蝎座之夜3.ScorpioNights3.2022.mp4"
    video.write_bytes(b"video")

    @dataclass
    class StubClient:
        settings: TmdbSettings = TmdbSettings(enabled=True, access_token="token")

        def search_movie(self, query, year=None):
            if query in ("ScorpioNights3", "天蝎座之夜3"):
                return [TmdbMovie(123, "天蝎座之夜3", "Scorpio Nights 3", 2022)]
            return []

    analyzer = Analyzer(
        env.config,
        env.rules,
        probe=_probe_ok,
        tmdb_client=StubClient(),
    )
    analysis = analyzer.analyze(video)
    assert analysis.primary is not None
    assert analysis.primary.suggested_name == "天蝎座之夜3 (2022)"
    assert analysis.primary.decision.value == "AUTO_CANDIDATE"
