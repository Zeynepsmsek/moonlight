from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from agent_service.config import get_weather_cache_path

_LOCK = threading.Lock()
_MEMORY_CACHE_BY_PATH: dict[str, dict[str, Any]] = {}


def _cache_key(path: Path) -> str:
    return str(path.resolve())


def _district_key(ilce: str) -> str:
    return ilce.replace("İ", "i").replace("I", "ı").strip().lower()


def save_weather_records(records: list[dict[str, Any]], cache_path: Optional[Path] = None) -> str:
    """Persist successful weather records in memory and cache/son_hava.json."""
    target = cache_path or get_weather_cache_path()
    key = _cache_key(target)
    updated_at = datetime.now().astimezone().isoformat(timespec="seconds")

    with _LOCK:
        existing = _MEMORY_CACHE_BY_PATH.get(key)
        if existing is None and target.is_file():
            try:
                existing = json.loads(target.read_text(encoding="utf-8"))
            except Exception:
                existing = None

        by_district_hour: dict[str, dict[str, Any]] = dict(
            (existing or {}).get("by_district_hour", {})
        )
        latest_by_district: dict[str, dict[str, Any]] = dict(
            (existing or {}).get("latest_by_district", {})
        )

        for rec in records:
            ilce = str(rec.get("ilce", "")).strip()
            saat = str(rec.get("saat", "")).strip()
            if not ilce:
                continue
            d_key = _district_key(ilce)
            if saat:
                by_district_hour[f"{d_key}|{saat}"] = rec
            latest_by_district[d_key] = rec

        snapshot: dict[str, Any] = {
            "updated_at": updated_at,
            "by_district_hour": by_district_hour,
            "latest_by_district": latest_by_district,
        }

        _MEMORY_CACHE_BY_PATH[key] = snapshot
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(target)

    return updated_at


def load_cached_weather(cache_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Load last-known weather snapshot from memory or disk cache."""
    target = cache_path or get_weather_cache_path()
    key = _cache_key(target)

    with _LOCK:
        cached = _MEMORY_CACHE_BY_PATH.get(key)
        if cached and (cached.get("by_district_hour") or cached.get("latest_by_district")):
            return cached

        if target.is_file():
            try:
                data = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(data, dict) and (
                    data.get("by_district_hour") or data.get("latest_by_district")
                ):
                    _MEMORY_CACHE_BY_PATH[key] = data
                    return data
            except Exception:
                return None
    return None


def get_cached_weather_for_district(
    snapshot: dict[str, Any],
    ilce: str,
    saat: str,
) -> Optional[dict[str, Any]]:
    """Lookup cached weather for (ilce, saat), falling back to latest record for that district."""
    d_key = _district_key(ilce)
    by_dh = snapshot.get("by_district_hour", {})
    exact = by_dh.get(f"{d_key}|{saat}")
    if exact:
        return exact
    latest = snapshot.get("latest_by_district", {}).get(d_key)
    if latest:
        return latest
    return None


def clear_memory_cache() -> None:
    """Clear in-memory cache dictionary (for isolated tests)."""
    with _LOCK:
        _MEMORY_CACHE_BY_PATH.clear()
