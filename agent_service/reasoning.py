from __future__ import annotations

from collections import defaultdict, deque
from typing import Any, Optional


def _fmt_num(value: Optional[float | int]) -> str:
    if value is None:
        return "0"
    num = float(value)
    if num.is_integer():
        return str(int(num))
    return f"{num:.2f}".rstrip("0").rstrip(".")


def describe_road_factors(road_risk: dict[str, Any]) -> str:
    """Produce a deterministic Turkish factor description from engine risk output."""
    etkenler = road_risk.get("etkenler") or {}
    hava = road_risk.get("hava") or {}
    parts: list[str] = []

    manuel = str(road_risk.get("manuel_durum", "acik")).lower()
    hesaplanan = str(road_risk.get("hesaplanan_durum", "acik")).lower()
    nihai = str(road_risk.get("nihai_durum", road_risk.get("durum", "acik"))).lower()

    if manuel == "kapali" and nihai == "kapali":
        parts.append("manuel kapalı")
    elif manuel == "riskli" and hesaplanan == "acik" and nihai == "riskli":
        parts.append("manuel riskli")

    yol_tipi_p = int(etkenler.get("yol_tipi_puani", 0))
    kar_p = int(etkenler.get("kar_puani", 0))
    ruzgar_p = int(etkenler.get("ruzgar_puani", 0))
    rakim_p = int(etkenler.get("rakim_puani", 0))
    buzlanma_p = int(etkenler.get("buzlanma_puani", 0))

    if yol_tipi_p > 0:
        parts.append(f"{road_risk.get('tip', 'yol')} yol (+{yol_tipi_p})")
    if kar_p > 0:
        kar_cm = _fmt_num(hava.get("kar_cm", 0))
        parts.append(f"kar {kar_cm} cm (+{kar_p})")
    if ruzgar_p > 0:
        ruzgar_kmh = _fmt_num(hava.get("ruzgar_kmh", 0))
        parts.append(f"rüzgâr {ruzgar_kmh} km/s (+{ruzgar_p})")
    if rakim_p > 0:
        rakim_m = int(road_risk.get("en_yuksek_rakim_m", 0))
        parts.append(f"rakım {rakim_m} m (+{rakim_p})")
    if buzlanma_p > 0:
        sicaklik = _fmt_num(hava.get("sicaklik_c", 0))
        parts.append(f"buzlanma {sicaklik}°C (+{buzlanma_p})")

    if not parts:
        return "ek risk etkeni yok"
    return ", ".join(parts)


def _reachable_component(
    kaynak_id: str,
    risk_roads: list[dict[str, Any]],
    arac: str,
) -> set[str]:
    """Find all settlement IDs reachable from kaynak_id with the chosen vehicle."""
    adj: dict[str, list[str]] = defaultdict(list)
    for road in risk_roads:
        durum = road.get("nihai_durum") or road.get("durum")
        if durum == "acik" or (durum == "riskli" and arac == "4x4"):
            adj[road["baslangic"]].append(road["bitis"])
            adj[road["bitis"]].append(road["baslangic"])

    visited: set[str] = {kaynak_id}
    queue: deque[str] = deque([kaynak_id])
    while queue:
        node = queue.popleft()
        for nb in adj.get(node, []):
            if nb not in visited:
                visited.add(nb)
                queue.append(nb)
    return visited


def build_decision_response(
    soru: str,
    route_data: dict[str, Any],
    risk_roads: list[dict[str, Any]],
    hava_verisi: str,
    fallback_used: bool = False,
    trace_id: Optional[str] = None,
) -> dict[str, Any]:
    """Assemble the final reasoned JSON strictly from engine-computed numbers."""
    risk_by_id = {r["id"]: r for r in risk_roads}
    kaynak = route_data["kaynak"]
    kaynak_id = kaynak["id"]
    kaynak_ad = kaynak["ad"]
    kaynak_ilce = str(kaynak.get("ilce", ""))
    arac = route_data["arac"]
    saat = route_data.get("saat") or ""
    durum = route_data["durum"]
    rota_ids: list[str] = list(route_data.get("yol_idleri") or [])
    rota_steps: list[dict[str, Any]] = list(route_data.get("yollar") or [])
    route_node_ids: set[str] = {n["id"] for n in (route_data.get("yerlesimler") or [])} | {kaynak_id}

    fallback_suffix = (
        " (Güncel hava verisi alınamadığı için son bilinen hava verisiyle hesaplandı.)"
        if fallback_used
        else ""
    )

    if durum == "BULUNDU":
        hastane = route_data["hastane"]
        maliyet_str = _fmt_num(route_data.get("maliyet"))
        if rota_ids:
            cevap = f"{hastane['ad']}, {maliyet_str} birim maliyetle ulaşılır.{fallback_suffix}"
        else:
            cevap = (
                f"{hastane['ad']} konumunda zaten hastane bulunmaktadır; "
                f"0 birim maliyetle ulaşılır.{fallback_suffix}"
            )
    else:
        cevap = (
            f"ULAŞILAMAZ: {kaynak_ad} ({kaynak_id}) konumundan {saat} saatinde "
            f"{arac} araçla ulaşılabilir hastane rotası bulunamadı.{fallback_suffix}"
        )

    gerekce: list[str] = []

    # 1. Selected route roads with exact status, score, cost, and factors
    for step in rota_steps:
        rid = step["id"]
        r_info = risk_by_id.get(rid)
        skor = r_info["ham_skor"] if r_info else step.get("ham_skor")
        r_durum = r_info["nihai_durum"] if r_info else step.get("durum")
        maliyet_str = _fmt_num(step.get("maliyet"))
        km_str = _fmt_num(step.get("uzunluk_km"))
        factor_text = describe_road_factors(r_info) if r_info else ""
        multiplier_note = " — 1.5x risk çarpanı" if r_durum == "riskli" else ""
        gerekce.append(
            f"{rid} {r_durum} (skor {skor}, {km_str} km, maliyet {maliyet_str}{multiplier_note}): {factor_text}"
        )

    # 2. Relevant closed (and blocking) roads with exact reasons
    closed_roads = [r for r in risk_roads if r.get("nihai_durum") == "kapali"]
    selected_closed: list[dict[str, Any]] = []
    seen_ids: set[str] = set(rota_ids)

    if durum == "ULAŞILAMAZ":
        reachable = _reachable_component(kaynak_id, risk_roads, arac)
        # First include blocking closed roads incident to the reachable component
        for road in closed_roads:
            if road["baslangic"] in reachable or road["bitis"] in reachable:
                if road["id"] not in seen_ids:
                    selected_closed.append(road)
                    seen_ids.add(road["id"])
        # If standart vehicle is blocked by riskli roads on the frontier, explain those too
        if arac == "standart":
            for road in risk_roads:
                if road.get("nihai_durum") == "riskli" and (
                    road["baslangic"] in reachable or road["bitis"] in reachable
                ):
                    if road["id"] not in seen_ids:
                        reason = describe_road_factors(road)
                        gerekce.append(
                            f"{road['id']} riskli (skor {road['ham_skor']}): "
                            f"standart araç riskli yoldan geçemez ({reason})"
                        )
                        seen_ids.add(road["id"])
    else:
        # Closed roads touching source or route nodes first
        for road in closed_roads:
            if road["baslangic"] in route_node_ids or road["bitis"] in route_node_ids:
                if road["id"] not in seen_ids:
                    selected_closed.append(road)
                    seen_ids.add(road["id"])
        # Then closed roads in the same district
        for road in closed_roads:
            if str(road.get("hava_bolgesi", "")).lower() == kaynak_ilce.lower():
                if road["id"] not in seen_ids:
                    selected_closed.append(road)
                    seen_ids.add(road["id"])

    # If no local closed roads were found, include up to 3 network closed roads for full situational context
    if not selected_closed and closed_roads:
        for road in closed_roads[:3]:
            if road["id"] not in seen_ids:
                selected_closed.append(road)
                seen_ids.add(road["id"])

    for road in selected_closed:
        reason = describe_road_factors(road)
        gerekce.append(f"{road['id']} kapali (skor {road['ham_skor']}): {reason}")

    if not gerekce and durum == "BULUNDU" and not rota_ids:
        gerekce.append(f"{kaynak_ad} ({kaynak_id}) doğrudan hastane bulunan merkezdir.")

    response: dict[str, Any] = {
        "soru": soru,
        "cevap": cevap,
        "rota": rota_ids,
        "gerekce": gerekce,
        "hava_verisi": hava_verisi,
        "detay": {
            "durum": durum,
            "kaynak_id": kaynak_id,
            "kaynak_ad": kaynak_ad,
            "hastane_id": route_data["hastane"]["id"] if route_data.get("hastane") else None,
            "hastane_ad": route_data["hastane"]["ad"] if route_data.get("hastane") else None,
            "arac": arac,
            "saat": saat,
            "maliyet": route_data.get("maliyet"),
            "toplam_km": route_data.get("toplam_km"),
            "yerlesimler": route_data.get("yerlesimler") or [],
        },
    }
    if trace_id:
        response["trace_id"] = trace_id
    return response
