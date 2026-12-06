"""Telegram-нотифікація після успішного запуску дайджесту."""
from __future__ import annotations

import json
import logging
import os
import urllib.error
from urllib.request import Request, urlopen

log = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"


def _build_message(data: dict) -> str:
    """Формує читабельний текст для Telegram (MarkdownV2)."""
    kind = data.get("kind", "?")
    count = data.get("count", 0)
    page = data.get("page", "")
    top_items = data.get("top", [])

    lines = [
        f"📊 *AI Digest* — `{kind}`",
        f"Нових матеріалів: *{count}*",
        f"Файл: `{page}`",
    ]
    if top_items:
        lines.append("\n*Топ матеріали:*")
        for i, item in enumerate(top_items[:5], 1):
            title = item.get("title", "?")[:80]
            url = item.get("url", "")
            # Екрануємо символи для MarkdownV2
            safe_title = title.replace("_", r"\_").replace("*", r"\*").replace("[", r"\[").replace("`", r"\`")
            if url:
                lines.append(f"{i}\\. [{safe_title}]({url})")
            else:
                lines.append(f"{i}\\. {safe_title}")
    return "\n".join(lines)


def notify_from_result(result_path: str = "out/run_result.json") -> None:
    """
    Відправляє Telegram-повідомлення з даними з result_path.

    Читає TELEGRAM_BOT_TOKEN та TELEGRAM_CHAT_ID з середовища.
    Якщо значень немає або файл не існує — повертає без помилок.
    """
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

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
    payload = json.dumps({
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "MarkdownV2",
        "disable_web_page_preview": True,
    }).encode("utf-8")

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
        log.info("✓ Telegram: повідомлення відправлено в чат %s", chat_id)
    else:
        log.error("✗ Telegram: %s", result)
