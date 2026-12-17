from __future__ import annotations

import hmac
import os
import sqlite3
from contextlib import asynccontextmanager
from typing import Iterator, Optional

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import risk, routing, services, weather
from app.db import BASE_DIR, create_connection, init_db
from app.models import (
    AjanSoruIn,
    HavaKaydiOut,
    HealthOut,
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
DEFAULT_INTERNAL_API_KEY = "kis-kalkani-dev-key"
DEFAULT_AGENT_SERVICE_URL = "http://127.0.0.1:8001"


def _is_truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def verify_internal_api_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> None:
    """Validate X-API-Key against INTERNAL_API_KEY using constant-time comparison."""
    expected_key = os.getenv("INTERNAL_API_KEY", DEFAULT_INTERNAL_API_KEY)
    if (
        not x_api_key
        or not expected_key
        or not hmac.compare_digest(x_api_key.encode("utf-8"), expected_key.encode("utf-8"))
    ):
        raise HTTPException(
            status_code=401,
            detail="Yetkisiz erişim: geçerli X-API-Key başlığı gerekli.",
        )


def _ensure_weather_available(simulate_header: Optional[str]) -> None:
    """Raise 503 when weather failure simulation is enabled via env var or header."""
    if _is_truthy(os.getenv("WEATHER_FORCE_FAIL")) or _is_truthy(simulate_header):
        raise HTTPException(
            status_code=503,
            detail="Hava verisi servisi geçici olarak kullanılamıyor (simülasyon).",
        )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Kış Kalkanı — Bitlis Kış Ulaşım ve Karar Destek Sistemi",
    description="Bitlis ili yerleşim ağı, hava riski analizi, en yakın hastane rota hesaplama ve karar ajanı çekirdek servisi.",
    version="3.0.0",
    lifespan=lifespan,
)


@app.get("/health", response_model=HealthOut, tags=["Sistem"])
def health_check() -> HealthOut:
    return HealthOut(status="ok", service="core")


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


# ---------------------------------------------------------------------------
# Modül 3 — Korumalı İç Servis Uç Noktaları (/internal/*)
# ---------------------------------------------------------------------------


@app.get(
    "/internal/yerlesimler",
    response_model=list[YerlesimOut],
    dependencies=[Depends(verify_internal_api_key)],
    tags=["İç Servis"],
)
def internal_list_yerlesimler(
    ilce: Optional[str] = Query(default=None, description="İlçe adına göre filtrele"),
    sort_by: Optional[str] = Query(default=None, description="Sıralama alanı: rakim_m, nufus, ad, id"),
    order: str = Query(default="asc", description="Sıralama yönü: asc veya desc"),
    conn: sqlite3.Connection = Depends(get_db),
):
    return services.list_settlements(conn, ilce=ilce, sort_by=sort_by, order=order)


@app.get(
    "/internal/yollar",
    response_model=list[YolOut],
    dependencies=[Depends(verify_internal_api_key)],
    tags=["İç Servis"],
)
def internal_list_yollar(
    durum: Optional[str] = Query(default=None, description="Durum filtresi: acik, riskli, kapali"),
    tip: Optional[str] = Query(default=None, description="Yol tipi: asfalt, stabilize, toprak"),
    hava_bolgesi: Optional[str] = Query(default=None, description="Hava bölgesi filtresi"),
    saat: Optional[str] = Query(default=None, description="Saatlik dinamik risk için saat (00-23 veya HH:00)"),
    x_simulate_weather_failure: Optional[str] = Header(default=None, alias="X-Simulate-Weather-Failure"),
    conn: sqlite3.Connection = Depends(get_db),
):
    if saat is not None and saat.strip() != "":
        _ensure_weather_available(x_simulate_weather_failure)
        risk_items = risk.evaluate_all_roads_risk(
            conn, saat=saat, durum=durum, tip=tip, hava_bolgesi=hava_bolgesi
        )
        return [YolOut(**item.model_dump()) for item in risk_items]
    return services.list_roads(conn, durum=durum, tip=tip, hava_bolgesi=hava_bolgesi)


@app.get(
    "/internal/hava",
    response_model=list[HavaKaydiOut],
    dependencies=[Depends(verify_internal_api_key)],
    tags=["İç Servis"],
)
def internal_get_hava(
    ilce: Optional[str] = Query(default=None, description="İlçe adı (ör. Hizan)"),
    saat: Optional[str] = Query(default=None, description="Saat (5, 05, 05:00)"),
    x_simulate_weather_failure: Optional[str] = Header(default=None, alias="X-Simulate-Weather-Failure"),
):
    _ensure_weather_available(x_simulate_weather_failure)
    return weather.query_weather(ilce=ilce, saat=saat)


@app.get(
    "/internal/risk",
    response_model=list[YolRiskOut],
    dependencies=[Depends(verify_internal_api_key)],
    tags=["İç Servis"],
)
def internal_get_risk(
    saat: str = Query(default="00:00", description="Risk hesaplama saati (0-23 veya HH:00)"),
    x_simulate_weather_failure: Optional[str] = Header(default=None, alias="X-Simulate-Weather-Failure"),
    conn: sqlite3.Connection = Depends(get_db),
):
    _ensure_weather_available(x_simulate_weather_failure)
    return risk.evaluate_all_roads_risk(conn, saat=saat)


@app.get(
    "/internal/rota",
    response_model=RotaSonucOut,
    dependencies=[Depends(verify_internal_api_key)],
    tags=["İç Servis"],
)
def internal_get_rota(
    kaynak: str = Query(..., description="Başlangıç yerleşim ID (ör. K01)"),
    arac: str = Query(default="standart", description="Araç tipi: standart veya 4x4"),
    saat: Optional[str] = Query(default=None, description="Saat (0-23 veya HH:00)"),
    x_simulate_weather_failure: Optional[str] = Header(default=None, alias="X-Simulate-Weather-Failure"),
    conn: sqlite3.Connection = Depends(get_db),
):
    if saat is not None and saat.strip() != "":
        _ensure_weather_available(x_simulate_weather_failure)
    return routing.find_nearest_hospital_route(conn, kaynak=kaynak, arac=arac, saat=saat)


@app.post("/api/ajan/sor", tags=["Karar Ajanı"])
async def api_proxy_ajan_sor(
    payload: AjanSoruIn,
    x_simulate_weather_failure: Optional[str] = Header(default=None, alias="X-Simulate-Weather-Failure"),
):
    """Web arayüzünden gelen doğal dil sorularını karar ajanı servisine yönlendirir."""
    agent_url = os.getenv("AGENT_SERVICE_URL", DEFAULT_AGENT_SERVICE_URL).rstrip("/")
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if x_simulate_weather_failure:
        headers["X-Simulate-Weather-Failure"] = x_simulate_weather_failure

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{agent_url}/sor",
                json={"soru": payload.soru},
                headers=headers,
            )
    except httpx.RequestError:
        return JSONResponse(
            status_code=503,
            content={
                "detail": (
                    "Karar ajanı servisi şu anda erişilebilir değil. "
                    "Ajan servisinin (port 8001) çalıştığından emin olun."
                ),
                "uyari": "Ajan servisi kapalı veya erişilemiyor.",
            },
        )

    try:
        body = resp.json()
    except ValueError:
        body = {"detail": resp.text or f"Ajan servisi beklenmeyen yanıt döndürdü (HTTP {resp.status_code})."}
    return JSONResponse(status_code=resp.status_code, content=body)


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
