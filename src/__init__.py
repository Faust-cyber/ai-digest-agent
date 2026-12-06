# src/__init__.py
# Автоматично завантажує .env якщо є python-dotenv
try:
    from dotenv import load_dotenv as _load
    _load(override=False)   # не перетирає вже встановлені env vars
except ImportError:
    pass   # python-dotenv не обов'язковий — можна export вручну
