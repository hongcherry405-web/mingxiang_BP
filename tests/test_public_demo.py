"""公開服務的資料邊界與 HTTP 版分析驗收。"""
import http.client
import json
import unittest
from threading import Thread
from unittest.mock import patch

from agent import SPEC_VERSION
from agent.public_demo import MODE, PAGES_ORIGIN, PublicDemoServer, analyze


class PublicDemoTest(unittest.TestCase):
    def start_server(self, sites):
        server = PublicDemoServer(("127.0.0.1", 0), sites)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server.server_port

    def request(self, port, path, method="GET", origin=PAGES_ORIGIN):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            conn.request(method, path, headers={"Origin": origin})
            response = conn.getresponse()
            return response.status, response.headers, json.load(response)
        finally:
            conn.close()

    def test_unapproved_data_and_all_writes_are_unavailable(self):
        port = self.start_server(())
        status, headers, health = self.request(port, "/health")
        self.assertEqual(status, 200)
        self.assertEqual(health, {"status": "ok", "mode": MODE, "spec_version": SPEC_VERSION, "sites": []})
        self.assertEqual(headers["Access-Control-Allow-Origin"], PAGES_ORIGIN)
        self.assertEqual(headers["Vary"], "Origin")
        _, headers, _ = self.request(port, "/health", origin=PAGES_ORIGIN + ".example.com")
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        for path in ("/api/analysis/fishpond", "/api/sources", "/config/config.json", "/"):
            with self.subTest(path=path):
                self.assertEqual(self.request(port, path)[0], 404)
        for path in ("/api/report", "/api/task", "/api/upload/preview", "/api/upload/confirm",
                     "/api/batch", "/api/source", "/api/peer", "/api/config", "/api/analysis/fishpond"):
            with self.subTest(path=path):
                self.assertEqual(self.request(port, path, "POST")[0], 405)
        for method in ("PUT", "PATCH", "DELETE"):
            with self.subTest(method=method):
                self.assertEqual(self.request(port, "/api/analysis/fishpond", method)[0], 405)

    def test_get_runs_agent_and_caches_only_approved_historical_result(self):
        port = self.start_server(("fishpond",))
        _, _, health = self.request(port, "/health")
        self.assertEqual([s["id"] for s in health["sites"]], ["fishpond"])
        self.assertEqual(self.request(port, "/api/analysis/sheep")[0], 404)
        with patch("agent.public_demo.analyze", wraps=analyze) as run:
            status, headers, result = self.request(port, "/api/analysis/fishpond")
            self.assertEqual(status, 200)
            self.assertEqual(headers["Access-Control-Allow-Origin"], PAGES_ORIGIN)
            self.assertEqual(result["mode"], MODE)
            self.assertEqual(result["spec_version"], SPEC_VERSION)
            file, = result["files"]
            self.assertEqual(file["site"], "fishpond")
            self.assertEqual(len(file["hours"]), 2878)
            self.assertEqual(len(file["lights"]), len(file["hours"]))
            self.assertTrue(file["decisions"])
            self.assertNotIn("scada", file["decisions"][0])
            self.assertNotIn("report", file["decisions"][0])
            self.assertEqual(file["external"], [])
            self.assertIn("回放期間無已保存的外部資料", file["external_reason"])
            self.assertEqual(self.request(port, "/api/analysis/fishpond")[2], result)
            run.assert_called_once_with("fishpond")
