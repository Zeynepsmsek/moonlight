from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CORE_SERVICE_URL = "http://127.0.0.1:8000"
DEFAULT_INTERNAL_API_KEY = "kis-kalkani-dev-key"
DEFAULT_WEATHER_CACHE_PATH = BASE_DIR / "cache" / "son_hava.json"


def is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def get_core_service_url() -> str:
    return os.getenv("CORE_SERVICE_URL", DEFAULT_CORE_SERVICE_URL).rstrip("/")


def get_internal_api_key() -> str:
    return os.getenv("INTERNAL_API_KEY", DEFAULT_INTERNAL_API_KEY)


def get_weather_cache_path() -> Path:
    raw = os.getenv("WEATHER_CACHE_PATH", "").strip()
    if not raw:
        return DEFAULT_WEATHER_CACHE_PATH
    path = Path(raw)
    if not path.is_absolute():
        return BASE_DIR / path
    return path


def is_weather_force_fail() -> bool:
    return is_truthy(os.getenv("WEATHER_FORCE_FAIL"))


def get_gemini_api_key() -> str:
    return os.getenv("GEMINI_API_KEY", "").strip()


def get_openai_api_key() -> str:
    return os.getenv("OPENAI_API_KEY", "").strip()
