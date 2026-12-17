from typing import Literal, Optional
from pydantic import BaseModel, Field

VALID_ROAD_STATUSES = ("acik", "riskli", "kapali")
VALID_ROAD_TYPES = ("asfalt", "stabilize", "toprak")
VALID_SETTLEMENT_SORT_FIELDS = ("rakim_m", "nufus", "ad", "id")
VALID_SORT_ORDERS = ("asc", "desc")
VALID_VEHICLE_TYPES = ("standart", "4x4")


class HavaKaydiOut(BaseModel):
    ilce: str
    zaman: str
    saat: str
    kar_cm: float
    ruzgar_kmh: float
    sicaklik_c: float


class RiskEtkenleriOut(BaseModel):
    yol_tipi_puani: int
    kar_puani: int
    ruzgar_puani: int
    rakim_puani: int
    buzlanma_puani: int


class YerlesimOut(BaseModel):
    id: str
    ad: str
    ilce: str
    tur: Literal["merkez", "koy"]
    lat: float
    lon: float
    rakim_m: int
    nufus: Optional[int] = None
    hastane: bool = False


class BagliYolOut(BaseModel):
    id: str
    baslangic: str
    bitis: str
    uzunluk_km: float
    tip: str
    en_yuksek_rakim_m: int
    durum: str
    hava_bolgesi: str
    komsu_id: str
    komsu_ad: str
    komsu_ilce: str
    komsu_tur: str


class YerlesimDetayOut(YerlesimOut):
    bagli_yollar: list[BagliYolOut]
    komsu_yerlesimler: list[YerlesimOut]


class YolGecmisiOut(BaseModel):
    id: int
    yol_id: str
    kim: str
    zaman: str
    eski_durum: str
    yeni_durum: str
    gerekce: str


class YolOut(BaseModel):
    id: str
    baslangic: str
    bitis: str
    baslangic_ad: str
    bitis_ad: str
    uzunluk_km: float
    tip: str
    en_yuksek_rakim_m: int
    durum: str
    hava_bolgesi: str
    saat: Optional[str] = None
    ham_skor: Optional[int] = None
    etkenler: Optional[RiskEtkenleriOut] = None
    hesaplanan_durum: Optional[str] = None
    manuel_durum: Optional[str] = None
    nihai_durum: Optional[str] = None
    hava: Optional[HavaKaydiOut] = None


class YolRiskOut(BaseModel):
    id: str
    baslangic: str
    bitis: str
    baslangic_ad: str
    bitis_ad: str
    uzunluk_km: float
    tip: str
    en_yuksek_rakim_m: int
    durum: str
    hava_bolgesi: str
    saat: str
    ham_skor: int
    etkenler: RiskEtkenleriOut
    hesaplanan_durum: str
    manuel_durum: str
    nihai_durum: str
    hava: HavaKaydiOut


class YolDetayOut(YolOut):
    baslangic_lat: float
    baslangic_lon: float
    bitis_lat: float
    bitis_lon: float
    gecmis: list[YolGecmisiOut]


class YolDurumGuncelleIn(BaseModel):
    durum: str = Field(..., description="Yeni yol durumu: acik, riskli veya kapali")
    kim: str = Field(default="Operatör", description="Değişikliği yapan kişi veya birim")
    gerekce: str = Field(default="", description="Durum değişikliği gerekçesi")


class YolDurumGuncelleOut(BaseModel):
    yol: YolDetayOut
    gecmis_kaydi: YolGecmisiOut


class RotaHedefOut(BaseModel):
    id: str
    ad: str
    ilce: str
    lat: float
    lon: float


class RotaYolAdimiOut(BaseModel):
    id: str
    baslangic: str
    bitis: str
    baslangic_ad: str
    bitis_ad: str
    uzunluk_km: float
    tip: str
    durum: str
    hava_bolgesi: str
    ham_skor: Optional[int] = None
    maliyet: float


class RotaSonucOut(BaseModel):
    durum: Literal["BULUNDU", "ULAŞILAMAZ"]
    kaynak: YerlesimOut
    arac: str
    saat: Optional[str] = None
    hastane: Optional[RotaHedefOut] = None
    maliyet: Optional[float] = None
    toplam_km: Optional[float] = None
    yol_idleri: list[str]
    yollar: list[RotaYolAdimiOut]
    yerlesimler: list[YerlesimOut]
    aciklama: str


class HealthOut(BaseModel):
    status: Literal["ok"] = "ok"
    service: str


class AjanSoruIn(BaseModel):
    soru: str = Field(..., min_length=1, description="Doğal dilde Türkçe ulaşım sorusu")
