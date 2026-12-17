from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "kis_kalkani.db"


def get_db_path() -> Path:
    """Return the active SQLite database path (overrideable via KIS_KALKANI_DB)."""
    env_path = os.getenv("KIS_KALKANI_DB")
    return Path(env_path) if env_path else DEFAULT_DB_PATH


def _resolve_data_file(filename: str) -> Path:
    """Look for a JSON seed file in `data/<filename>` first, then project root."""
    candidates = [
        BASE_DIR / "data" / filename,
        BASE_DIR / filename,
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError(
        f"Veri dosyası bulunamadı: '{filename}' (aranan yollar: {[str(p) for p in candidates]})"
    )


def create_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with Row factory and foreign key enforcement."""
    target = db_path or get_db_path()
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a managed SQLite connection with commit/rollback."""
    conn = create_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema(conn: sqlite3.Connection) -> None:
    """Create database tables and indexes if they do not exist."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS yerlesimler (
            id TEXT PRIMARY KEY,
            ad TEXT NOT NULL,
            ilce TEXT NOT NULL,
            tur TEXT NOT NULL CHECK(tur IN ('merkez', 'koy')),
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            rakim_m INTEGER NOT NULL,
            nufus INTEGER,
            hastane INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS yollar (
            id TEXT PRIMARY KEY,
            baslangic TEXT NOT NULL,
            bitis TEXT NOT NULL,
            uzunluk_km REAL NOT NULL,
            tip TEXT NOT NULL,
            en_yuksek_rakim_m INTEGER NOT NULL,
            durum TEXT NOT NULL CHECK(durum IN ('acik', 'riskli', 'kapali')),
            hava_bolgesi TEXT NOT NULL,
            FOREIGN KEY (baslangic) REFERENCES yerlesimler(id),
            FOREIGN KEY (bitis) REFERENCES yerlesimler(id)
        );

        CREATE TABLE IF NOT EXISTS yol_gecmisi (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            yol_id TEXT NOT NULL,
            kim TEXT NOT NULL,
            zaman TEXT NOT NULL,
            eski_durum TEXT NOT NULL,
            yeni_durum TEXT NOT NULL,
            gerekce TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (yol_id) REFERENCES yollar(id)
        );

        CREATE INDEX IF NOT EXISTS idx_yerlesimler_ilce ON yerlesimler(ilce);
        CREATE INDEX IF NOT EXISTS idx_yollar_baslangic ON yollar(baslangic);
        CREATE INDEX IF NOT EXISTS idx_yollar_bitis ON yollar(bitis);
        CREATE INDEX IF NOT EXISTS idx_yollar_durum ON yollar(durum);
        CREATE INDEX IF NOT EXISTS idx_yol_gecmisi_yol_id ON yol_gecmisi(yol_id);
        """
    )


def seed_initial_data(conn: sqlite3.Connection) -> None:
    """Idempotently import yerlesimler.json and yollar.json without duplicating rows."""
    yerlesimler_path = _resolve_data_file("yerlesimler.json")
    yollar_path = _resolve_data_file("yollar.json")

    with yerlesimler_path.open("r", encoding="utf-8") as f:
        yerlesim_data = json.load(f)

    with yollar_path.open("r", encoding="utf-8") as f:
        yol_data = json.load(f)

    settlement_rows: list[tuple] = []
    for item in yerlesim_data.get("merkezler", []):
        settlement_rows.append(
            (
                item["id"],
                item["ad"],
                item["ilce"],
                "merkez",
                float(item["lat"]),
                float(item["lon"]),
                int(item["rakim_m"]),
                item.get("nufus"),
                1 if item.get("hastane", False) else 0,
            )
        )

    for item in yerlesim_data.get("koyler", []):
        settlement_rows.append(
            (
                item["id"],
                item["ad"],
                item["ilce"],
                "koy",
                float(item["lat"]),
                float(item["lon"]),
                int(item["rakim_m"]),
                item.get("nufus"),
                1 if item.get("hastane", False) else 0,
            )
        )

    conn.executemany(
        """
        INSERT OR IGNORE INTO yerlesimler
            (id, ad, ilce, tur, lat, lon, rakim_m, nufus, hastane)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        settlement_rows,
    )

    road_rows: list[tuple] = [
        (
            road["id"],
            road["baslangic"],
            road["bitis"],
            float(road["uzunluk_km"]),
            road["tip"],
            int(road["en_yuksek_rakim_m"]),
            road["durum"],
            road["hava_bolgesi"],
        )
        for road in yol_data
    ]

    conn.executemany(
        """
        INSERT OR IGNORE INTO yollar
            (id, baslangic, bitis, uzunluk_km, tip, en_yuksek_rakim_m, durum, hava_bolgesi)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        road_rows,
    )


def init_db(db_path: Path | None = None) -> None:
    """Initialize schema and perform idempotent seed import."""
    with db_session(db_path) as conn:
        init_schema(conn)
        seed_initial_data(conn)
