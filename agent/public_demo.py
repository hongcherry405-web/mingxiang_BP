"""Render 用的公開唯讀示範。以明確核准的版本庫 CSV 重跑歷史分析。"""
from __future__ import annotations

import base64
import hmac
from hashlib import sha256
import json
import math
import re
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
from .replay_archive import ArchivedSource, ArchiveError, ReplayArchive
from .standards import StandardsMonitor
from .store import Store
from .trial_sampling import TrialSampling

PAGES_ORIGIN = "https://hongcherry405-web.github.io"
MODE = "public_demo_replay"
INVITED_MODE = "invited_upload_replay"
ARCHIVE_MODE = "archived_replay"
UPLOAD_LIMIT = 2 * 1024 * 1024
MAX_UPLOAD_HOURS = 180 * 24
UPLOAD_PATH = "/api/invite/analysis"
VERIFY_PATH = "/api/invite/verify"
SAMPLING_PATH = "/api/invite/sampling"
TASK_PATH = "/api/invite/task"
REPORT_PATH = "/api/invite/report"
INVITE_PATHS = (UPLOAD_PATH, VERIFY_PATH, SAMPLING_PATH, TASK_PATH, REPORT_PATH)
ARCHIVE_LIST = "/api/archive/list"
ARCHIVE_REPLAY = "/api/archive/replay"
ARCHIVE_PATHS = (ARCHIVE_LIST, ARCHIVE_REPLAY)
INVITE_FORMAT = re.compile(r"[A-Za-z0-9_-]{32,128}")


def encode_json(payload):
    return json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")


def analyze(site):
    filename = SITES[site]["file"]
    return analyze_file((Path(DATA_DIR) / filename).read_bytes(), filename, expected_site=site)


def analyze_file(raw, filename, *, expected_site=None, selected_site=None, sampling=None, archive=None):
    invited = expected_site is None
    sd, _ = upload.parse_upload(raw, filename, max_cells=300_000 if invited else None)
    if invited and (sd.end - sd.start).total_seconds() >= MAX_UPLOAD_HOURS * 3600:
        raise upload.UploadError("線上分析的資料期間最多 180 天")
    if invited and any(value is not None and not math.isfinite(value)
                       for row in sd.rows.values() for value in row.values()):
        raise upload.UploadError("資料含非有限數值")
    headers = upload.full_headers(sd)
    store = Store(":memory:")
    with closing(store.db):
        site_id = store.site(selected_site)["site_id"] if selected_site else store.detect(headers)["site_id"]
        if not site_id:
            raise upload.UploadError("無法判定場域，請選擇對應的場域")
        site = store.site(site_id)["key"]
    if expected_site and site != expected_site:
        raise ValueError("CSV 場域歸屬與核准清單不符")
    source = ArchivedSource(filename, site, headers, sd.rows, {
        "duplicate_hours": len(sd.duplicates), "conflict_cells": len(sd.conflicts),
        "format_error_rows": len(sd.format_errors),
    })
    mode = INVITED_MODE if invited else MODE
    payload = analyze_source(source, mode, selected=bool(selected_site), sampling=sampling)
    if archive is not None:
        payload["archive_id"] = archive.save(source, sha256(raw).hexdigest())
    return payload


def analyze_source(source, mode, *, selected=False, sampling=None):
    if mode == ARCHIVE_MODE:
        cfg = Config.load()
        if os.environ.get("REPLAY_ARCHIVE_CONFIG"):
            supplied = json.loads(os.environ["REPLAY_ARCHIVE_CONFIG"])
            cfg.data.update({key: value for key, value in supplied.items() if key != "params"})
            cfg.params.update(supplied["params"])
    else:
        cfg = Config().confirm_all_defaults(by="回放示範（不寫回設定）")
    store = Store(":memory:")
    site = source.site
    with closing(store.db):
        site_id = store.site(site)["site_id"]
        assigned = site_id if selected or mode == ARCHIVE_MODE else None
        source_id, _ = store.new_source("upload", source.filename, source.headers, site_id=assigned)
        store.merge_rows(source_id, source.rows)
        connector = ExternalConnector(cfg, mode="replay", saved_path="")
        standards = StandardsMonitor(cfg, mode="replay", state_path=None)
        run = Agent(cfg, data=store.site_data(), mode="replay", external=connector, standards=standards).run()
        if run.errors:
            raise RuntimeError("分析執行發生模組錯誤")
        payload = build_preview_payload(build_payload(run, store=store))
    result = payload["files"][0]
    payload["export_meta"]["sites"][site].update(file=source.filename, **source.quality)
    period_hours = len(result["hours"])
    entry = {INVITED_MODE: "邀請碼上傳檔案", MODE: "已核准的版本庫歷史 CSV",
             ARCHIVE_MODE: "已確認匯入的時序資料"}[mode]
    result["source"].update(entry=entry, summary={"rows": len(source.rows),
                            "missing_hours": period_hours - len(source.rows)})
    if selected:
        result["source"]["basis"] = "使用者選定"
    result["external_reason"] = connector.status(site)["reason"]
    for decision in result["decisions"]:
        decision.pop("scada", None)
        decision.pop("report", None)
    payload.update(mode=mode, generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if mode == INVITED_MODE and sampling is not None:
        session = sampling.start(run, result)
        if session:
            payload["sampling_session"] = session
    return payload


class PublicDemoServer(ThreadingHTTPServer):
    def __init__(self, address, sites, invite_code=None, archive=None):
        self.archive = archive
        self.invite_code = invite_code
        self.sampling = TrialSampling()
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
            health = {"status": "ok", "mode": MODE, "spec_version": SPEC_VERSION, "sites": sites}
            if self.server.archive:
                health["private_archive"] = True
            if self.server.invite_code:
                health["invite_upload"] = {
                    "max_bytes": UPLOAD_LIMIT,
                    "sites": [{"id": site, "name": meta["name"]} for site, meta in SITES.items()],
                }
            return self.send_json(200, health)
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

    do_PUT = do_PATCH = do_DELETE = reject_write

    def do_OPTIONS(self):
        if (not self.authorization_code()
                or self.headers.get("Origin") != PAGES_ORIGIN
                or self.headers.get("Access-Control-Request-Method") != "POST"):
            return self.reject_write()
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", PAGES_ORIGIN)
        self.send_header("Access-Control-Allow-Methods", "POST")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Vary", "Origin, Access-Control-Request-Method, Access-Control-Request-Headers")
        self.end_headers()

    def authorization_code(self):
        if self.path in ARCHIVE_PATHS:
            return self.server.archive.code if self.server.archive else None
        if self.path in INVITE_PATHS:
            return self.server.invite_code

    def do_POST(self):
        code = self.authorization_code()
        if not code:
            return self.reject_write()
        if self.headers.get("Origin") not in (None, PAGES_ORIGIN):
            return self.send_json(403, {"error": "不允許此網站來源"})
        scheme, _, credential = self.headers.get("Authorization", "").partition(" ")
        if (scheme.lower() != "bearer" or not INVITE_FORMAT.fullmatch(credential)
                or not hmac.compare_digest(credential, code)):
            message = "正式資料存取碼不正確" if self.path in ARCHIVE_PATHS else "邀請碼不正確"
            return self.send_json(401, {"error": message})
        if self.path == ARCHIVE_LIST:
            try:
                result = self.server.archive.list()
            except ArchiveError:
                return self.send_json(503, {"error": "時序資料庫目前無法使用"})
            return self.send_json(200, {"sources": result})
        if self.path == VERIFY_PATH:
            return self.send_json(200, {"authorized": True})
        if self.headers.get_content_type() != "application/json":
            return self.send_json(415, {"error": "上傳請求須為 JSON"})
        size = self.headers.get("Content-Length", "")
        if len(size) > 8 or not size.isascii() or not size.isdecimal() or not int(size):
            return self.send_json(400, {"error": "上傳請求長度不正確"})
        if self.path == ARCHIVE_REPLAY:
            return self.replay_archived(int(size))
        if self.path != UPLOAD_PATH:
            handlers = {SAMPLING_PATH: self.server.sampling.save, TASK_PATH: self.server.sampling.save_task,
                        REPORT_PATH: self.server.sampling.save_report}
            return self.save_trial(int(size), handlers[self.path])
        if int(size) > 4 * ((UPLOAD_LIMIT + 2) // 3) + 2048:
            return self.send_json(413, {"error": "檔案不得超過 2 MiB"})
        if not self.server.analysis_lock.acquire(blocking=False):
            return self.send_json(503, {"error": "正在分析，請稍後再試"})
        try:
            body = json.loads(self.rfile.read(int(size)))
            if not isinstance(body, dict):
                raise ValueError
            name, site, data = (body.get(key) for key in ("filename", "site", "data"))
            if (not isinstance(name, str) or not 1 <= len(name) <= 180
                    or not name.isprintable() or "/" in name or "\\" in name
                    or not isinstance(data, str)
                    or (site is not None and (not isinstance(site, str) or site not in SITES))):
                raise ValueError
            raw = base64.b64decode(data, validate=True)
            if len(raw) > UPLOAD_LIMIT:
                return self.send_json(413, {"error": "檔案不得超過 2 MiB"})
            archive = None
            archive_code = body.get("archive_code")
            if archive_code is not None:
                archive = self.server.archive
                if (not archive or not isinstance(archive_code, str) or not INVITE_FORMAT.fullmatch(archive_code)
                        or not hmac.compare_digest(archive_code, archive.code)):
                    return self.send_json(403, {"error": "正式資料存取碼不正確，檔案未保存"})
            result = encode_json(analyze_file(raw, name, selected_site=site, sampling=self.server.sampling, archive=archive))
        except upload.UploadError as error:
            return self.send_json(422, {"error": str(error)})
        except (ValueError, OverflowError, RecursionError, TimeoutError):
            return self.send_json(400, {"error": "請檢查檔案內容與上傳格式"})
        except ArchiveError:
            return self.send_json(503, {"error": "無法保存資料，請確認時序資料庫可用後重試"})
        except RuntimeError:
            return self.send_json(500, {"error": "分析失敗，請檢查資料後重試"})
        finally:
            self.server.analysis_lock.release()
        return self.send_result(200, result)

    def replay_archived(self, size):
        if size > 1024:
            return self.send_json(413, {"error": "回放請求超過大小限制"})
        try:
            body = json.loads(self.rfile.read(size))
            key = body.get("id") if isinstance(body, dict) else None
            if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key):
                raise ValueError
        except (ValueError, RecursionError, TimeoutError):
            return self.send_json(400, {"error": "回放來源格式不正確"})
        if not self.server.analysis_lock.acquire(blocking=False):
            return self.send_json(503, {"error": "正在分析，請稍後再試"})
        try:
            source = self.server.archive.load(key)
            if source is None:
                return self.send_json(404, {"error": "找不到有效的回放資料"})
            return self.send_json(200, analyze_source(source, ARCHIVE_MODE))
        except (RuntimeError, ValueError, KeyError):
            return self.send_json(503, {"error": "無法讀取或分析正式時序資料"})
        finally:
            self.server.analysis_lock.release()

    def save_trial(self, size, save):
        if size > 4096:
            return self.send_json(413, {"error": "回填內容超過大小限制"})
        try:
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError, TimeoutError):
            return self.send_json(400, {"error": "回填請求格式不正確"})
        try:
            result = save(body)
        except KeyError as error:
            return self.send_json(404, {"error": error.args[0]})
        except (ValueError, OverflowError, PermissionError) as error:
            return self.send_json(422, {"error": str(error)})
        return self.send_json(200, result)


def serve():
    approved = set(os.environ.get("PUBLIC_DEMO_SITES", "").replace(" ", "").split(",")) - {""}
    if approved - SITES.keys():
        raise SystemExit("PUBLIC_DEMO_SITES 含有未知場域代碼")
    sites = tuple(site for site in SITES if site in approved)
    if any(not (Path(DATA_DIR) / SITES[site]["file"]).is_file() for site in sites):
        raise SystemExit("缺少已核准的版本庫歷史 CSV")
    port = int(os.environ.get("PORT", "10000"))
    invite_code = os.environ.get("UPLOAD_INVITE_CODE")
    if invite_code and not INVITE_FORMAT.fullmatch(invite_code):
        raise SystemExit("UPLOAD_INVITE_CODE 須為 32 至 128 字元的 URL-safe 邀請碼")
    archive = None
    dsn = os.environ.get("REPLAY_ARCHIVE_DSN")
    archive_code = os.environ.get("REPLAY_ARCHIVE_CODE")
    if dsn or archive_code:
        if not dsn or not archive_code or not INVITE_FORMAT.fullmatch(archive_code) or archive_code == invite_code:
            raise SystemExit("正式回放需設定 REPLAY_ARCHIVE_DSN 與獨立的 REPLAY_ARCHIVE_CODE")
        try:
            archive = ReplayArchive(dsn, archive_code)
            archive.initialize()
        except ImportError:
            raise SystemExit("請先安裝 requirements-render.txt 中的 PostgreSQL 驅動") from None
        except ArchiveError:
            raise SystemExit("正式時序資料庫初始化失敗，請確認 PostgreSQL 連線及資料表權限") from None
    with PublicDemoServer(("0.0.0.0", port), sites, invite_code, archive) as server:
        print(f"公開歷史分析示範已啟動，PORT={server.server_port}，核准場域 {len(sites)} 個", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
