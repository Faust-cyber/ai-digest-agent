"""Telegram-нотифікація після успішного запуску дайджесту."""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
from urllib.request import Request, urlopen

log = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
_MD2_ESCAPE_RE = re.compile(r"([_*\[\]()~`>#+\-=|{}.!\\])")


def _escape_md2(text: str) -> str:
    """Екранує спецсимволи для Telegram MarkdownV2."""
    return _MD2_ESCAPE_RE.sub(r"\\\1", text)


def _resolve_chat_target() -> tuple[str, int | None]:
    """Повертає (chat_id, message_thread_id) з env."""
    raw_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    raw_thread = os.environ.get("TELEGRAM_THREAD_ID", "").strip()

    thread_id: int | None = None
    if ":" in raw_chat:
        chat_id, maybe_thread = raw_chat.split(":", 1)
        chat_id = chat_id.strip()
        if maybe_thread.strip().isdigit():
            thread_id = int(maybe_thread.strip())
    else:
        chat_id = raw_chat

    if raw_thread:
        try:
            thread_id = int(raw_thread)
        except ValueError:
            log.warning("Некоректний TELEGRAM_THREAD_ID: %s", raw_thread)

    return chat_id, thread_id


def _build_message(data: dict) -> str:
    """Формує компактне повідомлення з посиланням на сайт."""
    kind = str(data.get("kind", "news")).strip()
    count = _escape_md2(str(data.get("count", 0)))
    raw_page = str(data.get("page", f"latest_{kind}.html")).strip()
    page_name = os.path.basename(raw_page) or f"latest_{kind}.html"
    site_url = os.environ.get("DIGEST_SITE_URL", "").strip().rstrip("/")

    title_map = {
        "news": "AI Digest — Новини",
        "tools": "AI Digest — Інструменти",
    }
    header = _escape_md2(title_map.get(kind, f"AI Digest — {kind}"))

    lines = [
        f"📊 *{header}*",
        f"Нових матеріалів: *{count}*",
    ]

    if site_url:
        target_url = f"{site_url}/{page_name}".replace(")", "%29")
        lines.append(f"\n🌐 [Відкрити дайджест на сайті]({target_url})")
    else:
        lines.append(f"Файл: `{_escape_md2(page_name)}`")

    return "\n".join(lines)

def notify_from_result(result_path: str = "out/run_result.json") -> None:
    """Відправляє Telegram-повідомлення з даними з result_path."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id, thread_id = _resolve_chat_target()

    if not token or not chat_id:
        log.debug("TELEGRAM_BOT_TOKEN або TELEGRAM_CHAT_ID не задані — пропускаємо нотифікацію.")
        return

    if not os.path.exists(result_path):
        log.warning("Файл результату не знайдено: %s", result_path)
        return

    try:
        with open(result_path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        log.error("Не вдалося прочитати %s: %s", result_path, exc)
        return

    message = _build_message(data)
    body_obj: dict[str, object] = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "MarkdownV2",
        "disable_web_page_preview": False,
    }
    if thread_id is not None:
        body_obj["message_thread_id"] = thread_id

    payload = json.dumps(body_obj).encode("utf-8")
    url = TELEGRAM_API.format(token=token)
    request = Request(url, data=payload, headers={"Content-Type": "application/json"})

    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        log.error("Telegram HTTP %s: %s", exc.code, body)
        return
    except OSError as exc:
        log.error("Telegram мережева помилка: %s", exc)
        return

    if result.get("ok"):
        if thread_id is not None:
            log.info("✓ Telegram: повідомлення відправлено в чат %s (гілка %s)", chat_id, thread_id)
        else:
            log.info("✓ Telegram: повідомлення відправлено в чат %s", chat_id)
    else:
        log.error("✗ Telegram: %s", result)