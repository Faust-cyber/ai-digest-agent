"""Збір елементів з RSS / GitHub / Hacker News + префільтр."""
from __future__ import annotations

import calendar
import html
import logging
import math
import os
import re
from datetime import datetime, timedelta, timezone

import feedparser
import requests
import yaml

from src.common import SeenStore, make_id, normalize_url
from src.models import Item, Kind

log = logging.getLogger(__name__)

# ---------- константи (крути тут) ----------
RAW_TEXT_MAX = 600
HTTP_TIMEOUT = 20
DEFAULT_LIMIT = 30           # макс. елементів з одного джерела
GITHUB_DAYS = 7
HN_DAYS = 7
HEADERS = {"User-Agent": "ai-digest-agent/1.0"}

# ваги префільтра
W_FRESH = 0.6
W_METRIC = 0.4
FRESH_HALF_LIFE_H = 72       # через 3 доби свіжість = 0.5
NEUTRAL_METRIC = 0.4         # для RSS (метрик немає), щоб не топились

# Sentinel-значення, щоб відрізняти «немає метрики» від «0»
_NO_METRIC = -1


# ---------- утиліти ----------
def _clean(text: str | None) -> str:
    """Прибирає HTML, розкодовує entities, схлопує пробіли."""
    text = re.sub(r"<(script|style).*?</\1>", " ", text or "", flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_iso(s: str | None) -> datetime:
    if not s:
        return datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _get(url: str, **kwargs) -> requests.Response:
    headers = {**HEADERS, **kwargs.pop("headers", {})}
    r = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT, **kwargs)
    r.raise_for_status()
    return r


# ---------- fetchers: кожен повертає список "сирих" dict ----------
# ключі: title, url, raw_text, published_at, stars, points
def _fetch_rss(src: dict) -> list[dict]:
    resp = _get(src["url"])
    feed = feedparser.parse(resp.content)
    if feed.bozo and not feed.entries:
        raise ValueError(f"RSS не розпарсився: {feed.bozo_exception}")

    out = []
    for e in feed.entries[: src.get("limit", DEFAULT_LIMIT)]:
        ts = e.get("published_parsed") or e.get("updated_parsed")
        published = (
            datetime.fromtimestamp(calendar.timegm(ts), tz=timezone.utc)
            if ts else datetime.now(timezone.utc)
        )
        body = e.get("summary") or (e.get("content") or [{}])[0].get("value", "")
        out.append({
            "title": _clean(e.get("title")),
            "url": e.get("link", ""),
            "raw_text": body,
            "published_at": published,
            "stars": None,
            "points": None,
            "tags": [],
        })
    return out


def _fetch_github(src: dict) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=GITHUB_DAYS)).strftime("%Y-%m-%d")
    date_field = src.get("filter_field", "created")  # 'created' або 'pushed'
    min_stars = src.get("min_stars", 10)
    q = f'{src.get("query", "topic:llm")} {date_field}:>={since} stars:>={min_stars}'
    headers = {"Accept": "application/vnd.github+json"}
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    data = _get(
        "https://api.github.com/search/repositories",
        params={"q": q, "sort": "stars", "order": "desc",
                "per_page": src.get("limit", DEFAULT_LIMIT)},
        headers=headers,
    ).json()

    out = []
    for r in data.get("items", []):
        topics = ", ".join(r.get("topics") or [])
        text = r.get("description") or ""
        if topics:
            text += f" [topics: {topics}]"
        out.append({
            "title": r["full_name"],
            "url": r["html_url"],
            "raw_text": text,
            "published_at": _parse_iso(r.get("created_at")),
            "stars": r.get("stargazers_count", 0),
            "points": None,
            "tags": r.get("topics") or [],
        })
    return out


def _fetch_hn(src: dict) -> list[dict]:
    since_ts = int((datetime.now(timezone.utc) - timedelta(days=HN_DAYS)).timestamp())
    data = _get(
        "https://hn.algolia.com/api/v1/search_by_date",
        params={
            "query": src.get("query", "LLM"),
            "tags": "story",
            "numericFilters": f"created_at_i>{since_ts},points>={src.get('min_points', 30)}",
            "hitsPerPage": src.get("limit", DEFAULT_LIMIT),
        },
    ).json()

    out = []
    for h in data.get("hits", []):
        oid = h.get("objectID")
        out.append({
            "title": h.get("title") or "",
            "url": h.get("url") or f"https://news.ycombinator.com/item?id={oid}",
            "raw_text": h.get("story_text") or h.get("title") or "",
            "published_at": datetime.fromtimestamp(h["created_at_i"], tz=timezone.utc),
            "stars": None,
            "points": h.get("points", 0),
            "tags": [],
        })
    return out


_FETCHERS = {"rss": _fetch_rss, "github": _fetch_github, "hn": _fetch_hn}


# ---------- публічний API ----------
def _build_item(raw: dict, item_id: str, norm_url: str, source: str, kind: Kind) -> Item:
    """Єдине місце, де створюється Item. Якщо поля в models.py інші — міняй тут."""
    metrics: dict[str, int] = {}
    if raw.get("stars") is not None:
        metrics["stars"] = int(raw["stars"])
    if raw.get("points") is not None:
        metrics["points"] = int(raw["points"])

    published = raw["published_at"]
    if isinstance(published, datetime):
        published = published.isoformat()

    return Item(
        id=item_id,
        title=raw["title"],
        url=norm_url,
        source=source,
        kind=kind,
        published_at=published,
        raw_text=_clean(raw.get("raw_text", ""))[:RAW_TEXT_MAX],
        tags=list(raw.get("tags") or []),
        metrics=metrics,
    )


def fetch_all(config_path: str, kind: Kind, seen: SeenStore) -> tuple[list[Item], dict[str, dict]]:
    with open(config_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    sources = cfg.get("sources", []) if isinstance(cfg, dict) else cfg

    items: list[Item] = []
    health: dict[str, dict] = {}
    batch_ids: set[str] = set()

    for src in sources:
        name = src.get("name") or src.get("url") or src.get("query") or "unnamed"
        if src.get("enabled", True) is False:
            continue
        try:
            fetcher = _FETCHERS.get(src.get("type"))
            if fetcher is None:
                raise ValueError(f"невідомий type: {src.get('type')!r}")

            count = 0
            for raw in fetcher(src):
                if not raw["url"] or not raw["title"]:
                    continue
                norm = normalize_url(raw["url"])
                item_id = make_id(norm)
                if item_id in batch_ids or seen.has(item_id):
                    continue
                batch_ids.add(item_id)
                items.append(_build_item(raw, item_id, norm, name, kind))
                count += 1
            health[name] = {"ok": True, "count": count, "error": ""}
        except Exception as e:  # одне джерело не валить решту
            log.warning("Джерело %s впало: %s", name, e)
            health[name] = {"ok": False, "count": 0, "error": str(e)[:200]}

    return items, health


def prefilter(items: list[Item], limit: int = 40) -> list[Item]:
    """Свіжість (експоненційний спад) + метрика (log stars/points, нормована в своїй групі)."""
    if not items:
        return []
    now = datetime.now(timezone.utc)
    max_stars = max((i.metrics.get("stars", 0) for i in items), default=0)
    max_points = max((i.metrics.get("points", 0) for i in items), default=0)

    def score(i: Item) -> float:
        try:
            pub = datetime.fromisoformat(i.published_at)
            if pub.tzinfo is None:
                pub = pub.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            pub = now
        age_h = max((now - pub).total_seconds() / 3600, 0)
        fresh = 0.5 ** (age_h / FRESH_HALF_LIFE_H)

        stars = i.metrics.get("stars")
        points = i.metrics.get("points")
        if stars is not None and max_stars:
            metric = math.log1p(stars) / math.log1p(max_stars)
        elif points is not None and max_points:
            metric = math.log1p(points) / math.log1p(max_points)
        else:
            metric = NEUTRAL_METRIC
        return W_FRESH * fresh + W_METRIC * metric

    return sorted(items, key=score, reverse=True)[:limit]