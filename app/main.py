from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Iterator, Optional

from fastapi import Depends, FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import risk, routing, services, weather
from app.db import BASE_DIR, create_connection, init_db
from app.models import (
    HavaKaydiOut,
    RotaSonucOut,
    YerlesimDetayOut,
    YerlesimOut,
    YolDetayOut,
    YolDurumGuncelleIn,
    YolDurumGuncelleOut,
    YolGecmisiOut,
    YolOut,
    YolRiskOut,
)

STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Kış Kalkanı — Bitlis Kış Ulaşım ve Karar Destek Sistemi",
    description="Bitlis ili yerleşim ağı, hava riski analizi ve en yakın hastane rota hesaplama sistemi.",
    version="2.0.0",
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
    saat: Optional[str] = Query(
        default=None, description="Saatlik dinamik risk değerlendirmesi için saat (00-23 veya HH:00)"
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    if saat is not None and saat.strip() != "":
        risk_items = risk.evaluate_all_roads_risk(
            conn, saat=saat, durum=durum, tip=tip, hava_bolgesi=hava_bolgesi
        )
        return [YolOut(**item.model_dump()) for item in risk_items]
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


@app.get("/hava", response_model=list[HavaKaydiOut], tags=["Hava ve Risk"])
@app.get("/api/hava", response_model=list[HavaKaydiOut], tags=["Hava ve Risk"])
def api_get_hava(
    ilce: Optional[str] = Query(default=None, description="İlçe adı (ör. Hizan)"),
    saat: Optional[str] = Query(default=None, description="Saat (5, 05, 05:00)"),
):
    return weather.query_weather(ilce=ilce, saat=saat)


@app.get("/api/risk", response_model=list[YolRiskOut], tags=["Hava ve Risk"])
def api_get_risk(
    saat: str = Query(default="00:00", description="Risk hesaplama saati (0-23 veya HH:00)"),
    conn: sqlite3.Connection = Depends(get_db),
):
    return risk.evaluate_all_roads_risk(conn, saat=saat)


@app.get("/rota", response_model=RotaSonucOut, tags=["Rota"])
@app.get("/api/rota", response_model=RotaSonucOut, tags=["Rota"])
def api_get_rota(
    kaynak: str = Query(..., description="Başlangıç yerleşim ID (ör. K01)"),
    arac: str = Query(default="standart", description="Araç tipi: standart veya 4x4"),
    saat: Optional[str] = Query(default=None, description="Saat (0-23 veya HH:00)"),
    conn: sqlite3.Connection = Depends(get_db),
):
    return routing.find_nearest_hospital_route(conn, kaynak=kaynak, arac=arac, saat=saat)


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
