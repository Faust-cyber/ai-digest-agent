"""HTML-рендерер дайджесту на базі Jinja2."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

# Базова директорія проєкту (батьківська для src/)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_TEMPLATES_DIR = _PROJECT_ROOT / "templates"


def render(
    items: list[dict],
    kind: str,
    health: dict[str, dict],
    date: str | datetime,
    template_path: str = "templates/digest_template.html",
    out_dir: str = "out",
) -> str:
    """
    Рендерить Jinja2-шаблон і записує HTML-файл.

    Args:
        items:         Список dict (результат Item.to_dict()) для рендерингу.
        kind:          Тип дайджесту: 'news' або 'tools'.
        health:        Статус здоров'я джерел {name: {"ok": bool, "count": int, "error": str}}.
        date:          Дата (рядок ISO або datetime).
        template_path: Шлях до шаблону (ігнорується — використовується _TEMPLATES_DIR).
        out_dir:       Директорія для виводу HTML.

    Returns:
        Абсолютний шлях до створеного HTML-файлу.
    """
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    # Форматуємо дату для імені файлу
    if isinstance(date, datetime):
        date_str = date.strftime("%Y-%m-%d")
    else:
        date_str = str(date)

    filename = f"{kind}_{date_str}.html"
    latest_filename = f"latest_{kind}.html"

    output_path = out_path / filename
    latest_output_path = out_path / latest_filename

    # Jinja2: абсолютний шлях до templates/, autoescape тільки для HTML
    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=select_autoescape(["html"]),
        keep_trailing_newline=True,
    )
    template_name = Path(template_path).name or "digest_template.html"
    template = env.get_template(template_name)

    context = {
        "items": items,              # list[dict] — шаблон звертається через item["field"]
        "kind": kind,                # рядок 'news' або 'tools'
        "health": health,            # dict[str, dict]
        "date": date_str,
        "updated_at": datetime.now(timezone.utc),
        "news_url": "latest_news.html",
        "tools_url": "latest_tools.html",
        "portal_url": "index.html",
    }

    html_content = template.render(**context)

    output_path.write_text(html_content, encoding="utf-8")
    latest_output_path.write_text(html_content, encoding="utf-8")

    return str(output_path.resolve())