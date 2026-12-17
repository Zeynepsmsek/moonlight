from __future__ import annotations

import json
from functools import lru_cache
from typing import Optional

from fastapi import HTTPException

from app.db import _resolve_data_file
from app.models import HavaKaydiOut


def normalize_hour(saat: str | int) -> tuple[int, str]:
    """Parse hour inputs like 5, '5', '05', '05:00' into (hour_int, 'HH:00')."""
    raw = str(saat).strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Saat parametresi boş olamaz.")

    if ":" in raw:
        parts = raw.split(":")
        if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
            raise HTTPException(
                status_code=400,
                detail=f"Geçersiz saat formatı: '{saat}'. Örnek formatlar: 5, 05, 05:00.",
            )
        hour_int = int(parts[0])
        minute_int = int(parts[1])
        if minute_int != 0:
            raise HTTPException(
                status_code=400,
                detail=f"Geçersiz dakika değeri: '{saat}'. Saatlik kayıtlar için ':00' kullanın.",
            )
    elif raw.isdigit():
        hour_int = int(raw)
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Geçersiz saat değeri: '{saat}'. 0-23 arası veya HH:00 formatında olmalıdır.",
        )

    if not (0 <= hour_int <= 23):
        raise HTTPException(
            status_code=400,
            detail=f"Saat aralığı geçersiz: '{saat}'. Değer 0 ile 23 arasında olmalıdır.",
        )

    return hour_int, f"{hour_int:02d}:00"


@lru_cache(maxsize=1)
def load_weather_records() -> tuple[HavaKaydiOut, ...]:
    """Load and cache all weather entries from hava.json."""
    path = _resolve_data_file("hava.json")
    with path.open("r", encoding="utf-8") as f:
        raw_items = json.load(f)

    records: list[HavaKaydiOut] = []
    for item in raw_items:
        zaman = str(item["zaman"])
        hour_str = zaman[11:16] if len(zaman) >= 16 else "00:00"
        records.append(
            HavaKaydiOut(
                ilce=item["ilce"],
                zaman=zaman,
                saat=hour_str,
                kar_cm=float(item["kar_cm"]),
                ruzgar_kmh=float(item["ruzgar_kmh"]),
                sicaklik_c=float(item["sicaklik_c"]),
            )
        )
    return tuple(records)


@lru_cache(maxsize=1)
def _weather_index() -> tuple[dict[tuple[str, str], HavaKaydiOut], dict[str, str]]:
    by_key: dict[tuple[str, str], HavaKaydiOut] = {}
    districts: dict[str, str] = {}
    for rec in load_weather_records():
        key_ilce = rec.ilce.lower()
        districts[key_ilce] = rec.ilce
        by_key[(key_ilce, rec.saat)] = rec
    return by_key, districts


def get_weather_for_district_hour(ilce: str, saat: str | int) -> HavaKaydiOut:
    """Return a single weather record for a district and hour, raising 400/404 if invalid."""
    _, saat_str = normalize_hour(saat)
    by_key, districts = _weather_index()
    key_ilce = ilce.strip().lower()
    if key_ilce not in districts:
        raise HTTPException(status_code=404, detail=f"İlçe hava verisi bulunamadı: '{ilce}'")
    record = by_key.get((key_ilce, saat_str))
    if record is None:
        raise HTTPException(
            status_code=404,
            detail=f"'{ilce}' ilçesi için '{saat_str}' saatine ait hava kaydı bulunamadı.",
        )
    return record


def query_weather(
    ilce: Optional[str] = None,
    saat: Optional[str | int] = None,
) -> list[HavaKaydiOut]:
    """Query weather records optionally filtered by district and/or hour."""
    records = load_weather_records()
    _, districts = _weather_index()

    target_ilce: Optional[str] = None
    if ilce is not None and ilce.strip() != "":
        key_ilce = ilce.strip().lower()
        if key_ilce not in districts:
            raise HTTPException(status_code=404, detail=f"İlçe hava verisi bulunamadı: '{ilce}'")
        target_ilce = key_ilce

    target_saat: Optional[str] = None
    if saat is not None and str(saat).strip() != "":
        _, target_saat = normalize_hour(saat)

    result = [
        rec
        for rec in records
        if (target_ilce is None or rec.ilce.lower() == target_ilce)
        and (target_saat is None or rec.saat == target_saat)
    ]
    return result
