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

from app.db import init_db


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class KisKalkaniIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp_dir.name) / "test_kis_kalkani.db"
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
        raise RuntimeError("Uvicorn test sunucusu başlatılamadı.")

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

    def _request(
        self, path: str, method: str = "GET", body: dict | None = None
    ) -> tuple[int, dict | list | str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                ctype = resp.headers.get("Content-Type", "")
                parsed = json.loads(raw) if "application/json" in ctype else raw
                return resp.status, parsed
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = raw
            return err.code, parsed

    def test_01_seed_counts_and_idempotency(self) -> None:
        init_db(self.db_path)

        status, settlements = self._request("/api/yerlesimler")
        self.assertEqual(status, 200)
        self.assertEqual(len(settlements), 23)
        self.assertEqual(sum(1 for s in settlements if s["tur"] == "merkez"), 7)
        self.assertEqual(sum(1 for s in settlements if s["tur"] == "koy"), 16)

        status_r, roads = self._request("/api/yollar")
        self.assertEqual(status_r, 200)
        self.assertEqual(len(roads), 30)

    def test_02_settlement_filtering_and_sorting(self) -> None:
        status, items = self._request("/api/yerlesimler?ilce=Hizan&sort_by=rakim_m&order=desc")
        self.assertEqual(status, 200)
        self.assertEqual(len(items), 4)
        self.assertTrue(all(item["ilce"] == "Hizan" for item in items))
        elevations = [item["rakim_m"] for item in items]
        self.assertEqual(elevations, sorted(elevations, reverse=True))

        status_pop, pop_items = self._request("/api/yerlesimler?sort_by=nufus&order=desc")
        self.assertEqual(status_pop, 200)
        pops = [item["nufus"] for item in pop_items if item["nufus"] is not None]
        self.assertEqual(pops, sorted(pops, reverse=True))
        self.assertIsNone(pop_items[-1]["nufus"])

        status_bad, _ = self._request("/api/yerlesimler?sort_by=gecersiz")
        self.assertEqual(status_bad, 400)

    def test_03_settlement_detail_bidirectional_and_404(self) -> None:
        status, data = self._request("/api/yerlesimler/K05")
        self.assertEqual(status, 200)
        self.assertEqual(data["id"], "K05")
        self.assertEqual({r["id"] for r in data["bagli_yollar"]}, {"Y08", "Y09"})
        self.assertEqual({n["id"] for n in data["komsu_yerlesimler"]}, {"HIZ", "K03"})

        status_404, _ = self._request("/api/yerlesimler/YOK")
        self.assertEqual(status_404, 404)

    def test_04_road_filtering(self) -> None:
        status, kapali = self._request("/api/yollar?durum=kapali")
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in kapali], ["Y12"])

        status2, combo = self._request("/api/yollar?tip=toprak&hava_bolgesi=Merkez")
        self.assertEqual(status2, 200)
        self.assertEqual({r["id"] for r in combo}, {"Y12", "Y16", "Y30"})

    def test_05_road_status_update_history_and_errors(self) -> None:
        status, payload = self._request(
            "/api/yollar/Y01/durum",
            method="PATCH",
            body={"durum": "riskli", "kim": "Karayolları", "gerekce": "Tipi ve sis"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["yol"]["durum"], "riskli")
        self.assertEqual(payload["gecmis_kaydi"]["eski_durum"], "acik")
        self.assertEqual(payload["gecmis_kaydi"]["yeni_durum"], "riskli")
        self.assertEqual(payload["gecmis_kaydi"]["kim"], "Karayolları")
        self.assertEqual(payload["gecmis_kaydi"]["gerekce"], "Tipi ve sis")

        status_h, hist = self._request("/api/yollar/Y01/gecmis")
        self.assertEqual(status_h, 200)
        self.assertEqual(len(hist), 1)

        # Ensure re-seeding does not overwrite updated road status
        init_db(self.db_path)
        status_y, yol = self._request("/api/yollar/Y01")
        self.assertEqual(status_y, 200)
        self.assertEqual(yol["durum"], "riskli")

        status_400, _ = self._request(
            "/api/yollar/Y01/durum",
            method="PATCH",
            body={"durum": "gecersiz", "kim": "Test", "gerekce": "Test"},
        )
        self.assertEqual(status_400, 400)

        status_404_patch, _ = self._request(
            "/api/yollar/Y999/durum",
            method="PATCH",
            body={"durum": "kapali", "kim": "Test", "gerekce": "Test"},
        )
        self.assertEqual(status_404_patch, 404)
        self.assertEqual(self._request("/api/yollar/Y999")[0], 404)
        self.assertEqual(self._request("/api/yollar/Y999/gecmis")[0], 404)

    def test_06_static_index_served(self) -> None:
        status, html = self._request("/")
        self.assertEqual(status, 200)
        self.assertIn("Kış Kalkanı", html)


if __name__ == "__main__":
    unittest.main()
