# Kış Kalkanı — Bitlis Kış Ulaşım ve Karar Destek Sistemi (Modül 1 & 2)

**Kış Kalkanı**, Bitlis ilindeki ilçe merkezleri (7 merkez/hastane) ve köyler (16 köy) ile bunları birbirine bağlayan çift yönlü yol ağının (30 yol) kış şartlarındaki durumunu harita üzerinde izlemek, saatlik hava verilerine (`hava.json`) göre yol risk skorlarını hesaplamak ve seçilen araç tipine göre en yakın hastaneye en düşük maliyetli rotayı bulmak için geliştirilmiş karar destek sistemidir.

## Gereksinimler

- Python 3.10+
- `requirements.txt` içindeki paketler:
  - `fastapi`
  - `uvicorn[standard]`
  - `pydantic`

## Kurulum ve Çalıştırma

1. Bağımlılıkları yükleyin:

```bash
pip install -r requirements.txt
```

2. Uygulamayı tek komutla başlatın:

```bash
uvicorn app.main:app --reload
```

> Uygulama ilk açılışta `data/yerlesimler.json` (veya kök dizindeki `yerlesimler.json`) ve `data/yollar.json` (veya kök dizindeki `yollar.json`) verilerini otomatik olarak `kis_kalkani.db` SQLite veritabanına aktarır. Tekrar başlatmalarda mükerrer (duplicate) kayıt oluşturulmaz ve elle yapılan yol durum güncellemeleri korunur.

3. Tarayıcıdan açın:

- Web Arayüzü: `http://127.0.0.1:8000`
- Otomatik API Dokümantasyonu (Swagger UI): `http://127.0.0.1:8000/docs`

## Proje Yapısı

```text
.
├── app/
│   ├── __init__.py
│   ├── db.py          # SQLite şema yönetimi ve idempotent JSON veri aktarımı
│   ├── models.py      # Pydantic şemaları ve alan sabitleri
│   ├── weather.py     # Saatlik hava verisi yükleme ve sorgulama (hava.json)
│   ├── risk.py        # Dinamik risk puanlama ve manuel kural motoru
│   ├── routing.py     # Dijkstra tabanlı en yakın hastane rota hesaplama
│   ├── services.py    # Yerleşim / yol CRUD ve sorgu servisleri
│   └── main.py        # FastAPI uygulaması, API uç noktaları ve statik dosya sunumu
├── static/
│   └── index.html     # Tailwind CSS + Leaflet.js arayüzü (Saat seçici & Rota bulucu dahil)
├── tests/
│   ├── test_api.py    # Modül 1 API entegrasyon testleri
│   └── test_modul2.py # Modül 2 risk, rota ve hava/risk API testleri
├── .github/workflows/
│   └── ci.yml         # Python 3.12 otomatik test iş akışı
├── requirements.txt
├── .gitignore
└── README.md
```

## REST API Özeti

| Yöntem | Uç Nokta | Açıklama | Hata Kodları |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/yerlesimler` | Yerleşimleri listeler (`ilce`, `sort_by`, `order` parametreleri opsiyonel) | `400` (geçersiz sıralama) |
| `GET` | `/api/yerlesimler/{id}` | Yerleşim detayı, bağlı çift yönlü yollar ve komşu yerleşimler | `404` (yerleşim yok) |
| `GET` | `/api/yollar` | Yolları listeler (`durum`, `tip`, `hava_bolgesi` parametreleri opsiyonel) | — |
| `GET` | `/api/yollar/{id}` | Yol detayı, uç koordinatlar ve değişiklik geçmişi | `404` (yol yok) |
| `PATCH` | `/api/yollar/{id}/durum` | Yol durumunu günceller (`durum`, `kim`, `gerekce`) ve `yol_gecmisi`ne yazar | `400` (geçersiz durum), `404` (yol yok) |
| `GET` | `/api/yollar/{id}/gecmis` | Bir yolun tüm durum değişiklik geçmişini listeler | `404` (yol yok) |
| `GET` | `/hava`, `/api/hava` | Saatlik hava kayıtları (`ilce`, `saat`: `5`, `05`, `05:00`) | `400` (geçersiz saat), `404` (ilçe yok) |
| `GET` | `/api/risk` | Seçilen saat (`saat`) için tüm yolların ham skoru, etkenleri ve nihai durumu | `400` (geçersiz saat) |
| `GET` | `/api/yollar?saat=HH` | Yol listesini seçilen saatteki dinamik risk durumlarıyla döndürür | `400` (geçersiz saat) |
| `GET` | `/rota`, `/api/rota` | En yakın hastane rotası (`kaynak`, `arac`: `standart`/`4x4`, `saat`) | `400` (geçersiz araç/saat), `404` (kaynak yok) |

## Modül 2 Kuralları Özeti

- **Risk Skorlama:** Yol tipi (`asfalt`: 0, `stabilize`: 1, `toprak`: 2) + Kar (`10–29`: +1, `30–49`: +2, `50+`: +3) + Rüzgâr (`40–59`: +1, `60+`: +2) + Rakım (`>= 1800 m`: +1) + Buzlanma (`<= -10 °C`: +1). Skor `0–2` `acik`, `3–4` `riskli`, `5+` `kapali`.
- **Manuel Öncelik:** Elle `kapali` yol her zaman `kapali` kalır; elle `riskli` yol en az `riskli` sayılır (hesaplanan `kapali` ise `kapali` kalır).
- **Rota Maliyeti (Dijkstra):** `standart` araç yalnızca `acik` yolları kullanır (`uzunluk_km`). `4x4` araç `acik` (`uzunluk_km`) ve `riskli` (`uzunluk_km * 1.5`) yolları kullanabilir. Ulaşılabilir hastane yoksa `ULAŞILAMAZ` döner.

## Testleri Çalıştırma

```bash
python -m unittest discover -s tests -v
```
