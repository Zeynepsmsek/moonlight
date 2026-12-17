from __future__ import annotations

import sqlite3
from typing import Optional

from app.models import (
    HavaKaydiOut,
    RiskEtkenleriOut,
    YolRiskOut,
)
from app.weather import get_weather_for_district_hour, normalize_hour

ROAD_TYPE_SCORES = {
    "asfalt": 0,
    "stabilize": 1,
    "toprak": 2,
}


def compute_road_risk(
    tip: str,
    en_yuksek_rakim_m: int,
    kar_cm: float,
    ruzgar_kmh: float,
    sicaklik_c: float,
    manuel_durum: str = "acik",
) -> tuple[int, RiskEtkenleriOut, str, str]:
    """Calculate raw risk score, factor breakdown, calculated status, and final status."""
    yol_tipi_puani = ROAD_TYPE_SCORES.get(tip.strip().lower(), 0)

    if kar_cm >= 50:
        kar_puani = 3
    elif kar_cm >= 30:
        kar_puani = 2
    elif kar_cm >= 10:
        kar_puani = 1
    else:
        kar_puani = 0

    if ruzgar_kmh >= 60:
        ruzgar_puani = 2
    elif ruzgar_kmh >= 40:
        ruzgar_puani = 1
    else:
        ruzgar_puani = 0

    rakim_puani = 1 if en_yuksek_rakim_m >= 1800 else 0
    buzlanma_puani = 1 if sicaklik_c <= -10 else 0

    ham_skor = yol_tipi_puani + kar_puani + ruzgar_puani + rakim_puani + buzlanma_puani

    if ham_skor <= 2:
        hesaplanan_durum = "acik"
    elif ham_skor <= 4:
        hesaplanan_durum = "riskli"
    else:
        hesaplanan_durum = "kapali"

    manuel_norm = manuel_durum.strip().lower()
    if manuel_norm == "kapali":
        nihai_durum = "kapali"
    elif manuel_norm == "riskli":
        nihai_durum = "kapali" if hesaplanan_durum == "kapali" else "riskli"
    else:
        nihai_durum = hesaplanan_durum

    etkenler = RiskEtkenleriOut(
        yol_tipi_puani=yol_tipi_puani,
        kar_puani=kar_puani,
        ruzgar_puani=ruzgar_puani,
        rakim_puani=rakim_puani,
        buzlanma_puani=buzlanma_puani,
    )
    return ham_skor, etkenler, hesaplanan_durum, nihai_durum


def evaluate_all_roads_risk(
    conn: sqlite3.Connection,
    saat: str | int,
    durum: Optional[str] = None,
    tip: Optional[str] = None,
    hava_bolgesi: Optional[str] = None,
) -> list[YolRiskOut]:
    """Evaluate dynamic risk for all (or filtered) roads at a given hour."""
    _, saat_str = normalize_hour(saat)

    clauses: list[str] = []
    params: list[str] = []
    if tip:
        clauses.append("LOWER(y.tip) = LOWER(?)")
        params.append(tip.strip())
    if hava_bolgesi:
        clauses.append("LOWER(y.hava_bolgesi) = LOWER(?)")
        params.append(hava_bolgesi.strip())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT
            y.id,
            y.baslangic,
            y.bitis,
            b.ad AS baslangic_ad,
            e.ad AS bitis_ad,
            y.uzunluk_km,
            y.tip,
            y.en_yuksek_rakim_m,
            y.durum AS manuel_durum,
            y.hava_bolgesi
        FROM yollar y
        JOIN yerlesimler b ON b.id = y.baslangic
        JOIN yerlesimler e ON e.id = y.bitis
        {where_sql}
        ORDER BY y.id ASC
        """,
        params,
    ).fetchall()

    weather_cache: dict[str, HavaKaydiOut] = {}
    results: list[YolRiskOut] = []

    durum_filter = durum.strip().lower() if durum else None

    for row in rows:
        bolge = row["hava_bolgesi"]
        if bolge not in weather_cache:
            weather_cache[bolge] = get_weather_for_district_hour(bolge, saat_str)
        hava = weather_cache[bolge]

        ham_skor, etkenler, hesaplanan_durum, nihai_durum = compute_road_risk(
            tip=row["tip"],
            en_yuksek_rakim_m=row["en_yuksek_rakim_m"],
            kar_cm=hava.kar_cm,
            ruzgar_kmh=hava.ruzgar_kmh,
            sicaklik_c=hava.sicaklik_c,
            manuel_durum=row["manuel_durum"],
        )

        if durum_filter and nihai_durum != durum_filter:
            continue

        results.append(
            YolRiskOut(
                id=row["id"],
                baslangic=row["baslangic"],
                bitis=row["bitis"],
                baslangic_ad=row["baslangic_ad"],
                bitis_ad=row["bitis_ad"],
                uzunluk_km=row["uzunluk_km"],
                tip=row["tip"],
                en_yuksek_rakim_m=row["en_yuksek_rakim_m"],
                durum=nihai_durum,
                hava_bolgesi=bolge,
                saat=saat_str,
                ham_skor=ham_skor,
                etkenler=etkenler,
                hesaplanan_durum=hesaplanan_durum,
                manuel_durum=row["manuel_durum"],
                nihai_durum=nihai_durum,
                hava=hava,
            )
        )

    return results
