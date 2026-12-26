"""TMDB 元数据辅助：搜索/缓存电影标题与年份，并用于补救 CAT3 识别。

凭据只从环境变量读取（由宿主机 .env 经 Compose 注入）：
- TMDB_ACCESS_TOKEN（v4 Read Access Token，优先）
- TMDB_API_KEY（v3 API Key，备选）
未配置凭据时整个模块停用，不影响离线识别。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Callable, Mapping, Optional

from ..config import AppConfig, Rules
from ..database import Database
from ..models import Cat3Recognition, ClassificationResult, Decision, MediaType
from ..utils.text import normalize_text, strip_known_extension, tokenize_segments

_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_HAN_CANDIDATE_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+(?:\d{1,2}(?![0-9]))?"
)
_EN_CANDIDATE_RE = re.compile(r"[A-Za-z][A-Za-z0-9'&]*(?:-[A-Za-z0-9'&]+)*")
_YEAR_TOKEN_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


TMDB_ACCESS_TOKEN_SETTING = "tmdb_access_token"
TMDB_API_KEY_SETTING = "tmdb_api_key"
TMDB_LANGUAGE_SETTING = "tmdb_language"
TMDB_TIMEOUT_SETTING = "tmdb_timeout_seconds"
TMDB_CACHE_DAYS_SETTING = "tmdb_cache_days"
TMDB_ENABLED_SETTING = "tmdb_enabled"


@dataclass(frozen=True)
class TmdbSettings:
    enabled: bool = False
    access_token: str = ""
    api_key: str = ""
    language: str = "zh-CN"
    timeout_seconds: int = 10
    cache_days: int = 30
    base_url: str = "https://api.themoviedb.org/3"

    @property
    def configured(self) -> bool:
        return bool(self.access_token or self.api_key)


@dataclass(frozen=True)
class TmdbMovie:
    id: int
    title: str
    original_title: str
    release_year: Optional[int]
    popularity: float = 0.0
    vote_count: int = 0
    original_language: str = ""


def _env_int(env: Mapping[str, str], key: str, default: int, min_value: int, max_value: int) -> int:
    raw = str(env.get(key, "")).strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(min_value, min(max_value, value))


def load_tmdb_settings_from_env(environ: Optional[Mapping[str, str]] = None) -> TmdbSettings:
    env = os.environ if environ is None else environ
    access_token = str(env.get("TMDB_ACCESS_TOKEN", "")).strip()
    api_key = str(env.get("TMDB_API_KEY", "")).strip()
    configured = bool(access_token or api_key)
    enabled_raw = str(env.get("TMDB_ENABLED", "auto")).strip().lower()
    enabled = configured and enabled_raw not in ("0", "false", "no", "off", "disabled")
    language = str(env.get("TMDB_LANGUAGE", "zh-CN")).strip() or "zh-CN"
    return TmdbSettings(
        enabled=enabled,
        access_token=access_token,
        api_key=api_key,
        language=language,
        timeout_seconds=_env_int(env, "TMDB_TIMEOUT_SECONDS", 10, 1, 60),
        cache_days=_env_int(env, "TMDB_CACHE_DAYS", 30, 0, 3650),
        base_url=str(env.get("TMDB_BASE_URL", "https://api.themoviedb.org/3")).strip()
        or "https://api.themoviedb.org/3",
    )


def _parse_release_year(value: object) -> Optional[int]:
    text = str(value or "").strip()
    if len(text) >= 4 and text[:4].isdigit():
        year = int(text[:4])
        if 1000 <= year <= 9999:
            return year
    return None


def _tmdb_explicitly_disabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if environ is None else environ
    raw = str(env.get("TMDB_ENABLED", "auto")).strip().lower()
    return raw in ("0", "false", "no", "off", "disabled")


def _enabled_preference(
    database: Optional[Database], environ: Optional[Mapping[str, str]]
) -> bool:
    if database is not None:
        raw = database.get_setting(TMDB_ENABLED_SETTING)
        if raw is not None and raw.strip() != "":
            return raw.strip().lower() in ("1", "true", "yes", "on")
    return not _tmdb_explicitly_disabled(environ)


def _int_setting(
    database: Optional[Database],
    key: str,
    min_value: int,
    max_value: int,
) -> Optional[int]:
    if database is None:
        return None
    raw = database.get_setting(key)
    if raw is None or raw.strip() == "":
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    if not (min_value <= value <= max_value):
        return None
    return value


def load_tmdb_settings(
    database: Optional[Database] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> TmdbSettings:
    """解析当前生效的 TMDB 设置：WebUI（SQLite）参数优先，其次环境变量回退。"""

    env = os.environ if environ is None else environ
    env_settings = load_tmdb_settings_from_env(env)
    db_token = ""
    db_key = ""
    db_language = ""
    if database is not None:
        db_token = (database.get_setting(TMDB_ACCESS_TOKEN_SETTING) or "").strip()
        db_key = (database.get_setting(TMDB_API_KEY_SETTING) or "").strip()
        db_language = (database.get_setting(TMDB_LANGUAGE_SETTING) or "").strip()
    if db_token or db_key:
        access_token = db_token
        api_key = db_key
    else:
        access_token = env_settings.access_token
        api_key = env_settings.api_key
    configured = bool(access_token or api_key)
    language = db_language or env_settings.language
    timeout_seconds = (
        _int_setting(database, TMDB_TIMEOUT_SETTING, 1, 60)
        or env_settings.timeout_seconds
    )
    cache_days = _int_setting(database, TMDB_CACHE_DAYS_SETTING, 0, 3650)
    if cache_days is None:
        cache_days = env_settings.cache_days
    enabled = configured and _enabled_preference(database, env)
    return replace(
        env_settings,
        enabled=enabled,
        access_token=access_token,
        api_key=api_key,
        language=language,
        timeout_seconds=timeout_seconds,
        cache_days=cache_days,
    )


def tmdb_status(
    database: Optional[Database] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> dict[str, object]:
    """返回可安全展示的 TMDB 状态（不包含任何密钥值）。"""

    env = os.environ if environ is None else environ
    env_settings = load_tmdb_settings_from_env(env)
    db_token = ""
    db_key = ""
    if database is not None:
        db_token = (database.get_setting(TMDB_ACCESS_TOKEN_SETTING) or "").strip()
        db_key = (database.get_setting(TMDB_API_KEY_SETTING) or "").strip()
    settings = load_tmdb_settings(database, env)
    enabled_preference = _enabled_preference(database, env)
    if db_token or db_key:
        source = "web"
    elif env_settings.configured:
        source = "env"
    else:
        source = "none"
    return {
        "configured": settings.configured,
        "enabled": settings.enabled,
        "enabled_preference": enabled_preference,
        "language": settings.language,
        "timeout_seconds": settings.timeout_seconds,
        "cache_days": settings.cache_days,
        "source": source,
        "access_token_configured": bool(settings.access_token),
        "api_key_configured": bool(settings.api_key),
        "web_access_token_configured": bool(db_token),
        "web_api_key_configured": bool(db_key),
        "env_access_token_configured": bool(env_settings.access_token),
        "env_api_key_configured": bool(env_settings.api_key),
    }


def check_tmdb_credentials(
    settings: TmdbSettings, *, urlopen: Optional[Callable[..., object]] = None
) -> dict[str, object]:
    """用 TMDB /configuration 轻量接口验证凭据可用性，不返回/记录密钥。"""

    if not settings.configured:
        return {
            "ok": False,
            "message": "尚未配置 TMDB 凭据，请填写 Access Token 或 API Key",
            "http_status": None,
        }
    params: dict[str, str] = {}
    headers = {
        "Accept": "application/json",
        "User-Agent": "MediaAutoOrganizer/1.0",
    }
    if settings.access_token:
        headers["Authorization"] = f"Bearer {settings.access_token}"
    elif settings.api_key:
        params["api_key"] = settings.api_key
    url = settings.base_url.rstrip("/") + "/configuration"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers=headers)
    opener = urlopen or urllib.request.urlopen
    try:
        response = opener(request, timeout=settings.timeout_seconds)
        try:
            status = int(getattr(response, "status", 200) or 200)
            response.read()
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()
        if 200 <= status < 300:
            return {
                "ok": True,
                "message": "TMDB 凭据可用（鉴权成功）",
                "http_status": status,
            }
        return {
            "ok": False,
            "message": f"TMDB 凭据验证失败（HTTP {status}）",
            "http_status": status,
        }
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        if code == 401:
            message = "TMDB 凭据无效或已过期（HTTP 401）"
        elif code == 403:
            message = "TMDB 凭据无权限或被拒绝（HTTP 403）"
        else:
            message = f"TMDB 凭据验证失败（HTTP {code}）"
        return {"ok": False, "message": message, "http_status": code}
    except Exception:
        return {
            "ok": False,
            "message": "无法连接 TMDB 或请求超时，请检查容器网络后重试",
            "http_status": None,
        }


class TmdbClient:
    def __init__(
        self,
        settings: TmdbSettings,
        database: Optional[Database] = None,
        *,
        now: Callable[[], float] = time.time,
        urlopen: Optional[Callable[..., object]] = None,
    ) -> None:
        self._settings = settings
        self._db = database
        self._now = now
        self._urlopen = urlopen or urllib.request.urlopen
        self.request_count = 0

    @property
    def settings(self) -> TmdbSettings:
        return self._settings

    def check_credentials(self) -> dict[str, object]:
        return check_tmdb_credentials(self._settings, urlopen=self._urlopen)

    def _cache_get(self, cache_key: str) -> Optional[list[TmdbMovie]]:
        if self._db is None or self._settings.cache_days <= 0:
            return None
        row = self._db.get_metadata_cache(cache_key)
        if row is None:
            return None
        payload_text, fetched_at = row
        if self._now() - fetched_at > self._settings.cache_days * 86400:
            return None
        try:
            data = json.loads(payload_text)
            if not isinstance(data, list):
                return None
            return [TmdbMovie(**item) for item in data]
        except (TypeError, ValueError, json.JSONDecodeError):
            return None

    def _cache_set(self, cache_key: str, movies: list[TmdbMovie]) -> None:
        if self._db is None or self._settings.cache_days <= 0:
            return
        payload = json.dumps(
            [
                {
                    "id": movie.id,
                    "title": movie.title,
                    "original_title": movie.original_title,
                    "release_year": movie.release_year,
                    "popularity": movie.popularity,
                    "vote_count": movie.vote_count,
                    "original_language": movie.original_language,
                }
                for movie in movies
            ],
            ensure_ascii=False,
        )
        self._db.set_metadata_cache(cache_key, payload, float(self._now()))

    def search_movie(self, query: str, year: Optional[int] = None) -> list[TmdbMovie]:
        text = query.strip()
        if not text or not self._settings.configured:
            return []
        # 中文候选使用配置语言（默认 zh-CN）；纯英文候选使用 en-US，
        # 这样 TMDB 才会返回英文标题（例如 Silver Ornaments / 原名 银饰）。
        effective_language = (
            self._settings.language if _HAN_RE.search(text) else "en-US"
        )
        cache_key = (
            f"tmdb.search|{effective_language}|{year if year is not None else ''}|"
            f"{text.casefold()}"
        )
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        movies = self._fetch_search(text, year, effective_language)
        self._cache_set(cache_key, movies)
        return movies

    def _fetch_search(
        self, query: str, year: Optional[int], language: str
    ) -> list[TmdbMovie]:
        params: dict[str, str] = {
            "query": query,
            "language": language,
            "include_adult": "true",
            "page": "1",
        }
        if year is not None:
            params["year"] = str(year)
        headers = {
            "Accept": "application/json",
            "User-Agent": "MediaAutoOrganizer/1.0",
        }
        if self._settings.access_token:
            headers["Authorization"] = f"Bearer {self._settings.access_token}"
        elif self._settings.api_key:
            params["api_key"] = self._settings.api_key
        url = (
            self._settings.base_url.rstrip("/")
            + "/search/movie?"
            + urllib.parse.urlencode(params)
        )
        request = urllib.request.Request(url, headers=headers)
        self.request_count += 1
        try:
            response = self._urlopen(request, timeout=self._settings.timeout_seconds)
            try:
                raw = response.read()
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return []
        if not isinstance(data, dict):
            return []
        results = data.get("results")
        if not isinstance(results, list):
            return []
        movies: list[TmdbMovie] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            movie_id = item.get("id")
            if not isinstance(movie_id, int):
                continue
            title = str(item.get("title") or "").strip()
            original_title = str(item.get("original_title") or "").strip()
            if not title and not original_title:
                continue
            try:
                popularity = float(item.get("popularity") or 0.0)
            except (TypeError, ValueError):
                popularity = 0.0
            try:
                vote_count = int(item.get("vote_count") or 0)
            except (TypeError, ValueError):
                vote_count = 0
            movies.append(
                TmdbMovie(
                    id=movie_id,
                    title=title,
                    original_title=original_title,
                    release_year=_parse_release_year(item.get("release_date")),
                    popularity=popularity,
                    vote_count=vote_count,
                    original_language=str(item.get("original_language") or ""),
                )
            )
        return movies


def _title_key(text: str) -> str:
    normalized = normalize_text(text).casefold()
    return re.sub(r"[\W_]+", "", normalized, flags=re.UNICODE)


def _title_similarity(query: str, movie: TmdbMovie) -> float:
    query_key = _title_key(query)
    if not query_key:
        return 0.0
    best = 0.0
    for candidate in (movie.title, movie.original_title):
        candidate_key = _title_key(candidate)
        if not candidate_key:
            continue
        if query_key == candidate_key:
            score = 1.0
        else:
            score = SequenceMatcher(None, query_key, candidate_key).ratio()
            if query_key in candidate_key or candidate_key in query_key:
                shorter = min(len(query_key), len(candidate_key))
                longer = max(len(query_key), len(candidate_key))
                score = max(score, 0.1 + 0.9 * shorter / longer)
        best = max(best, score)
    return best


def _extract_year_from_name(name: str, rules: Rules, result: Optional[Cat3Recognition]) -> Optional[int]:
    if result is not None and result.year is not None:
        return int(result.year)
    normalized = normalize_text(name)
    stem = strip_known_extension(normalized, rules.video_extensions)
    years = sorted({int(value) for value in _YEAR_TOKEN_RE.findall(stem)})
    if len(years) == 1:
        return years[0]
    return None


def _candidate_queries(
    name: str, rules: Rules, result: Optional[Cat3Recognition], year: Optional[int]
) -> list[str]:
    candidates: list[str] = []

    def add(value: Optional[str]) -> None:
        if not value:
            return
        text = str(value).strip()
        if len(_title_key(text)) < 2:
            return
        if year is not None and text == str(year):
            return
        if text not in candidates:
            candidates.append(text)

    if result is not None:
        add(result.chinese_title)

    normalized = normalize_text(name)
    stem = strip_known_extension(normalized, rules.video_extensions)
    raw_han: list[str] = []
    raw_english_words: list[str] = []
    for segment, _bracketed in tokenize_segments(stem):
        for match in _HAN_CANDIDATE_RE.finditer(segment):
            raw_han.append(match.group(0))
        raw_english_words.extend(_EN_CANDIDATE_RE.findall(segment))

    # 中文优先：结果中的错误中文候选失败后，尝试原始片段中的中文候选
    for item in sorted(set(raw_han), key=lambda v: len(_title_key(v)), reverse=True):
        add(item)

    if result is not None and result.english_title:
        tokens = result.english_title.split()
        # 逐个去掉尾部词，兼容“Uncut/Director's Cut”等未入词典的尾部噪声
        for end in range(len(tokens), 0, -1):
            add(" ".join(tokens[:end]))

    # 英文原始 n-gram 兜底，用于清理前缀噪声（如 BluRay.The.Dreamers）
    if 2 <= len(raw_english_words) <= 12:
        ngrams: list[str] = []
        for start in range(len(raw_english_words)):
            for end in range(start + 2, len(raw_english_words) + 1):
                ngrams.append(" ".join(raw_english_words[start:end]))
        ngrams.sort(key=lambda v: (len(_title_key(v)), v), reverse=True)
        for item in ngrams:
            add(item)

    # 限制单文件名最多 5 个候选，避免首次在线测试耗时过长
    return candidates[:5]


def _best_tmdb_match(
    client: TmdbClient, queries: list[str], year: Optional[int]
) -> Optional[tuple[TmdbMovie, str]]:
    best: Optional[tuple[float, TmdbMovie, str]] = None
    exact_without_year: dict[int, tuple[TmdbMovie, str]] = {}
    for query in queries:
        movies = client.search_movie(query, year)
        matched_exact = False
        for movie in movies:
            if year is not None and movie.release_year != year:
                continue
            similarity = _title_similarity(query, movie)
            if year is None:
                if similarity < 1.0:
                    continue
                exact_without_year.setdefault(movie.id, (movie, query))
                continue
            if similarity < 0.88:
                continue
            score = similarity + 0.5 + min(movie.popularity / 1000.0, 0.05)
            if best is None or score > best[0]:
                best = (score, movie, query)
            if similarity >= 0.999:
                matched_exact = True
        # 已有年份精确匹配且标题完全一致时无需继续消耗候选查询
        if year is not None and matched_exact and best is not None:
            break
    if year is None:
        if len(exact_without_year) == 1:
            movie, query = next(iter(exact_without_year.values()))
            return movie, query
        return None
    if best is None:
        return None
    return best[1], best[2]


def _select_titles(
    movie: TmdbMovie,
    matched_query: str,
    existing_chinese: Optional[str],
    existing_english: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    query = matched_query.strip()
    query_has_han = bool(_HAN_RE.search(query))
    query_has_latin = bool(_LATIN_RE.search(query))
    chinese: Optional[str] = None
    english: Optional[str] = None

    if query_has_han:
        # 中文候选命中：保留文件名中的中文标题；英文名优先取 TMDB，缺失时保留原识别
        chinese = query
        for candidate in (movie.original_title, movie.title):
            if candidate and _LATIN_RE.search(candidate) and not _HAN_RE.search(candidate):
                english = candidate
                break
        if english is None and existing_english and _LATIN_RE.search(existing_english):
            english = existing_english
    elif query_has_latin:
        # 纯英文文件名：保持英文命名，不把 TMDB 中文译名强行引入成中文片名
        english = query
        if existing_chinese and _HAN_RE.search(existing_chinese):
            if _title_similarity(existing_chinese, movie) >= 0.88:
                chinese = existing_chinese
    else:
        for candidate in (movie.title, movie.original_title):
            if candidate and _HAN_RE.search(candidate):
                chinese = candidate
                break
        for candidate in (movie.original_title, movie.title):
            if candidate and _LATIN_RE.search(candidate) and not _HAN_RE.search(candidate):
                english = candidate
                break
    return chinese, english


def enrich_with_tmdb(
    client: TmdbClient,
    name: str,
    config: AppConfig,
    rules: Rules,
    classification: ClassificationResult,
) -> ClassificationResult:
    """用 TMDB 匹配结果校正 CAT3 标题与年份；未匹配到可信结果时原样返回。"""

    if not client.settings.configured:
        return classification
    if classification.media_type not in (MediaType.CAT3, MediaType.UNKNOWN):
        return classification
    cat3_result = (
        classification.result
        if isinstance(classification.result, Cat3Recognition)
        else None
    )
    year = _extract_year_from_name(name, rules, cat3_result)
    queries = _candidate_queries(name, rules, cat3_result, year)
    if not queries:
        return classification
    match = _best_tmdb_match(client, queries, year)
    if match is None:
        return classification
    movie, matched_query = match
    existing_chinese = cat3_result.chinese_title if cat3_result is not None else None
    existing_english = cat3_result.english_title if cat3_result is not None else None
    chinese, english = _select_titles(
        movie, matched_query, existing_chinese, existing_english
    )
    resolved_year = year if year is not None else movie.release_year

    def clean_title(title: Optional[str]) -> Optional[str]:
        if not title:
            return None
        from ..utils.text import sanitize_filename_component

        cleaned, _changed = sanitize_filename_component(title)
        return cleaned or None

    chinese = clean_title(chinese)
    english = clean_title(english)

    cleaned_title: Optional[str] = None
    if resolved_year is not None:
        if chinese:
            cleaned_title = rules.naming.cat3_chinese.format(title=chinese, year=resolved_year)
        elif english:
            cleaned_title = rules.naming.cat3_english.format(title=english, year=resolved_year)

    weights = rules.cat3.weights
    confidence = 0.0
    if chinese or english:
        confidence += weights["title_found"]
    if chinese and english:
        confidence += weights["both_titles_corroborated"]
    if resolved_year is not None:
        confidence += weights["year_unique"]
    if cleaned_title is not None:
        confidence += weights["clean_structure"]
    confidence = round(max(0.0, min(1.0, confidence)), 2)

    evidence = list(cat3_result.evidence) if cat3_result is not None else []
    evidence.append(
        f"TMDB 匹配: id={movie.id}, query={matched_query!r}, "
        f"title={movie.title!r}, original_title={movie.original_title!r}, year={movie.release_year}"
    )
    warnings: list[str] = []
    if cleaned_title is None:
        warnings.append("TMDB 匹配成功但缺少年份，无法生成正式名称")
    enriched = Cat3Recognition(
        original_name=classification.original_name,
        chinese_title=chinese,
        english_title=english,
        year=resolved_year,
        release_tags=list(cat3_result.release_tags) if cat3_result is not None else [],
        cleaned_title=cleaned_title,
        confidence=confidence,
        warnings=warnings,
        evidence=evidence,
        media_type=MediaType.CAT3,
    )
    threshold = config.classification.auto_archive_threshold
    auto = (
        enriched.cleaned_title is not None
        and enriched.confidence >= threshold
        and not enriched.warnings
    )
    decision = Decision.AUTO_CANDIDATE if auto else Decision.REVIEW_REQUIRED
    reasons = [
        f"TMDB 元数据匹配（id={movie.id}，标题 {chinese or english}，年份 {resolved_year}）",
        f"置信度 {confidence:.2f}，阈值 {threshold:.2f}",
    ]
    if auto:
        reasons.append("TMDB 匹配确认标题与年份，可直接进入归档候选")
    return ClassificationResult(
        original_name=classification.original_name,
        media_type=MediaType.CAT3,
        confidence=confidence,
        decision=decision,
        suggested_name=cleaned_title,
        target_folder="CAT3",
        result=enriched,
        reasons=reasons,
        warnings=list(enriched.warnings),
    )


__all__ = [
    "TMDB_ACCESS_TOKEN_SETTING",
    "TMDB_API_KEY_SETTING",
    "TMDB_LANGUAGE_SETTING",
    "TMDB_TIMEOUT_SETTING",
    "TMDB_CACHE_DAYS_SETTING",
    "TMDB_ENABLED_SETTING",
    "TmdbClient",
    "TmdbMovie",
    "TmdbSettings",
    "check_tmdb_credentials",
    "enrich_with_tmdb",
    "load_tmdb_settings",
    "load_tmdb_settings_from_env",
    "tmdb_status",
]
