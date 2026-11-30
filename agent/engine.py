"""階段 8、10、12、13:決策引擎、標準決策資料、處理任務、Fallback、成效驗證、每日自檢、L1 紀錄。

Agent 只提出建議;本專案不連接任何 SCADA 或 PLC(原則 2、16)。
回放模式(mode=replay)逐小時推進,每個小時只用該小時以前的資料;執行為 stub(第 16 節)。
"""
from __future__ import annotations

import copy
import json
import os
import statistics
import traceback
from datetime import datetime, timedelta

from . import library
from .baseline import MAIN_INDICATORS, Baseline, baseline_value
from .config import ParamNotActive, env_key_status
from .diagnosis import diagnose, unknown_cause
from .external import ExternalConnector
from .forecast import fishpond_night, generic as forecast_generic
from .loader import load_all
from . import species as SP
from .notify import render, render_alert, render_selfcheck
from .river import do_band
from .sensor import HARD_RULES, LINK_PREFIX, build_flags
from .sites import KEY_COMPONENTS, LIGHT_ORDER, SITE_FIELDS, Judge, aq_windows, aq_windows_text, is_normal_light
from .standards import StandardsMonitor
from .validation import validate
from .workorders import TaskManager

SAFETY_REMINDERS = {"CS-03", "CS-04"}     # 涉及人員安全(9.8 高風險)
REPORT_FIELDS = ("executor", "executed_at", "action_taken", "level_taken", "as_advised")
ADVISED_OUTCOME = {"是": "executed_as_advised", "部分": "executed_partially", "否": "executed_differently",
                   "未執行": "not_executed"}
ADVISED_REASON = {"executed_partially": "部分執行,原建議成效無法驗證",
                  "executed_differently": "執行其他動作,原建議成效無法驗證",
                  "not_executed": "回報未執行"}
FP07_RULES = {"R2", "R3", "R5"}   # 硬旗標部分;R7 另開現場比對任務
ALL_LEVELS_ORDER = ["官方", "台灣研究", "國外", "廠商", "資料", "資料推論", "學術", "業界", "假設", "設計", "企業提供"]
OUT_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "output"))
STORE_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "data_store"))


def iso(t):
    return t.isoformat(sep=" ") if t else None


def _levels(*groups):
    s = set()
    for g in groups:
        s.update(x for x in g if x)
    return [x for x in ALL_LEVELS_ORDER if x in s]


# 決策判斷所用的輸入期間(小時):空品即時濃度用前 12 小時(5.2),其餘以當小時為準
INPUT_HOURS = {"AQ-01": 11, "AQ-02": 11, "AQ-03": 11, "CS-07": 11, "FP-02": 23}


class Agent:
    def __init__(self, cfg, data=None, mode="live", external=None, standards=None, inject=None,
                 sites=None, process_time=None, input_version=0, peer_pairs=None):
        if mode == "live" and not cfg.base_settings_confirmed():
            # 11.1 第 20 步(v7.7):四個基礎設定參數都確認後才可進入正式運行
            raise PermissionError("四個基礎設定參數尚未全部確認,不能進入 mode: live:" + "、".join(cfg.pending_base_settings()))
        self.cfg = cfg
        self.mode = mode
        self.data = data if data is not None else load_all()
        if sites:
            self.data = {k: v for k, v in self.data.items() if k in sites}
        self.flags = {s: build_flags(sd, cfg) for s, sd in self.data.items()}
        self.judges = {s: Judge(sd, cfg, self.flags[s]) for s, sd in self.data.items()}
        self.tasks = TaskManager(cfg, mode)
        self.ext = external or ExternalConnector(cfg, mode=mode)
        self.standards = standards or StandardsMonitor(cfg, mode=mode)
        self.inject = inject or {}
        self.decisions, self.rejected, self.notifications = [], [], []
        self.status_notes = []           # 燈號回到正常等狀態通知(無動作)
        self.state_log = {s: {} for s in self.data}   # site → {t: 精簡狀態}
        self.prev_light = {}
        self.daily_keys = set()
        self.fallback = {s: set() for s in self.data}
        self.f2_active = False
        self.f5 = set()                  # (site, library_id) 已失敗一次
        self.selfchecks = []
        self.baselines = {}
        self.baseline_at = {}
        self.last_data = {}
        self.errors = []
        self.l1_records = []
        self.digest_buffer = []
        self.rv = {"rv03_last": None, "rv04_last": None, "prev_band10": None, "prev_ph_out": None}
        self.night_forecast_keys = set()
        self.alerts = []                 # 10.1 告警紀錄(本機)
        self.open_alerts = {}            # (site, 類型, 鍵) → 觸發中的告警
        self.cs07 = {}                   # 場域 → 進行中的揚塵事件(9.5)
        self.cs07_events = []            # 已結束的揚塵事件
        self.cycle_ok = True
        self.setup_done = cfg.data.get("setup", {}).get("completed_at") or None
        self.snapshots = []              # 回放儀表板逐小時快照
        # 3.8.5 補登界線:以固定的本次處理時間比較資料小時(v7.8)
        self.process_time = process_time
        self.input_version = input_version
        self.backfill_hours = 0
        # 3.4 規則 9 同類型互比(v7.6):只用使用者在第 10 塊選定的配對,存於資料來源登錄表,不預設
        self.peer_pairs = [tuple(x) for x in (peer_pairs or [])]

    # ================================================================ 參數
    def p(self, name):
        return self.cfg.get_or_none(name)

    def check_after_for(self, site_type, lid, t):
        ca = self.p("check_after_by_action")
        if ca is None:
            return None, False
        if site_type == "fishpond" and lid in ("FP-01",) and (t.hour >= 20 or t.hour < 6):
            return ca.get("fishpond_night_aeration"), True
        return ca.get("default"), False

    # ================================================================ 主迴圈
    def timeline(self):
        start = min(sd.start for sd in self.data.values())
        end = max(sd.end for sd in self.data.values())
        n = int((end - start).total_seconds() // 3600) + 1
        return [start + timedelta(hours=i) for i in range(n)]

    def run(self, start=None, end=None, snapshot_every=1, on_hour=None):
        for t in self.timeline():
            if start and t < start:
                continue
            if end and t > end:
                break
            self.step(t)
            if on_hour:
                on_hour(self, t)
        return self

    def peer_states(self, site, t):
        """8.2 區域性污染只採計已選且兩站皆有座標的配對;任一方缺座標、當小時缺資料時輸出無法比較並附原因。"""
        mates = [b if a == site else a for a, b in self.peer_pairs if site in (a, b)]
        if not mates:
            return {}, "未選定互比配對"
        loc = (self.cfg.raw("site_location") or {}) if self.cfg.status("site_location") == "set" else {}
        out, why = {}, []
        for m in mates:
            if m not in self.data:
                why.append(f"{m} 未歸屬資料")
            elif not loc.get(site) or not loc.get(m):
                why.append(f"{self.data[m].name} 與本站缺座標")
            elif t not in self.data[m].rows:
                why.append(f"{self.data[m].name} 當小時缺資料")
            else:
                out[m] = self.state_log[m].get(t, {})
        return out, "、".join(why)

    def is_backfill(self, t):
        """早於或等於「本次處理時間 − data_gap_hours」為補登:更新時序與狀態,不建立新的決策、通知與工單(3.8.5)。"""
        gap = self.p("data_gap_hours")
        return self.process_time is not None and gap is not None and t <= self.process_time - timedelta(hours=gap)

    def step(self, t):
        if self.is_backfill(t):
            n = (len(self.decisions), len(self.notifications), len(self.tasks.tasks), len(self.status_notes),
                 len(self.digest_buffer), len(self.rejected), len(self.alerts))
            self._step(t)
            # 10.1(v7.7):補登期間建立的告警不混入正式運行的即時告警清單
            for a in self.alerts[n[6]:]:
                a["mode"] = "補登"
            del self.decisions[n[0]:]
            del self.notifications[n[1]:]
            for task in self.tasks.tasks[n[2]:]:
                self.tasks._close_key(task)
            del self.tasks.tasks[n[2]:]
            del self.status_notes[n[3]:]
            del self.digest_buffer[n[4]:]
            del self.rejected[n[5]:]
            self.backfill_hours += 1
            return
        self._step(t)

    def _step(self, t):
        self.cycle_ok = True
        for site, sd in self.data.items():
            if t < sd.start or t > sd.end:
                continue
            try:
                if self.inject.get("module_error") == (site, iso(t)):
                    raise RuntimeError("注入的模組例外(模擬情境)")
                self.site_step(site, t)
            except Exception as e:  # noqa: BLE001
                self.cycle_ok = False
                self.errors.append({"time": iso(t), "site": site, "error": f"{type(e).__name__}: {e}",
                                    "trace": traceback.format_exc(limit=3)})
        self.verify_pending(t)
        self.verify_tasks(t)
        sh = self.p("selfcheck_hour")
        if sh is not None and t.hour == int(str(sh).split(":")[0]):
            self.selfcheck(t)

    # ================================================================ 場域每小時
    def site_step(self, site, t):
        sd, fl, judge = self.data[site], self.flags[site], self.judges[site]
        typ = sd.site_type
        gap = self.p("data_gap_hours")
        if t in sd.rows:
            self.last_data[site] = t
            if "F1" in self.fallback[site]:
                self.fallback[site].discard("F1")
        last = self.last_data.get(site)
        if t not in sd.rows:
            # 14.1 F1 邊界(v7.8):距今「達」data_gap_hours 即觸發(末筆 09:00、閾值 3 小時時 12:00 觸發)
            if gap is not None and last is not None and (t - last) >= timedelta(hours=gap):
                self._f1(site, typ, t, last)
                if typ == "fishpond":
                    self._f4(site, typ, t, with_f1=True)
            if typ == "airquality":
                self._aq04(site, typ, t, aq_windows(fl, t, t))
            self.state_log[site][t] = {"light": "無法判斷", "items": {}, "no_data": True,
                                       "fallback": sorted(self.fallback[site])}
            return
        st = judge.judge(t, asof=t)
        # 基準(擴大視窗,只用 t 以前資料)
        bl = self._baseline(site, t)
        st["baseline"] = self._baseline_state(st, bl, t)
        st["coverage"]["baseline"] = {"version": st["baseline"]["version"], "status": st["baseline"]["status"]}
        # 外部資料
        es = self.ext.status(site)
        st["coverage"]["external"] = ("可用" if es["enabled"] else
                                      (es["reason"] if self.mode == "replay" else f"不可用({es['reason']})"))
        # 感測器健康 7.5
        st["sensor_health"] = self._sensor_health(site, t)
        # 診斷
        peers = {}
        if typ == "airquality":
            peers, why = self.peer_states(site, t)
            if why:
                st["notes"].append(f"同類型互比:無法比較({why})")
        rv03 = self._rv03(site, t) if typ == "river" else False
        st["rv03"] = rv03
        ext_ctx = {"mode": "replay"} if self.mode == "replay" else (None if not es["enabled"] else {"status": "可用"})
        anomaly, cands = diagnose(st, fl, ext_ctx, peers, asof=t)
        st["anomaly"], st["diagnosis"] = anomaly, cands
        # 燈號跨級
        prev = self.prev_light.get(site)
        cur = st["light"]["overall"]
        crossed = prev is not None and prev != cur
        st["crossed"] = crossed
        self.prev_light[site] = cur
        self._alerts(site, t, st, prev, cur)
        if crossed and is_normal_light(cur):
            self.status_notes.append({"mode": self.mode, "site": site, "time": iso(t),
                                      "text": f"{'回放示範。' if self.mode == 'replay' else ''}{sd.name} {iso(t)[5:16]} 燈號由{prev}回到{cur}(狀況解除判定 14.2.1)"})
        # 處理任務(旗標)
        self._flag_tasks(site, typ, t, st)
        if typ == "airquality":
            if self.aq04_startup_exempt(site, t) and not any(x["sufficient"] for x in st["aq_windows"].values()):
                st["notes"].append("資料開始未滿 12 小時,前 12 小時窗口含資料開始以前的時間,AQ-04 不檢查"
                                   "(啟動期豁免【設計】,開頭斷線由 F1 處理)")
            self._aq04(site, typ, t, st["aq_windows"])
        # F4
        if st.get("f4"):
            self._f4(site, typ, t)
        else:
            self.fallback[site].discard("F4")
        # 決策
        getattr(self, "_decide_" + typ)(site, t, st)
        if cands and unknown_cause(cands) and anomaly:
            self.tasks.open_task(t, site, typ, "原因不明現場確認", st["light"].get("worst_item") or "場域",
                                 ["8.2"], f"{anomaly}:證據不支持表內任何原因,原因不明,建議現場確認", "低")
        self.state_log[site][t] = {"light": cur, "items": dict(st["light"]["items"]),
                                   "values": {k: v["value"] for k, v in st["items"].items()},
                                   "worst_item": st["light"].get("worst_item"),
                                   "flagged": [x["field"] for x in st["coverage"]["flagged"]],
                                   "fallback": sorted(self.fallback[site]), "anomaly": anomaly}
        if typ == "river":
            self.state_log[site][t]["river"] = {"do": st["items"].get("DO"),
                                                "rpi": next((x for x in st.get("indices") or []
                                                             if x.get("index") == "RPI"), None)}

    # ---------------------------------------------------------------- 基準
    def _baseline(self, site, t):
        days = self.p("baseline_refresh_days")
        last = self.baseline_at.get(site)
        if last is None or days is None or (t - last) >= timedelta(days=days):
            self.baselines[site] = Baseline(self.data[site], self.flags[site], asof=t,
                                            min_n=self.p("baseline_min_n"))
            self.baseline_at[site] = t
        return self.baselines[site]

    def _baseline_state(self, st, bl, t):
        out = {"version": bl.version, "status": "未啟用", "deviation": None}
        devs = []
        for f in MAIN_INDICATORS.get(st["site_type"], []):
            v = self.flags[st["site"]].usable(t, f, asof=t) if f in self.flags[st["site"]].components else self.data[st["site"]].value(t, f)
            v = baseline_value(st["site_type"], f, v)
            c = bl.compare(f, t, v)
            out["status"] = c["status"] if out["status"] in ("未啟用", "基準資料不足") else out["status"]
            if c.get("deviation"):
                devs.append(c["deviation"])
        out["deviation"] = ";".join(devs) or None
        if devs:
            st["evidence"].append({"class": "A", "text": "基準補充說明:" + out["deviation"]})
        return out

    def _sensor_health(self, site, t):
        fl = self.flags[site]
        w, mh = self.p("flat_hours"), self.p("anomaly_ratio_min_hours")
        out = []
        for f in KEY_COMPONENTS[self.data[site].site_type] + (["OA4_temp"] if site == "fishpond" else []):
            if f not in fl.components:
                continue
            if w is None or mh is None:
                out.append({"component": f, "anomaly_ratio": None, "current_flag": bool(fl.hard_rules(t, f, t)),
                            "episodes": 0, "last_flag_time": None, "note": "數值尚未確認(flat_hours 或 anomaly_ratio_min_hours)"})
                continue
            r = fl.anomaly_ratio(t, f, window=w, min_hours=mh)
            r.pop("hours_with_data", None)
            out.append(r)
        return out

    # ---------------------------------------------------------------- Fallback
    def _f1(self, site, typ, t, last):
        new = "F1" not in self.fallback[site]
        self.fallback[site].add("F1")
        comp = "通訊與電源模組"
        key = (site, comp, "資料中斷")
        long_term = site == "yucheng_n"
        text = (f"長期資料中斷:最新資料 {iso(last)},已超過 data_gap_hours" if long_term
                else f"資料中斷:最新資料 {iso(last)},已超過 data_gap_hours({self.p('data_gap_hours')} 小時)【設計】")
        task, is_new = self.tasks.open_task(t, site, typ, "資料中斷", comp, ["F1"], text, "高", key=key)
        # 13.1(v7.5):F1 與 AQ-04 的任務內容分開寫
        task.setdefault("trigger_contents", {}).setdefault(
            "F1", f"{text};檢查通訊、電源及主機")
        if new:
            self.notifications.append(self._task_notice(task, t, f"F1 資料中斷:停止自動執行,降為只通知;設備維持現況"))

    def aq04_startup_exempt(self, site, t):
        first = self.data[site].start
        return first is not None and t - timedelta(hours=11) < first

    def _aq04(self, site, typ, t, w):
        """9.6 AQ-04(v7.5):PM2.5、PM10 兩項都因兩窗有效筆數不足而無法分級時開檢查處理任務。
        兩窗筆數依環境部即時 AQI 算法【官方】;兩項皆不足才開任務【設計】。
        同一問題併入未結案的資料中斷任務(13.1),長期缺資料合併為單一任務。
        啟動期豁免【設計】(使用者 2026-11-28 核准,尚未寫入規格):前 12 小時窗口內有任何小時早於
        該站第一筆資料時不檢查 AQ-04;燈號說明照常顯示樣本不足。開頭斷線仍由 F1 處理。"""
        if self.aq04_startup_exempt(site, t):
            return None
        if any(x["sufficient"] for x in w.values()):
            return None
        counts = aq_windows_text(w)
        comp = "通訊與電源模組"
        task, _ = self.tasks.open_task(
            t, site, typ, "資料中斷", comp, ["AQ-04"],
            f"AQ-04 樣本不足:{counts};PM2.5、PM10 皆無法換算空品參考等級(5.2)",
            "高", library_id="AQ-04", key=(site, comp, "資料中斷"))
        tc = task.setdefault("trigger_contents", {})
        tc.setdefault("AQ-04", f"兩項 PM 皆因樣本不足而無法分級:{counts};檢查感測與傳輸")
        task.setdefault("aq04_first_time", iso(t))
        task["aq04_last_counts"] = {"time": iso(t), "counts": counts}
        return task

    def _f4(self, site, typ, t, with_f1=False):
        """F4(14.1,v7.8):各 DO 探頭皆不可用(缺測、硬旗標或兩者混合);與 F1 同時發生時合併呈現,保存兩個原因及巡查要求。"""
        new = "F4" not in self.fallback[site]
        self.fallback[site].add("F4")
        why = "資料中斷(F1),DO1 至 DO3 當小時皆無資料" if with_f1 else "DO1 至 DO3 當小時皆不可用(缺測、硬旗標或兩者混合)"
        task, is_new = self.tasks.open_task(
            t, site, typ, "人工巡查", "DO1", ["F4"] + (["F1"] if with_f1 else ["R1", "R2", "R3"]),
            f"{why}:不給等級與燈號;建議人工巡查,夜間每兩小時量測各池溶氧【國外】",
            "高", safety=True, key=(site, "DO群組", "人工巡查"))
        tc = task.setdefault("trigger_contents", {})
        tc.setdefault("F1" if with_f1 else "F4", why)
        if "F1" in self.fallback[site]:
            task["merged_fallback"] = sorted(set(task.get("merged_fallback", [])) | {"F1", "F4"})
        for a in self.alerts:
            if a["site"] == site and a["type"] == "危急低氧" and a["status"] == "觸發中":
                a["f4_merged"] = True
        if new:
            txt = ("F1 與 F4 同時發生,合併呈現:資料中斷且 DO 探頭皆不可用;不產生控制類決策,只開人工巡查任務並通知"
                   if "F1" in self.fallback[site] else "F4 安全關鍵變數全部失效:不產生控制類決策,只開任務並通知")
            self.notifications.append(self._task_notice(task, t, txt))

    def _task_notice(self, task, t, text):
        return {"type": "task", "mode": self.mode, "site": task["site"], "time": iso(t), "when": "immediate",
                "task_id": task["task_id"], "priority": task["priority"],
                "text": f"{'回放示範。' if self.mode == 'replay' else ''}{text}。處理任務 {task['task_id']}({task['type']},{task['priority']},派給{task['assignee_role']})",
                "acked": False}

    # ---------------------------------------------------------------- 旗標任務
    def _flag_tasks(self, site, typ, t, st):
        fl = self.flags[site]
        fields = [f for f in SITE_FIELDS[typ] if f in fl.components] + (["OA4_temp"] if typ == "fishpond" else [])
        wh = self.p("flat_hours")
        for f in fields:
            rules = [r for r in fl.hard_rules(t, f, asof=t) if not r.startswith(LINK_PREFIX)]
            if rules:
                if "R1" in rules:
                    # 主機全數歸零停擺:合併為單一資料中斷任務(13.1),不逐欄位開立
                    self.tasks.open_task(t, site, typ, "資料中斷", "通訊與電源模組", ["R1"],
                                         "感測器主機全數歸零停擺(R1):檢查通訊、電源、主機", "高",
                                         key=(site, "通訊與電源模組", "資料中斷"))
                    continue
                else:
                    ttype = "清潔與校正"
                    long = "R3" in rules or (wh is not None and self._flag_hours(site, f, t) > wh)
                    sev = "高" if long else "中"
                lid = {"fishpond": "FP-07", "river": "RV-02"}.get(typ)
                # 9.4 FP-07(v7.6)指標只有 R2、R3、R5、R7 旗標;缺資料由 F1 處理,不屬本條
                if typ == "fishpond" and not set(rules) & FP07_RULES:
                    lid = None
                self.tasks.open_task(t, site, typ, ttype, f, rules,
                                     f"{f} {'、'.join(rules)}:" + "、".join(_rule_text(r) for r in rules),
                                     sev, library_id=lid, key=(site, f, "flag"))
            soft = fl.soft_rules(t, f, asof=t)
            if soft:
                self.tasks.open_task(t, site, typ, "現場比對", f, soft,
                                     f"{f} R7 疑似漂移或位置差異,建議以校正過的手持儀現場比對", "中",
                                     library_id="FP-07", key=(site, f, "R7"))

    def _flag_hours(self, site, f, t):
        fl = self.flags[site]
        n = 0
        for k in range(0, 24 * 30):
            tt = t - timedelta(hours=k)
            if tt < fl.timeline[0]:
                break
            if fl.hard_rules(tt, f, asof=tt):
                n += 1
            elif tt in fl.sd.rows:
                break
        return n

    # ================================================================ 決策產生
    def _once(self, key):
        if key in self.daily_keys:
            return False
        self.daily_keys.add(key)
        return True

    def _when(self, st, default):
        if st.get("crossed") and LIGHT_ORDER.get(st["light"]["overall"], 0) > 0:
            return "immediate"
        return default

    def _decide_sheep(self, site, t, st):
        items = st["items"]
        hot = {k: v for k, v in items.items() if LIGHT_ORDER.get(v["light"], 0) >= 1}
        if not hot or st["light"]["overall"] == "無法判斷":
            return
        worst = max(hot, key=lambda k: LIGHT_ORDER[hot[k]["light"]])
        both = len(hot) == 2
        note = "SH-06:兩區同時達中度以上,優先處理仔羊區【資料】。" if both else ""
        if both:
            worst = "kid_thi"
        worsened = st.get("crossed") and LIGHT_ORDER.get(st["light"]["overall"], 0) > 0
        if worsened or self._once((site, "SH-01", t.date())):
            self.add_decision(site, t, st, "SH-01", worst, "immediate",
                              extra_reason=note + "其他可選動作庫條目:SH-02 開帆布與通風口、SH-03 遮陽、SH-04 噴霧降溫並監控濕度。")
        if self._once((site, "SH-05", t.date())):
            self.add_decision(site, t, st, "SH-05", worst, self._when(st, "daily_digest"))

    def _decide_fishpond(self, site, t, st):
        if st["light"]["overall"] == "無法判斷":
            return
        th = st.get("thresholds")
        items = st["items"]
        lows = [k for k, v in items.items() if LIGHT_ORDER.get(v["light"], 0) >= 1]
        warn = [k for k, v in items.items() if LIGHT_ORDER.get(v["light"], 0) >= 2]
        # FP-01:多探頭同時低於曝氣門檻才判池塘問題;單一探頭先走 R7(5.4.1)
        if len(lows) >= 2 and self._once((site, "FP-01", t.date())):
            worst = max(lows, key=lambda k: LIGHT_ORDER[items[k]["light"]])
            dev_note = "" if self.cfg.status("aeration_devices") == "set" else "曝氣設備清單未提供,不指定哪一台;"
            self.add_decision(site, t, st, "FP-01", worst, "daily_digest",
                              extra_reason=f"{'、'.join(lows)} 低於曝氣門檻 {th['aeration_lt']} mg/L;{dev_note}"
                                           "FP-06 提示:分層池塘不得突然啟動深層擴散器,需先確認曝氣方式【國外】。",
                              force_confirm=True)
        if len(warn) >= 2 and self._once((site, "FP-02", t.date())):
            self.add_decision(site, t, st, "FP-02", warn[0], "daily_digest")
        # FP-03 夜間預測
        fe = (self.cfg.get_or_none("forecast_enabled_by_site") or {}).get("fishpond_night")
        n = self.p("forecast_hours")
        if fe and n and th:
            night = (t - timedelta(hours=8)).date()
            for f in ("DO1", "DO2", "DO3"):
                fc = fishpond_night(self.flags[site], t, f, th["aeration_lt"], n)
                if fc.get("crosses") and (site, f, night) not in self.night_forecast_keys:
                    self.night_forecast_keys.add((site, f, night))
                    self.add_decision(site, t, st, "FP-03", f, "before_crossing", forecast=fc,
                                      extra_reason=f"{f} 外推預計 {fc['crossing_time'][11:16]} 低於門檻;精確率 0.57 至 0.78、召回率 0.40 至 0.48(7.2 回測,這份資料上的表現)【資料】。")
        # FP-04 外部資料
        if self._once((site, "FP-04-check", t.date())):
            r = self.ext.fp04(site, t, self.cfg)
            if r.get("triggered"):
                self.add_decision(site, t, st, "FP-04", "DO1", "daily_digest",
                                  extra_reason="外部條件:" + ("暴雨" if r.get("rain") else "") + ("連續陰天" if r.get("cloudy") else ""))
            else:
                st["notes"].append("FP-04:" + (r.get("output") or "未觸發") + ("(" + r["reason"] + ")" if r.get("reason") else ""))
        # FP-08 魚種未填時不啟用
        if self.cfg.status("fish_species") == "set" and "FP-08" in (self.cfg.raw("optional_actions_enabled") or []):
            from .species import SPECIES
            sp = SPECIES.get(self.cfg.raw("fish_species"))
            wt = self.flags[site].usable(t, "DO1_temp", asof=t)
            if sp and wt is not None:
                for lim, txt in sp["temp_alerts"]:
                    if wt <= lim and self._once((site, "FP-08", t.date())):
                        self.add_decision(site, t, st, "FP-08", "DO1", "daily_digest",
                                          extra_reason=f"DO1 水溫 {wt}°C,{txt}【台灣研究】")
                        break

    def _cs07(self, site, t, st):
        """CS-07(9.5,v7.6)以「揚塵事件」為單位:事件開始時提醒一次並併入當日彙整;
        無法判斷的小時不延長也不中斷事件(計數方式與 R7 相同,與 5.5.2 低溶氧事件不同)。"""
        pm = st.get("pm_rt") or {}
        known = {k: v for k, v in pm.items() if v.get("light")}
        orange = [k for k, v in known.items() if LIGHT_ORDER[v["light"]] >= 2]
        ev = self.cs07.get(site)
        if orange:
            if ev is None:
                ev = {"start": t, "hours": 0, "last": t}
                self.cs07[site] = ev
                ev["hours"] += 1
                if "CS-07" in (self.cfg.raw("optional_actions_enabled") or []):
                    parts = []
                    for k in ("pm25", "pm10"):
                        v = pm.get(k) or {}
                        lab = "PM2.5" if k == "pm25" else "PM10"
                        if v.get("status") == "saturated_lb":
                            parts.append(f"{lab} 達量測上限且落在前 4 小時窗口,以保守下限 {v['value']:g} 計,至少達紅色【設計】")
                        elif v.get("light"):
                            parts.append(f"{lab} 即時濃度 {v['value']:g},{v['level']}")
                        else:
                            parts.append(f"{lab} 無法判斷")
                    self.add_decision(site, t, st, "CS-07", "pm10" if "pm10" in orange else "pm25", "daily_digest",
                                      extra_reason="揚塵事件開始:" + ";".join(parts)
                                      + "。依環境部即時 AQI 算法換算的參考等級【官方】,以工地自身微型感測器觸發屬【設計】。")
            else:
                ev["hours"] += 1
                ev["last"] = t
                st["notes"].append(f"揚塵事件持續中,已 {ev['hours']} 小時(CS-07 不重複提醒)")
        elif len(known) == 2 and ev is not None:
            st["notes"].append(f"揚塵事件結束:{ev['start']:%m/%d %H:%M} 至 {ev['last']:%m/%d %H:%M},持續 {ev['hours']} 小時")
            self.cs07_events.append({"site": site, "start": iso(ev["start"]), "end": iso(ev["last"]),
                                     "hours": ev["hours"], "mode": self.mode})
            self.cs07[site] = None

    def _decide_construction(self, site, t, st):
        self._cs07(site, t, st)
        hi = st["items"].get("hi")
        if not hi or hi["grade"] < 1:
            return
        g = hi["grade"]
        for lid, need in (("CS-01", 1), ("CS-02", 1), ("CS-03", 2), ("CS-04", 3)):
            if g >= need and self._once((site, lid, t.date())):
                when = "scheduled_window" if lid == "CS-02" else self._when(st, "immediate" if lid in SAFETY_REMINDERS else "daily_digest")
                self.add_decision(site, t, st, lid, "hi", when)
        if self._once((site, "CS-08-check", t.date())) and "CS-08" in (self.cfg.raw("optional_actions_enabled") or []):
            r = self.ext.cs08(site, t, self.cfg)
            if r.get("triggered"):
                self.add_decision(site, t, st, "CS-08", "hi", "daily_digest")

    def _decide_airquality(self, site, t, st):
        items = st["items"]
        rank = LIGHT_ORDER.get(st["light"]["overall"], -1)
        if rank < 2:                       # 橘燈以上才提醒(9.6)
            return
        worst = max(items, key=lambda k: LIGHT_ORDER[items[k]["light"]])
        lids = ["AQ-02", "AQ-03"] if rank >= 3 else ["AQ-01", "AQ-03"]   # AQ-02:紅燈以上
        for lid in lids:
            if self._once((site, lid, t.date())) or st.get("crossed"):
                self.add_decision(site, t, st, lid, worst, self._when(st, "daily_digest"))

    def _decide_river(self, site, t, st):
        fl = self.flags[site]
        typ = "river"
        do_i, ph_i = st["items"].get("DO"), st["items"].get("pH")
        field_open = False
        # RV-01 DO 點數帶變化(進入或離開 10 點帶)即時,否則每日彙整
        if do_i:
            b10 = do_i["band"] == 10
            changed = self.rv["prev_band10"] is not None and b10 != self.rv["prev_band10"]
            self.rv["prev_band10"] = b10
            if b10:
                field_open = True
            if changed:
                self.add_decision(site, t, st, "RV-01", "DO", "immediate",
                                  extra_reason=("DO 進入" if b10 else "DO 離開") + " 10 點帶(取位後 D < 2.0,原始值低於 2.0 一律 10 點)【官方端點】。")
            elif b10 and self._once((site, "RV-01-DO", t.date())):
                self.add_decision(site, t, st, "RV-01", "DO", "daily_digest",
                                  extra_reason="DO 低於 2.0 占可用小時 54.2%,以每日彙整一則為主【資料】。")
        if ph_i:
            out = ph_i["light"] == "警告"
            if out:
                field_open = True
                if not self.rv["prev_ph_out"]:
                    self.add_decision(site, t, st, "RV-01", "pH", "immediate",
                                      extra_reason="pH 超出各類別最寬鬆範圍 6.0 至 9.0【官方】。")
                    self.tasks.open_task(t, site, typ, "現場比對", "pH", ["RV-01"],
                                         f"pH {ph_i['value']} 超出 6.0 至 9.0,以校正過的手持儀現場比對", "中",
                                         library_id="RV-01", key=(site, "pH", "RV-01"))
            self.rv["prev_ph_out"] = out
        # RV-02 旗標(含缺小時)→ 已在 _flag_tasks;此處只判斷現場任務是否開啟
        for f in ("DO", "pH", "water_temp"):
            if fl.hard_rules(t, f, asof=t):
                field_open = True
        if st.get("rv03"):
            field_open = True
            task, new = self.tasks.open_task(
                t, site, typ, "現場確認", "water_temp", ["RV-03"],
                f"水溫比前 24 小時未被旗標中位數高 {self.p('water_temp_jump_C')}°C 以上:確認探頭是否浸沒、日照直射或外殼受熱、露出水面;拍照記錄【設計】",
                "低", library_id="RV-03", key=(site, "water_temp", "RV-03", iso(t)))
        # RV-04 附帶採樣:在已開啟的現場任務上附加,冷卻以日曆日計
        cd = self.p("sampling_cooldown_days")
        if field_open and cd is not None:
            last = self.rv["rv04_last"]
            if last is None or (t.date() - last.date()).days >= cd:
                self.rv["rv04_last"] = t
                self.tasks.open_task(t, site, typ, "附帶採樣", "採樣", ["RV-04"],
                                     "同一趟現場取水樣送驗 BOD5、SS、氨氮(RPI 所需);記錄手持儀 DO 與 pH;實驗室值回填後依 5.5.4 計算 RPI",
                                     "低", library_id="RV-04", key=(site, "採樣", "RV-04", iso(t)))

    def _rv03(self, site, t):
        jump, cool = self.p("water_temp_jump_C"), self.p("water_temp_cooldown_days")
        if jump is None or cool is None:
            return False
        fl = self.flags[site]
        v = fl.usable(t, "water_temp", asof=t)
        if v is None:
            return False
        prev = [fl.usable(t - timedelta(hours=k), "water_temp", asof=t) for k in range(1, 25)]
        prev = [x for x in prev if x is not None]
        if len(prev) < 12:
            return False
        if v - statistics.median(prev) >= jump:
            last = self.rv["rv03_last"]
            if last is None or t - last >= timedelta(days=cool):
                self.rv["rv03_last"] = t
                return True
        return False

    # ================================================================ 標準決策資料
    def add_decision(self, site, t, st, lid, item, when, extra_reason="", forecast=None, force_confirm=False):
        d = self.build_decision(site, t, st, lid, item, when, extra_reason, forecast, force_confirm)
        self.submit(d)
        return d

    def build_decision(self, site, t, st, lid, item, when, extra_reason="", forecast=None, force_confirm=False):
        sd = self.data[site]
        typ = sd.site_type
        lib = library.get(lid)
        kind = lib["kind"]
        device_map = self.cfg.status("device_state_map") == "set"
        trust = st.get("sensor_trust", {})
        key_failed = any(trust.get(k) == "failed" for k in KEY_COMPONENTS[typ] if k in trust)
        diag = [{"cause": c["cause"], "evidence_class": c["evidence_class"], "confidence": c["confidence"],
                 "basis": c["basis"]} for c in (st.get("diagnosis") or [])[:3]]
        top_classes = set((st.get("diagnosis") or [{}])[0].get("evidence_class", [])) if st.get("diagnosis") else set()
        from .whitelist import whitelisted
        in_wl = whitelisted(self.cfg, lid)
        # 9.8 風險(v7.8):白名單不屬於風險條件;外部資料不計入;先查高風險,再查低風險,其餘為中風險
        local = top_classes - {"C"}
        key_soft = any(trust.get(k) == "suspect" for k in KEY_COMPONENTS[typ] if k in trust)
        if kind == "control":
            if (site, lid) in self.f5:
                risk, why = "高", "同一動作曾驗證失敗(F5)"
            elif lib.get("irreversible"):
                risk, why = "高", "動作不可逆"
            elif len(local) >= 2 and not key_soft:
                risk, why = "低", "可逆、在現有控制級別內、關鍵感測器無軟旗標、兩類可計分本地證據一致"
            elif key_soft:
                risk, why = "中", "關鍵感測器有 R7 軟旗標"
            else:
                risk, why = "中", "只有一類可計分本地證據"
        else:
            risk, why = ("高", "涉及人員安全") if lid in SAFETY_REMINDERS else ("低", "管理提醒,不控制設備")
        # 10.2 execution_mode
        if kind != "control":
            mode = "notify_only"
        elif not device_map or key_failed or "F1" in self.fallback[site]:
            mode = "notify_only"
        elif self.f2_active or risk != "低" or not in_wl:
            mode = "confirm"
        else:
            mode = "auto"
        # 10.1(v7.9):confirm 決策與中、高風險決策一律立即顯示;動作庫或 5.4.1 已規定通知方式者沿用
        if when == "daily_digest" and (mode == "confirm" or risk in ("中", "高")) and not self._own_notice_rule(lid):
            when = "immediate"
        needs_confirm = kind == "control" or mode == "confirm" or force_confirm
        if self.f2_active and kind == "control":
            needs_confirm = True
        # 驗證設定
        ca, capped = self.check_after_for(typ, lid, t)
        ver = {"check_after": ca, "check_at": iso(t + timedelta(hours=ca)) if ca else "",
               "baseline_level": st["light"]["items"].get(item, st["light"]["overall"]),
               "state_recovered": "false", "result": None, "reason": ""}
        if kind == "control" and ca is None:
            ver["reason"] = "check_after_by_action 數值尚未確認"
        fh = self.p("flat_hours")
        if kind == "task":
            ee = f"對應旗標於 flat_hours({fh} 小時)內不再觸發;依據:13.7【設計】"
        else:
            ee = (f"預期於 check_after({ca if ca else '數值尚未確認'}"
                  f"{' 小時' if ca else ''})內,主指標等級比動作前至少降一級或回到正常級;依據:14.2 pass_condition【設計】")
        it = st["items"].get(item, {})
        level_text = it.get("text") or ""
        evidence = [e["text"] if isinstance(e, dict) else str(e) for e in st.get("evidence", [])]
        for c in (st.get("diagnosis") or [])[:2]:
            evidence += [x for x in c.get("evidence", []) if x]
        fb_rule = sorted(self.fallback[site])[0] if self.fallback[site] else ("F2" if self.f2_active else None)
        unset = sorted(set(st["coverage"]["unset_params"]) | self._global_unset(typ, lid))
        cost = self._cost(lid)
        device = lib["device"]
        if lid == "FP-01" and self.cfg.status("aeration_devices") != "set":
            device = "曝氣設備(未指定哪一台,曝氣設備清單未提供)"
        d = {
            "decision_id": f"{site}-{t:%Y%m%d%H}-{lid}-{item}",
            "mode": self.mode, "site": site, "site_name": sd.name, "time": iso(t),
            "goal": {"type": lib["goal"][0], "name": lib["goal"][1]},
            "status": "proposed",
            "state": {"item": item, "level": it.get("level"), "level_text": level_text,
                      "light": {"overall": st["light"]["overall"], "worst_item": st["light"]["worst_item"],
                                "items": dict(st["light"]["items"])},
                      "evidence": evidence, "coverage": copy.deepcopy(st["coverage"]),
                      "sensor_trust": dict(trust), "baseline": st.get("baseline"),
                      "sensor_health": st.get("sensor_health", []),
                      "water_use_class": st.get("water_use_class") or {"class": "不適用", "do_standard_mgL": None,
                                                                         "result": "無法比較"}},
            "diagnosis": diag,
            "forecast": forecast or {"method": "extrapolation", "model_version": None, "crossing_time": None,
                                     "reliability": "不預測",
                                     "note": "本場域預測預設不啟用(7.2)" if typ != "fishpond" else "非夜間預測決策"},
            "action": {"library_id": lid, "device": device, "action": lib["action"], "when": when,
                       "level": "" if not device_map else "依設備狀態對照表"},
            "reason": f"{level_text}。{lib['basis']}【{'、'.join(lib['levels'])}】。{extra_reason}風險:{why}。".replace("。。", "。"),
            "expected_effect": ee,
            "estimated_cost": cost,
            "risk": risk, "execution_mode": mode, "needs_human_confirm": needs_confirm,
            "fallback": {"rule_id": fb_rule, "behavior": "維持現況,人工接手"},
            "work_order": None,
            "verification": ver,
            "execution_report": {"reported": False, "executor": "", "executed_at": "", "reported_at": None,
                                 "action_taken": "", "level_taken": "", "as_advised": None, "late_report": False},
            # 第 10 節(v7.8):execution_evidence 由系統依回報內容產生,不開放直接寫入
            "execution_evidence": {"outcome": "unreported", "source": None, "executed_at": None, "reason": None},
            "source_levels": _levels(lib["levels"], st.get("source_levels", []), ["設計"]),
            "unset_params": unset,
            "validation": {"passed": True, "failed_rules": []},
            "kind": kind, "sunrise_capped": capped,
            "trigger": {"rule_id": lid, "event_id": self._event_id(site, lid, t),
                        "input_from": iso(t - timedelta(hours=INPUT_HOURS.get(lid, 0))), "input_to": iso(t),
                        "input_version": self.input_version, "item": item, "level": it.get("level")},
        }
        return d

    def _own_notice_rule(self, lid):
        """10.1 例外:曝氣與停餵建議在曝氣設備清單填入前依 5.4.1 每日彙整;RV-01、CS-07 依各自規定。"""
        if lid in ("FP-01", "FP-02") and self.cfg.status("aeration_devices") != "set":
            return True
        return lid in ("RV-01", "CS-07")

    def _event_id(self, site, lid, t):
        if lid == "CS-07" and self.cs07.get(site):
            return f"{site}-CS07-{self.cs07[site]['start']:%Y%m%d%H}"
        return f"{site}-{lid}-{t:%Y%m%d%H}"

    # ================================================================ 10.1 儀表板即時告警與告警紀錄
    def _alert_open(self, key, site, t, typ, reason, levels, extra=None):
        a = self.open_alerts.get(key)
        if a is not None:
            if a.get("mode") == "補登" and not self.is_backfill(t):
                a["mode"] = self.mode
                a["history"].append({"time": iso(t), "event": "補登期間開始的事件,正式運行時仍觸發,列入即時告警"})
            a["last_time"] = iso(t)
            a["reason"] = reason
            if extra:
                a.update(extra)
            return a, False
        n = sum(1 for x in self.alerts if x["site"] == site) + 1
        a = {"event_id": f"AL-{site}-{t:%Y%m%d%H}-{n:03d}", "decision_id": None, "site": site, "type": typ,
             "reason": reason, "source_levels": sorted(set(levels) or {"設計"}), "first_time": iso(t),
             "last_time": iso(t), "status": "觸發中", "resolved_at": None, "resolve_reason": None,
             "mode": self.mode, "history": [], "coverage": {"missing": [], "flagged": []}}
        if extra:
            a.update(extra)
        self.alerts.append(a)
        self.open_alerts[key] = a
        self.notifications.append({"type": "alert", "mode": self.mode, "site": site, "time": iso(t), "when": "immediate",
                                   "event_id": a["event_id"], "text": render_alert(a, self.data[site].name),
                                   "acked": False})
        return a, True

    def _alert_close(self, key, t, why, coverage=None):
        a = self.open_alerts.pop(key, None)
        if a is None:
            return None
        a["status"], a["resolved_at"], a["resolve_reason"] = "已解除", iso(t), why
        if coverage:
            a["coverage"] = coverage
        return a

    def _alerts(self, site, t, st, prev, cur):
        typ = self.data[site].site_type
        fl = self.flags[site]
        # 1 魚塭危急低氧:任一可用 DO 探頭低於已確認的危急門檻(不必等日最低值或曝氣設備清單)
        if typ == "fishpond":
            try:
                th, _n, lv = SP.do_thresholds(self.cfg)
            except ParamNotActive:
                th = None
            if th and th.get("danger_lt") is not None:
                crit = th["danger_lt"]
                key = (site, "危急低氧", "DO")
                valid = {k: fl.usable(t, k, asof=t) for k in ("DO1", "DO2", "DO3")}
                missing = [k for k, v in valid.items() if v is None and self.data[site].value(t, k) is None]
                flagged = [k for k, v in valid.items() if v is None and k not in missing]
                ok = {k: v for k, v in valid.items() if v is not None}
                low = [k for k, v in ok.items() if v < crit]
                a = self.open_alerts.get(key)
                if low:
                    a, _new = self._alert_open(key, site, t, "危急低氧",
                                               "、".join(f"{k} {ok[k]} mg/L" for k in low) + f" 低於危急門檻 {crit} mg/L(5.4)",
                                               set(lv) | {"設計"}, {"trigger_probes": sorted(set((a or {}).get("trigger_probes", [])) | set(low))})
                    a["coverage"] = {"missing": missing, "flagged": flagged}
                elif a is not None:
                    cov = {"missing": missing, "flagged": flagged}
                    if not ok:
                        # 所有探頭都缺測或被硬旗標:不算解除,依 F4 處理並合併呈現(14.1)
                        a["f4_merged"] = True
                        a["coverage"] = cov
                        a["last_time"] = iso(t)
                    else:
                        why = ("觸發探頭已被硬旗標,其餘有效探頭不低於危急門檻"
                               if set(a.get("trigger_probes", [])) & set(flagged) else "所有有效探頭不低於危急門檻")
                        self._alert_close(key, t, why, cov)
        # 2 燈號跨級:往較差方向建立告警;往較佳方向只留已解除的狀態紀錄;缺測或無法判斷的小時不改變狀態
        if cur in LIGHT_ORDER and not (cur == "無法判斷"):
            key = (site, "燈號跨級", "overall")
            a = self.open_alerts.get(key)
            lvl = LIGHT_ORDER.get(cur, 0)
            if a is not None:
                if lvl < LIGHT_ORDER.get(a["level"], 0):
                    self._alert_close(key, t, f"燈號降為{cur}")
                elif lvl > LIGHT_ORDER.get(a["level"], 0):
                    a["history"].append({"time": iso(t), "event": f"升級為{cur}"})
                    a["level"], a["last_time"] = cur, iso(t)
                else:
                    a["last_time"] = iso(t)
            if prev in LIGHT_ORDER and prev != cur:
                worse = lvl > LIGHT_ORDER.get(prev, 0)
                crit = self.open_alerts.get((site, "危急低氧", "DO"))
                if worse and a is None and lvl > 0:
                    if crit is not None and crit["first_time"] == iso(t):
                        crit["history"].append({"time": iso(t), "event": f"同一事件:燈號由{prev}升為{cur},合併"})
                    else:
                        self._alert_open(key, site, t, "燈號跨級", f"燈號由{prev}升為{cur}",
                                         st.get("source_levels") or {"設計"}, {"level": cur})
                elif not worse:
                    n = sum(1 for x in self.alerts if x["site"] == site) + 1
                    self.alerts.append({"event_id": f"AL-{site}-{t:%Y%m%d%H}-{n:03d}", "decision_id": None, "site": site,
                                        "type": "狀態通知", "reason": f"燈號由{prev}降為{cur}",
                                        "source_levels": sorted(st.get("source_levels") or {"設計"}),
                                        "first_time": iso(t), "last_time": iso(t), "status": "已解除",
                                        "resolved_at": iso(t), "resolve_reason": "往較佳方向跨級,屬狀態通知",
                                        "mode": self.mode, "history": [], "coverage": {"missing": [], "flagged": []}})
        # 3 空品站量程飽和(5.3 保護規則):同一污染物持續飽和只維持一筆告警,另一項 PM 獨立分級
        if typ == "airquality":
            sat = set(st.get("aq_saturated") or [])
            for k in ("pm25", "pm10"):
                key = (site, "量測上限飽和", k)
                lab = "PM2.5" if k == "pm25" else "PM10"
                if k in sat:
                    self._alert_open(key, site, t, "量測上限飽和", f"{lab} 分級窗口內有達量測上限的讀值,無法計算分級濃度(5.3)",
                                     {"廠商", "設計"})
                elif key in self.open_alerts and t in self.data[site].rows:
                    self._alert_close(key, t, f"{lab} 分級窗口內已無達量測上限的讀值")

    # ================================================================ 作廢(3.8.4、3.8.5、3.8.7)
    def void_decision(self, d, reason, ref=None):
        """voided 為終止狀態:不進入 7.6 的 L1 與 L2、成效驗證統計,也不出現在待回報清單。
        已有人工執行回報者,execution_report 保留不刪,verification.result 改為 unverifiable。"""
        if d["status"] == "voided":
            return
        d["status_before_void"] = d["status"]
        d["status"] = "voided"
        d["verification"]["result"] = "unverifiable"
        d["verification"]["reason"] = reason
        d["voided"] = {"reason": reason, "time": iso(datetime.now()), "ref": ref}
        self.l1_records = [r for r in self.l1_records if r.get("decision_id") != d["decision_id"]]
        for n in self.notifications:
            if n.get("decision_id") == d["decision_id"]:
                n["status"] = "已作廢"
        for a in self.alerts:
            if a.get("decision_id") == d["decision_id"] and a["status"] != "已作廢":
                a["history"].append({"time": iso(datetime.now()), "event": f"作廢:{reason}", "previous": a["status"]})
                a["status"] = "已作廢"

    def void_site(self, site, reason, start=None, end=None, ref=None):
        """依錯誤場域(或撤回批次)產生的決策與處理任務一律作廢。回傳 (決策數, 任務數)。"""
        nd = nt = 0
        for d in self.decisions:
            t = datetime.fromisoformat(d["time"])
            if d["site"] == site and (start is None or t >= start) and (end is None or t <= end) and d["status"] != "voided":
                self.void_decision(d, reason, ref)
                nd += 1
        for task in self.tasks.tasks:
            t = datetime.fromisoformat(task["opened_at"])
            if task["site"] == site and (start is None or t >= start) and (end is None or t <= end):
                if task["status"] != "voided":
                    self.tasks.void(task["task_id"], reason)
                    nt += 1
        return nd, nt

    def _global_unset(self, typ, lid):
        s = set()
        if self.cfg.status("device_state_map") != "set":
            s.add("device_state_map")
        if typ == "fishpond":
            for n in ("fish_species", "aeration_devices"):
                if self.cfg.status(n) != "set":
                    s.add(n)
        if typ == "construction":
            for n in ("noise_limit_db", "noise_zone_class"):
                if self.cfg.status(n) != "set":
                    s.add(n)
        if self.cfg.status("site_location") != "set":
            s.add("site_location")
        return s

    def _cost(self, lid):
        if self.cfg.cost_table.get("status") == "unset":
            return {"total": None, "currency": "TWD", "completeness": "無法計算", "breakdown": [],
                    "missing": ["成本資料未提供"], "note": "成本資料未提供(cost_table 未設定,9.1)"}
        # cost_table 已設定:只用企業提供與台電電價表的出處,不自行估算(原則 1、10.7 規則 13)
        ct = self.cfg.cost_table
        hours = (ct.get("labor_hours_by_task") or {}).get(lid)
        hourly = (ct.get("labor_hourly") or {}).get("value")
        bd, missing = [], []
        if hours is not None and hourly is not None:
            bd.append({"item": "人力", "quantity": hours, "unit": "小時", "unit_price": hourly,
                       "price_basis": "企業提供人力時薪", "effective_date": ct["labor_hourly"].get("effective_date"),
                       "subtotal": round(hours * hourly, 1)})
        else:
            missing.append("人力時薪或任務工時")
        missing.append("電費(需設備額定功率與運轉時數)")
        total = sum(b["subtotal"] for b in bd) if bd else None
        return {"total": total, "currency": "TWD", "completeness": "部分" if bd else "無法計算",
                "breakdown": bd, "missing": missing, "note": ""}

    def submit(self, d):
        typ = self.data[d["site"]].site_type
        res = validate(d, device_map_set=self.cfg.status("device_state_map") == "set",
                       sunrise_cap_hour=self.p("sunrise_cap_hour"), key_components=KEY_COMPONENTS[typ])
        d["validation"] = res
        if not res["passed"]:
            self.rejected.append(d)
            return False
        d["status"] = "notified"          # 第 2 節(v7.8):proposed 先通過 10.7 才發布為 notified
        self.decisions.append(d)
        note = {"type": "decision", "mode": self.mode, "site": d["site"], "time": d["time"],
                "when": d["action"]["when"], "decision_id": d["decision_id"], "text": render(d),
                "needs_ack": d["needs_human_confirm"] and d["action"]["when"] == "immediate",
                "acked": False}
        if d["action"]["when"] == "daily_digest":
            self.digest_buffer.append(note)
        else:
            self.notifications.append(note)
        if self.mode == "live":
            self.l1_records.append({"type": "decision", "decision_id": d["decision_id"], "site": d["site"],
                                    "time": d["time"], "light": d["state"]["light"]["overall"],
                                    "diagnosis": d["diagnosis"], "action": d["action"]["library_id"],
                                    "approved": None, "verification": None})
        return True

    # ================================================================ 驗證 14.2
    def verify_pending(self, t):
        for d in self.decisions:
            if d.get("kind") != "control":
                continue
            v = d["verification"]
            site = d["site"]
            # 14.2.1 狀況解除判定(不需回報)
            s = self.state_log[site].get(t)
            if s and v["result"] is None:
                li = s.get("items", {}).get(d["state"]["item"])
                if s.get("no_data") or li is None:
                    v["state_recovered"] = "無法判斷" if t >= datetime.fromisoformat(d["time"]) else v["state_recovered"]
                else:
                    v["state_recovered"] = "true" if is_normal_light(li) else "false"
            if v["result"] is not None or not v["check_at"]:
                continue
            if self.mode == "replay":
                if t >= datetime.fromisoformat(v["check_at"]):
                    v["result"], v["reason"] = "unverifiable", "replay"
                    d["status"] = "closed"
                continue
            rep = d["execution_report"]
            if d["status"] == "voided":
                continue
            if rep["reported"]:
                if d["execution_evidence"]["outcome"] == "executed_as_advised":
                    self._attribute(d, t)
            elif t >= datetime.fromisoformat(v["check_at"]):
                v["result"], v["reason"] = "unverifiable", "未收到執行回報"
                d["status"] = "closed"

    def _attribute(self, d, now):
        """14.2.2 成效歸因:自 executed_at 起算 check_after。"""
        v, rep = d["verification"], d["execution_report"]
        ex = datetime.fromisoformat(rep["executed_at"])
        ca = v["check_after"]
        if ca is None:
            v["result"], v["reason"] = "pending_manual", "check_after 明確設為空,轉人工驗證"
            return
        check_at = ex + timedelta(hours=ca)
        v["check_at"] = iso(check_at)
        if check_at > now:
            return
        if d.get("sunrise_capped"):
            cap = self.p("sunrise_cap_hour") or "06:00"
            h, m = (int(x) for x in str(cap).split(":"))
            if (check_at.hour, check_at.minute) > (h, m) and check_at.hour < 12:
                v["result"], v["reason"] = "unverifiable", "sunrise_confounded"
                d["status"] = "closed"
                return
        s = self.state_log[d["site"]].get(check_at.replace(minute=0, second=0, microsecond=0))
        li = (s or {}).get("items", {}).get(d["state"]["item"])
        if s is None or li is None:
            v["result"], v["reason"] = "unverifiable", "檢查時間點關鍵變數被旗標或缺值,轉人工"
        else:
            before = LIGHT_ORDER.get(v["baseline_level"], 0)
            after = LIGHT_ORDER[li]
            if after == 0 or after <= before - 1:
                v["result"], v["reason"] = "verified", "主指標回到正常級" if after == 0 else "主指標等級降一級以上"
            else:
                v["result"], v["reason"] = "failed", "主指標等級沒變或更差"
                self.f5.add((d["site"], d["action"]["library_id"]))
                # 第 10 節「已驗證」:failed 一次時回到人工確認,並依 11.3 重新觸發白名單設定
                from .whitelist import revoke
                revoke(self.cfg, d["action"]["library_id"], reason=f"{d['decision_id']} 驗證 failed")
        d["status"] = "closed"
        if self.mode == "live":
            self.l1_records.append({"type": "verification", "decision_id": d["decision_id"],
                                    "result": v["result"], "reason": v["reason"], "reported": True})

    # ================================================================ 人工執行回報 10.9
    def report(self, decision_id, form, now=None, *, demonstration=False):
        """10.9 人工執行回報(v7.8):四種回報(照建議執行、部分執行、執行其他動作、未執行),均計為已回報。
        寫入對象只有 execution_report;execution_evidence 由系統依回報內容產生。"""
        if self.mode == "replay" and not demonstration:
            raise PermissionError("回放模式不接受人工執行回報(第 16 節規則 4)")
        if not self.p("execution_report_enabled") and self.cfg.raw("execution_report_enabled") is False:
            raise PermissionError("execution_report_enabled 為關閉")
        extra = set(form) - set(REPORT_FIELDS)
        if extra:
            raise PermissionError(f"回報入口只能寫入 execution_report 欄位,拒絕:{sorted(extra)}")
        d = next((x for x in self.decisions if x["decision_id"] == decision_id), None)
        if d is None:
            raise KeyError(decision_id)
        if d.get("kind") != "control":
            raise PermissionError("人工執行回報只適用控制類決策;管理任務回填見 13.6")
        now = now or datetime.now()
        if d["status"] == "voided":
            # 已作廢決策只保留操作紀錄,效力及統計資格維持作廢
            d.setdefault("report_log", []).append({"received_at": iso(now), "as_advised": form.get("as_advised")})
            return {"accepted": False, "status": "voided", "note": "決策已作廢,回報只保留操作紀錄"}
        adv = form.get("as_advised")
        if adv not in ADVISED_OUTCOME:
            return {"accepted": False, "failed_rules": [10], "note": "as_advised 須為是、部分、否或未執行"}
        trial = copy.deepcopy(d)
        rep = trial["execution_report"]
        rep.update({k: form.get(k, rep.get(k)) for k in REPORT_FIELDS})
        if adv == "未執行":
            rep.update({"executed_at": "", "action_taken": "", "level_taken": ""})
        elif rep.get("executed_at"):
            try:
                if datetime.fromisoformat(str(rep["executed_at"])) > now:
                    return {"accepted": False, "failed_rules": [10], "note": "executed_at 不得晚於回報時間"}
            except ValueError:
                return {"accepted": False, "failed_rules": [10], "note": "executed_at 格式不正確"}
        rep["reported"] = True
        rep["reported_at"] = iso(now)
        was_closed = d["status"] == "closed" and d["verification"].get("reason") == "未收到執行回報"
        ca = d["verification"]["check_at"]
        rep["late_report"] = bool(was_closed or (ca and now > datetime.fromisoformat(ca)))
        outcome = ADVISED_OUTCOME[adv]
        trial["execution_evidence"] = {"outcome": outcome, "source": "人工回報",
                                       "executed_at": rep.get("executed_at") or None, "reason": None}
        trial["status"] = "executed_by_human" if outcome == "executed_as_advised" else "closed"
        trial["verification"]["result"] = None if outcome == "executed_as_advised" else "unverifiable"
        trial["verification"]["reason"] = "" if outcome == "executed_as_advised" else ADVISED_REASON[outcome]
        # 10.7 規則 12(sunrise_confounded)只套用於照建議執行;部分執行、執行其他動作、未執行
        # 的 reason 一律為 10.9 指定的原因,不進入成效驗證(2026-11-28 專案負責人核定,待寫入 v7.10)
        res = validate(trial, device_map_set=self.cfg.status("device_state_map") == "set",
                       sunrise_cap_hour=self.p("sunrise_cap_hour"))
        if not res["passed"]:
            return {"accepted": False, "failed_rules": res["failed_rules"]}
        if was_closed:
            d.setdefault("history", []).append({"time": iso(now), "event": "遲到補登,保留原結案紀錄",
                                                "previous": copy.deepcopy(d["verification"])})
        for k in ("execution_report", "execution_evidence", "status"):
            d[k] = trial[k]
        d["verification"]["result"] = trial["verification"]["result"]
        d["verification"]["reason"] = trial["verification"]["reason"]
        d["verification"].pop("note", None)      # note 只放回報者備註;10.9 目前沒有備註欄位,不寫入
        if outcome == "executed_as_advised" and demonstration:
            d["status"] = "closed"
            d["verification"].update(result="unverifiable", reason="試用回報，歷史資料無法驗證執行成效")
        elif outcome == "executed_as_advised":
            self._attribute(d, now)
            if d["verification"]["result"] is None:
                d["status"] = "verifying"
        return {"accepted": True, "status": d["status"], "verification": d["verification"],
                "execution_evidence": d["execution_evidence"]}

    # ================================================================ 13.7 感測驗證類的觀察期
    def task_check(self, task, t):
        """依原觸發條件檢查某小時:"triggered"、"ok",或 None(該小時無法依原規則判定)。"""
        site = task["site"]
        sd = self.data.get(site)
        fl = self.flags.get(site)
        if sd is None or fl is None or t < sd.start or t > sd.end:
            return None
        rules = set(task["rules"])
        if t not in sd.rows:
            gap = self.p("data_gap_hours")
            if "F1" in rules and gap is not None:
                last = max((x for x in sd.rows if x <= t), default=None)
                if last is None or t - last > timedelta(hours=gap):
                    return "triggered"
            return None
        if "AQ-04" in rules:
            w = aq_windows(fl, t, t)
            if all(x["sufficient"] for x in w.values()):
                return "ok"
            return "triggered" if not any(x["sufficient"] for x in w.values()) else None
        if "F1" in rules:
            return "ok"
        if "R1" in rules:
            hit = any("R1" in fl.hard_rules(t, f, asof=t) for f in fl.components)
            return "triggered" if hit else "ok"
        if "RV-03" in rules:
            v = fl.usable(t, "water_temp", asof=t)
            jump = self.p("water_temp_jump_C")
            prev = [x for x in (fl.usable(t - timedelta(hours=k), "water_temp", asof=t) for k in range(1, 25)) if x is not None]
            if v is None or jump is None or len(prev) < 12:
                return None
            return "triggered" if v - statistics.median(prev) >= jump else "ok"
        f = task["component"]
        if f not in fl.components:
            return None
        if "R7" in rules and "R7" in fl.soft_rules(t, f, asof=t):
            return "triggered"
        hard = {r for r in fl.hard_rules(t, f, asof=t) if not r.startswith(LINK_PREFIX)}
        if hard & rules:
            return "triggered"
        return "ok" if fl.usable(t, f, asof=t) is not None else None

    def verify_tasks(self, t):
        for task, result in self.tasks.verify(t, self.task_check):
            v = task["verification"]
            if result == "unverifiable" and "感測資料" in v.get("missing", []):
                key = (task["site"], "通訊與電源模組", "資料中斷")
                if task["type"] == "資料中斷":
                    # 既有資料中斷工單驗證不足時更新原工單,不再自我衍生(13.7)
                    task.setdefault("notes", []).append(f"{iso(t)} 驗證不足:{v['reason']}")
                    continue
                typ = self.data[task["site"]].site_type if task["site"] in self.data else "global"
                dt, _ = self.tasks.open_task(t, task["site"], typ, "資料中斷", "通訊與電源模組", ["13.7"],
                                             f"{task['task_id']} 驗證缺感測資料:檢查通訊與電源(13.1)", "中", key=key)
                dt.setdefault("related_tasks", [])
                if task["task_id"] not in dt["related_tasks"]:
                    dt["related_tasks"].append(task["task_id"])
                v["related_task"] = dt["task_id"]
            elif result == "failed":
                self.notifications.append(self._task_notice(
                    task, t, f"{task['task_id']} 驗證失敗:原觸發條件再次出現,優先級升為 {task['priority']},轉設備工程師"))

    # ================================================================ 告警確認(v7.7 刪除 F6 與 notify_timeout_min)
    def ack(self, decision_or_task_id):
        for n in self.notifications:
            if n.get("decision_id") == decision_or_task_id or n.get("task_id") == decision_or_task_id:
                n["acked"] = True

    # ================================================================ 每日自檢 14.3
    def selfcheck(self, t):
        sc = {"time": iso(t), "mode": self.mode, "items": {}, "failed": False, "errors": []}
        steps = [self._sc1, self._sc2, self._sc3, self._sc4, self._sc5, self._sc6, self._sc7, self._sc8, self._sc9]
        for i, fn in enumerate(steps, 1):
            try:
                if self.inject.get("selfcheck_fail_item") == i:
                    raise RuntimeError("注入的自檢例外(模擬情境)")
                sc["items"][str(i)] = fn(t)
            except Exception as e:  # noqa: BLE001
                sc["failed"] = True
                sc["errors"].append(f"第 {i} 項:{type(e).__name__}: {e}")
                sc["items"][str(i)] = {"summary": "無法產出(程式錯誤)"}
        # F2:唯一條件為自檢流程本身失敗
        self.f2_active = sc["failed"]
        if sc["failed"]:
            self.notifications.append({"type": "selfcheck", "mode": self.mode, "site": "全域", "time": iso(t),
                                       "when": "immediate", "text": "每日自檢失敗,觸發 F2:所有動作改人工確認,通知指定角色",
                                       "acked": False})
        # 每日彙整
        digest = [n for n in self.digest_buffer]
        self.digest_buffer = []
        if digest:
            self.notifications.append({"type": "digest", "mode": self.mode, "site": "全域", "time": iso(t),
                                       "when": "daily_digest", "count": len(digest),
                                       "text": f"{'回放示範。' if self.mode == 'replay' else ''}每日彙整 {len(digest)} 則:\n\n" + "\n\n".join(n["text"] for n in digest),
                                       "items": [n["decision_id"] for n in digest], "acked": False})
        sc["text"] = render_selfcheck(sc)
        self.selfchecks.append(sc)
        return sc

    def _window(self, t):
        return t - timedelta(hours=23), t

    def _sc1(self, t):
        lo, hi = self._window(t)
        out = {}
        for s, sd in self.data.items():
            if hi < sd.start or lo > sd.end:
                continue
            exp = [lo + timedelta(hours=k) for k in range(24) if sd.start <= lo + timedelta(hours=k) <= sd.end]
            miss = [iso(x) for x in exp if x not in sd.rows]
            out[s] = {"expected": len(exp), "actual": len(exp) - len(miss), "missing": miss[:48]}
            if sd.site_type == "river" and miss:
                # v7.6:三爺宮溪缺資料時段並列中斷前後的供電讀值(JNC CB 使用手冊與通訊總表【廠商】),不推論原因
                from .river import power_around_gaps
                out[s]["power"] = power_around_gaps(sd, lo, hi)
        txt = ";".join(f"{self.data[s].name} {v['actual']}/{v['expected']}" for s, v in out.items())
        return {"summary": txt or "無場域在此期間", "detail": out}

    def _sc2(self, t):
        lo, hi = self._window(t)
        out = {}
        for s, fl in self.flags.items():
            cnt = {r: 0 for r in list(HARD_RULES) + ["R6", "R7", "R8"]}
            comps = {r: set() for r in cnt}
            for k in range(24):
                tt = lo + timedelta(hours=k)
                if tt not in fl.idx:
                    continue
                if tt not in fl.sd.rows:
                    cnt["R6"] += 1
                    continue
                for f in fl.components:
                    for r in fl.hard_rules(tt, f, asof=tt):
                        # 同模組連動依來源規則分列,名稱為「同模組連動(來源 Rx)」(14.3 第 2 項,v7.9)
                        cnt[r] = cnt.get(r, 0) + 1
                        comps.setdefault(r, set()).add(f)
                    if fl.soft_rules(tt, f, asof=tt):
                        cnt["R7"] += 1
                        comps["R7"].add(f)
                if fl.r8(tt, tt):
                    cnt["R8"] += 1
            out[s] = {r: {"count": c, "components": sorted(comps[r])} for r, c in cnt.items() if c}
        txt = ";".join(f"{self.data[s].name} " + "、".join(f"{r}×{v['count']}" for r, v in d.items())
                       for s, d in out.items() if d)
        return {"summary": txt or "過去 24 小時無旗標", "detail": out}

    def _sc3(self, t):
        out = {}
        for s, fl in self.flags.items():
            if t < self.data[s].start or t > self.data[s].end:
                continue
            out[s] = {"sensor_trust": {f: fl.trust(t, f, t) for f in KEY_COMPONENTS[self.data[s].site_type] if f in fl.components},
                      "sensor_health": self._sensor_health(s, t)}
        bad = [f"{self.data[s].name} {f}" for s, v in out.items() for f, tr in v["sensor_trust"].items() if tr != "normal"]
        # v7.6:三爺宮溪原始 DO ≥ 2.0 且飽和度 0% 列為「待查」【設計】(只作讀值一致性查核,不改等級)
        from .river import do_sat_zero_pending
        pend = []
        for s, sd in self.data.items():
            if sd.site_type == "river":
                for r in do_sat_zero_pending(sd, t - timedelta(hours=23), t):
                    pend.append({"site": s, "status": "待查", "time": iso(r["time"]), "DO": r["DO"],
                                 "water_temp": r["water_temp"], "DO_sat": r["DO_sat"]})
        txt = ("非 normal:" + "、".join(bad)) if bad else "關鍵元件皆為 normal"
        if pend:
            txt += f";DO 有值而飽和度 0% 待查 {len(pend)} 小時"
        return {"summary": txt, "detail": out, "do_sat_pending": pend,
                "do_sat_basis": "飽和度為實測 DO 除以依水溫、氣壓與鹽度計算的溶解度(USGS DOTABLES)【國外】;本查核不重算飽和度"}

    def _sc4(self, t):
        lo, _ = self._window(t)
        out = {}
        for s, sd in self.data.items():
            if t < sd.start or t > sd.end:
                continue
            bl = self._baseline(s, t)
            fl = self.flags[s]
            for f in MAIN_INDICATORS.get(sd.site_type, []):
                hrs = []
                for k in range(24):
                    tt = lo + timedelta(hours=k)
                    v = fl.usable(tt, f, asof=t) if f in fl.components else sd.value(tt, f)
                    if v is None:
                        continue
                    c = bl.compare(f, tt, v)
                    if c.get("deviation"):
                        hrs.append(iso(tt))
                out[f"{s}:{f}"] = {"outside_hours": len(hrs), "hours": hrs, "baseline_version": bl.version}
        n = sum(v["outside_hours"] for v in out.values())
        return {"summary": f"主指標落在 Tukey 圍籬外共 {n} 小時(只列不通知,不觸發動作)", "detail": out,
                "workload_note": WORKLOAD_NOTE}

    def _sc5(self, t):
        ext = {s: self.ext.status(s) for s in self.data}
        ext_txt = "回放期間無已保存的外部資料" if self.mode == "replay" else \
            ("、".join(f"{self.data[s].name}:{'可用' if v['enabled'] else v['reason']}" for s, v in ext.items()))
        std = self.standards.check(t) if self.mode == "live" else {"status": "回放模式不執行標準監測", "items": []}
        return {"summary": f"外部資料 {ext_txt};Weather 有值比例 {self.ext.weather_fill_ratio(t)};標準來源監測:{std['status']}",
                "external": ext, "weather_fill_ratio": self.ext.weather_fill_ratio(t),
                "comparisons": {k: len(v) for k, v in self.ext.diff_series.items()},
                "standards": std, "keys": env_key_status()}

    def _sc6(self, t):
        start = datetime.fromisoformat(self.setup_done) if self.setup_done else None
        rows = []
        from .config import PARAM_FUNCTIONS
        for name in self.cfg.unset_params():
            st = self.cfg.status(name)
            rows.append({"param": name, "status": st,
                         "pending_days": (t - start).days if (start and st == "default_pending") else None,
                         "affected_functions": [{"function": f, "state": "功能暫停,參數待確認"}
                                                for f in PARAM_FUNCTIONS.get(name, [])] if st == "default_pending" else []})
        # v7.6:量測上限未設定的 PM 欄位,列歷史最大值、次數與最近一次時間(【資料推論】,只供參考)
        pm_max = []
        for s, fl in self.flags.items():
            for k in ("pm25", "pm10"):
                if k not in fl.components or fl.specs.get(k):
                    continue
                vals = [(tt, fl.sd.value(tt, k)) for tt in fl.timeline if tt <= t and fl.sd.value(tt, k) is not None]
                if vals:
                    mx = max(v for _, v in vals)
                    hits = [tt for tt, v in vals if v == mx]
                    pm_max.append({"site": s, "field": k, "max": mx, "count": len(hits), "last": iso(hits[-1]),
                                   "note": "【資料推論】供人判斷是否為量測上限,不自動帶入"})
        # v7.8:目前停在「達量測下限」的欄位與已持續時數,只列不判
        lower = []
        for s, fl in self.flags.items():
            if t not in fl.sd.rows:
                continue
            for k in fl.components:
                if fl.limit_state(t, k, t) == "lower":
                    n = 0
                    while fl.limit_state(t - timedelta(hours=n), k, t) == "lower":
                        n += 1
                    lower.append({"site": s, "field": k, "hours": n})
        # v7.6:自動執行白名單中仍有未涵蓋月份的動作
        wl = self.cfg.raw("auto_execute_whitelist") if self.cfg.has("auto_execute_whitelist") else None
        uncovered = [{"action": w.get("library_id"), "uncovered_months": w.get("uncovered_months")}
                     for w in (wl or []) if isinstance(w, dict) and w.get("uncovered_months")]
        ct = self.cfg.cost_table
        cost_age = {}
        if ct.get("status") != "unset":
            for k, v in (("electricity", ct.get("electricity", {}).get("effective_date")),
                         ("labor_hourly", (ct.get("labor_hourly") or {}).get("effective_date"))):
                if v:
                    cost_age[k] = (t - datetime.fromisoformat(v)).days
        pend = sum(1 for r in rows if r["status"] == "default_pending")
        return {"summary": f"unset {len(rows) - pend} 項、default_pending {pend} 項(相依功能暫停)"
                           + (f";成本資料已使用天數 {cost_age}" if cost_age else ";cost_table 未設定")
                           + (f";停在達量測下限 {len(lower)} 欄" if lower else ""),
                "params": rows, "cost_table_status": ct.get("status"), "cost_age_days": cost_age,
                "pm_unset_range_max": pm_max, "at_lower_limit": lower, "whitelist_uncovered": uncovered}

    def _sc7(self, t):
        day = [d for d in self.decisions if d["time"][:10] == (t - timedelta(hours=23)).date().isoformat()
               or d["time"][:10] == t.date().isoformat()]
        day = [d for d in day if datetime.fromisoformat(d["time"]) > t - timedelta(hours=24)]
        counts = {"低": 0, "中": 0, "高": 0}
        for d in day:
            counts[d["risk"]] += 1
        highest = "高" if counts["高"] else "中" if counts["中"] else "低"
        fbs = sorted({f for s in self.fallback.values() for f in s} | ({"F2"} if self.f2_active else set()))
        tc = self.tasks.counts()
        risk = {"date": t.date().isoformat(), "highest_risk": highest, "counts": counts,
                "active_fallbacks": fbs, "open_tasks": {"P1": tc["P1"], "P2": tc["P2"]}}
        return {"summary": json.dumps(risk, ensure_ascii=False), "operational_risk": risk}

    def _sc8(self, t):
        errs = [e for e in self.errors if datetime.fromisoformat(e["time"]) > t - timedelta(hours=24)]
        return {"summary": "上一週期完整執行,無模組錯誤" if not errs else f"{len(errs)} 個模組錯誤",
                "errors": errs, "cycle_ok": self.cycle_ok}

    def _sc9(self, t):
        lo = t - timedelta(hours=24)
        ctl = [d for d in self.decisions if d.get("kind") == "control" and lo < datetime.fromisoformat(d["time"]) <= t]
        rep = [d for d in ctl if d["execution_report"]["reported"]]
        overdue = [{"decision_id": d["decision_id"], "site": d["site"], "time": d["time"]}
                   for d in ctl if not d["execution_report"]["reported"] and d["verification"].get("check_at")
                   and datetime.fromisoformat(d["verification"]["check_at"]) <= t]
        ratio = (len(ctl) - len(rep)) / len(ctl) if ctl else None
        out = {"suggestions": len(ctl), "reported": len(rep), "unreported": len(ctl) - len(rep),
               "unreported_ratio": ratio, "overdue": overdue}
        if self.mode == "replay":
            out["note"] = "回放模式不接受人工執行回報"
        gd, gr = self.p("report_gap_days"), self.p("report_gap_ratio")
        self._gap_hist = getattr(self, "_gap_hist", [])
        self._gap_hist.append(ratio)
        if gd is None or gr is None:
            out["note"] = (out.get("note", "") + ";report_gap_days 或 report_gap_ratio 未確認,只列數字不開任務").strip(";")
        elif self.mode == "live" and len(self._gap_hist) >= gd and all(r is not None and r > gr for r in self._gap_hist[-gd:]):
            self.tasks.open_task(t, "全域", "global", "回報率偏低", "回報流程", ["10.9"],
                                 f"連續 {gd} 天未回報率超過 {gr}:檢查通知是否送達、回報流程是否可行", "低")
        r_txt = "無" if ratio is None else f"{ratio:.0%}"
        order = {"P1": 0, "P2": 1, "P3": 2, "P4": 3}
        open_rows = sorted(self.tasks.open_age(t), key=lambda r: (order[r["priority"]], -r["opened_days"]))
        out["open_tasks"] = open_rows
        if not self.cfg.has("task_overdue_days") or not isinstance(self.cfg.get_or_none("task_overdue_days"), dict):
            out["overdue_note"] = "task_overdue_days 未設定,只列已開立天數"
        overdue = [r for r in open_rows if r.get("overdue")]
        self._overdue_sent = getattr(self, "_overdue_sent", set())
        for r in overdue:
            if r["task_id"] in self._overdue_sent:
                continue
            self._overdue_sent.add(r["task_id"])
            role = self.cfg.get_or_none("backup_role") if self.cfg.has("backup_role") else None
            self.notifications.append({"type": "task_overdue", "mode": self.mode, "site": r["site"], "time": iso(t),
                                       "when": "immediate", "task_id": r["task_id"], "priority": r["priority"],
                                       "to_role": role or "場域主管",
                                       "text": f"{r['task_id']}({r['type']},{r['priority']})已開立 {r['opened_days']} 天仍未結案,"
                                               "超過 task_overdue_days;逾期不改變優先級(13.7)",
                                       "acked": False})
        wait = [r for r in open_rows if r.get("missing")]
        return {"summary": f"控制類建議 {len(ctl)} 則、已回報 {len(rep)}、未回報 {len(ctl) - len(rep)}、未回報率 {r_txt};"
                           f"未結案任務 {len(open_rows)} 則" + (f"(逾期 {len(overdue)} 則)" if overdue else "")
                           + (f";紀錄驗證類待補填 {len(wait)} 則" if wait else ""), **out}

    # ================================================================ 匯出
    def export(self, out_dir, include_snapshots=False):
        os.makedirs(out_dir, exist_ok=True)
        # 10.6 第 9 塊與 3.8.7:操作者與回報者姓名、人員欄位只留本機紀錄,匯出檔只標「已填」
        decs = copy.deepcopy(self.decisions)
        for d in decs:
            rep = d.get("execution_report") or {}
            if rep.get("executor"):
                rep["executor"] = "已填"
        tasks = copy.deepcopy(self.tasks.tasks)
        for task in tasks:
            task.pop("operator_log", None)
            task.pop("assignee", None)
            if (task.get("backfill") or {}).get("personnel"):
                task["backfill"]["personnel"] = "已填"
        data = {"generated_at": datetime.now().isoformat(timespec="seconds"), "mode": self.mode,
                "decisions": decs, "tasks": tasks, "alerts": self.alerts, "selfchecks": self.selfchecks,
                "notifications": self.notifications, "status_notes": self.status_notes,
                "rejected_count": len(self.rejected), "errors": self.errors}
        path = os.path.join(out_dir, "export.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, default=str)
        return path


def _rule_text(r):
    from .sensor import RULE_TEXT
    return RULE_TEXT.get(r, r)


WORKLOAD_NOTE = ("以整份資料算基準的報告工作量(3.5,只用來估算):魚塭 DO1 0.7%、DO2 5.2%、DO3 8.8%;"
                 "河川 pH 5.8%、DO 0.0%、水溫 0.0%;階段 4 實測其餘 5 檔:羊舍成羊區 THI 1.5%(8/37 天)、"
                 "東北角 PM2.5 4.1%(18/85 天)、育成一廠 PM2.5 2.9%(27/92 天)、育成北側 PM2.5 樣本不足無法比較、"
                 "工地熱指數多數小時桶基準無離散度,不比較【資料】")
