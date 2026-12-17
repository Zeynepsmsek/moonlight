# Kış Kalkanı — Bitlis Kış Ulaşım ve Karar Destek Sistemi (Modül 1)

**Kış Kalkanı**, Bitlis ilindeki ilçe merkezleri (7 merkez) ve köyler (16 köy) ile bunları birbirine bağlayan çift yönlü yol ağının (30 yol) kış şartlarındaki durumunu harita üzerinde izlemek, yerleşim-yol bağlantılarını incelemek ve yol durum değişikliklerini gerekçeli geçmiş kaydıyla yönetmek için geliştirilmiş Modül 1 (Temel Sistem) web uygulamasıdır.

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
│   ├── services.py    # İş mantığı / sorgular (Modül 2 ve 3 için genişletilebilir katman)
│   └── main.py        # FastAPI uygulaması, API uç noktaları ve statik dosya sunumu
├── static/
│   └── index.html     # Tailwind CSS + Leaflet.js tabanlı tek sayfa arayüz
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
