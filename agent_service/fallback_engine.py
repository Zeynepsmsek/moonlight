from __future__ import annotations

import heapq
from collections import defaultdict
from typing import Any, Optional

from agent_service.cache import get_cached_weather_for_district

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
) -> tuple[int, dict[str, int], str, str]:
    """Deterministic Module 2 risk calculation rules (exact mirror of app.risk)."""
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

    etkenler = {
        "yol_tipi_puani": yol_tipi_puani,
        "kar_puani": kar_puani,
        "ruzgar_puani": ruzgar_puani,
        "rakim_puani": rakim_puani,
        "buzlanma_puani": buzlanma_puani,
    }
    return ham_skor, etkenler, hesaplanan_durum, nihai_durum


def evaluate_roads_from_cache(
    roads: list[dict[str, Any]],
    weather_snapshot: dict[str, Any],
    saat: str,
) -> list[dict[str, Any]]:
    """Compute risk for every road using last-known cached weather data."""
    results: list[dict[str, Any]] = []
    for road in roads:
        bolge = road["hava_bolgesi"]
        hava = get_cached_weather_for_district(weather_snapshot, bolge, saat)
        if hava is None:
            # If this specific district wasn't cached yet, try any available record conservatively
            latest_map = weather_snapshot.get("latest_by_district", {})
            if latest_map:
                hava = next(iter(latest_map.values()))
            else:
                raise ValueError(f"Önbellekte '{bolge}' için hava verisi bulunamadı.")

        manuel_durum = str(road.get("manuel_durum") or road.get("durum") or "acik")
        ham_skor, etkenler, hesaplanan_durum, nihai_durum = compute_road_risk(
            tip=str(road["tip"]),
            en_yuksek_rakim_m=int(road["en_yuksek_rakim_m"]),
            kar_cm=float(hava["kar_cm"]),
            ruzgar_kmh=float(hava["ruzgar_kmh"]),
            sicaklik_c=float(hava["sicaklik_c"]),
            manuel_durum=manuel_durum,
        )

        results.append(
            {
                "id": road["id"],
                "baslangic": road["baslangic"],
                "bitis": road["bitis"],
                "baslangic_ad": road["baslangic_ad"],
                "bitis_ad": road["bitis_ad"],
                "uzunluk_km": float(road["uzunluk_km"]),
                "tip": road["tip"],
                "en_yuksek_rakim_m": int(road["en_yuksek_rakim_m"]),
                "durum": nihai_durum,
                "hava_bolgesi": bolge,
                "saat": saat,
                "ham_skor": ham_skor,
                "etkenler": etkenler,
                "hesaplanan_durum": hesaplanan_durum,
                "manuel_durum": manuel_durum,
                "nihai_durum": nihai_durum,
                "hava": hava,
            }
        )
    return results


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


def find_nearest_hospital_route_local(
    settlements: list[dict[str, Any]],
    risk_roads: list[dict[str, Any]],
    kaynak: str,
    arac: str,
    saat: str,
) -> dict[str, Any]:
    """Compute shortest hospital route using Dijkstra (exact mirror of app.routing)."""
    settlements_by_id = {s["id"]: s for s in settlements}
    source_node = settlements_by_id[kaynak]

    adj: dict[str, list[tuple[str, float, dict[str, Any]]]] = defaultdict(list)
    for road in risk_roads:
        cost = _edge_cost(float(road["uzunluk_km"]), str(road["nihai_durum"]), arac)
        if cost is None:
            continue
        adj[road["baslangic"]].append((road["bitis"], cost, road))
        adj[road["bitis"]].append((road["baslangic"], cost, road))

    dist: dict[str, float] = {kaynak: 0.0}
    prev: dict[str, tuple[str, dict[str, Any], float]] = {}
    heap: list[tuple[float, str]] = [(0.0, kaynak)]
    visited: set[str] = set()
    target_hospital_id: Optional[str] = None

    while heap:
        curr_cost, u = heapq.heappop(heap)
        if u in visited:
            continue
        visited.add(u)

        if bool(settlements_by_id[u].get("hastane", False)):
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

    if target_hospital_id is None:
        return {
            "durum": "ULAŞILAMAZ",
            "kaynak": source_node,
            "arac": arac,
            "saat": saat,
            "hastane": None,
            "maliyet": None,
            "toplam_km": None,
            "yol_idleri": [],
            "yollar": [],
            "yerlesimler": [],
            "aciklama": "Seçilen saat ve araç tipi için hiçbir hastaneye ulaşılabilir rota bulunamadı.",
        }

    node_ids: list[str] = []
    road_steps_rev: list[dict[str, Any]] = []
    curr = target_hospital_id
    while curr != kaynak:
        node_ids.append(curr)
        parent, road, step_cost = prev[curr]
        road_steps_rev.append(
            {
                "id": road["id"],
                "baslangic": parent,
                "bitis": curr,
                "baslangic_ad": settlements_by_id[parent]["ad"],
                "bitis_ad": settlements_by_id[curr]["ad"],
                "uzunluk_km": float(road["uzunluk_km"]),
                "tip": road["tip"],
                "durum": road["nihai_durum"],
                "hava_bolgesi": road["hava_bolgesi"],
                "ham_skor": road["ham_skor"],
                "maliyet": round(step_cost, 2),
            }
        )
        curr = parent
    node_ids.append(kaynak)
    node_ids.reverse()
    road_steps = list(reversed(road_steps_rev))

    hospital_node = settlements_by_id[target_hospital_id]
    total_cost = round(dist[target_hospital_id], 2)
    total_km = round(sum(step["uzunluk_km"] for step in road_steps), 2)

    return {
        "durum": "BULUNDU",
        "kaynak": source_node,
        "arac": arac,
        "saat": saat,
        "hastane": {
            "id": hospital_node["id"],
            "ad": hospital_node["ad"],
            "ilce": hospital_node["ilce"],
            "lat": hospital_node["lat"],
            "lon": hospital_node["lon"],
        },
        "maliyet": total_cost,
        "toplam_km": total_km,
        "yol_idleri": [step["id"] for step in road_steps],
        "yollar": road_steps,
        "yerlesimler": [settlements_by_id[nid] for nid in node_ids],
        "aciklama": (
            f"{source_node['ad']} konumundan en yakın hastane ({hospital_node['ad']}) "
            f"toplam {total_cost} maliyetle ({total_km} km) bulundu."
        ),
    }
