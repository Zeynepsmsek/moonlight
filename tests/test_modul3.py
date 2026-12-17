from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import httpx

from agent_service.nlp import parse_question_rule_based


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_health(url: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            resp = httpx.get(f"{url}/health", timeout=1.5)
            if resp.status_code == 200:
                return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(f"Servis ayağa kalkmadı: {url}")


class NlpParserUnitTests(unittest.TestCase):
    SAMPLE_SETTLEMENTS = [
        {"id": "M", "ad": "Bitlis Merkez", "ilce": "Merkez"},
        {"id": "K06", "ad": "Taşlıyamaç", "ilce": "Mutki"},
        {"id": "K08", "ad": "Sarıçiçek", "ilce": "Mutki"},
        {"id": "K15", "ad": "Bozdağ", "ilce": "Güroymak"},
        {"id": "K16", "ad": "Kuşkonağı", "ilce": "Merkez"},
    ]

    def test_turkish_suffixes_hours_and_vehicles(self) -> None:
        p1 = parse_question_rule_based(
            "Saat 10:00'da Taşlıyamaç'tan ambulans çıkarsa hangi hastaneye gider, hangi yoldan?",
            self.SAMPLE_SETTLEMENTS,
        )
        self.assertEqual(p1.kaynak_id, "K06")
        self.assertEqual(p1.saat, "10:00")
        self.assertEqual(p1.arac, "4x4")

        p2 = parse_question_rule_based(
            "Gece 1'de Kuşkonağı'ndan normal binek araçla hastaneye gidilir mi?",
            self.SAMPLE_SETTLEMENTS,
        )
        self.assertEqual(p2.kaynak_id, "K16")
        self.assertEqual(p2.saat, "01:00")
        self.assertEqual(p2.arac, "standart")

        p3 = parse_question_rule_based(
            "07:00 Sarıçiçek arazi aracı en yakın hastane",
            self.SAMPLE_SETTLEMENTS,
        )
        self.assertEqual(p3.kaynak_id, "K08")
        self.assertEqual(p3.saat, "07:00")
        self.assertEqual(p3.arac, "4x4")

        p4 = parse_question_rule_based(
            "saat 14'te K15'ten standart araç çıkarsa ne olur?",
            self.SAMPLE_SETTLEMENTS,
        )
        self.assertEqual(p4.kaynak_id, "K15")
        self.assertEqual(p4.saat, "14:00")
        self.assertEqual(p4.arac, "standart")


class Module3ServicesIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp_dir.name) / "test_modul3.db"
        cls.cache_path = Path(cls.tmp_dir.name) / "son_hava.json"
        cls.api_key = "test-secret-internal-key"

        cls.core_port = _find_free_port()
        cls.agent_port = _find_free_port()
        cls.core_url = f"http://127.0.0.1:{cls.core_port}"
        cls.agent_url = f"http://127.0.0.1:{cls.agent_port}"

        core_env = os.environ.copy()
        core_env["KIS_KALKANI_DB"] = str(cls.db_path)
        core_env["INTERNAL_API_KEY"] = cls.api_key
        core_env["AGENT_SERVICE_URL"] = cls.agent_url
        core_env["WEATHER_FORCE_FAIL"] = "0"

        agent_env = os.environ.copy()
        agent_env["CORE_SERVICE_URL"] = cls.core_url
        agent_env["INTERNAL_API_KEY"] = cls.api_key
        agent_env["WEATHER_CACHE_PATH"] = str(cls.cache_path)
        agent_env["WEATHER_FORCE_FAIL"] = "0"
        # Ensure CI/offline tests strictly use rule-based NLP without calling external APIs
        agent_env["GEMINI_API_KEY"] = ""
        agent_env["OPENAI_API_KEY"] = ""

        cls.core_log = (Path(cls.tmp_dir.name) / "core.log").open("wb")
        cls.agent_log = (Path(cls.tmp_dir.name) / "agent.log").open("wb")

        cls.core_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.core_port),
                "--log-level",
                "warning",
            ],
            env=core_env,
            stdout=cls.core_log,
            stderr=cls.core_log,
        )

        try:
            _wait_for_health(cls.core_url)
        except Exception:
            cls.tearDownClass()
            raise

        cls.agent_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "agent_service.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.agent_port),
                "--log-level",
                "warning",
            ],
            env=agent_env,
            stdout=cls.agent_log,
            stderr=cls.agent_log,
        )

        try:
            _wait_for_health(cls.agent_url)
        except Exception:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        for attr in ("agent_proc", "core_proc"):
            proc = getattr(cls, attr, None)
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        for attr in ("agent_log", "core_log"):
            fh = getattr(cls, attr, None)
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
        if hasattr(cls, "tmp_dir"):
            cls.tmp_dir.cleanup()

    def test_01_health_endpoints(self) -> None:
        core_resp = httpx.get(f"{self.core_url}/health", timeout=5.0)
        self.assertEqual(core_resp.status_code, 200)
        self.assertEqual(core_resp.json(), {"status": "ok", "service": "core"})

        agent_resp = httpx.get(f"{self.agent_url}/health", timeout=5.0)
        self.assertEqual(agent_resp.status_code, 200)
        self.assertEqual(agent_resp.json(), {"status": "ok", "service": "agent"})

    def test_02_internal_endpoints_api_key_auth(self) -> None:
        endpoints = [
            "/internal/yerlesimler",
            "/internal/yollar",
            "/internal/hava?ilce=Mutki&saat=10:00",
            "/internal/risk?saat=10:00",
            "/internal/rota?kaynak=K06&arac=4x4&saat=10:00",
        ]
        for path in endpoints:
            # Missing key -> 401
            r_missing = httpx.get(f"{self.core_url}{path}", timeout=5.0)
            self.assertEqual(r_missing.status_code, 401, f"Anahtarsız 401 bekleniyordu: {path}")

            # Wrong key -> 401
            r_wrong = httpx.get(
                f"{self.core_url}{path}",
                headers={"X-API-Key": "yanlis-anahtar"},
                timeout=5.0,
            )
            self.assertEqual(r_wrong.status_code, 401, f"Yanlış anahtarla 401 bekleniyordu: {path}")

            # Correct key -> 200
            r_ok = httpx.get(
                f"{self.core_url}{path}",
                headers={"X-API-Key": self.api_key},
                timeout=5.0,
            )
            self.assertEqual(r_ok.status_code, 200, f"Doğru anahtarla 200 bekleniyordu: {path}")

    def test_03_empty_cache_weather_failure_returns_warning_json(self) -> None:
        # Cache does not exist yet
        self.assertFalse(self.cache_path.exists())
        soru = "Saat 10:00'da Taşlıyamaç'tan ambulans çıkarsa hangi hastaneye gider, hangi yoldan?"
        resp = httpx.post(
            f"{self.agent_url}/sor",
            json={"soru": soru},
            headers={"X-Simulate-Weather-Failure": "true"},
            timeout=10.0,
        )
        # Must NOT return 500 traceback; must return structured warning JSON
        self.assertNotEqual(resp.status_code, 500)
        self.assertEqual(resp.status_code, 503)
        data = resp.json()
        self.assertEqual(data["soru"], soru)
        self.assertEqual(data["rota"], [])
        self.assertIn("önbellek boş", data["hava_verisi"])
        self.assertIn("Uyarı", data["cevap"])
        self.assertTrue(len(data["gerekce"]) >= 1)

    def test_04_tasliyamac_question_matches_engine_and_logs(self) -> None:
        soru = "Saat 10:00'da Taşlıyamaç'tan ambulans çıkarsa hangi hastaneye gider, hangi yoldan?"

        # Query Core engine directly for ground-truth comparison
        headers = {"X-API-Key": self.api_key}
        engine_route = httpx.get(
            f"{self.core_url}/internal/rota?kaynak=K06&arac=4x4&saat=10:00",
            headers=headers,
            timeout=5.0,
        ).json()
        engine_risk = httpx.get(
            f"{self.core_url}/internal/risk?saat=10:00",
            headers=headers,
            timeout=5.0,
        ).json()
        risk_by_id = {r["id"]: r for r in engine_risk}

        # Query Agent service
        resp = httpx.post(f"{self.agent_url}/sor", json={"soru": soru}, timeout=10.0)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        self.assertEqual(data["soru"], soru)
        self.assertEqual(data["rota"], engine_route["yol_idleri"])
        self.assertEqual(data["hava_verisi"], "güncel")
        self.assertIn(engine_route["hastane"]["ad"], data["cevap"])
        expected_cost = (
            str(int(engine_route["maliyet"]))
            if float(engine_route["maliyet"]).is_integer()
            else str(engine_route["maliyet"])
        )
        self.assertIn(f"{expected_cost} birim maliyetle", data["cevap"])

        # Every road on the route must appear in gerekce with exact engine score & status
        joined_gerekce = " | ".join(data["gerekce"])
        for rid in engine_route["yol_idleri"]:
            r_info = risk_by_id[rid]
            self.assertIn(f"{rid} {r_info['nihai_durum']} (skor {r_info['ham_skor']}", joined_gerekce)

        # Closed road reasoning (e.g. manually closed Y12) must appear
        self.assertIn("kapali (skor", joined_gerekce)

        # Verify cache file was persisted
        self.assertTrue(self.cache_path.is_file())

        # Verify structured step logs via GET /logs
        trace_id = data["trace_id"]
        logs_resp = httpx.get(f"{self.agent_url}/logs?trace_id={trace_id}", timeout=5.0)
        self.assertEqual(logs_resp.status_code, 200)
        logs = logs_resp.json()["logs"]
        steps = [entry["step"] for entry in logs]
        for expected_step in (
            "soru_alindi",
            "niyet_cozumlendi",
            "arac_cagrisi_hava",
            "arac_cagrisi_risk",
            "arac_cagrisi_rota",
            "yanit_olusturuldu",
        ):
            self.assertIn(expected_step, steps)
        for entry in logs:
            self.assertEqual(entry["trace_id"], trace_id)
            self.assertIn("timestamp", entry)
            self.assertIn("duration_ms", entry)
            self.assertIsInstance(entry["duration_ms"], (int, float))

    def test_05_weather_outage_fallback_uses_last_known_data(self) -> None:
        # Cache is now populated by test_04
        soru = "Saat 10:00'da Taşlıyamaç'tan ambulans çıkarsa hangi hastaneye gider, hangi yoldan?"
        resp = httpx.post(
            f"{self.agent_url}/sor",
            json={"soru": soru},
            headers={"X-Simulate-Weather-Failure": "true"},
            timeout=10.0,
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        self.assertEqual(data["soru"], soru)
        self.assertEqual(data["rota"], ["Y18", "Y17"])
        self.assertIn("Mutki", data["cevap"])
        self.assertIn("17 birim maliyetle", data["cevap"])
        self.assertIn("son bilinen hava verisi", data["cevap"].lower())
        self.assertIn("son bilinen veri (güncel hava verisi alınamadı", data["hava_verisi"])

        # Fallback step must be logged
        trace_id = data["trace_id"]
        logs = httpx.get(f"{self.agent_url}/logs?trace_id={trace_id}", timeout=5.0).json()["logs"]
        steps = [entry["step"] for entry in logs]
        self.assertIn("hava_fallback_kullanildi", steps)
        self.assertIn("yanit_olusturuldu", steps)

    def test_06_unreachable_route_and_core_proxy(self) -> None:
        # At 03:00, Bozdağ (K15) roads Y29 (score 6, kapali) and Y30 (score 6+, kapali) are closed
        soru = "Saat 03:00'da Bozdağ'dan standart araç çıkarsa hastaneye ulaşabilir mi?"
        resp = httpx.post(f"{self.core_url}/api/ajan/sor", json={"soru": soru}, timeout=10.0)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        self.assertIn("ULAŞILAMAZ", data["cevap"])
        self.assertEqual(data["rota"], [])
        joined = " | ".join(data["gerekce"])
        self.assertIn("kapali (skor", joined)
        self.assertEqual(data["hava_verisi"], "güncel")


if __name__ == "__main__":
    unittest.main()
