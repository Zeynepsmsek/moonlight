# Kış Kalkanı — Bitlis Kış Ulaşım ve Karar Destek Sistemi (Modül 1, 2 & 3)

**Kış Kalkanı**, Bitlis ilindeki ilçe merkezleri (7 merkez/hastane) ve köyler (16 köy) ile bunları birbirine bağlayan çift yönlü yol ağının (30 yol) kış şartlarındaki durumunu harita üzerinde izlemek, saatlik hava verilerine (`hava.json`) göre yol risk skorlarını hesaplamak, seçilen araç tipine göre en yakın hastaneye en düşük maliyetli rotayı bulmak ve Türkçe doğal dil sorularına gerekçeli karar üretmek için geliştirilmiş iki servisli karar destek sistemidir.

## Gereksinimler

- Python 3.10+ (CI üzerinde Python 3.12)
- `requirements.txt` içindeki paketler:
  - `fastapi`
  - `uvicorn[standard]`
  - `pydantic`
  - `httpx`
- Docker & Docker Compose (konteynerli çalıştırma için opsiyonel)

## Modül 3 Mimarisi (İki Servis + Karar Ajanı)

Sistem iki bağımsız FastAPI servisi olarak çalışır:

1. **Çekirdek Servis (`core`, port `8000`) — `app/main.py`**
   - Modül 1 & 2 arayüzü, SQLite veritabanı (`kis_kalkani.db`), hava/risk motoru ve Dijkstra rota hesaplama motorunu barındırır.
   - Ajanın araç çağrıları için `X-API-Key` başlığını `INTERNAL_API_KEY` ile sabit zamanlı (`hmac.compare_digest`) doğrulayan `/internal/*` uç noktalarını sunar.
   - Web arayüzündeki **Karar Ajanı** sekmesi için `POST /api/ajan/sor` proxy uç noktasını sağlar.
2. **Karar Ajanı Servisi (`agent`, port `8001`) — `agent_service/main.py`**
   - Bağımsız servistir; çekirdek servise `CORE_SERVICE_URL` ve `X-API-Key` başlığıyla `httpx` üzerinden bağlanır.
   - `POST /sor` uç noktası Türkçe soruları çözümler (`GEMINI_API_KEY` veya `OPENAI_API_KEY` tanımlıysa isteğe bağlı niyet çıkarımı; yoksa veya hata olursa %100 kural tabanlı Türkçe çözümleyici).
   - Risk skorları, maliyetler ve yol durumları **asla uydurulmaz**; tamamı çekirdek servisin deterministik motorundan alınır.
   - **Hava Kesintisi Dayanıklılığı:** Başarılı her hava verisi bellekte ve `cache/son_hava.json` dosyasında saklanır. Hava verisi alınamadığında (503, zaman aşımı, `WEATHER_FORCE_FAIL=1` veya `X-Simulate-Weather-Failure: true`) önbellekteki son bilinen veriyle Modül 2 kurallarına göre risk + rota hesaplanır. Önbellek boşken hata olursa 500 traceback yerine anlaşılır uyarı JSON'u döner.
   - **Adım Loglama:** Her adım (`soru_alindi`, `niyet_cozumlendi`, `arac_cagrisi_hava`, `arac_cagrisi_risk`, `arac_cagrisi_rota`, `hava_fallback_kullanildi`, `yanit_olusturuldu`) `trace_id`, zaman damgası ve süre (`duration_ms`) ile `stdout`'a JSON olarak yazılır ve `GET /logs` üzerinden görüntülenir.

## Ortam Değişkenleri

Şablon dosya [`.env.example`](.env.example) içinde yer alır (gerçek sırlar repoya eklenmez):

| Değişken | Varsayılan | Açıklama |
| :--- | :--- | :--- |
| `INTERNAL_API_KEY` | `kis-kalkani-dev-key` | `core` `/internal/*` ile `agent` arasındaki paylaşılan `X-API-Key` anahtarı |
| `CORE_SERVICE_URL` | `http://127.0.0.1:8000` | Ajan servisinin eriştiği çekirdek servis adresi (Docker'da `http://core:8000`) |
| `AGENT_SERVICE_URL` | `http://127.0.0.1:8001` | Çekirdek arayüz proxy'sinin eriştiği ajan adresi (Docker'da `http://agent:8001`) |
| `WEATHER_CACHE_PATH` | `cache/son_hava.json` | Son bilinen hava verisinin saklandığı JSON önbellek yolu |
| `WEATHER_FORCE_FAIL` | `0` | `1` yapıldığında hava verisi kesintisi simüle edilir |
| `GEMINI_API_KEY` | *(boş)* | İsteğe bağlı Gemini API anahtarı (boşsa kural tabanlı çözümleyici çalışır) |
| `OPENAI_API_KEY` | *(boş)* | İsteğe bağlı OpenAI API anahtarı (boşsa kural tabanlı çözümleyici çalışır) |

## Kurulum ve Çalıştırma

### 1. Yerel Çalıştırma (İki Servis)

```bash
pip install -r requirements.txt
```

Terminal 1 — Çekirdek servis (`8000`):
```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Terminal 2 — Karar Ajanı servisi (`8001`):
```bash
uvicorn agent_service.main:app --host 127.0.0.1 --port 8001 --reload
```

- Web Arayüzü (Karar Ajanı sekmesi dahil): `http://127.0.0.1:8000`
- Çekirdek Swagger UI: `http://127.0.0.1:8000/docs`
- Ajan Swagger UI: `http://127.0.0.1:8001/docs`

### 2. Docker Compose ile Çalıştırma

`.env` dosyası oluşturmadan da varsayılan `kis-kalkani-dev-key` ile tek komutla ayağa kalkar:

```bash
docker compose up --build
```

Arka planda çalıştırmak ve sağlık durumunu görmek için:

```bash
docker compose up --build -d
docker compose ps
```

## Örnek Ajan Sorguları

### Normal Sorgu (`POST http://127.0.0.1:8001/sor`)

```bash
curl -X POST http://127.0.0.1:8001/sor \
  -H "Content-Type: application/json" \
  -d '{"soru": "Saat 10:00'\''da Taşlıyamaç'\''tan ambulans çıkarsa hangi hastaneye gider, hangi yoldan?"}'
```

Örnek yanıt:

```json
{
  "soru": "Saat 10:00'da Taşlıyamaç'tan ambulans çıkarsa hangi hastaneye gider, hangi yoldan?",
  "cevap": "Mutki, 17 birim maliyetle ulaşılır.",
  "rota": ["Y18", "Y17"],
  "gerekce": [
    "Y18 acik (skor 2, 10 km, maliyet 10): stabilize yol (+1), kar 24 cm (+1)",
    "Y17 acik (skor 1, 7 km, maliyet 7): kar 24 cm (+1)",
    "Y12 kapali (skor 4): manuel kapalı, toprak yol (+2), kar 25 cm (+1), rakım 2010 m (+1)"
  ],
  "hava_verisi": "güncel"
}
```

### Hava Kesintisi Simülasyonu (Son Bilinen Veri Fallback)

```bash
curl -X POST http://127.0.0.1:8001/sor \
  -H "Content-Type: application/json" \
  -H "X-Simulate-Weather-Failure: true" \
  -d '{"soru": "Saat 10:00'\''da Taşlıyamaç'\''tan ambulans çıkarsa hangi hastaneye gider, hangi yoldan?"}'
```

### Adım Loglarını Görüntüleme

```bash
curl http://127.0.0.1:8001/logs?limit=20
```

## Proje Yapısı

```text
.
├── app/                     # Çekirdek servis (port 8000)
│   ├── db.py                # SQLite şema yönetimi ve idempotent JSON veri aktarımı
│   ├── models.py            # Pydantic şemaları
│   ├── weather.py           # Saatlik hava verisi sorgulama (hava.json)
│   ├── risk.py              # Dinamik risk puanlama ve manuel kural motoru
│   ├── routing.py           # Dijkstra tabanlı en yakın hastane rota hesaplama
│   ├── services.py          # Yerleşim / yol CRUD ve sorgu servisleri
│   └── main.py              # Public API + korumalı /internal/* + /health + /api/ajan/sor
├── agent_service/           # Bağımsız Karar Ajanı servisi (port 8001)
│   ├── config.py            # Ortam değişkeni yardımcıları
│   ├── logger.py            # trace_id + ms zamanlamalı JSON adım loglayıcı
│   ├── cache.py             # Bellek + cache/son_hava.json önbellek yönetimi
│   ├── fallback_engine.py   # Hava kesintisinde Modül 2 kurallarıyla yerel hesaplama
│   ├── nlp.py               # Türkçe kural tabanlı (+ opsiyonel LLM) çözümleyici
│   ├── reasoning.py         # Motor verilerinden gerekçeli JSON üretimi
│   └── main.py              # FastAPI uygulaması (/sor, /health, /logs)
├── static/
│   └── index.html           # Leaflet harita + Saat seçici + Rota Bul + Karar Ajanı sekmesi
├── tests/
│   ├── test_api.py          # Modül 1 API entegrasyon testleri
│   ├── test_modul2.py       # Modül 2 risk, rota ve hava/risk API testleri
│   └── test_modul3.py       # Modül 3 auth, doğal dil, fallback ve log testleri
├── Dockerfile.core
├── Dockerfile.agent
├── docker-compose.yml
├── .env.example
├── requirements.txt
└── README.md
```

## REST API Özeti

| Servis | Yöntem | Uç Nokta | Açıklama | Hata Kodları |
| :--- | :--- | :--- | :--- | :--- |
| `core` | `GET` | `/health` | Çekirdek servis sağlık durumu (`{"status": "ok", "service": "core"}`) | — |
| `core` | `GET` | `/api/yerlesimler`, `/api/yerlesimler/{id}` | Yerleşim listesi ve detayı | `400`, `404` |
| `core` | `GET` | `/api/yollar`, `/api/yollar/{id}`, `/api/yollar/{id}/gecmis` | Yol listesi, detay, geçmiş | `400`, `404` |
| `core` | `PATCH` | `/api/yollar/{id}/durum` | Manuel yol durum güncellemesi ve geçmiş kaydı | `400`, `404` |
| `core` | `GET` | `/hava`, `/api/hava`, `/api/risk`, `/rota`, `/api/rota` | Saatlik hava, risk ve en yakın hastane rotası | `400`, `404` |
| `core` | `GET` | `/internal/yerlesimler`, `/internal/yollar`, `/internal/hava`, `/internal/risk`, `/internal/rota` | `X-API-Key` korumalı iç servis uç noktaları | `401`, `400`, `404`, `503` |
| `core` | `POST` | `/api/ajan/sor` | Arayüz için karar ajanı proxy uç noktası | `503` |
| `agent` | `GET` | `/health` | Ajan servisi sağlık durumu (`{"status": "ok", "service": "agent"}`) | — |
| `agent` | `POST` | `/sor` | Doğal dilde soru yanıtı + gerekçeli JSON | `400`, `503` |
| `agent` | `GET` | `/logs` | Yapılandırılmış adım logları (`limit`, `trace_id`) | — |

## Testleri Çalıştırma

```bash
py -m unittest discover -s tests -v
```
