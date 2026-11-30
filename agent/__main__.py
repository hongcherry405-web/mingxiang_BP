"""命令列入口(v7.9)。

  python -m agent setup [--answers 檔案] [--defaults] [--by 確認者]
  python -m agent replay [--demo-confirm] [--sites fishpond,river] [--from 2026-06-20 --to 2026-07-02]
  python -m agent serve [--port 8765] [--as-of 2026-08-24T09:00]   本地儀表板(10.6 十塊,只在本機)
  python -m agent serve-public                                 公開唯讀歷史資料分析示範
  python -m agent import 檔案 [--site yucheng1] [--preview]          匯入(3.8.2);未填 --site 時依 3.8.3 自動判斷
  python -m agent reassign 資料來源編號 場域代碼                      更正場域(3.8.4)
  python -m agent sources                    列出資料來源(10.6 第 10 塊)
  python -m agent withdraw 上傳編號 / replace 上傳編號 新檔           批次撤回與替換(3.8.7)
  python -m agent sync                       資料庫唯讀同步(3.8.1;需 db_type 與環境變數 AGENT_DB_DSN)
  python -m agent tools                      列出實作用到的模型與工具(來源與國別)
  python -m agent preview [--out 路徑] [--api-base URL]       前端儀表板(內嵌歷史回放，可設定公開分析 API)
"""
from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

from .config import DEFAULT_CONFIG_PATH, Config, env_key_status
from .dashboard import build_payload, write_html
from .engine import OUT_DIR, STORE_DIR, Agent
from .loader import SITES
from . import upload as UP
from .wizard import Wizard, tools_report


def _cfg(args):
    cfg = Config.load(DEFAULT_CONFIG_PATH)
    if getattr(args, "demo_confirm", False):
        cfg = cfg.copy()
        cfg.confirm_all_defaults(by="回放示範(採用全部預設值,未寫回 config)")
    return cfg


def cmd_setup(args):
    answers = {}
    if args.answers:
        with open(args.answers, encoding="utf-8") as fh:
            answers = json.load(fh)
    w = Wizard(Config.load(DEFAULT_CONFIG_PATH), answers=answers,
               interactive=not (args.answers or args.defaults), by=args.by or answers.get("confirmed_by", ""))
    cfg = w.run()
    path = cfg.save(DEFAULT_CONFIG_PATH)
    rep = os.path.join(os.path.dirname(path), "setup_report.md")
    with open(rep, "w", encoding="utf-8") as fh:
        fh.write(f"# 設定報告\n\n產生時間:{datetime.now():%Y-%m-%d %H:%M}\n\n## 設定流程紀錄\n\n")
        for e in w.log:
            fh.write(f"- 第 {e['step']} 步:{e['text']}\n")
        fh.write("\n## 金鑰狀態(只顯示已設定或未設定)\n\n")
        for k, v in env_key_status().items():
            fh.write(f"- {k}:{v}\n")
        fh.write("\n## 實作用到的模型與工具\n\n| 名稱 | 來源 | 國別 | 用途 |\n|---|---|---|---|\n")
        for t in tools_report():
            fh.write(f"| {t['name']} | {t['source']} | {t['country']} | {t['use']} |\n")
        fh.write("\n不含任何中資模型與介接工具。外部資料連接器的資料集代碼與欄位,須在金鑰與座標到位後以實際 API 回應再核對一次並補記於此。\n")
    print(f"\nconfig 已寫入 {path}\n設定報告 {rep}")


def cmd_replay(args):
    cfg = _cfg(args)
    sites = args.sites.split(",") if args.sites else None
    from .store import Store
    st = Store()
    if not st.sources():
        from .service import Service
        print("時序儲存尚無資料:以 3.1 的 7 份檔案經入口二匯入(3.8)")
        Service(cfg, mode="replay").seed_from_csv()
        st = Store()
    # 第 16 節規則 12:回放讀正式時序儲存中有效且場域已歸屬的資料
    a = Agent(cfg, data=st.site_data(), mode="replay", sites=sites)
    start = datetime.fromisoformat(args.start) if args.start else None
    end = datetime.fromisoformat(args.end) if args.end else None
    a.run(start, end)
    out = os.path.join(OUT_DIR, "replay")
    a.export(out)
    html = write_html(build_payload(a, store=st), os.path.join(out, "dashboard.html"), live=False)
    print(f"回放示範完成:決策 {len(a.decisions)} 筆、被 10.7 擋下 {len(a.rejected)} 筆、處理任務 {len(a.tasks.tasks)} 則、"
          f"每日自檢 {len(a.selfchecks)} 次、模組錯誤 {len(a.errors)} 次")
    print(f"匯出 {os.path.join(out, 'export.json')}\n儀表板 {html}")
    pend = [k for k, v in cfg.params.items() if k != "cost_table" and v.get("status") == "default_pending"]
    if pend:
        print(f"注意:仍有 {len(pend)} 項數值型預設值未確認,依 11.3 相關判斷輸出「數值尚未確認」。展示前請先完成 setup 第 20 步,或加 --demo-confirm。")


def _service(args, mode="live"):
    from .service import Service
    return Service(_cfg(args), mode=mode)


def _print_preview(info):
    print(f"{info['filename']}({info['encoding']}、{info['delimiter']}分隔,標頭在第 {info['header_row']} 列)")
    print(f"場域:{info['site_label']}(判斷依據:{info['basis']})")
    if info.get("type_warning"):
        print(f"提醒:{info['type_warning']}")
    print(f"資料期間 {info['data_start']} 至 {info['data_end']},{info['rows']} 小時,缺 {info['missing_hours']} 小時;"
          f"與既有資料重疊 {info['overlap_hours']} 小時、衝突 {info['conflict_cells']} 格、格式錯誤 {info['format_error_rows']} 列")
    if info["unknown_headers"]:
        print(f"未登記欄位(保留不判斷):{'、'.join(info['unknown_headers'])}")


def cmd_import(args):
    with open(args.file, "rb") as fh:
        raw = fh.read()
    svc = _service(args, mode="replay")
    try:
        if args.preview:
            _print_preview(svc.preview(raw, os.path.basename(args.file), args.site))
            return 0
        info = svc.confirm_upload(raw, os.path.basename(args.file), args.site, entry="命令列")
    except UP.UploadError as e:
        print(f"拒收:{e}")
        return 1
    _print_preview(info)
    print(f"上傳編號 {info['batch_id']},資料來源 {info['source_id']};新增 {info['merge']['inserted']} 格、"
          f"更正 {info['merge']['corrected']} 格、相同 {info['merge']['unchanged']} 格")
    if info["pending_assignment"]:
        print("資料已保存,場域未歸屬;請以 reassign 指令或儀表板第 10 塊選定場域後才併入處理(3.8.4 第 1 點)")


def cmd_reassign(args):
    svc = _service(args, mode="replay")
    res = svc.reassign(args.source_id, args.site)
    print(f"{args.source_id} 已改歸 {args.site};依原場域產生的決策 {res['voided_decisions']} 筆、任務 {res['voided_tasks']} 則標作廢")


def cmd_sources(args):
    svc = _service(args, mode="replay")
    for r in svc.source_rows():
        flag = "【需指定】" if r["unassigned"] else ""
        print(f"{r['source_id']} | {r['entry']} | {r['name']} | {r['period']}({r['hours']} 小時)| {r['basis']} | "
              f"{flag}{r['site_label']} | {r['status']}")


def cmd_withdraw(args):
    res = _service(args, mode="replay").withdraw_batch(args.batch_id)
    print(f"{args.batch_id} 已撤回(原檔保留);作廢決策 {res['voided_decisions']} 筆、任務 {res['voided_tasks']} 則")


def cmd_replace(args):
    with open(args.file, "rb") as fh:
        raw = fh.read()
    try:
        res = _service(args, mode="replay").replace_batch(args.batch_id, raw, os.path.basename(args.file))
    except (UP.UploadError, ValueError) as e:
        print(f"拒絕替換:{e}")
        return 1
    print(f"已替換為 {res['new_batch']};新舊數值不同 {len(res['diff'])} 格")
    for d in res["diff"][:20]:
        print(f"  {d['time']} {d['field']}:原值 {d['old']} → 新值 {d['new']}")


def cmd_sync(args):
    from .dbsource import dsn_status
    print(f"AGENT_DB_DSN:{dsn_status()}")
    out = _service(args, mode="replay").sync_db()
    for k, v in out.items():
        print(f"{k}:{v}")


class _Handler(BaseHTTPRequestHandler):
    timeout = 5
    agent = None
    html_path = None
    cfg = None

    def log_message(self, *a):  # 不寫入任何可能含敏感內容的日誌
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    service = None

    def _json(self, n_max=None):
        n = int(self.headers.get("Content-Length", 0) or 0)
        if n_max and n > n_max:
            raise ValueError("檔案過大")
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        if not isinstance(body, dict):
            raise ValueError("格式不正確")
        return body

    def _raw(self, body):
        try:
            return base64.b64decode(body.get("content_b64") or "", validate=True)
        except binascii.Error:
            raise ValueError("檔案內容傳送格式錯誤,請重新選擇檔案上傳")

    def _refresh(self):
        write_html(build_payload(self.agent, service=self.service), self.html_path, live=True)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(self.html_path, encoding="utf-8") as fh:
                return self._send(200, fh.read(), "text/html; charset=utf-8")
        if self.path == "/api/sources":
            return self._send(200, json.dumps(self.service.source_rows(), ensure_ascii=False, default=str))
        return self._send(404, json.dumps({"error": "not found"}))

    # 10.6 寫入入口共六項;此外不提供任何寫入或控制介面
    WRITE_PATHS = {"/api/report": "第 2 塊卡片與第 5 塊的執行回報",
                   "/api/task": "第 3 塊任務回填、標記完成與不需處理",
                   "/api/upload/preview": "第 7 塊上傳(預覽)", "/api/upload/confirm": "第 7 塊上傳(確認匯入)",
                   "/api/batch": "第 7 塊批次替換與撤回",
                   "/api/source": "第 10 塊場域更正", "/api/peer": "第 10 塊互比配對"}

    def do_POST(self):
        if self.path not in self.WRITE_PATHS:
            return self._send(403, json.dumps({"accepted": False, "error": "儀表板只提供 10.6 列出的寫入入口,不提供其他寫入或控制"},
                                              ensure_ascii=False))
        try:
            body = self._json(UP.MAX_BYTES * 2)
            res = getattr(self, "_post_" + self.path.strip("/").split("/", 1)[1].replace("/", "_"))(body)
        except (PermissionError, KeyError, ValueError, UP.UploadError) as e:
            return self._send(400, json.dumps({"accepted": False, "error": str(e)}, ensure_ascii=False))
        self._refresh()
        return self._send(200, json.dumps(res, ensure_ascii=False, default=str))

    def _post_report(self, body):
        did = body.pop("decision_id")
        res = self.agent.report(did, body, now=datetime.now())
        if res.get("accepted"):
            _append_report(did, body)
        return res

    def _post_task(self, body):
        op, tid = body.get("op"), body.get("task_id")
        tm = self.agent.tasks
        if op == "backfill":
            task = tm.backfill(tid, body.get("fields") or {})
        elif op == "complete":
            task = tm.complete(tid, datetime.now(), body.get("fields") or {}, completed_at=body.get("completed_at"),
                               confirmed=bool(body.get("confirmed")))
        elif op == "dismiss":
            task = tm.dismiss(tid, body.get("reason"), body.get("operator"), body.get("role"), datetime.now())
        else:
            raise ValueError("不支援的操作")
        if self.service is not None:   # 操作者姓名只寫入本機操作紀錄
            self.service.store.log({"backfill": "任務回填", "complete": "任務標記完成", "dismiss": "任務不需處理"}[op],
                                   tid, "本機", {}, body.get("operator") or "", "")
        return {"accepted": True, "task_id": task["task_id"], "status": task["status"],
                "verification": task.get("verification")}

    def _post_upload_preview(self, body):
        return {"accepted": True, "info": self.service.preview(self._raw(body), os.path.basename(body.get("filename") or ""),
                                                                body.get("site") or None)}

    def _post_upload_confirm(self, body):
        info = self.service.confirm_upload(self._raw(body), os.path.basename(body.get("filename") or ""),
                                           body.get("site") or None, body.get("operator") or "", body.get("note") or "",
                                           entry="儀表板")
        self.agent = self.service.process(self.service.now)
        return {"accepted": True, "info": info}

    def _post_batch(self, body):
        if body.get("op") == "withdraw":
            res = self.service.withdraw_batch(body["batch_id"], body.get("operator") or "", body.get("note") or "")
        else:
            res = self.service.replace_batch(body["batch_id"], self._raw(body), os.path.basename(body.get("filename") or ""),
                                             body.get("operator") or "", body.get("note") or "")
        self.agent = self.service.agent
        return {"accepted": True, **res}

    def _post_source(self, body):
        if body.get("op") == "note":
            return self.service.add_note(body["source_id"], body.get("note") or "", body.get("operator") or "")
        res = self.service.reassign(body["source_id"], body["site"], body.get("operator") or "", body.get("note") or "")
        self.agent = self.service.agent
        return {"accepted": True, **res}

    def _post_peer(self, body):
        if body.get("op") == "remove":
            self.service.store.remove_peer_pair(body["a"], body["b"], body.get("operator") or "", body.get("note") or "")
        else:
            self.service.store.add_peer_pair(body["a"], body["b"], body.get("operator") or "", body.get("note") or "")
        self.agent = self.service.process(self.service.now)
        return {"accepted": True, "pairs": self.service.store.peer_pairs()}


def _append_report(did, body):
    os.makedirs(STORE_DIR, exist_ok=True)
    with open(os.path.join(STORE_DIR, "execution_reports.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"decision_id": did, **body, "received_at": datetime.now().isoformat(timespec="seconds")},
                            ensure_ascii=False) + "\n")


def cmd_serve(args):
    from .service import Service
    cfg = _cfg(args)
    if not cfg.base_settings_confirmed():
        print("四個基礎設定參數尚未全部確認,不能進入 mode: live(11.1 第 20 步):" + "、".join(cfg.pending_base_settings()))
        print("請先完成 setup 第 20 步;展示可加 --demo-confirm。")
        return 1
    svc = Service(cfg, mode="live")
    if not svc.store.sources():
        print("時序儲存尚無資料:以 3.1 的 7 份檔案經入口二匯入(3.8)")
        svc.seed_from_csv()
    data = svc.store.site_data()
    now = datetime.fromisoformat(args.as_of) if args.as_of else max(sd.end for sd in data.values())
    print(f"本次處理時間 {now:%Y-%m-%d %H:%M}(預設為最後一筆資料時間);早於 {cfg.get_or_none('data_gap_hours')} 小時以前的資料為補登")
    a = svc.process(now)
    path = os.path.join(STORE_DIR, "execution_reports.jsonl")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                did = r.pop("decision_id")
                r.pop("received_at", None)
                try:
                    a.report(did, r, now=datetime.now())
                except (KeyError, PermissionError, ValueError):
                    pass
    out = os.path.join(OUT_DIR, "live")
    if cfg.get_or_none("readonly_export_enabled"):
        a.export(out)
    html = write_html(build_payload(a, service=svc), os.path.join(out, "dashboard.html"), live=True)
    _Handler.agent, _Handler.html_path, _Handler.cfg, _Handler.service = a, html, cfg, svc
    # 本機 Service 共用 SQLite 連線，處理請求的執行緒須與建立連線的執行緒相同。
    with HTTPServer(("127.0.0.1", args.port), _Handler) as srv:
        print(f"儀表板:http://127.0.0.1:{args.port}/ (只在本機;Ctrl+C 結束)")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup")
    s.add_argument("--answers")
    s.add_argument("--defaults", action="store_true")
    s.add_argument("--by")
    r = sub.add_parser("replay")
    r.add_argument("--demo-confirm", action="store_true")
    r.add_argument("--sites")
    r.add_argument("--from", dest="start")
    r.add_argument("--to", dest="end")
    v = sub.add_parser("serve")
    v.add_argument("--port", type=int, default=8765)
    v.add_argument("--demo-confirm", action="store_true")
    v.add_argument("--as-of", dest="as_of")
    sub.add_parser("serve-public")
    im = sub.add_parser("import")
    im.add_argument("file")
    im.add_argument("--site")
    im.add_argument("--preview", action="store_true")
    rs = sub.add_parser("reassign")
    rs.add_argument("source_id")
    rs.add_argument("site")
    sub.add_parser("sources")
    wd = sub.add_parser("withdraw")
    wd.add_argument("batch_id")
    rp = sub.add_parser("replace")
    rp.add_argument("batch_id")
    rp.add_argument("file")
    sub.add_parser("sync")
    sub.add_parser("tools")
    pv = sub.add_parser("preview")
    pv.add_argument("--out")
    pv.add_argument("--api-base", default="")
    args = ap.parse_args(argv)
    if args.cmd == "serve-public":
        from .public_demo import serve
        return serve()
    if args.cmd == "preview":
        from .preview import DEFAULT_OUT, build_preview_payload, load_replay_payload, write_preview
        path = write_preview(build_preview_payload(load_replay_payload()), args.out or DEFAULT_OUT, api_base=args.api_base)
        print(f"畫面示範:{path}(資料取自 output/replay/dashboard.html,請先執行 replay)")
        return 0
    if args.cmd == "setup":
        cmd_setup(args)
    elif args.cmd == "replay":
        cmd_replay(args)
    elif args.cmd == "serve":
        return cmd_serve(args)
    elif args.cmd in ("import", "reassign", "sources", "withdraw", "replace", "sync"):
        return globals()["cmd_" + args.cmd](args)
    else:
        for t in tools_report():
            print(f"{t['name']} | {t['source']} | {t['country']} | {t['use']}")


if __name__ == "__main__":
    sys.exit(main())
