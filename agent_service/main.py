from __future__ import annotations

import time
import uuid
from typing import Any, Optional

import httpx
from fastapi import FastAPI, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from agent_service.cache import load_cached_weather, save_weather_records
from agent_service.config import (
    get_core_service_url,
    get_internal_api_key,
    is_truthy,
    is_weather_force_fail,
)
from agent_service.fallback_engine import (
    evaluate_roads_from_cache,
    find_nearest_hospital_route_local,
)
from agent_service.logger import get_recent_logs, record_step
from agent_service.nlp import parse_question
from agent_service.reasoning import build_decision_response


class SoruRequest(BaseModel):
    soru: str = Field(..., min_length=1, description="Doğal dilde Türkçe soru")


app = FastAPI(
    title="Kış Kalkanı — Karar Ajanı Servisi",
    description="Doğal dil çözümleme, çekirdek servis araç çağrıları, gerekçeli karar üretimi ve hava kesintisi dayanıklılığı.",
    version="3.0.0",
)


def _internal_headers(simulate_weather_failure: bool = False) -> dict[str, str]:
    headers = {"X-API-Key": get_internal_api_key()}
    if simulate_weather_failure:
        headers["X-Simulate-Weather-Failure"] = "true"
    return headers


@app.get("/health", tags=["Sistem"])
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "agent"}


@app.get("/logs", tags=["Gözlemlenebilirlik"])
def list_logs(
    limit: int = Query(default=50, ge=1, le=500, description="Döndürülecek son log sayısı"),
    trace_id: Optional[str] = Query(default=None, description="Belirli bir istek iz kimliği"),
) -> dict[str, Any]:
    logs = get_recent_logs(limit=limit, trace_id=trace_id)
    return {"count": len(logs), "logs": logs}


async def _run_fallback_calculation(
    client: httpx.AsyncClient,
    core_url: str,
    settlements: list[dict[str, Any]],
    kaynak_id: str,
    arac: str,
    saat: str,
    soru: str,
    trace_id: str,
    weather_error: str,
) -> JSONResponse:
    """Handle weather service outage using last-known cached weather data."""
    t_fb = time.perf_counter()
    snapshot = load_cached_weather()

    if snapshot is None:
        record_step(
            trace_id,
            "hava_fallback_kullanildi",
            (time.perf_counter() - t_fb) * 1000,
            {"basarili": False, "sebep": "onbellek_bos", "hata": weather_error},
        )
        t_resp = time.perf_counter()
        warning_payload = {
            "soru": soru,
            "cevap": (
                "Uyarı: Güncel hava verisi alınamadı ve önbellekte kayıtlı son bilinen hava verisi "
                "bulunmuyor. Lütfen hava verisi erişilebilir olduğunda tekrar deneyin."
            ),
            "rota": [],
            "gerekce": [
                f"Hava verisi servisi erişilemez durumda ({weather_error}) ve önbellek (cache/son_hava.json) boş."
            ],
            "hava_verisi": "alınamadı (önbellek boş)",
            "uyari": "Güncel hava verisi alınamadı ve önbellekte kayıtlı veri bulunamadı.",
            "trace_id": trace_id,
        }
        record_step(
            trace_id,
            "yanit_olusturuldu",
            (time.perf_counter() - t_resp) * 1000,
            {"durum": "ONBELLEK_BOS_UYARI"},
        )
        return JSONResponse(status_code=503, content=warning_payload)

    cached_at = str(snapshot.get("updated_at", "bilinmiyor"))
    record_step(
        trace_id,
        "hava_fallback_kullanildi",
        (time.perf_counter() - t_fb) * 1000,
        {"basarili": True, "cached_at": cached_at, "hata": weather_error},
    )

    # Fetch static road network (does not depend on weather)
    t_risk = time.perf_counter()
    try:
        roads_resp = await client.get(
            f"{core_url}/internal/yollar",
            headers=_internal_headers(simulate_weather_failure=False),
        )
        roads_resp.raise_for_status()
        base_roads = roads_resp.json()
        risk_roads = evaluate_roads_from_cache(base_roads, snapshot, saat)
    except Exception as exc:
        record_step(
            trace_id,
            "arac_cagrisi_risk",
            (time.perf_counter() - t_risk) * 1000,
            {"kaynak": "fallback_cache", "durum": "hata", "hata": str(exc)},
        )
        return JSONResponse(
            status_code=503,
            content={
                "soru": soru,
                "cevap": "Uyarı: Son bilinen hava verisiyle risk hesaplanırken yol ağı verisi alınamadı.",
                "rota": [],
                "gerekce": [f"Çekirdek yol verisi alınamadı: {exc}"],
                "hava_verisi": f"son bilinen veri (güncel hava verisi alınamadı; {cached_at})",
                "trace_id": trace_id,
            },
        )

    record_step(
        trace_id,
        "arac_cagrisi_risk",
        (time.perf_counter() - t_risk) * 1000,
        {"kaynak": "fallback_cache", "saat": saat, "yol_sayisi": len(risk_roads)},
    )

    t_route = time.perf_counter()
    route_data = find_nearest_hospital_route_local(
        settlements=settlements,
        risk_roads=risk_roads,
        kaynak=kaynak_id,
        arac=arac,
        saat=saat,
    )
    record_step(
        trace_id,
        "arac_cagrisi_rota",
        (time.perf_counter() - t_route) * 1000,
        {
            "kaynak": "fallback_cache",
            "kaynak_id": kaynak_id,
            "arac": arac,
            "saat": saat,
            "durum": route_data["durum"],
            "maliyet": route_data.get("maliyet"),
            "rota": route_data.get("yol_idleri"),
        },
    )

    t_resp = time.perf_counter()
    hava_etiketi = f"son bilinen veri (güncel hava verisi alınamadı; önbellek zamanı: {cached_at})"
    result = build_decision_response(
        soru=soru,
        route_data=route_data,
        risk_roads=risk_roads,
        hava_verisi=hava_etiketi,
        fallback_used=True,
        trace_id=trace_id,
    )
    record_step(
        trace_id,
        "yanit_olusturuldu",
        (time.perf_counter() - t_resp) * 1000,
        {"durum": route_data["durum"], "hava_verisi": "fallback"},
    )
    return JSONResponse(status_code=200, content=result)


@app.post("/sor", tags=["Karar Ajanı"])
async def ask_agent(
    payload: SoruRequest,
    x_simulate_weather_failure: Optional[str] = Header(default=None, alias="X-Simulate-Weather-Failure"),
) -> JSONResponse:
    trace_id = uuid.uuid4().hex[:12]
    t_start = time.perf_counter()
    soru = payload.soru.strip()
    simulate_failure = is_weather_force_fail() or is_truthy(x_simulate_weather_failure)

    record_step(
        trace_id,
        "soru_alindi",
        (time.perf_counter() - t_start) * 1000,
        {"soru": soru, "simulate_weather_failure": simulate_failure},
    )

    core_url = get_core_service_url()

    async with httpx.AsyncClient(timeout=10.0) as client:
        # Fetch settlements from Core service
        t_intent = time.perf_counter()
        try:
            sett_resp = await client.get(
                f"{core_url}/internal/yerlesimler",
                headers=_internal_headers(simulate_weather_failure=False),
            )
            if sett_resp.status_code == 401:
                return JSONResponse(
                    status_code=502,
                    content={
                        "soru": soru,
                        "cevap": "Uyarı: Çekirdek servis API anahtarı doğrulaması başarısız (401).",
                        "rota": [],
                        "gerekce": ["Servisler arası INTERNAL_API_KEY yapılandırmasını kontrol edin."],
                        "hava_verisi": "bilinmiyor",
                        "trace_id": trace_id,
                    },
                )
            sett_resp.raise_for_status()
            settlements: list[dict[str, Any]] = sett_resp.json()
        except Exception as exc:
            record_step(
                trace_id,
                "niyet_cozumlendi",
                (time.perf_counter() - t_intent) * 1000,
                {"hata": f"yerlesimler_alinamadi: {exc}"},
            )
            return JSONResponse(
                status_code=503,
                content={
                    "soru": soru,
                    "cevap": "Uyarı: Çekirdek servise ulaşılamadığı için soru yanıtlanamadı.",
                    "rota": [],
                    "gerekce": [f"Çekirdek servis bağlantı hatası: {exc}"],
                    "hava_verisi": "alınamadı",
                    "trace_id": trace_id,
                },
            )

        # Parse natural language question
        intent = await parse_question(soru, settlements)
        record_step(
            trace_id,
            "niyet_cozumlendi",
            (time.perf_counter() - t_intent) * 1000,
            {
                "kaynak_id": intent.kaynak_id,
                "kaynak_ad": intent.kaynak_ad,
                "saat": intent.saat,
                "arac": intent.arac,
                "yontem": intent.yontem,
            },
        )

        if not intent.kaynak_id:
            t_resp = time.perf_counter()
            error_payload = {
                "soru": soru,
                "cevap": (
                    "Uyarı: Soruda geçerli bir başlangıç yerleşimi tespit edilemedi. "
                    "Örnek: \"Saat 10:00'da Taşlıyamaç'tan ambulans çıkarsa hangi hastaneye gider?\""
                ),
                "rota": [],
                "gerekce": ["Yerleşim adı veya kodu (ör. Taşlıyamaç, K06, Sarıçiçek) belirtilmelidir."],
                "hava_verisi": "sorgulanmadı",
                "trace_id": trace_id,
            }
            record_step(
                trace_id,
                "yanit_olusturuldu",
                (time.perf_counter() - t_resp) * 1000,
                {"durum": "YERLESIM_BULUNAMADI"},
            )
            return JSONResponse(status_code=400, content=error_payload)

        # Tool Call 1: Weather (/internal/hava?saat=...)
        t_hava = time.perf_counter()
        weather_error: Optional[str] = None
        if simulate_failure:
            weather_error = "Hava kesintisi simülasyonu etkin (WEATHER_FORCE_FAIL / X-Simulate-Weather-Failure)"
            # Also probe core when header simulation is active to mirror real 503 flow if reachable
            try:
                probe = await client.get(
                    f"{core_url}/internal/hava",
                    params={"saat": intent.saat},
                    headers=_internal_headers(simulate_weather_failure=True),
                )
                if probe.status_code != 200:
                    weather_error = f"HTTP {probe.status_code}"
            except Exception as exc:
                weather_error = str(exc)
        else:
            try:
                hava_resp = await client.get(
                    f"{core_url}/internal/hava",
                    params={"saat": intent.saat},
                    headers=_internal_headers(simulate_weather_failure=False),
                )
                if hava_resp.status_code != 200:
                    weather_error = f"HTTP {hava_resp.status_code}"
                else:
                    weather_records = hava_resp.json()
                    save_weather_records(weather_records)
            except Exception as exc:
                weather_error = str(exc)

        if weather_error is not None:
            record_step(
                trace_id,
                "arac_cagrisi_hava",
                (time.perf_counter() - t_hava) * 1000,
                {"saat": intent.saat, "durum": "hata", "hata": weather_error},
            )
            return await _run_fallback_calculation(
                client=client,
                core_url=core_url,
                settlements=settlements,
                kaynak_id=intent.kaynak_id,
                arac=intent.arac,
                saat=intent.saat,
                soru=soru,
                trace_id=trace_id,
                weather_error=weather_error,
            )

        record_step(
            trace_id,
            "arac_cagrisi_hava",
            (time.perf_counter() - t_hava) * 1000,
            {"saat": intent.saat, "durum": "basarili", "kayit_sayisi": len(weather_records)},
        )

        # Tool Call 2: Risk (/internal/risk?saat=...)
        t_risk = time.perf_counter()
        try:
            risk_resp = await client.get(
                f"{core_url}/internal/risk",
                params={"saat": intent.saat},
                headers=_internal_headers(simulate_weather_failure=False),
            )
            if risk_resp.status_code == 503:
                raise httpx.HTTPStatusError(
                    "Hava verisi 503", request=risk_resp.request, response=risk_resp
                )
            risk_resp.raise_for_status()
            risk_roads: list[dict[str, Any]] = risk_resp.json()
        except Exception as exc:
            record_step(
                trace_id,
                "arac_cagrisi_risk",
                (time.perf_counter() - t_risk) * 1000,
                {"saat": intent.saat, "durum": "hata", "hata": str(exc)},
            )
            return await _run_fallback_calculation(
                client=client,
                core_url=core_url,
                settlements=settlements,
                kaynak_id=intent.kaynak_id,
                arac=intent.arac,
                saat=intent.saat,
                soru=soru,
                trace_id=trace_id,
                weather_error=f"risk_servisi_hatasi: {exc}",
            )

        record_step(
            trace_id,
            "arac_cagrisi_risk",
            (time.perf_counter() - t_risk) * 1000,
            {"saat": intent.saat, "yol_sayisi": len(risk_roads)},
        )

        # Tool Call 3: Route (/internal/rota?kaynak=...&arac=...&saat=...)
        t_route = time.perf_counter()
        try:
            route_resp = await client.get(
                f"{core_url}/internal/rota",
                params={"kaynak": intent.kaynak_id, "arac": intent.arac, "saat": intent.saat},
                headers=_internal_headers(simulate_weather_failure=False),
            )
            if route_resp.status_code == 503:
                raise httpx.HTTPStatusError(
                    "Hava verisi 503", request=route_resp.request, response=route_resp
                )
            route_resp.raise_for_status()
            route_data: dict[str, Any] = route_resp.json()
        except Exception as exc:
            record_step(
                trace_id,
                "arac_cagrisi_rota",
                (time.perf_counter() - t_route) * 1000,
                {"durum": "hata", "hata": str(exc)},
            )
            return await _run_fallback_calculation(
                client=client,
                core_url=core_url,
                settlements=settlements,
                kaynak_id=intent.kaynak_id,
                arac=intent.arac,
                saat=intent.saat,
                soru=soru,
                trace_id=trace_id,
                weather_error=f"rota_servisi_hatasi: {exc}",
            )

        record_step(
            trace_id,
            "arac_cagrisi_rota",
            (time.perf_counter() - t_route) * 1000,
            {
                "kaynak": intent.kaynak_id,
                "arac": intent.arac,
                "saat": intent.saat,
                "durum": route_data["durum"],
                "maliyet": route_data.get("maliyet"),
                "rota": route_data.get("yol_idleri"),
            },
        )

        t_resp = time.perf_counter()
        result = build_decision_response(
            soru=soru,
            route_data=route_data,
            risk_roads=risk_roads,
            hava_verisi="güncel",
            fallback_used=False,
            trace_id=trace_id,
        )
        record_step(
            trace_id,
            "yanit_olusturuldu",
            (time.perf_counter() - t_resp) * 1000,
            {"durum": route_data["durum"], "hava_verisi": "güncel"},
        )
        return JSONResponse(status_code=200, content=result)
