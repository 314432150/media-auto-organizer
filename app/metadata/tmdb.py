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
        cache_key = (
            f"tmdb.search|{self._settings.language}|{year if year is not None else ''}|"
            f"{text.casefold()}"
        )
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        movies = self._fetch_search(text, year)
        self._cache_set(cache_key, movies)
        return movies

    def _fetch_search(self, query: str, year: Optional[int]) -> list[TmdbMovie]:
        params: dict[str, str] = {
            "query": query,
            "language": self._settings.language,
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
        add(result.english_title)

    normalized = normalize_text(name)
    stem = strip_known_extension(normalized, rules.video_extensions)
    raw_candidates: list[str] = []
    for segment, _bracketed in tokenize_segments(stem):
        for match in _HAN_CANDIDATE_RE.finditer(segment):
            raw_candidates.append(match.group(0))
        en_tokens = _EN_CANDIDATE_RE.findall(segment)
        if en_tokens:
            raw_candidates.append(" ".join(en_tokens))
    # 较长的候选片名更有可能是真实标题；限制查询数量避免过多 API 调用
    raw_candidates.sort(key=lambda item: len(_title_key(item)), reverse=True)
    for item in raw_candidates:
        add(item)
    # 限制单文件名最多 3 个查询候选，避免首次在线预览耗时过长
    return candidates[:3]


def _best_tmdb_match(
    client: TmdbClient, queries: list[str], year: Optional[int]
) -> Optional[tuple[TmdbMovie, str]]:
    best: Optional[tuple[float, TmdbMovie, str]] = None
    exact_without_year: dict[int, tuple[TmdbMovie, str]] = {}
    for query in queries:
        movies = client.search_movie(query, year)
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
    if year is None:
        if len(exact_without_year) == 1:
            movie, query = next(iter(exact_without_year.values()))
            return movie, query
        return None
    if best is None:
        return None
    return best[1], best[2]


def _select_titles(movie: TmdbMovie, matched_query: str) -> tuple[Optional[str], Optional[str]]:
    chinese: Optional[str] = None
    english: Optional[str] = None
    query = matched_query.strip()
    if _HAN_RE.search(query):
        chinese = query
    if _LATIN_RE.search(query) and not _HAN_RE.search(query):
        english = query
    for candidate in (movie.title, movie.original_title):
        if not candidate:
            continue
        if chinese is None and _HAN_RE.search(candidate):
            chinese = candidate
        if english is None and _LATIN_RE.search(candidate) and not _HAN_RE.search(candidate):
            english = candidate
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
    chinese, english = _select_titles(movie, matched_query)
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
    "TmdbClient",
    "TmdbMovie",
    "TmdbSettings",
    "enrich_with_tmdb",
    "load_tmdb_settings_from_env",
]
