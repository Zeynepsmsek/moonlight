from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Optional

from fastapi import HTTPException

from app.models import (
    VALID_ROAD_STATUSES,
    VALID_SETTLEMENT_SORT_FIELDS,
    VALID_SORT_ORDERS,
    BagliYolOut,
    YerlesimDetayOut,
    YerlesimOut,
    YolDetayOut,
    YolDurumGuncelleOut,
    YolGecmisiOut,
    YolOut,
)


def _row_to_yerlesim(row: sqlite3.Row) -> YerlesimOut:
    return YerlesimOut(
        id=row["id"],
        ad=row["ad"],
        ilce=row["ilce"],
        tur=row["tur"],
        lat=row["lat"],
        lon=row["lon"],
        rakim_m=row["rakim_m"],
        nufus=row["nufus"],
        hastane=bool(row["hastane"]),
    )


def _row_to_yol(row: sqlite3.Row) -> YolOut:
    return YolOut(
        id=row["id"],
        baslangic=row["baslangic"],
        bitis=row["bitis"],
        baslangic_ad=row["baslangic_ad"],
        bitis_ad=row["bitis_ad"],
        uzunluk_km=row["uzunluk_km"],
        tip=row["tip"],
        en_yuksek_rakim_m=row["en_yuksek_rakim_m"],
        durum=row["durum"],
        hava_bolgesi=row["hava_bolgesi"],
    )


def _row_to_gecmis(row: sqlite3.Row) -> YolGecmisiOut:
    return YolGecmisiOut(
        id=row["id"],
        yol_id=row["yol_id"],
        kim=row["kim"],
        zaman=row["zaman"],
        eski_durum=row["eski_durum"],
        yeni_durum=row["yeni_durum"],
        gerekce=row["gerekce"],
    )


def list_settlements(
    conn: sqlite3.Connection,
    ilce: Optional[str] = None,
    sort_by: Optional[str] = None,
    order: str = "asc",
) -> list[YerlesimOut]:
    """List settlements with optional district filter and safe sorting."""
    normalized_order = order.lower()
    if normalized_order not in VALID_SORT_ORDERS:
        raise HTTPException(
            status_code=400,
            detail=f"Geçersiz sıralama yönü: '{order}'. Geçerli değerler: {', '.join(VALID_SORT_ORDERS)}.",
        )

    order_sql = "ASC" if normalized_order == "asc" else "DESC"

    if sort_by is not None:
        if sort_by not in VALID_SETTLEMENT_SORT_FIELDS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Geçersiz sıralama alanı: '{sort_by}'. "
                    f"Geçerli alanlar: {', '.join(VALID_SETTLEMENT_SORT_FIELDS)}."
                ),
            )
        if sort_by == "nufus":
            # Keep district centers with NULL population at the end in both sort directions.
            order_clause = f"CASE WHEN nufus IS NULL THEN 1 ELSE 0 END, nufus {order_sql}, ad ASC"
        else:
            order_clause = f"{sort_by} {order_sql}, id ASC"
    else:
        order_clause = f"CASE WHEN tur = 'merkez' THEN 0 ELSE 1 END, ad {order_sql}"

    query = "SELECT id, ad, ilce, tur, lat, lon, rakim_m, nufus, hastane FROM yerlesimler"
    params: list[str] = []
    if ilce:
        query += " WHERE LOWER(ilce) = LOWER(?)"
        params.append(ilce.strip())

    query += f" ORDER BY {order_clause}"
    rows = conn.execute(query, params).fetchall()
    return [_row_to_yerlesim(r) for r in rows]


def get_settlement_detail(conn: sqlite3.Connection, yerlesim_id: str) -> YerlesimDetayOut:
    """Return a settlement with its bidirectional connected roads and neighbor settlements."""
    row = conn.execute(
        "SELECT id, ad, ilce, tur, lat, lon, rakim_m, nufus, hastane FROM yerlesimler WHERE id = ?",
        (yerlesim_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Yerleşim bulunamadı: '{yerlesim_id}'")

    road_rows = conn.execute(
        """
        SELECT
            y.id,
            y.baslangic,
            y.bitis,
            y.uzunluk_km,
            y.tip,
            y.en_yuksek_rakim_m,
            y.durum,
            y.hava_bolgesi,
            k.id AS komsu_id,
            k.ad AS komsu_ad,
            k.ilce AS komsu_ilce,
            k.tur AS komsu_tur,
            k.lat AS komsu_lat,
            k.lon AS komsu_lon,
            k.rakim_m AS komsu_rakim_m,
            k.nufus AS komsu_nufus,
            k.hastane AS komsu_hastane
        FROM yollar y
        JOIN yerlesimler k
          ON k.id = CASE WHEN y.baslangic = ? THEN y.bitis ELSE y.baslangic END
        WHERE y.baslangic = ? OR y.bitis = ?
        ORDER BY y.id ASC
        """,
        (yerlesim_id, yerlesim_id, yerlesim_id),
    ).fetchall()

    bagli_yollar: list[BagliYolOut] = []
    neighbors_by_id: dict[str, YerlesimOut] = {}

    for r in road_rows:
        bagli_yollar.append(
            BagliYolOut(
                id=r["id"],
                baslangic=r["baslangic"],
                bitis=r["bitis"],
                uzunluk_km=r["uzunluk_km"],
                tip=r["tip"],
                en_yuksek_rakim_m=r["en_yuksek_rakim_m"],
                durum=r["durum"],
                hava_bolgesi=r["hava_bolgesi"],
                komsu_id=r["komsu_id"],
                komsu_ad=r["komsu_ad"],
                komsu_ilce=r["komsu_ilce"],
                komsu_tur=r["komsu_tur"],
            )
        )
        if r["komsu_id"] not in neighbors_by_id:
            neighbors_by_id[r["komsu_id"]] = YerlesimOut(
                id=r["komsu_id"],
                ad=r["komsu_ad"],
                ilce=r["komsu_ilce"],
                tur=r["komsu_tur"],
                lat=r["komsu_lat"],
                lon=r["komsu_lon"],
                rakim_m=r["komsu_rakim_m"],
                nufus=r["komsu_nufus"],
                hastane=bool(r["komsu_hastane"]),
            )

    base = _row_to_yerlesim(row)
    return YerlesimDetayOut(
        **base.model_dump(),
        bagli_yollar=bagli_yollar,
        komsu_yerlesimler=list(neighbors_by_id.values()),
    )


def list_roads(
    conn: sqlite3.Connection,
    durum: Optional[str] = None,
    tip: Optional[str] = None,
    hava_bolgesi: Optional[str] = None,
) -> list[YolOut]:
    """List roads with optional filtering by status, surface type, and weather zone."""
    clauses: list[str] = []
    params: list[str] = []

    if durum:
        clauses.append("LOWER(y.durum) = LOWER(?)")
        params.append(durum.strip())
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
            y.durum,
            y.hava_bolgesi
        FROM yollar y
        JOIN yerlesimler b ON b.id = y.baslangic
        JOIN yerlesimler e ON e.id = y.bitis
        {where_sql}
        ORDER BY y.id ASC
        """,
        params,
    ).fetchall()
    return [_row_to_yol(r) for r in rows]


def get_road_history(conn: sqlite3.Connection, yol_id: str) -> list[YolGecmisiOut]:
    """Return status change history for a road, raising 404 if the road does not exist."""
    exists = conn.execute("SELECT 1 FROM yollar WHERE id = ?", (yol_id,)).fetchone()
    if exists is None:
        raise HTTPException(status_code=404, detail=f"Yol bulunamadı: '{yol_id}'")

    rows = conn.execute(
        """
        SELECT id, yol_id, kim, zaman, eski_durum, yeni_durum, gerekce
        FROM yol_gecmisi
        WHERE yol_id = ?
        ORDER BY id DESC
        """,
        (yol_id,),
    ).fetchall()
    return [_row_to_gecmis(r) for r in rows]


def get_road_detail(conn: sqlite3.Connection, yol_id: str) -> YolDetayOut:
    """Return full road details including endpoint coordinates and change history."""
    row = conn.execute(
        """
        SELECT
            y.id,
            y.baslangic,
            y.bitis,
            b.ad AS baslangic_ad,
            b.lat AS baslangic_lat,
            b.lon AS baslangic_lon,
            e.ad AS bitis_ad,
            e.lat AS bitis_lat,
            e.lon AS bitis_lon,
            y.uzunluk_km,
            y.tip,
            y.en_yuksek_rakim_m,
            y.durum,
            y.hava_bolgesi
        FROM yollar y
        JOIN yerlesimler b ON b.id = y.baslangic
        JOIN yerlesimler e ON e.id = y.bitis
        WHERE y.id = ?
        """,
        (yol_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Yol bulunamadı: '{yol_id}'")

    gecmis = get_road_history(conn, yol_id)
    return YolDetayOut(
        id=row["id"],
        baslangic=row["baslangic"],
        bitis=row["bitis"],
        baslangic_ad=row["baslangic_ad"],
        bitis_ad=row["bitis_ad"],
        baslangic_lat=row["baslangic_lat"],
        baslangic_lon=row["baslangic_lon"],
        bitis_lat=row["bitis_lat"],
        bitis_lon=row["bitis_lon"],
        uzunluk_km=row["uzunluk_km"],
        tip=row["tip"],
        en_yuksek_rakim_m=row["en_yuksek_rakim_m"],
        durum=row["durum"],
        hava_bolgesi=row["hava_bolgesi"],
        gecmis=gecmis,
    )


def update_road_status(
    conn: sqlite3.Connection,
    yol_id: str,
    yeni_durum: str,
    kim: str,
    gerekce: str,
) -> YolDurumGuncelleOut:
    """Update a road's status and append an audit entry to yol_gecmisi."""
    normalized_status = yeni_durum.strip().lower()
    if normalized_status not in VALID_ROAD_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Geçersiz yol durumu: '{yeni_durum}'. "
                f"Geçerli değerler: {', '.join(VALID_ROAD_STATUSES)}."
            ),
        )

    road_row = conn.execute("SELECT id, durum FROM yollar WHERE id = ?", (yol_id,)).fetchone()
    if road_row is None:
        raise HTTPException(status_code=404, detail=f"Yol bulunamadı: '{yol_id}'")

    eski_durum = road_row["durum"]
    actor = kim.strip() or "Operatör"
    reason = gerekce.strip()
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")

    conn.execute(
        "UPDATE yollar SET durum = ? WHERE id = ?",
        (normalized_status, yol_id),
    )

    cursor = conn.execute(
        """
        INSERT INTO yol_gecmisi (yol_id, kim, zaman, eski_durum, yeni_durum, gerekce)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (yol_id, actor, timestamp, eski_durum, normalized_status, reason),
    )

    inserted_row = conn.execute(
        "SELECT id, yol_id, kim, zaman, eski_durum, yeni_durum, gerekce FROM yol_gecmisi WHERE id = ?",
        (cursor.lastrowid,),
    ).fetchone()

    yol_detay = get_road_detail(conn, yol_id)
    return YolDurumGuncelleOut(
        yol=yol_detay,
        gecmis_kaydi=_row_to_gecmis(inserted_row),
    )
