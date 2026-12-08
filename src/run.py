import argparse
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from src import fetcher, analyzer, renderer, notifier
from src.common import SeenStore, atomic_write_json
from src.models import Analysis, Item

log = logging.getLogger(__name__)

MAX_TO_LLM = int(os.getenv("LLM_MAX_ITEMS", "15"))     # скільки елементів максимум віддаємо в LLM за запуск
MAX_IN_DIGEST = int(os.getenv("MAX_IN_DIGEST", "15"))  # скільки максимум у дайджесті
MIN_RELEVANCE = int(os.getenv("MIN_RELEVANCE", "6"))

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _mock_analyze(items: list[Item]) -> list[Item]:
    """Спрощений аналіз для тестового прогону без підключення до LLM."""
    for it in items:
        # Автоматично формуємо короткий підсумок із заголовка та тексту
        summary = it.raw_text[:200] if it.raw_text else it.title
        it.analysis = Analysis(
            status="ok",
            relevance=7,
            category=it.tags[0] if it.tags else "news",
            summary_uk=summary,
            why_it_matters="Автоматично відібрано за критеріями релевантності та свіжості джерела.",
        )
    return items


def main(kind: str, dry_run: bool = False) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    state_path = PROJECT_ROOT / "state" / f"seen_{kind}.json"
    config_path = PROJECT_ROOT / "config" / f"sources_{kind}.yaml"
    out_dir = PROJECT_ROOT / "out"

    seen = SeenStore(str(state_path))
    items, health = fetcher.fetch_all(str(config_path), kind, seen)
    log.info("Зібрано %d нових елементів з джерел", len(items))

    # Дешевий префільтр до LLM: свіжість / метрики
    items = fetcher.prefilter(items, limit=MAX_TO_LLM)

    if dry_run:
        log.info("[DRY-RUN] Пропускаємо звернення до LLM, використовуємо mock-аналіз")
        items = _mock_analyze(items)
    else:
        items = analyzer.analyze(items)  # ставить status для кожного елемента

    for it in items:
        if it.analysis.status in ("ok", "rejected"):
            seen.add(it.id, it.analysis.status)

    published = sorted(
        (i for i in items
         if i.analysis.status == "ok" and i.analysis.relevance >= MIN_RELEVANCE),
        key=lambda i: i.analysis.relevance, reverse=True,
    )[:MAX_IN_DIGEST]

    run_result_path = str(out_dir / "run_result.json")

    if published:
        page_path = renderer.render(
            [i.to_dict() for i in published],
            kind=kind,
            health=health,
            date=datetime.now(timezone.utc).date().isoformat(),
            out_dir=str(out_dir),
        )
        atomic_write_json(run_result_path, {
            "kind": kind,
            "count": len(published),
            "page": page_path,
            "top": [{"title": i.title, "url": i.url} for i in published[:5]],
        })
        log.info("Дайджест успішно згенеровано: %s", page_path)

        # Відправка в Telegram, якщо задані TELEGRAM_BOT_TOKEN та TELEGRAM_CHAT_ID
        notifier.notify_from_result(run_result_path)
    else:
        log.warning("Немає нових матеріалів з релевантністю >= %d для публікації", MIN_RELEVANCE)

    seen.save()

    # Якщо ВСІ джерела впали, сигналізуємо помилку
    if health and all(not h["ok"] for h in health.values()):
        raise SystemExit("Усі джерела завершилися з помилкою")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="AI Digest Runner")
    ap.add_argument("--kind", choices=["news", "tools"], required=True, help="Тип дайджесту (news або tools)")
    ap.add_argument("--dry-run", action="store_true", help="Запуск без звернення до зовнішньої LLM")
    args = ap.parse_args()
    main(kind=args.kind, dry_run=args.dry_run)
