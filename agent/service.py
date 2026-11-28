"""資料匯入後的同一套流程(v7.9 3.8):上傳、資料庫同步、場域更正、批次替換與撤回、重算與作廢。

上傳與資料庫資料一律併入該場域時序儲存(store.py),再走第 4 至第 14 節的同一套流程(engine.Agent)。
- 補登界線(3.8.5):以固定的本次處理時間比較資料小時,早於或等於「現在 − data_gap_hours」者只更新時序與狀態,
  不建立新的決策、通知與處理任務。
- 場域更正(3.8.4)與批次撤回(3.8.7):相關決策與任務一律作廢,不重算比對。
- 資料更正(3.8.5)與批次替換(3.8.7):依更正後資料重算觸發條件與等級;相同則保留,不同則作廢。
- 作廢的決策不進 L1、L2、成效驗證統計與待回報清單。
"""
from __future__ import annotations

import copy
import os
from datetime import datetime, timedelta

from . import dbsource as DB
from . import upload as UP
from .engine import Agent
from .loader import DATA_DIR, SITES
from .store import STORE_PATH, UNASSIGNED, Store


def _key(d):
    tr = d.get("trigger") or {}
    return (d["site"], d["time"], tr.get("rule_id") or d["action"]["library_id"], tr.get("item") or d["state"]["item"],
            tr.get("level") if tr.get("level") is not None else d["state"].get("level"))


class Service:
    def __init__(self, cfg, store_path=STORE_PATH, mode="live", external=None, standards=None):
        if mode == "live" and not cfg.base_settings_confirmed():
            raise PermissionError("四個基礎設定參數尚未全部確認,不能進入 mode: live(11.1 第 20 步):"
                                  + "、".join(cfg.pending_base_settings()))
        self.cfg = cfg
        self.mode = mode
        self.store = Store(store_path)
        self.external = external
        self.standards = standards
        self.agent = None           # 最新一次處理結果(決策與任務為累積帳本)
        self.now = None

    # ------------------------------------------------------------ 入口二:上傳
    def preview(self, raw, filename, site=None):
        try:
            _sd, info = UP.preview(self.store, raw, filename, site)
        except UP.UploadError as e:
            self.store.log("拒收", filename, "上傳", {"reason": str(e)})
            raise
        return info

    def confirm_upload(self, raw, filename, site=None, operator="", note="", entry="上傳"):
        """確認匯入:保存原檔、建立資料來源與上傳編號,併入時序儲存。預覽時已更正的場域不產生作廢紀錄。"""
        try:
            sd, info = UP.preview(self.store, raw, filename, site)
        except UP.UploadError as e:
            self.store.log("拒收", filename, entry, {"reason": str(e)})
            raise
        batch_id, path = UP.save_raw(raw, info)
        src, det = self.store.new_source("upload", filename, UP.full_headers(sd),
                                         site_id=self.store.site(site)["site_id"] if site else None)
        info["source_id"] = src
        info["batch_id"] = batch_id
        summary = {k: info[k] for k in ("site_label", "basis", "data_start", "data_end", "rows", "missing_hours",
                                        "overlap_hours", "conflict_cells", "format_error_rows", "unknown_headers",
                                        "type_warning")}
        self.store.add_batch(batch_id, src, {**info, "summary": summary}, os.path.relpath(path, UP.ROOT), entry)
        res = self.store.merge_rows(src, sd.rows, batch_id=batch_id)
        self.store.log("上傳", batch_id, entry, {"filename": filename, "source_id": src, "site": info["site_label"],
                                                "sha256": info["sha256"], "inserted": res["inserted"]}, operator, note)
        info["merge"] = {k: res[k] for k in ("inserted", "corrected", "unchanged")}
        info["pending_assignment"] = info["site"] is None
        return info

    def seed_from_csv(self, data_dir=DATA_DIR, sites=None):
        """把 3.1 的 7 份檔案經入口二匯入(3.8 開頭)。"""
        out = []
        for k, m in SITES.items():
            if sites and k not in sites:
                continue
            with open(os.path.join(data_dir, m["file"]), "rb") as fh:
                out.append(self.confirm_upload(fh.read(), m["file"], entry="初始匯入"))
        return out

    # ------------------------------------------------------------ 入口一:資料庫
    def sync_db(self, now=None, mappings=None):
        """每個已設定的來源每小時唯讀同步。回傳 {table: 摘要}。連線失敗時標「不可用」並記錄原因。"""
        out = {}
        try:
            con = DB.connect_readonly(self.cfg)
        except DB.DBUnavailable as e:
            return {"_status": "不可用", "reason": str(e)}
        changed = {}
        try:
            for table in DB.list_tables(con):
                desc = DB.describe(con, table, (mappings or {}).get(table))
                src = next((s for s in self.store.sources() if s["kind"] == "db" and s["name"] == table), None)
                if desc["shape"] is None:
                    out[table] = {"status": "無法判斷", "reason": desc["reason"]}
                    continue
                if src is None:
                    sid, det = self.store.new_source("db", table, DB.table_headers(con, table, desc),
                                                     settings={"shape": desc["shape"]}, table_name=table)
                else:
                    sid = src["source_id"]
                rows, keys, cur, note = DB.read_table(con, table, desc, self.store.cursor(sid),
                                                      self.cfg.get_or_none("db_reread_period"),
                                                      self.cfg.get_or_none("db_hourly_rule"))
                res = self.store.merge_rows(sid, rows, row_keys=keys, cursor=cur, reason="資料庫更正",
                                            updated_at=cur.get("updated_at"))
                unused = cur["unused"] / cur["total"] if cur["total"] else 0
                out[table] = {"source_id": sid, "shape": desc["shape"], **{k: res[k] for k in ("inserted", "corrected")},
                              "unused_ratio": unused, "note": note}
                if res["corrected"]:
                    changed[sid] = res["changed_hours"]
        except Exception as e:  # noqa: BLE001
            out["_status"] = "不可用"
            out["reason"] = f"查詢錯誤:{type(e).__name__}"
        finally:
            con.close()
        for sid, hours in changed.items():
            self._recompare(sid, hours, "資料更正", now or self.now)
        return out

    # ------------------------------------------------------------ 處理
    def _run(self, now, full=False):
        data = self.store.site_data(until=now)
        a = Agent(self.cfg, data=data, mode=self.mode, external=self.external, standards=self.standards,
                  process_time=None if full else now, input_version=self.store.revision(),
                  peer_pairs=self.store.peer_pairs())
        a.run(end=now)
        return a

    def process(self, now):
        """以固定的本次處理時間處理已歸屬的資料。第一次處理之後,新決策只保留晚於補登界線者。"""
        self.now = now
        a = self._run(now)
        if self.agent is None:
            self.agent = a
            return a
        known = {_key(d) for d in self.agent.decisions}
        for d in a.decisions:
            if _key(d) not in known:
                self.agent.decisions.append(d)
        self.agent.notifications += [n for n in a.notifications
                                     if n.get("decision_id") not in {d["decision_id"] for d in self.agent.decisions
                                                                     if d not in a.decisions}]
        self._merge_tasks(a)
        self.agent.state_log, self.agent.flags, self.agent.data = a.state_log, a.flags, a.data
        self.agent.baselines, self.agent.judges = a.baselines, a.judges
        self.agent.selfchecks += a.selfchecks
        self.agent.process_time = now
        return self.agent

    def _merge_tasks(self, a):
        tm = self.agent.tasks
        for task in a.tasks.tasks:
            same = next((x for x in tm.tasks if x["site"] == task["site"] and x["type"] == task["type"]
                         and x["component"] == task["component"] and x["status"] not in ("closed", "voided")), None)
            if same:
                same["merged_triggers"] += 1 + task["merged_triggers"]
                continue
            tm.seq += 1
            task["task_id"] = f"WO-{self.mode[0].upper()}{tm.seq:05d}"
            tm.tasks.append(task)

    def _void_tasks_for(self, d, reason):
        lid = d["action"]["library_id"]
        lo = datetime.fromisoformat(d["trigger"]["input_from"]) if d.get("trigger") else datetime.fromisoformat(d["time"])
        hi = datetime.fromisoformat(d["time"])
        for task in self.agent.tasks.tasks:
            if task["site"] == d["site"] and task.get("library_id") == lid \
                    and lo <= datetime.fromisoformat(task["opened_at"]) <= hi:
                self.agent.tasks.void(task["task_id"], reason)

    def _recompare(self, source_id, hours, reason, now, ref=None):
        """更正對既有決策的影響(3.8.5):重算觸發條件與等級,相同則保留,不同則 voided。"""
        if self.agent is None or now is None or not hours:
            return {"voided": 0, "kept": 0}
        src = self.store.source(source_id)
        site = self.store.site(src["site_id"])["key"] if src and src["site_id"] else None
        full = self._run(now, full=True)
        fk = {_key(d) for d in full.decisions}
        lo, hi = min(hours), max(hours)
        voided = kept = 0
        for d in self.agent.decisions:
            if d["site"] != site or d["status"] == "voided":
                continue
            tr = d.get("trigger") or {}
            a = datetime.fromisoformat(tr.get("input_from") or d["time"])
            b = datetime.fromisoformat(tr.get("input_to") or d["time"])
            if b < lo or a > hi:
                continue
            if _key(d) in fk:
                kept += 1
            else:
                self.agent.void_decision(d, reason, ref or source_id)
                self._void_tasks_for(d, reason)
                voided += 1
        self.process(now)
        return {"voided": voided, "kept": kept}

    # ------------------------------------------------------------ 3.8.4 場域更正
    def reassign(self, source_id, site, operator="", note=""):
        new = self.store.site(site)
        if not new:
            raise ValueError("未登記的場域;請先於 11.1 第 1 步新增場域")
        old_id, _ = self.store.assign(source_id, new["site_id"], operator, note)
        a, b, _n = self.store.source_period(source_id)
        res = {"voided_decisions": 0, "voided_tasks": 0}
        if self.agent is not None and old_id:
            old_key = self.store.site(old_id)["key"]
            nd, nt = self.agent.void_site(old_key, "場域歸屬更正", datetime.fromisoformat(a), datetime.fromisoformat(b)
                                          + timedelta(hours=24), ref=source_id)
            res = {"voided_decisions": nd, "voided_tasks": nt}
        if self.now is not None:
            self.process(self.now)
        return res

    # ------------------------------------------------------------ 3.8.7 批次替換與撤回
    def replace_batch(self, batch_id, raw, filename, operator="", note=""):
        old = self.store.batch(batch_id)
        if not old or old["status"] != "active":
            raise ValueError("找不到有效的上傳批次")
        src = self.store.source(old["source_id"])
        try:
            sd, info = UP.preview(self.store, raw, filename)
        except UP.UploadError as e:
            raise UP.UploadError(f"新檔未通過匯入檢查:{e};原批次維持有效")
        if info["site_id"] != src["site_id"]:
            raise UP.UploadError("新檔的場域與原批次不同;原批次維持有效")
        a, b, _n = self.store.source_period(src["source_id"])
        if sd.end < datetime.fromisoformat(a) or sd.start > datetime.fromisoformat(b):
            raise UP.UploadError("新檔的資料期間與原批次不重疊;原批次維持有效")
        new_id, path = UP.save_raw(raw, info)
        self.store.add_batch(new_id, src["source_id"], {**info, "summary": {}}, os.path.relpath(path, UP.ROOT), "批次替換")
        _src, diff = self.store.replace_batch_rows(batch_id, new_id, sd.rows)
        self.store.log("批次替換", batch_id, "上傳", {"new_batch": new_id, "changed_cells": len(diff)}, operator, note)
        hours = sorted({datetime.fromisoformat(d["time"]) for d in diff})
        res = self._recompare(src["source_id"], hours, "上傳批次替換", self.now, ref=batch_id)
        return {"new_batch": new_id, "diff": diff, **res}

    def withdraw_batch(self, batch_id, operator="", note=""):
        b = self.store.batch(batch_id)
        if not b or b["status"] != "active":
            raise ValueError("找不到有效的上傳批次")
        src = self.store.source(b["source_id"])
        a, e, _n = self.store.source_period(src["source_id"])
        self.store.withdraw_batch(batch_id)
        self.store.log("批次撤回", batch_id, "上傳", {}, operator, note)
        res = {"voided_decisions": 0, "voided_tasks": 0}
        if self.agent is not None and src["site_id"]:
            key = self.store.site(src["site_id"])["key"]
            nd, nt = self.agent.void_site(key, "上傳批次撤回", datetime.fromisoformat(a),
                                          datetime.fromisoformat(e) + timedelta(hours=24), ref=batch_id)
            res = {"voided_decisions": nd, "voided_tasks": nt}
        if self.now is not None:
            self.process(self.now)
        return res

    def add_note(self, source_id, note, operator=""):
        """10.6 第 10 塊:資料庫自動帶入的更正可事後補填備註。只寫入本機操作紀錄,不出現在報告與匯出檔。"""
        if not self.store.source(source_id):
            raise KeyError(source_id)
        if not (note or "").strip():
            raise ValueError("備註為空")
        self.store.log("補填備註", source_id, "本機", {}, operator, note)
        return {"accepted": True}

    # ------------------------------------------------------------ 10.6 第 10 塊
    def source_rows(self):
        rows = []
        for s in self.store.sources():
            a, b, n = self.store.source_period(s["source_id"])
            site = self.store.site(s["site_id"]) if s["site_id"] else None
            cur = self.store.cursor(s["source_id"]) if s["kind"] == "db" else None
            label = site["name"] if site else s["detected_label"]
            rows.append({"source_id": s["source_id"], "name": s["name"], "entry": "資料庫" if s["kind"] == "db" else "上傳",
                         "period": f"{a} 至 {b}" if a else "無資料", "hours": n, "basis": s["basis"],
                         "site": site["key"] if site else None, "site_label": label,
                         "unassigned": site is None and any(label.startswith(u) for u in UNASSIGNED),
                         "status": "已撤回" if s["status"] == "withdrawn" else s["availability"],
                         "unused_ratio": (cur["unused"] / cur["total"]) if cur and cur["total"] else None})
        return rows


def source_rows(store):
    """不需 Service 實例的資料來源列表(唯讀匯出用)。"""
    import types
    return Service.source_rows(types.SimpleNamespace(store=store))
