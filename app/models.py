from typing import Literal, Optional
from pydantic import BaseModel, Field

VALID_ROAD_STATUSES = ("acik", "riskli", "kapali")
VALID_ROAD_TYPES = ("asfalt", "stabilize", "toprak")
VALID_SETTLEMENT_SORT_FIELDS = ("rakim_m", "nufus", "ad", "id")
VALID_SORT_ORDERS = ("asc", "desc")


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
