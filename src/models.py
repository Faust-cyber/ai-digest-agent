from __future__ import annotations
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Literal

SCHEMA_VERSION = 1
Kind = Literal["news", "tools"]
Status = Literal["new", "ok", "rejected", "failed"]


@dataclass
class Analysis:
    status: Status = "new"       # new -> ok | rejected | failed
    relevance: int = 0           # 0-10
    summary_uk: str = ""         # 2-3 речення українською
    why_it_matters: str = ""     # 1 речення
    category: str = ""           # напр. "models", "agents", "dev-tools"
    error: str = ""              # причина failed (для логів, не для HTML)


@dataclass
class Item:
    id: str                      # sha1(normalized_url)[:16]
    kind: Kind
    url: str                     # вже нормалізований
    title: str
    source: str                  # ім'я джерела з yaml
    published_at: str            # ISO 8601 UTC
    raw_text: str = ""           # plain text, обрізаний до ~600 символів
    tags: list[str] = field(default_factory=list)
    metrics: dict[str, int] = field(default_factory=dict)  # stars, points, comments
    extra: dict[str, str] = field(default_factory=dict)    # language, license
    analysis: Analysis = field(default_factory=Analysis)

    def to_dict(self) -> dict:
        d = asdict(self)
        # kind — рядок (Literal), зберігаємо як є
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Item":
        d = dict(d)
        d["analysis"] = Analysis(**d.get("analysis", {}))
        # Видаляємо невідомі поля (сумісність при зміні схеми)
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        d = {k: v for k, v in d.items() if k in known}
        return cls(**d)