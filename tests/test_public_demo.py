"""公開服務的資料邊界與 HTTP 版分析驗收。"""
import base64
import http.client
import json
import unittest
import secrets
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from agent import SPEC_VERSION
from agent.public_demo import (
    ARCHIVE_LIST, ARCHIVE_MODE, ARCHIVE_REPLAY, INVITED_MODE, MODE, PAGES_ORIGIN, REPORT_PATH, SAMPLING_PATH, TASK_PATH, UPLOAD_LIMIT, UPLOAD_PATH, VERIFY_PATH, PublicDemoServer, analyze,
)


class PublicDemoTest(unittest.TestCase):
    def start_server(self, sites, code=None, archive=None):
        server = PublicDemoServer(("127.0.0.1", 0), sites, code, archive)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server.server_port

    def request(self, port, path, method="GET", origin=PAGES_ORIGIN, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            conn.request(method, path, body=body, headers={"Origin": origin, **(headers or {})})
            response = conn.getresponse()
            return response.status, response.headers, json.load(response) if response.status != 204 else None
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

    def test_invited_upload_is_private_and_authenticated(self):
        code = secrets.token_urlsafe(32)
        port = self.start_server((), code)
        headers = {"Authorization": f"Bearer {code}", "Content-Type": "application/json"}
        status, response_headers, _ = self.request(port, UPLOAD_PATH, "OPTIONS", headers={
            "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type",
        })
        self.assertEqual(status, 204)
        self.assertEqual(response_headers["Access-Control-Allow-Origin"], PAGES_ORIGIN)
        self.assertIn("Authorization", response_headers["Access-Control-Allow-Headers"])
        self.assertEqual(self.request(port, VERIFY_PATH, "POST")[0], 401)
        self.assertEqual(self.request(port, VERIFY_PATH, "POST", origin="https://example.com", headers=headers)[0], 403)
        self.assertEqual(self.request(port, VERIFY_PATH, "POST", headers=headers)[2], {"authorized": True})
        self.assertEqual(self.request(port, UPLOAD_PATH, "POST")[0], 401)
        self.assertEqual(self.request(port, UPLOAD_PATH, "POST", headers=headers, body="[]")[0], 400)

        def upload_rows(rows):
            raw = base64.b64encode(rows.encode()).decode()
            body = json.dumps({"filename": "upload.csv", "site": "fishpond", "data": raw})
            return self.request(port, UPLOAD_PATH, "POST", headers=headers, body=body)

        self.assertEqual(upload_rows("日期,小時,DO1 即時值\n2026/06/20,0,4\n2026/12/20,0,3")[0], 422)
        self.assertEqual(upload_rows("x" * (UPLOAD_LIMIT + 30))[0], 413)
        status, response_headers, result = upload_rows("日期,小時,DO1 即時值\n2026/06/20,0,4\n2026/06/20,1,3")
        self.assertEqual(status, 200)
        self.assertEqual(response_headers["Cache-Control"], "no-store")
        self.assertEqual(result["mode"], INVITED_MODE)
        file, = result["files"]
        self.assertEqual(file["file"], "upload.csv")
        self.assertEqual(file["hours"], ["2026-06-20 00:00", "2026-06-20 01:00"])
        self.assertEqual(self.request(port, "/api/analysis/fishpond")[0], 404)
        self.assertEqual(self.request(port, UPLOAD_PATH)[0], 404)
        self.assertEqual(self.request(port, "/api/report", "POST", headers=headers)[0], 405)
        self.assertEqual(self.request(self.start_server(()), UPLOAD_PATH, "POST", headers=headers)[0], 405)

    def test_sampling_backfill_is_scoped_to_invited_river_analysis(self):
        code = secrets.token_urlsafe(32)
        port = self.start_server((), code)
        headers = {"Authorization": f"Bearer {code}", "Content-Type": "application/json"}
        filename = "三爺宮溪.csv"
        raw = (Path(__file__).resolve().parents[1] / filename).read_bytes()
        body = json.dumps({"filename": filename, "data": base64.b64encode(raw).decode()})
        status, _, result = self.request(port, UPLOAD_PATH, "POST", headers=headers, body=body)
        self.assertEqual(status, 200)
        file, = result["files"]
        task = next(t for t in file["tasks"] if t["type"] == "附帶採樣")
        other = next(t for t in file["tasks"] if t["type"] != "附帶採樣")
        fields = {"sampled_at": "2026-01-08T08:30", "BOD5": 2.3, "SS": 0, "NH3N": 0.2}
        record = {"session": result["sampling_session"], "task_id": task["id"], "fields": fields}
        self.assertEqual(self.request(port, SAMPLING_PATH, "POST", body=json.dumps(record))[0], 401)
        self.assertEqual(self.request(port, SAMPLING_PATH)[0], 404)

        def save(**changes):
            return self.request(port, SAMPLING_PATH, "POST", headers=headers,
                                body=json.dumps({**record, **changes}))

        self.assertEqual(save(task_id=other["id"])[0], 404)
        self.assertEqual(save(session=secrets.token_urlsafe(32))[0], 404)
        self.assertEqual(save(fields={**fields, "BOD5": -1})[0], 422)
        status, response_headers, saved = save()
        self.assertEqual(status, 200)
        self.assertEqual(response_headers["Cache-Control"], "no-store")
        self.assertEqual(saved["task_id"], task["id"])
        self.assertEqual(saved["fields"], fields)
        self.assertTrue(saved["saved_at"])
        self.assertEqual(saved["do_hour"], "2026-01-08 08:00")
        self.assertEqual(saved["do_value"], 7.68)
        self.assertEqual(saved["rpi"]["display"], "1.00")
        self.assertEqual(saved["rpi"]["level"], "未(稍)受污染")
        changed = save(fields={**fields, "SS": 110})[2]
        self.assertGreater(changed["rpi"]["result"], saved["rpi"]["result"])
        flagged = save(fields={**fields, "sampled_at": "2026-02-09T17:32"})[2]
        self.assertEqual(flagged["rpi"]["result"], "資料不足")
        self.assertIsNone(flagged["do_value"])
        self.assertEqual(flagged["do_quality"], "被硬旗標排除")
        no_data = save(fields={**fields, "sampled_at": "2026-05-02T09:30"})[2]
        self.assertEqual(no_data["rpi"]["missing"], ["DO"])
        self.assertEqual(no_data["do_quality"], "沒有該小時的現場資料")

        def task_action(op, fields, **extra):
            return self.request(port, TASK_PATH, "POST", headers=headers, body=json.dumps({
                "session": result["sampling_session"], "task_id": task["id"], "op": op, "fields": fields, **extra,
            }))

        self.assertEqual(task_action("backfill", {"BOD5": "99"})[0], 422)
        self.assertEqual(task_action("backfill", {"work_order_no": "TEST-01"})[2]["fields"]["work_order_no"], "TEST-01")
        completed_at = "2026-01-08T10:00"
        self.assertEqual(task_action("complete", {}, completed_at=completed_at)[0], 422)
        pending = task_action("complete", {}, completed_at=completed_at, confirmed=True)[2]
        self.assertEqual(pending["status"], "awaiting_backfill")
        verified = task_action("backfill", {"maintained_at": completed_at, "personnel": "測試"})[2]
        self.assertEqual(verified["status"], "closed")
        self.assertEqual(verified["verification"]["result"], "verified")

    def test_invited_control_report_keeps_demo_separate_from_live(self):
        code = secrets.token_urlsafe(32)
        port = self.start_server((), code)
        headers = {"Authorization": f"Bearer {code}", "Content-Type": "application/json"}
        filename = "專家系統.csv"
        raw = (Path(__file__).resolve().parents[1] / filename).read_bytes()
        body = json.dumps({"filename": filename, "data": base64.b64encode(raw).decode()})
        status, _, result = self.request(port, UPLOAD_PATH, "POST", headers=headers, body=body)
        self.assertEqual(status, 200)
        decision = next(d for d in result["files"][0]["decisions"] if d["kind"] == "control")

        def report(fields, **extra):
            return self.request(port, REPORT_PATH, "POST", headers=headers, body=json.dumps({
                "session": result["sampling_session"], "decision_id": decision["id"], "fields": fields, **extra,
            }))

        self.assertEqual(report({"as_advised": "未執行"})[0], 422)
        fields = {"as_advised": "是", "executor": "測試", "executed_at": "2026-06-20T08:00",
                  "action_taken": decision["advice"], "level_taken": "1"}
        self.assertEqual(report(fields)[0], 422)
        status, _, saved = report(fields, confirmed=True)
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved["report"]["as_advised"], "是")
        self.assertEqual(saved["execution_evidence"]["outcome"], "executed_as_advised")
        self.assertEqual(saved["verification"]["result"], "unverifiable")
        self.assertNotIn("executor", saved["report"])
        self.assertEqual(report(fields, confirmed=True)[0], 422)

    def test_archived_replay_requires_separate_code_and_valid_source(self):
        class MemoryArchive:
            code = secrets.token_urlsafe(32)
            key = "a" * 32
            source = None

            def save(self, source, fingerprint):
                self.source = source
                return self.key

            def load(self, key):
                return self.source if key == self.key else None

            def list(self):
                return [{"id": self.key}] if self.source else []

        archive = MemoryArchive()
        invite = secrets.token_urlsafe(32)
        port = self.start_server((), invite, archive)
        auth = lambda code: {"Authorization": f"Bearer {code}", "Content-Type": "application/json"}

        self.assertEqual(self.request(port, ARCHIVE_LIST, "POST", headers=auth(invite))[0], 401)
        self.assertEqual(self.request(port, ARCHIVE_LIST)[0], 404)
        self.assertEqual(self.request(port, ARCHIVE_LIST, "POST", headers=auth(archive.code))[2]["sources"], [])
        data = base64.b64encode("日期,小時,DO1 即時值\n2026/06/20,0,4\n2026/06/20,1,3".encode()).decode()
        request = {"filename": "private.csv", "site": "fishpond", "data": data}
        status, _, _ = self.request(port, UPLOAD_PATH, "POST", headers=auth(invite), body=json.dumps({
            **request, "archive_code": invite,
        }))
        self.assertEqual(status, 403)
        status, _, saved = self.request(port, UPLOAD_PATH, "POST", headers=auth(invite), body=json.dumps({
            **request, "archive_code": archive.code,
        }))
        self.assertEqual(status, 200)
        self.assertEqual(saved["archive_id"], archive.key)
        body = json.dumps({"id": archive.key})
        status, _, replay = self.request(port, ARCHIVE_REPLAY, "POST", headers=auth(archive.code), body=body)
        self.assertEqual(status, 200)
        self.assertEqual(replay["mode"], ARCHIVE_MODE)
        self.assertNotIn("sampling_session", replay)
        self.assertEqual(replay["files"][0]["hours"], ["2026-06-20 00:00", "2026-06-20 01:00"])
        archive.source = None
        self.assertEqual(self.request(port, ARCHIVE_REPLAY, "POST", headers=auth(archive.code), body=body)[0], 404)
