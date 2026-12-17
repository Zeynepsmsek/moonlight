from __future__ import annotations

import json
import sys
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.db import db_session, init_db  # noqa: E402


def _resolve_json(filename: str) -> Path:
    for candidate in (BASE_DIR / "data" / filename, BASE_DIR / filename):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Dosya bulunamadı: {filename}")


def apply_s1_closures_to_db(kapatma_data: dict) -> list[str]:
    """Initialize DB if needed and record S1 road closures into SQLite."""
    init_db()
    kapatilan_yollar: list[str] = list(kapatma_data.get("kapatilan_yollar", []))
    kim = (
        kapatma_data.get("kim")
        or kapatma_data.get("kaynak")
        or "AKOM - Fırtına Uyarısı 2027/03"
    )
    gerekce = kapatma_data.get("gerekce") or "Kuvvetli tipi"
    zaman = (
        kapatma_data.get("yayin_zamani")
        or datetime.now().astimezone().isoformat(timespec="seconds")
    )

    with db_session() as conn:
        for yol_id in kapatilan_yollar:
            row = conn.execute(
                "SELECT id, durum FROM yollar WHERE id = ?",
                (yol_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"S1 listesinde tanımlı yol DB'de bulunamadı: {yol_id}")

            eski_durum = row["durum"]
            already_logged = conn.execute(
                """
                SELECT 1 FROM yol_gecmisi
                WHERE yol_id = ? AND kim = ? AND yeni_durum = 'kapali' AND zaman = ?
                """,
                (yol_id, kim, zaman),
            ).fetchone()

            conn.execute(
                "UPDATE yollar SET durum = 'kapali' WHERE id = ?",
                (yol_id,),
            )

            if already_logged is None:
                conn.execute(
                    """
                    INSERT INTO yol_gecmisi (yol_id, kim, zaman, eski_durum, yeni_durum, gerekce)
                    VALUES (?, ?, ?, ?, 'kapali', ?)
                    """,
                    (yol_id, kim, zaman, eski_durum, gerekce),
                )

    return kapatilan_yollar


def analyze_isolated_villages(
    yerlesimler_data: dict,
    yollar_data: list[dict],
    kapatma_data: dict,
) -> tuple[list[str], list[dict], int]:
    """Run multi-source BFS from hospital centers over passable (acik/riskli) roads."""
    kapatilan_set = set(kapatma_data.get("kapatilan_yollar", []))
    merkezler = yerlesimler_data.get("merkezler", [])
    koyler = yerlesimler_data.get("koyler", [])

    adj: dict[str, list[str]] = defaultdict(list)
    for yol in yollar_data:
        effective_status = "kapali" if yol["id"] in kapatilan_set else yol["durum"]
        if effective_status in ("acik", "riskli"):
            u = yol["baslangic"]
            v = yol["bitis"]
            adj[u].append(v)
            adj[v].append(u)

    # All district centers have hospitals (merkezler).
    visited: set[str] = {m["id"] for m in merkezler}
    queue: deque[str] = deque(visited)

    while queue:
        current = queue.popleft()
        for neighbor in adj.get(current, []):
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append(neighbor)

    izole_koyler = sorted(
        [k for k in koyler if k["id"] not in visited],
        key=lambda k: k["id"],
    )
    toplam_nufus = sum(int(k.get("nufus") or 0) for k in izole_koyler)
    return sorted(kapatilan_set), izole_koyler, toplam_nufus


def main() -> None:
    yerlesimler_path = _resolve_json("yerlesimler.json")
    yollar_path = _resolve_json("yollar.json")
    kapatma_path = _resolve_json("S1_kapatma_listesi.json")

    with yerlesimler_path.open("r", encoding="utf-8") as f:
        yerlesimler_data = json.load(f)
    with yollar_path.open("r", encoding="utf-8") as f:
        yollar_data = json.load(f)
    with kapatma_path.open("r", encoding="utf-8") as f:
        kapatma_data = json.load(f)

    uygulanan_yollar = apply_s1_closures_to_db(kapatma_data)
    _, izole_koyler, toplam_nufus = analyze_isolated_villages(
        yerlesimler_data, yollar_data, kapatma_data
    )

    print("=== S1 FIRTINA UYARISI ANALİZ SONUCU ===")
    print(f"Kapatılan Yol ID'leri ({len(uygulanan_yollar)}): {', '.join(uygulanan_yollar)}")
    print("\nHastaneye Ulaşımı Kalmayan Köyler (ID sırasıyla):")
    if not izole_koyler:
        print("  (Yok)")
    else:
        for koy in izole_koyler:
            print(f"  - {koy['id']} | {koy['ad']} | Nüfus: {koy['nufus']}")
    print(f"\nTOPLAM İZOLE NÜFUS: {toplam_nufus}")


if __name__ == "__main__":
    main()
