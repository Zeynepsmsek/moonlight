from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Iterator, Optional

from fastapi import Depends, FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import services
from app.db import BASE_DIR, create_connection, init_db
from app.models import (
    YerlesimDetayOut,
    YerlesimOut,
    YolDetayOut,
    YolDurumGuncelleIn,
    YolDurumGuncelleOut,
    YolGecmisiOut,
    YolOut,
)

STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Kış Kalkanı — Bitlis Kış Ulaşım ve Karar Destek Sistemi",
    description="Bitlis ili yerleşim ağı ve yol durumu takip sistemi (Modül 1: Temel Sistem).",
    version="1.0.0",
    lifespan=lifespan,
)


def get_db() -> Iterator[sqlite3.Connection]:
    conn = create_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.get("/api/yerlesimler", response_model=list[YerlesimOut], tags=["Yerleşimler"])
def api_list_yerlesimler(
    ilce: Optional[str] = Query(default=None, description="İlçe adına göre filtrele"),
    sort_by: Optional[str] = Query(
        default=None, description="Sıralama alanı: rakim_m, nufus, ad, id"
    ),
    order: str = Query(default="asc", description="Sıralama yönü: asc veya desc"),
    conn: sqlite3.Connection = Depends(get_db),
):
    return services.list_settlements(conn, ilce=ilce, sort_by=sort_by, order=order)


@app.get("/api/yerlesimler/{yerlesim_id}", response_model=YerlesimDetayOut, tags=["Yerleşimler"])
def api_get_yerlesim(
    yerlesim_id: str,
    conn: sqlite3.Connection = Depends(get_db),
):
    return services.get_settlement_detail(conn, yerlesim_id)


@app.get("/api/yollar", response_model=list[YolOut], tags=["Yollar"])
def api_list_yollar(
    durum: Optional[str] = Query(default=None, description="Durum filtresi: acik, riskli, kapali"),
    tip: Optional[str] = Query(default=None, description="Yol tipi: asfalt, stabilize, toprak"),
    hava_bolgesi: Optional[str] = Query(default=None, description="Hava bölgesi filtresi"),
    conn: sqlite3.Connection = Depends(get_db),
):
    return services.list_roads(conn, durum=durum, tip=tip, hava_bolgesi=hava_bolgesi)


@app.get("/api/yollar/{yol_id}", response_model=YolDetayOut, tags=["Yollar"])
def api_get_yol(
    yol_id: str,
    conn: sqlite3.Connection = Depends(get_db),
):
    return services.get_road_detail(conn, yol_id)


@app.patch("/api/yollar/{yol_id}/durum", response_model=YolDurumGuncelleOut, tags=["Yollar"])
def api_patch_yol_durum(
    yol_id: str,
    payload: YolDurumGuncelleIn,
    conn: sqlite3.Connection = Depends(get_db),
):
    return services.update_road_status(
        conn,
        yol_id=yol_id,
        yeni_durum=payload.durum,
        kim=payload.kim,
        gerekce=payload.gerekce,
    )


@app.get("/api/yollar/{yol_id}/gecmis", response_model=list[YolGecmisiOut], tags=["Yollar"])
def api_get_yol_gecmis(
    yol_id: str,
    conn: sqlite3.Connection = Depends(get_db),
):
    return services.get_road_history(conn, yol_id)


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
