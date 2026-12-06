import hashlib
import json
import os
import tempfile
from datetime import date, timedelta
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

TRACKING = {"fbclid", "gclid", "ref", "ref_src", "mc_cid", "mc_eid", "igshid"}


def normalize_url(url: str) -> str:
    p = urlsplit(url.strip())
    if p.scheme not in ("http", "https"):      # відсікає javascript:, data: тощо
        raise ValueError(f"bad scheme: {url!r}")
    host = (p.hostname or "").lower().removeprefix("www.")
    if not host:
        raise ValueError(f"no host: {url!r}")
    query = sorted(
        (k, v) for k, v in parse_qsl(p.query)
        if not k.startswith("utm_") and k not in TRACKING
    )
    path = p.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(query), ""))


def make_id(norm_url: str) -> str:
    return hashlib.sha1(norm_url.encode()).hexdigest()[:16]


def atomic_write_json(path: str, data) -> None:
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)          # атомарно: файл або старий, або новий


class SeenStore:
    def __init__(self, path: str, ttl_days: int = 60, max_items: int = 5000):
        self.path, self.ttl_days, self.max_items = path, ttl_days, max_items
        try:
            with open(path, encoding="utf-8") as f:
                self.items: dict = json.load(f).get("items", {})
        except (FileNotFoundError, json.JSONDecodeError):
            self.items = {}        # битий файл не валить пайплайн

    def has(self, item_id: str) -> bool:
        return item_id in self.items

    def add(self, item_id: str, status: str) -> None:
        self.items[item_id] = {"d": date.today().isoformat(), "s": status}

    def save(self) -> None:
        cutoff = (date.today() - timedelta(days=self.ttl_days)).isoformat()
        self.items = {k: v for k, v in self.items.items() if v["d"] >= cutoff}
        if len(self.items) > self.max_items:
            newest = sorted(self.items.items(), key=lambda kv: kv[1]["d"], reverse=True)
            self.items = dict(newest[: self.max_items])
        atomic_write_json(self.path, {"version": 1, "items": self.items})