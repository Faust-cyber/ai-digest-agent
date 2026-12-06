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
    """Формує читабельний текст для Telegram (MarkdownV2)."""
    kind = _escape_md2(str(data.get("kind", "?")))
    count = _escape_md2(str(data.get("count", 0)))
    page = _escape_md2(str(data.get("page", "")))
    top_items = data.get("top", [])

    lines = [
        f"📊 *AI Digest* — `{kind}`",
        f"Нових матеріалів: *{count}*",
        f"Файл: `{page}`",
    ]
    if top_items:
        lines.append("\n*Топ матеріали:*")
        for i, item in enumerate(top_items[:5], 1):
            title = str(item.get("title", "?"))[:80]
            url = str(item.get("url", "")).strip()
            safe_title = _escape_md2(title)
            safe_url = url.replace(")", "%29")
            if url:
                lines.append(f"{i}\\. [{safe_title}]({safe_url})")
            else:
                lines.append(f"{i}\\. {safe_title}")
    return "\n".join(lines)


def notify_from_result(result_path: str = "out/run_result.json") -> None:
    """
    Відправляє Telegram-повідомлення з даними з result_path.

    Читає TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID та (опціонально) TELEGRAM_THREAD_ID
    з середовища. Якщо значень немає або файл не існує — повертає без помилок.
    """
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
        "disable_web_page_preview": True,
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