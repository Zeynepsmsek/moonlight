from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from app.db import create_connection, init_db
from app.risk import compute_road_risk, evaluate_all_roads_risk
from app.routing import find_nearest_hospital_route

BASE_DIR = Path(__file__).resolve().parent.parent


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class RiskUnitTests(unittest.TestCase):
    def test_boundary_scores_and_status_thresholds(self) -> None:
        # Score 0: asfalt(0) + kar<10(0) + ruzgar<40(0) + rakim<1800(0) + sicaklik>-10(0)
        skor, _, hesap, nihai = compute_road_risk("asfalt", 1799, 9, 39, -9, "acik")
        self.assertEqual((skor, hesap, nihai), (0, "acik", "acik"))

        # Score 2: toprak(2) + all zeros -> acik
        skor2, _, hesap2, nihai2 = compute_road_risk("toprak", 1799, 9, 39, -9, "acik")
        self.assertEqual((skor2, hesap2, nihai2), (2, "acik", "acik"))

        # Score 3: stabilize(1) + kar=10(1) + ruzgar=40(1) -> riskli
        skor3, etken3, hesap3, _ = compute_road_risk("stabilize", 1500, 10, 40, 0, "acik")
        self.assertEqual(skor3, 3)
        self.assertEqual(etken3.kar_puani, 1)
        self.assertEqual(etken3.ruzgar_puani, 1)
        self.assertEqual(hesap3, "riskli")

        # Score 4: asfalt(0) + kar=30(2) + ruzgar=60(2) -> riskli
        skor4, etken4, hesap4, _ = compute_road_risk("asfalt", 1500, 30, 60, 0, "acik")
        self.assertEqual(skor4, 4)
        self.assertEqual(etken4.kar_puani, 2)
        self.assertEqual(etken4.ruzgar_puani, 2)
        self.assertEqual(hesap4, "riskli")

        # Score 5: asfalt(0) + kar=50(3) + rakim=1800(1) + sicaklik=-10(1) -> kapali
        skor5, etken5, hesap5, _ = compute_road_risk("asfalt", 1800, 50, 10, -10, "acik")
        self.assertEqual(skor5, 5)
        self.assertEqual(etken5.kar_puani, 3)
        self.assertEqual(etken5.rakim_puani, 1)
        self.assertEqual(etken5.buzlanma_puani, 1)
        self.assertEqual(hesap5, "kapali")

    def test_manual_override_rules(self) -> None:
        # Manual kapali overrides score 0
        skor, _, hesap, nihai = compute_road_risk("asfalt", 1200, 0, 10, 2, "kapali")
        self.assertEqual((skor, hesap, nihai), (0, "acik", "kapali"))

        # Manual riskli raises calculated acik -> riskli
        _, _, hesap_a, nihai_a = compute_road_risk("asfalt", 1200, 0, 10, 2, "riskli")
        self.assertEqual((hesap_a, nihai_a), ("acik", "riskli"))

        # Manual riskli preserves calculated kapali -> kapali
        _, _, hesap_k, nihai_k = compute_road_risk("toprak", 2000, 50, 65, -12, "riskli")
        self.assertEqual((hesap_k, nihai_k), ("kapali", "kapali"))


class RoutingAndSampleDatasetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_m2.db"
        init_db(self.db_path)
        self.conn = create_connection(self.db_path)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp_dir.cleanup()

    def test_ornek_testler_all_cases(self) -> None:
        with (BASE_DIR / "ornek_testler.json").open("r", encoding="utf-8") as f:
            cases = json.load(f)

        road_cases = [c for c in cases if "yol" in c]
        route_cases = [c for c in cases if "sorgu" in c]
        self.assertEqual(len(road_cases), 5)
        self.assertEqual(len(route_cases), 2)

        for case in road_cases:
            risk_list = evaluate_all_roads_risk(self.conn, saat=case["saat"])
            road_map = {r.id: r for r in risk_list}
            item = road_map[case["yol"]]
            self.assertEqual(item.ham_skor, case["beklenen_skor"], f"Skor uyuşmadı: {case}")
            self.assertEqual(item.nihai_durum, case["beklenen_durum"], f"Durum uyuşmadı: {case}")

        for case in route_cases:
            kaynak = case["sorgu"].split()[0]
            result = find_nearest_hospital_route(
                self.conn, kaynak=kaynak, arac=case["arac"], saat=case["saat"]
            )
            self.assertEqual(result.durum, "BULUNDU")
            self.assertIsNotNone(result.hastane)
            self.assertEqual(result.hastane.id, case["beklenen_hedef"])
            self.assertEqual(result.maliyet, case["beklenen_maliyet"])
            self.assertEqual(result.yol_idleri, case["beklenen_yollar"])

    def test_vehicle_rules_and_risky_cost_multiplier(self) -> None:
        # At 07:00, Y19 (K06<->K08, 8km) and Y20 (K08<->MUT, 22km) are riskli,
        # while Y18 (K06<->K07, 10km) and Y17 (K07<->MUT, 7km) are acik.
        # Force Y18 manually kapali so only riskli path K06->K08->MUT remains.
        self.conn.execute("UPDATE yollar SET durum = 'kapali' WHERE id = 'Y18'")
        self.conn.commit()

        # Standart vehicle cannot use riskli roads -> ULASILAMAZ
        res_std = find_nearest_hospital_route(self.conn, kaynak="K06", arac="standart", saat="07:00")
        self.assertEqual(res_std.durum, "ULAŞILAMAZ")
        self.assertEqual(res_std.yollar, [])

        # 4x4 vehicle uses Y19 (8*1.5=12) + Y20 (22*1.5=33) = 45.0
        res_4x4 = find_nearest_hospital_route(self.conn, kaynak="K06", arac="4x4", saat="07:00")
        self.assertEqual(res_4x4.durum, "BULUNDU")
        self.assertEqual(res_4x4.hastane.id, "MUT")
        self.assertEqual(res_4x4.yol_idleri, ["Y19", "Y20"])
        self.assertEqual(res_4x4.maliyet, 45.0)
        self.assertEqual(res_4x4.toplam_km, 30.0)


class Module2ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp_dir.name) / "test_api_m2.db"
        cls.port = _find_free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

        env = os.environ.copy()
        env["KIS_KALKANI_DB"] = str(cls.db_path)

        cls.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.port),
                "--log-level",
                "warning",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{cls.base_url}/api/yerlesimler", timeout=1) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.25)

        cls.tearDownClass()
        raise RuntimeError("Modül 2 API test sunucusu başlatılamadı.")

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "proc") and cls.proc.poll() is None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        if hasattr(cls, "tmp_dir"):
            cls.tmp_dir.cleanup()

    def _get(self, path: str) -> tuple[int, dict | list | str]:
        req = urllib.request.Request(f"{self.base_url}{path}", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_weather_endpoints_and_hour_formats(self) -> None:
        for path in (
            "/hava?ilce=Hizan&saat=05",
            "/api/hava?ilce=Hizan&saat=5",
            "/hava?ilce=Hizan&saat=05:00",
        ):
            status, data = self._get(path)
            self.assertEqual(status, 200)
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["ilce"], "Hizan")
            self.assertEqual(data[0]["saat"], "05:00")

        self.assertEqual(self._get("/hava?ilce=Hizan&saat=25")[0], 400)
        self.assertEqual(self._get("/hava?ilce=OlmayanIlce&saat=05")[0], 404)

    def test_risk_and_route_endpoints(self) -> None:
        status, risk_items = self._get("/api/risk?saat=07")
        self.assertEqual(status, 200)
        self.assertEqual(len(risk_items), 30)

        status_y, yollar_items = self._get("/api/yollar?saat=07:00")
        self.assertEqual(status_y, 200)
        self.assertEqual(len(yollar_items), 30)
        y01 = next(y for y in yollar_items if y["id"] == "Y01")
        self.assertEqual(y01["ham_skor"], 2)
        self.assertEqual(y01["nihai_durum"], "acik")

        status_r, rota = self._get("/api/rota?kaynak=K06&arac=4x4&saat=07")
        self.assertEqual(status_r, 200)
        self.assertEqual(rota["durum"], "BULUNDU")
        self.assertEqual(rota["hastane"]["id"], "MUT")
        self.assertEqual(rota["maliyet"], 17)
        self.assertEqual(rota["yol_idleri"], ["Y18", "Y17"])

        status_alias, rota2 = self._get("/rota?kaynak=K09&arac=standart&saat=07:00")
        self.assertEqual(status_alias, 200)
        self.assertEqual(rota2["hastane"]["id"], "TAT")
        self.assertEqual(rota2["maliyet"], 9)

        self.assertEqual(self._get("/api/rota?kaynak=YOK&arac=4x4&saat=07")[0], 404)
        self.assertEqual(self._get("/api/rota?kaynak=K01&arac=ucak&saat=07")[0], 400)
        self.assertEqual(self._get("/api/rota?kaynak=K01&arac=4x4&saat=99")[0], 400)


if __name__ == "__main__":
    unittest.main()
