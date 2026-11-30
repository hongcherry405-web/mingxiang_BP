"""Render 用的公開唯讀示範。以明確核准的版本庫 CSV 重跑歷史分析。"""
from __future__ import annotations

import json
import os
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from . import SPEC_VERSION, upload
from .config import Config
from .dashboard import build_payload
from .engine import Agent
from .external import ExternalConnector
from .loader import DATA_DIR, SITES
from .preview import build_preview_payload
from .standards import StandardsMonitor
from .store import Store

PAGES_ORIGIN = "https://hongcherry405-web.github.io"
MODE = "public_demo_replay"


def encode_json(payload):
    return json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")


def analyze(site):
    filename = SITES[site]["file"]
    cfg = Config().confirm_all_defaults(by="回放示範（公開展示，不寫回設定）")
    # 走既有的上傳解析、場域歸屬及合併邏輯。每次計算使用獨立的記憶體資料庫。
    store = Store(":memory:")
    with closing(store.db):
        sd, info = upload.preview(store, (Path(DATA_DIR) / filename).read_bytes(), filename)
        if info["site"] != site:
            raise ValueError("CSV 場域歸屬與核准清單不符")
        source, _ = store.new_source("upload", filename, upload.full_headers(sd))
        store.merge_rows(source, sd.rows)
        connector = ExternalConnector(cfg, mode="replay", saved_path="")
        standards = StandardsMonitor(cfg, mode="replay", state_path=None)
        run = Agent(cfg, data=store.site_data(), mode="replay", external=connector, standards=standards).run()
        if run.errors:
            raise RuntimeError("分析執行發生模組錯誤")
        payload = build_preview_payload(build_payload(run, store=store))
    result = payload["files"][0]
    result["source"].update(entry="已核准的版本庫歷史 CSV",
                            summary={key: info[key] for key in ("rows", "missing_hours")})
    result["external_reason"] = connector.status(site)["reason"]
    for decision in result["decisions"]:
        decision.pop("scada", None)
        decision.pop("report", None)
    payload.update(mode=MODE, generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return payload


class PublicDemoServer(ThreadingHTTPServer):
    def __init__(self, address, sites):
        self.sites = sites
        self.results = {}
        self.analysis_lock = Lock()
        super().__init__(address, PublicDemoHandler)


class PublicDemoHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *args):
        pass

    def send_json(self, status, payload):
        return self.send_result(status, encode_json(payload))

    def send_result(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if status == 405:
            self.send_header("Allow", "GET")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Origin")
        if self.headers.get("Origin") == PAGES_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", PAGES_ORIGIN)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/health":
            sites = [{"id": site, "name": SITES[site]["name"]} for site in self.server.sites]
            return self.send_json(200, {"status": "ok", "mode": MODE, "spec_version": SPEC_VERSION,
                                        "sites": sites})
        prefix = "/api/analysis/"
        site = path.removeprefix(prefix)
        if not path.startswith(prefix) or site not in self.server.sites:
            return self.send_json(404, {"error": "找不到此公開唯讀資源"})
        result = self.server.results.get(site)
        if result is not None:
            return self.send_result(200, result)
        if not self.server.analysis_lock.acquire(blocking=False):
            return self.send_json(503, {"error": "正在分析，請稍後再試"})
        try:
            result = self.server.results.get(site)
            if result is None:
                result = encode_json(analyze(site))
                self.server.results[site] = result
        except (OSError, ValueError, RuntimeError, upload.UploadError):
            return self.send_json(500, {"error": "示範分析失敗"})
        finally:
            self.server.analysis_lock.release()
        return self.send_result(200, result)

    def reject_write(self):
        return self.send_json(405, {"error": "公開示範僅提供唯讀查詢"})

    do_POST = do_PUT = do_PATCH = do_DELETE = reject_write


def serve():
    approved = set(os.environ.get("PUBLIC_DEMO_SITES", "").replace(" ", "").split(",")) - {""}
    if approved - SITES.keys():
        raise SystemExit("PUBLIC_DEMO_SITES 含有未知場域代碼")
    sites = tuple(site for site in SITES if site in approved)
    if any(not (Path(DATA_DIR) / SITES[site]["file"]).is_file() for site in sites):
        raise SystemExit("缺少已核准的版本庫歷史 CSV")
    port = int(os.environ.get("PORT", "10000"))
    with PublicDemoServer(("0.0.0.0", port), sites) as server:
        print(f"公開歷史分析示範已啟動，PORT={server.server_port}，核准場域 {len(sites)} 個", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
