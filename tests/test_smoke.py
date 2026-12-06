"""
Smoke-тести для ai-digest-agent.
Запуск: pytest tests/ -v
"""
from __future__ import annotations

import os
import sys
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

# Переконуємось, що кореневий каталог у sys.path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.models import Analysis, Item
from src.common import SeenStore, make_id, normalize_url
from src.renderer import render

# ---------- Fixtures ----------------------------------------------------------------

def _make_item(
    title: str = "Test Title",
    url: str = "https://example.com/article",
    kind: str = "news",
    relevance: int = 8,
    status: str = "ok",
    tags: list[str] | None = None,
) -> Item:
    norm = normalize_url(url)
    return Item(
        id=make_id(norm),
        kind=kind,
        url=norm,
        title=title,
        source="test-source",
        published_at=datetime.now(timezone.utc).isoformat(),
        raw_text="Short raw text.",
        tags=tags or [],
        analysis=Analysis(
            status=status,
            relevance=relevance,
            summary_uk="Тестовий опис.",
            why_it_matters="Важливо для практика.",
            category="models",
        ),
    )


# ---------- models.py ---------------------------------------------------------------

class TestModels:
    def test_item_to_dict_roundtrip(self):
        item = _make_item()
        d = item.to_dict()
        restored = Item.from_dict(d)
        assert restored.id == item.id
        assert restored.kind == item.kind
        assert restored.analysis.status == "ok"
        assert restored.analysis.relevance == 8

    def test_item_from_dict_ignores_unknown_fields(self):
        item = _make_item()
        d = item.to_dict()
        d["unknown_field_xyz"] = "should be ignored"
        restored = Item.from_dict(d)
        assert restored.id == item.id

    def test_analysis_defaults(self):
        a = Analysis()
        assert a.status == "new"
        assert a.relevance == 0

    def test_item_metrics_stored_correctly(self):
        item = _make_item()
        item.metrics["stars"] = 1234
        d = item.to_dict()
        assert d["metrics"]["stars"] == 1234


# ---------- common.py ---------------------------------------------------------------

class TestNormalizeUrl:
    def test_strips_utm(self):
        url = "https://example.com/page?utm_source=twitter&utm_medium=social"
        assert "utm_" not in normalize_url(url)

    def test_strips_www(self):
        assert "www." not in normalize_url("https://www.example.com/")

    def test_strips_trailing_slash(self):
        norm = normalize_url("https://example.com/path/")
        assert not norm.endswith("/") or norm == "https://example.com/"

    def test_bad_scheme_raises(self):
        with pytest.raises(ValueError, match="bad scheme"):
            normalize_url("javascript:alert(1)")

    def test_no_host_raises(self):
        with pytest.raises(ValueError):
            normalize_url("https:///path")

    def test_stable_id(self):
        """Однаковий URL завжди дає однаковий ID."""
        url = "https://example.com/article"
        assert make_id(normalize_url(url)) == make_id(normalize_url(url))

    def test_different_urls_different_ids(self):
        a = make_id(normalize_url("https://example.com/a"))
        b = make_id(normalize_url("https://example.com/b"))
        assert a != b


class TestSeenStore:
    def test_add_and_has(self, tmp_path):
        store = SeenStore(str(tmp_path / "seen.json"))
        assert not store.has("abc")
        store.add("abc", "ok")
        assert store.has("abc")

    def test_save_and_reload(self, tmp_path):
        path = str(tmp_path / "seen.json")
        store = SeenStore(path)
        store.add("xyz", "ok")
        store.save()
        store2 = SeenStore(path)
        assert store2.has("xyz")

    def test_dedup_across_instances(self, tmp_path):
        """Перевірка: один і той самий ID не потрапить двічі після збереження."""
        path = str(tmp_path / "seen.json")
        s1 = SeenStore(path)
        s1.add("dup-id", "ok")
        s1.save()
        s2 = SeenStore(path)
        assert s2.has("dup-id")
        # Не додаємо повторно — has() повертає True
        count_before = len(s2.items)
        if not s2.has("dup-id"):
            s2.add("dup-id", "ok")
        assert len(s2.items) == count_before

    def test_ttl_prune(self, tmp_path):
        """Застарілі записи видаляються при save()."""
        path = str(tmp_path / "seen.json")
        store = SeenStore(path, ttl_days=0)  # всі відразу протерміновані
        store.items["old"] = {"d": "2000-01-01", "s": "ok"}
        store.save()
        store2 = SeenStore(path)
        assert not store2.has("old")

    def test_broken_file_gives_empty_store(self, tmp_path):
        path = tmp_path / "seen.json"
        path.write_text("{{broken json", encoding="utf-8")
        store = SeenStore(str(path))
        assert store.items == {}


# ---------- renderer.py -------------------------------------------------------------

class TestRenderer:
    def _ok_item_dict(self, url: str = "https://example.com/test") -> dict:
        return _make_item(url=url).to_dict()

    def test_render_creates_file(self, tmp_path):
        items = [self._ok_item_dict()]
        health = {"test-source": {"ok": True, "count": 1, "error": ""}}
        path = render(items, kind="news", health=health, date="2026-01-01", out_dir=str(tmp_path))
        assert Path(path).exists()
        assert Path(path).stat().st_size > 100

    def test_render_latest_file_created(self, tmp_path):
        items = [self._ok_item_dict()]
        health = {}
        render(items, kind="news", health=health, date="2026-01-01", out_dir=str(tmp_path))
        assert (tmp_path / "latest_news.html").exists()

    def test_html_contains_title(self, tmp_path):
        items = [self._ok_item_dict()]
        health = {}
        path = render(items, kind="news", health=health, date="2026-01-01", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        assert "Test Title" in content

    def test_html_contains_summary(self, tmp_path):
        items = [self._ok_item_dict()]
        health = {}
        path = render(items, kind="news", health=health, date="2026-01-01", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        assert "Тестовий опис." in content

    def test_html_doctype_first(self, tmp_path):
        """DOCTYPE має бути першим рядком — не Jinja-тег."""
        items = [self._ok_item_dict()]
        path = render(items, kind="news", health={}, date="2026-01-01", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        assert content.lstrip().startswith("<!DOCTYPE html>")

    def test_html_no_jinja_artifacts(self, tmp_path):
        """У результаті не повинно бути незакритих Jinja-виразів."""
        items = [self._ok_item_dict()]
        path = render(items, kind="tools", health={}, date="2026-01-02", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        assert "{%" not in content
        assert "{{" not in content

    def test_render_empty_items(self, tmp_path):
        """Порожній список не викидає помилку, показує empty-state."""
        path = render([], kind="news", health={}, date="2026-01-01", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        assert "empty-state" in content

    def test_render_rejected_items_excluded(self, tmp_path):
        """Відхилені елементи (status != ok) не з'являються в HTML."""
        item = _make_item(title="REJECTED ITEM", status="rejected")
        path = render([item.to_dict()], kind="news", health={}, date="2026-01-01", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        assert "REJECTED ITEM" not in content

    def test_render_xss_escaped(self, tmp_path):
        """Jinja2 autoescape: небезпечний HTML у title не виконується."""
        item = _make_item(title='<script>alert("xss")</script>')
        path = render([item.to_dict()], kind="news", health={}, date="2026-01-01", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        assert "<script>alert" not in content

    def test_render_health_badge_warn(self, tmp_path):
        health = {
            "src-a": {"ok": True, "count": 5, "error": ""},
            "src-b": {"ok": False, "count": 0, "error": "timeout"},
        }
        path = render([self._ok_item_dict()], kind="news", health=health, date="2026-01-01", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        assert "warn" in content
        assert "1/2" in content

    def test_render_bad_url_becomes_hash(self, tmp_path):
        """URL без схеми → href='#' (не відкриває небезпечне посилання)."""
        item = _make_item()
        d = item.to_dict()
        d["url"] = "not-a-url"
        path = render([d], kind="news", health={}, date="2026-01-01", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        # href має бути '#', а не 'not-a-url'
        assert 'href="not-a-url"' not in content

    def test_render_tools_kind(self, tmp_path):
        item = _make_item(kind="tools", url="https://example.com/tool")
        path = render([item.to_dict()], kind="tools", health={}, date="2026-01-01", out_dir=str(tmp_path))
        content = Path(path).read_text(encoding="utf-8")
        assert "badge-tool" in content


# ---------- analyzer.py (unit, без мережі) ------------------------------------------

class TestAnalyzerHelpers:
    def test_extract_json_basic(self):
        from src.analyzer import extract_json
        data = extract_json('{"ok": true, "relevance": 7, "category": "models", "summary_uk": "X", "why_it_matters": "Y"}')
        assert data["ok"] is True
        assert data["relevance"] == 7

    def test_extract_json_with_think_tag(self):
        from src.analyzer import extract_json
        text = '<think>internal reasoning</think>{"ok": false, "relevance": 2, "category": "other", "summary_uk": "A", "why_it_matters": "B"}'
        data = extract_json(text)
        assert data["ok"] is False

    def test_extract_json_wrapped_in_markdown(self):
        from src.analyzer import extract_json
        text = '```json\n{"ok": true, "relevance": 9, "category": "tools", "summary_uk": "S", "why_it_matters": "W"}\n```'
        data = extract_json(text)
        assert data["relevance"] == 9

    def test_extract_json_raises_on_no_json(self):
        from src.analyzer import extract_json
        with pytest.raises(ValueError, match="JSON"):
            extract_json("no json here at all")

    def test_normalize_clamps_relevance(self):
        from src.analyzer import _normalize
        data = {"ok": True, "relevance": 999, "category": "models", "summary_uk": "X", "why_it_matters": "Y"}
        result = _normalize(data)
        assert result["relevance"] == 10

    def test_normalize_negative_relevance(self):
        from src.analyzer import _normalize
        data = {"ok": True, "relevance": -5, "category": "models", "summary_uk": "X", "why_it_matters": "Y"}
        result = _normalize(data)
        assert result["relevance"] == 0

    def test_normalize_missing_ok_raises(self):
        from src.analyzer import _normalize
        with pytest.raises(ValueError, match="ok"):
            _normalize({"relevance": 5})
