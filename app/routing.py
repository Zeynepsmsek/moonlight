from __future__ import annotations

import heapq
import sqlite3
from collections import defaultdict
from typing import Optional

from fastapi import HTTPException

from app.models import (
    VALID_VEHICLE_TYPES,
    RotaHedefOut,
    RotaSonucOut,
    RotaYolAdimiOut,
    YerlesimOut,
)
from app.risk import evaluate_all_roads_risk
from app.weather import normalize_hour


def _normalize_vehicle(arac: str) -> str:
    norm = arac.strip().lower()
    if norm not in VALID_VEHICLE_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Geçersiz araç tipi: '{arac}'. Geçerli değerler: {', '.join(VALID_VEHICLE_TYPES)}.",
        )
    return norm


def _edge_cost(uzunluk_km: float, durum: str, arac: str) -> Optional[float]:
    if durum == "kapali":
        return None
    if durum == "riskli":
        if arac == "standart":
            return None
        return uzunluk_km * 1.5
    if durum == "acik":
        return float(uzunluk_km)
    return None


def find_nearest_hospital_route(
    conn: sqlite3.Connection,
    kaynak: str,
    arac: str = "standart",
    saat: Optional[str | int] = None,
) -> RotaSonucOut:
    """Compute the lowest-cost route from a source settlement to any hospital using Dijkstra."""
    norm_arac = _normalize_vehicle(arac)
    saat_str: Optional[str] = None
    if saat is not None and str(saat).strip() != "":
        _, saat_str = normalize_hour(saat)

    settlement_rows = conn.execute(
        "SELECT id, ad, ilce, tur, lat, lon, rakim_m, nufus, hastane FROM yerlesimler"
    ).fetchall()
    settlements: dict[str, YerlesimOut] = {
        r["id"]: YerlesimOut(
            id=r["id"],
            ad=r["ad"],
            ilce=r["ilce"],
            tur=r["tur"],
            lat=r["lat"],
            lon=r["lon"],
            rakim_m=r["rakim_m"],
            nufus=r["nufus"],
            hastane=bool(r["hastane"]),
        )
        for r in settlement_rows
    }

    if kaynak not in settlements:
        raise HTTPException(status_code=404, detail=f"Kaynak yerleşim bulunamadı: '{kaynak}'")

    if saat_str is not None:
        road_items = evaluate_all_roads_risk(conn, saat=saat_str)
        roads_data = [
            {
                "id": r.id,
                "baslangic": r.baslangic,
                "bitis": r.bitis,
                "baslangic_ad": r.baslangic_ad,
                "bitis_ad": r.bitis_ad,
                "uzunluk_km": r.uzunluk_km,
                "tip": r.tip,
                "durum": r.nihai_durum,
                "hava_bolgesi": r.hava_bolgesi,
                "ham_skor": r.ham_skor,
            }
            for r in road_items
        ]
    else:
        raw_roads = conn.execute(
            """
            SELECT
                y.id,
                y.baslangic,
                y.bitis,
                b.ad AS baslangic_ad,
                e.ad AS bitis_ad,
                y.uzunluk_km,
                y.tip,
                y.durum,
                y.hava_bolgesi
            FROM yollar y
            JOIN yerlesimler b ON b.id = y.baslangic
            JOIN yerlesimler e ON e.id = y.bitis
            ORDER BY y.id ASC
            """
        ).fetchall()
        roads_data = [dict(r) | {"ham_skor": None} for r in raw_roads]

    adj: dict[str, list[tuple[str, float, dict]]] = defaultdict(list)
    for road in roads_data:
        cost = _edge_cost(road["uzunluk_km"], road["durum"], norm_arac)
        if cost is None:
            continue
        adj[road["baslangic"]].append((road["bitis"], cost, road))
        adj[road["bitis"]].append((road["baslangic"], cost, road))

    # Dijkstra from source node until the first hospital node is popped.
    dist: dict[str, float] = {kaynak: 0.0}
    prev: dict[str, tuple[str, dict, float]] = {}
    heap: list[tuple[float, str]] = [(0.0, kaynak)]
    visited: set[str] = set()
    target_hospital_id: Optional[str] = None

    while heap:
        curr_cost, u = heapq.heappop(heap)
        if u in visited:
            continue
        visited.add(u)

        if settlements[u].hastane:
            target_hospital_id = u
            break

        for v, edge_cost, road in adj.get(u, []):
            if v in visited:
                continue
            new_cost = curr_cost + edge_cost
            if new_cost < dist.get(v, float("inf")):
                dist[v] = new_cost
                prev[v] = (u, road, edge_cost)
                heapq.heappush(heap, (new_cost, v))

    source_node = settlements[kaynak]

    if target_hospital_id is None:
        return RotaSonucOut(
            durum="ULAŞILAMAZ",
            kaynak=source_node,
            arac=norm_arac,
            saat=saat_str,
            hastane=None,
            maliyet=None,
            toplam_km=None,
            yol_idleri=[],
            yollar=[],
            yerlesimler=[],
            aciklama="Seçilen saat ve araç tipi için hiçbir hastaneye ulaşılabilir rota bulunamadı.",
        )

    # Reconstruct path from source to target_hospital_id
    node_ids: list[str] = []
    road_steps_rev: list[RotaYolAdimiOut] = []
    curr = target_hospital_id
    while curr != kaynak:
        node_ids.append(curr)
        parent, road, step_cost = prev[curr]
        road_steps_rev.append(
            RotaYolAdimiOut(
                id=road["id"],
                baslangic=parent,
                bitis=curr,
                baslangic_ad=settlements[parent].ad,
                bitis_ad=settlements[curr].ad,
                uzunluk_km=road["uzunluk_km"],
                tip=road["tip"],
                durum=road["durum"],
                hava_bolgesi=road["hava_bolgesi"],
                ham_skor=road["ham_skor"],
                maliyet=round(step_cost, 2),
            )
        )
        curr = parent
    node_ids.append(kaynak)
    node_ids.reverse()
    road_steps = list(reversed(road_steps_rev))

    hospital_node = settlements[target_hospital_id]
    total_cost = round(dist[target_hospital_id], 2)
    total_km = round(sum(step.uzunluk_km for step in road_steps), 2)

    return RotaSonucOut(
        durum="BULUNDU",
        kaynak=source_node,
        arac=norm_arac,
        saat=saat_str,
        hastane=RotaHedefOut(
            id=hospital_node.id,
            ad=hospital_node.ad,
            ilce=hospital_node.ilce,
            lat=hospital_node.lat,
            lon=hospital_node.lon,
        ),
        maliyet=total_cost,
        toplam_km=total_km,
        yol_idleri=[step.id for step in road_steps],
        yollar=road_steps,
        yerlesimler=[settlements[nid] for nid in node_ids],
        aciklama=(
            f"{source_node.ad} konumundan en yakın hastane ({hospital_node.ad}) "
            f"toplam {total_cost} maliyetle ({total_km} km) bulundu."
        ),
    )
