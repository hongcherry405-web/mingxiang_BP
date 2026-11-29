"""10.6 最小呈現入口:唯讀、本地運行、不含金鑰的網頁儀表板(十塊,v7.9)。

- 資料直接嵌入 HTML(file:// 開啟即可,不需網路);選配匯出關閉時本機各區塊照常可用。
- 寫入入口只有六項(第 3 塊任務回填與結案、第 5 塊與第 2 塊卡片的執行回報、第 7 塊上傳與批次替換撤回、
  第 10 塊場域更正與互比配對),只有本地伺服器才接受;六者都不修改 config、門檻或動作庫,也不控制設備。
- 第 6 塊 SCADA 指令預覽只顯示,沒有任何送出或連線功能。
- 操作者姓名與備註只寫入本機操作紀錄,不出現在報告與匯出檔(第 9 塊)。
"""
from __future__ import annotations

import json
import os
from datetime import datetime

from .notify import render
from .scada_preview import to_command

# 0 至 3 四級燈號;4 無法判斷;5 不在期間;6 無資料;7 至 12 空品六色(v7.3 5.6)
LIGHT_CODE = {"正常": 0, "注意": 1, "警告": 2, "危險": 3, "無法判斷": 4,
              "綠燈": 7, "黃燈": 8, "橘燈": 9, "紅燈": 10, "紫燈": 11, "褐紅燈": 12}


def _refs(site_type, cfg):
    """趨勢圖的參考線:只取本文件既有的分級門檻,不新增數值。門檻未確認時不畫。"""
    from .config import ParamNotActive
    from .sites import PM10_UPPER, PM25_UPPER, AQI_LEVELS
    if site_type == "airquality":
        return {"pm25": [{"v": v, "label": f"{lv}上限 {v}"} for v, lv in zip(PM25_UPPER, AQI_LEVELS)],
                "pm10": [{"v": v, "label": f"{lv}上限 {v}"} for v, lv in zip(PM10_UPPER, AQI_LEVELS)]}
    if site_type == "construction":
        return {"hi": [{"v": v, "label": f"第 {i} 級起 {v}"} for i, v in enumerate((26.7, 32.2, 40.6, 54.4), 1)]}
    if site_type == "river":
        return {"do": [{"v": 2.0, "label": "10 點帶以下 2.0"}, {"v": 4.5, "label": "6 點帶上限 4.5"},
                       {"v": 6.5, "label": "1 點帶起 6.5"}],
                "ph": [{"v": 6.0, "label": "下限 6.0"}, {"v": 9.0, "label": "上限 9.0"}]}
    if site_type == "sheep":
        a, b = cfg.get_or_none("sheep_thi_normal_max"), cfg.get_or_none("sheep_thi_severe_gt")
        return {"thi": [{"v": a, "label": f"中度起 {a}"}, {"v": b, "label": f"嚴重 >{b}"}] if a and b else []}
    if site_type == "fishpond":
        from .species import do_thresholds
        try:
            th, _, _ = do_thresholds(cfg)
        except ParamNotActive:
            return {"do": []}
        out = [{"v": th[k], "label": f"{lab} {th[k]}"} for k, lab in
               (("normal_min", "正常下限"), ("warn_lt", "警告線"), ("danger_lt", "危險線")) if th.get(k) is not None]
        return {"do": out}
    return {}


# 每類場域要畫的趨勢圖:(圖代碼, 標題, 單位, [(數列來源, 圖例名稱, 旗標欄位)])
# 數列來源:state 值的鍵(分級用的值,被旗標或缺值為空),或 "@欄位" 表示原始實測值。
TREND_SPEC = {
    "airquality": [("pm25", "PM2.5", "μg/m³", [("pm25_rt", "即時濃度(分級用)", "pm25"), ("@pm25", "實測值", None)]),
                   ("pm10", "PM10", "μg/m³", [("pm10_rt", "即時濃度(分級用)", "pm10"), ("@pm10", "實測值", None)])],
    "sheep": [("thi", "THI", "", [("adult_thi", "成羊區", "adult_thi"), ("kid_thi", "仔羊區", "kid_thi")])],
    "construction": [("hi", "熱指數", "°C", [("hi", "熱指數", "hi")])],
    "fishpond": [("do", "溶氧", "mg/L", [("DO1", "DO1", "DO1"), ("DO2", "DO2", "DO2"), ("DO3", "DO3", "DO3")])],
    "river": [("do", "DO", "mg/L", [("DO", "DO", "DO")]), ("ph", "pH", "", [("pH", "pH", "pH")])],
}


def _r(v):
    return None if v is None else round(v, 2)


def build_trends(agent, tl):
    """趨勢圖資料(10.6 第 8 塊):分級用的值、原始實測值、被旗標的小時與達量測上限的小時,與時間軸逐小時對齊。
    河川 DO 畫 5.5.2 的取位值;達量測上限的讀值不畫進數列,另以特殊符號標出(5.3)。"""
    from .river import do_round
    out = {}
    for s, log in agent.state_log.items():
        sd = agent.data[s]
        fl = agent.flags.get(s)
        refs = _refs(sd.site_type, agent.cfg)
        charts = []
        for key, title, unit, series in TREND_SPEC.get(sd.site_type, []):
            ser = []
            for src, label, flag_field in series:
                if src.startswith("@"):
                    f = src[1:]
                    if f not in sd.fields:
                        continue
                    vals = [_r(sd.value(t, f)) if t in log else None for t in tl]
                    ser.append({"name": label, "values": vals, "raw": True})
                    continue
                vals, flags, upper = [], [], []
                rounding = sd.site_type == "river" and src == "DO"
                for t in tl:
                    e = log.get(t) or {}
                    v = (e.get("values") or {}).get(src)
                    vals.append(_r(do_round(v) if (rounding and v is not None) else v))
                    fld = flag_field and flag_field in (e.get("flagged") or [])
                    flags.append(_r(sd.value(t, flag_field)) if fld else None)
                    up = bool(flag_field and fl is not None and t in log and fl.limit_state(t, flag_field, t) == "upper")
                    upper.append(_r(sd.value(t, flag_field)) if up else None)
                if any(v is not None for v in vals) or any(v is not None for v in flags) or any(v is not None for v in upper):
                    item = {"name": label, "values": vals, "flagged": flags}
                    if any(v is not None for v in upper):
                        item["upper"] = upper
                    ser.append(item)
            if ser:
                charts.append({"key": key, "title": title, "unit": unit, "series": ser, "refs": refs.get(key, []),
                               "rounded": sd.site_type == "river" and key == "do"})
        out[s] = charts
    return out


def _h16(t):
    return t.isoformat(sep=" ")[:16]


def build_river(agent, tl):
    """河川卡片(10.6 第 1 塊)與分析報告(第 9 塊)逐小時資料:DO 預警與 RPI 以相同評估時點(當小時)保存。"""
    out = {}
    for s, log in agent.state_log.items():
        sd = agent.data[s]
        if sd.site_type != "river":
            continue
        fl = agent.flags[s]
        rows = []
        for t in tl:
            e = log.get(t)
            if e is None or e.get("no_data"):
                rows.append(None)
                continue
            rv = e.get("river") or {}
            do = rv.get("do")
            raw = sd.value(t, "DO")
            if do:
                q = "有效"
            elif raw is None:
                q = "缺測"
            else:
                lim = fl.limit_state(t, "DO", t)
                q = {"upper": "達量測上限", "lower": "達量測下限"}.get(lim, "被硬旗標排除")
            rpi = rv.get("rpi") or {}
            rows.append({"raw": raw, "q": q, "r": do["rounded"] if do else None, "pts": do["points"] if do else None,
                         "light": do["light"] if do else None, "ph": (e.get("values") or {}).get("pH"),
                         "rpi": rpi.get("display"), "rpi_level": rpi.get("level"),
                         "rpi_missing": rpi.get("missing") or []})
        out[s] = rows
    return out


def build_retro(agent):
    """R3 事後判定疑似停擺的時段(3.5、10.6 第 9 塊):只在觸發時刻不晚於目前時刻時成立,由前端依時刻篩選。"""
    out = {}
    for s, fl in agent.flags.items():
        segs = []
        for f, m in getattr(fl, "r3_retro", {}).items():
            cur = None
            for i in sorted(m):
                if cur and i == cur["i1"] + 1 and m[i] == cur["trig"]:
                    cur["i1"] = i
                else:
                    cur = {"f": f, "i0": i, "i1": i, "trig": m[i]}
                    segs.append(cur)
        out[s] = [{"field": x["f"], "from": _h16(fl.timeline[x["i0"]]), "to": _h16(fl.timeline[x["i1"]]),
                   "trig": _h16(fl.timeline[x["trig"]]), "hours": x["i1"] - x["i0"] + 1} for x in segs]
    return out


def build_sources(store, private=False):
    """第 7、10 塊:資料來源登錄表、上傳批次、互比配對與更正紀錄。
    private 只用於本機伺服器:操作備註可能含人名,只在本機儀表板顯示於作廢說明旁,不進入報告與匯出檔。"""
    from .service import source_rows
    from .dbsource import dsn_status
    sites = store.sites()
    rows = source_rows(store)
    for r in rows:
        hdr = store.source_headers(r["source_id"])
        r["warn"] = {x["key"]: store.type_warning(x["site_id"], hdr) for x in sites}
        r["corrections"] = [{"t": c["t"][:16], "field": c["field"], "old": c["old_value"], "new": c["new_value"],
                             "changed_at": c["changed_at"], "reason": c["reason"]}
                            for c in store.corrections(r["source_id"])][-50:]
    src_site = {r["source_id"]: r["site_label"] for r in rows}
    batches = []
    for bt in store.batches():
        try:
            summ = json.loads(bt["summary"] or "{}")
        except ValueError:
            summ = {}
        batches.append({"batch_id": bt["batch_id"], "source_id": bt["source_id"], "filename": bt["filename"],
                        "uploaded_at": bt["uploaded_at"], "entry": bt["entry"], "status": bt["status"],
                        "replaced_by": bt["replaced_by"], "site_label": summ.get("site_label") or src_site.get(bt["source_id"]),
                        "summary": summ})
    out = {"store_sites": [{"id": x["key"], "name": x["name"], "type": x["type"]} for x in sites],
           "sources": rows, "batches": batches, "peer_pairs": [list(x) for x in store.peer_pairs()],
           "db_status": dsn_status()}
    if private:
        notes = {}
        for o in store.oplog(include_private=True):
            if o.get("note"):
                notes.setdefault(o["ref"], []).append({"time": o["time"], "action": o["action"], "note": o["note"]})
        out["local_notes"] = notes
    return out


def _paused(cfg):
    from .config import PARAM_FUNCTIONS
    return [{"param": n, "functions": PARAM_FUNCTIONS.get(n, [])} for n in cfg.unset_params()
            if cfg.status(n) == "default_pending"]


def build_payload(agent, max_decisions=None, service=None, store=None, private=None):
    from .workorders import STATUS_LABEL, FIELD_LABEL, task_category_label, required_fields
    if service is not None:
        store = service.store
        private = True if private is None else private
    tl = agent.timeline()
    hours = [t.isoformat(sep=" ")[:16] for t in tl]
    lights, fbs = {}, {}
    for s, log in agent.state_log.items():
        arr, fb = [], {}
        for i, t in enumerate(tl):
            e = log.get(t)
            if e is None:
                arr.append(5)
                continue
            arr.append(6 if e.get("no_data") else LIGHT_CODE.get(e["light"], 4))
            if e.get("fallback"):
                fb[i] = ",".join(e["fallback"])
        lights[s] = arr
        fbs[s] = fb
    decs = []
    for d in agent.decisions[:max_decisions] if max_decisions else agent.decisions:
        decs.append({"id": d["decision_id"], "time": d["time"][:16], "site": d["site"], "lid": d["action"]["library_id"],
                     "when": d["action"]["when"], "mode": d["execution_mode"], "risk": d["risk"],
                     "confirm": d["needs_human_confirm"], "kind": d.get("kind"), "status": d["status"],
                     "light": d["state"]["light"]["overall"], "text": render(d), "advice": d["action"].get("action"),
                     "cost": d["estimated_cost"], "scada": to_command(d), "verification": d["verification"],
                     "report": {k: d["execution_report"].get(k) for k in ("reported", "as_advised", "late_report",
                                                                            "reported_at")},
                     "evidence": {"outcome": (d.get("execution_evidence") or {}).get("outcome")},
                     "voided": ({"reason": d["voided"].get("reason"), "ref": d["voided"].get("ref")}
                                if d.get("voided") else None)})
    tasks = []
    for t in agent.tasks.tasks:
        bf = t.get("backfill") or {}
        tasks.append({"id": t["task_id"], "site": t["site"], "type": t["type"], "priority": t["priority"],
                      "ved": "、".join(f"{p['category']}({p['ved']})" for p in t["spare_parts"]),
                      "role": t["assignee_role"], "opened": t["opened_at"][:16], "phen": t["phenomenon"],
                      "rules": t["rules"], "status": t["status"], "crit": t["criticality"], "sev": t["severity"],
                      "status_label": STATUS_LABEL.get(t["status"], {"closed": "已結案", "voided": "已作廢"}.get(t["status"], t["status"])),
                      "category": task_category_label(t),
                      "required": [{"k": k, "label": FIELD_LABEL.get(k, k), "filled": bool(bf.get(k))}
                                   for k in required_fields(t)],
                      "verification": t.get("verification"), "cost": t.get("estimated_cost"),
                      "expected_effect": t.get("expected_effect")})
    scs = [{"time": s["time"][:16], "text": s["text"], "failed": s["failed"],
            "risk": s["items"].get("7", {}).get("operational_risk")} for s in agent.selfchecks]
    notes = [{"time": n["time"][:16], "site": n["site"], "type": n["type"], "when": n.get("when"),
              "text": n["text"][:4000]} for n in agent.notifications if n["type"] not in ("decision", "alert")]
    notes += [{"time": n["time"][:16], "site": n["site"], "type": "status", "when": "immediate", "text": n["text"]}
              for n in agent.status_notes]
    notes.sort(key=lambda x: x["time"])
    alerts = [{k: a.get(k) for k in ("event_id", "decision_id", "site", "type", "reason", "source_levels", "first_time",
                                     "last_time", "status", "resolved_at", "resolve_reason", "mode", "history",
                                     "coverage", "f4_merged", "trigger_probes", "level")}
              for a in getattr(agent, "alerts", [])]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "mode": agent.mode,
           "sites": [{"id": s, "name": sd.name, "type": sd.site_type} for s, sd in agent.data.items()],
           "hours": hours, "lights": lights, "fallbacks": fbs, "decisions": decs, "tasks": tasks,
           "selfchecks": scs, "notes": notes, "alerts": alerts, "paused": _paused(agent.cfg),
           "scada_connected": False,
           "report_fields": ["executor", "executed_at", "action_taken", "level_taken", "as_advised"],
           "trends": build_trends(agent, tl), "river": build_river(agent, tl), "retro": build_retro(agent),
           "export_meta": build_export_meta(agent),
           "worst": {s: [((log.get(t) or {}).get("worst_item") or "").split("=")[0] or None for t in tl]
                     for s, log in agent.state_log.items()}}
    if store is not None:
        out.update(build_sources(store, private=bool(private)))
    return out


ITEM_NAMES = {"pm25_rt": "PM2.5 即時濃度", "pm10_rt": "PM10 即時濃度", "adult_thi": "成羊區 THI",
              "kid_thi": "仔羊區 THI", "hi": "熱指數", "DO1": "DO1", "DO2": "DO2", "DO3": "DO3",
              "DO": "DO", "pH": "pH"}


def build_export_meta(agent):
    """匯出報告(10.6 第 9 塊)需要的固定資訊。不含金鑰,也不含任何確認者姓名。"""
    from . import SPEC_VERSION
    from .forecast import BACKTEST_NOTE
    params = {k: v for k, v in agent.cfg.params.items() if k != "cost_table"}
    sites = {}
    for s, sd in agent.data.items():
        sites[s] = {"file": sd.file, "type": sd.site_type,
                    "data_start": sd.start.isoformat(sep=" ", timespec="minutes") if sd.rows else None,
                    "data_end": sd.end.isoformat(sep=" ", timespec="minutes") if sd.rows else None,
                    "duplicate_hours": len(sd.duplicates), "conflict_cells": len(sd.conflicts),
                    "format_error_rows": len(getattr(sd, "format_errors", []))}
    forecast = {t: f"預設不啟用,不輸出預測數值。{note}" for t, note in BACKTEST_NOTE.items()}
    forecast["fishpond"] = ("夜間溶氧預測預設啟用:20:00 至 03:00 每小時以近 6 小時外推至 07:00,判斷是否低於門檻;"
                            "回測精確率 0.57 至 0.78、召回率 0.40 至 0.48,約半數事件仍會漏報,為提醒不是保證(7.2、7.3)【資料】")
    return {"spec_version": SPEC_VERSION, "sites": sites, "item_names": ITEM_NAMES, "forecast": forecast,
            "params_pending": sum(1 for v in params.values() if v.get("status") == "default_pending"),
            "params_adopted_default": sum(1 for v in params.values() if v.get("status") == "set" and v.get("adopted_default")),
            "params_set": sum(1 for v in params.values() if v.get("status") == "set" and not v.get("adopted_default")),
            "demo_confirm": any(str(v.get("confirmed_by") or "").startswith("回放示範") for v in params.values())}


def write_html(payload, path, live=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, default=str).replace("</", "<\\/")
    html = TEMPLATE.replace("__DATA__", data).replace("__LIVE__", "true" if live else "false")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return path


TEMPLATE = r"""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AIoT 決策儀表板</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1b2430;--muted:#5b6675;--line:#e2e6eb;--accent:#2f6fde;
--ok:#2e9e5b;--care:#d8a400;--warn:#e0702a;--bad:#c9342f;--na:#8b94a1;--nodata:#cfd5dc;
--aq-g:#2e9e5b;--aq-y:#e6c200;--aq-o:#ef7d1a;--aq-r:#d9302c;--aq-p:#8e44ad;--aq-m:#7e1f2f;
--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--raw:#8b94a1;--flag:#c9342f;--grid:#e2e6eb}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#12161c;--card:#1b2129;--ink:#e6eaef;
--muted:#9aa4b1;--line:#2c3440;--accent:#6c9cf0;--nodata:#38414d;--s1:#3987e5;--s2:#d95926;--s3:#199e70;--raw:#7d8794;--flag:#e66767;--grid:#2c3440}}
:root[data-theme="dark"]{--bg:#12161c;--card:#1b2129;--ink:#e6eaef;--muted:#9aa4b1;--line:#2c3440;--accent:#6c9cf0;--nodata:#38414d;
--s1:#3987e5;--s2:#d95926;--s3:#199e70;--raw:#7d8794;--flag:#e66767;--grid:#2c3440}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 "Noto Sans TC","Microsoft JhengHei",system-ui,sans-serif}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
h1{font-size:17px;margin:0 12px 0 0}.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:var(--line);color:var(--ink)}
.badge.replay{background:#6b4fd8;color:#fff}.ctrl{display:flex;gap:8px;align-items:center;flex:1;min-width:260px}
input[type=range]{flex:1;min-width:120px}button,select,input,textarea{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:4px 8px}
button{cursor:pointer}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:14px;padding:14px 16px}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;min-width:0}
section h2{font-size:15px;margin:0 0 8px}section h2 small{color:var(--muted);font-weight:normal;margin-left:6px}
.lights{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.light{border:1px solid var(--line);border-radius:8px;padding:8px}.light .dot{width:12px;height:12px;border-radius:50%;display:inline-block;margin-right:6px;vertical-align:-1px}
.l0{background:var(--ok)}.l1{background:var(--care)}.l2{background:var(--warn)}.l3{background:var(--bad)}.l4{background:var(--na)}.l5,.l6{background:var(--nodata)}
.l7{background:var(--aq-g)}.l8{background:var(--aq-y)}.l9{background:var(--aq-o)}.l10{background:var(--aq-r)}.l11{background:var(--aq-p)}.l12{background:var(--aq-m)}
.spark{display:flex;height:10px;margin-top:6px;gap:0}.spark i{flex:1}
.light .cov{font-size:12px;margin-top:4px}
.list{max-height:460px;overflow:auto;display:flex;flex-direction:column;gap:8px}
.item{border:1px solid var(--line);border-radius:8px;padding:8px 10px;white-space:pre-wrap;word-break:break-word}
.meta{color:var(--muted);font-size:12px;margin-bottom:3px}table{width:100%;border-collapse:collapse;font-size:13px}
td,th{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;vertical-align:top}th{color:var(--muted);font-weight:600;position:sticky;top:0;background:var(--card)}
#tasks td:nth-child(2),#tasks td:nth-child(3),#tasks td:nth-child(4),#tasks td:nth-child(6){white-space:nowrap}
.p1{color:var(--bad);font-weight:700}.p2{color:var(--warn);font-weight:700}details summary{cursor:pointer;color:var(--accent)}
pre{white-space:pre-wrap;word-break:break-word;margin:4px 0;font-size:12px}.muted{color:var(--muted)}
form.rep{display:grid;grid-template-columns:110px 1fr;gap:4px 8px;margin-top:6px}
.wide{grid-column:1/-1}.trend-ctrl{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,460px),1fr));gap:12px}
.chart{border:1px solid var(--line);border-radius:8px;padding:8px 10px;position:relative;min-width:0}
.chart h3{font-size:13px;margin:0 0 4px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}.chart h3 button{margin-left:auto;font-size:12px;padding:2px 8px}
.legend{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12px;color:var(--muted);margin-bottom:2px}.legend i{display:inline-block;width:14px;height:2px;vertical-align:middle;margin-right:4px}
.chart svg{width:100%;height:auto;display:block;touch-action:none}.tip{position:absolute;pointer-events:none;background:var(--card);border:1px solid var(--line);border-radius:6px;padding:6px 8px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.15);white-space:nowrap;display:none;z-index:3}
.alert-now{border:2px solid var(--bad);border-radius:8px;padding:8px 10px;margin:0 0 10px;display:flex;flex-direction:column;gap:3px}
.alert-now b{color:var(--bad)}.btns{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px;white-space:normal}.btns button{font-size:12px;padding:3px 9px}
h3.sub{font-size:13px;margin:12px 0 6px}.warn{color:var(--bad);font-size:12px}tr.unassigned td{background:rgba(201,52,47,.08)}
.chk{display:flex;gap:6px;align-items:center}.rcard{font-size:12px;margin-top:4px;line-height:1.45}
.modal{position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:20}.modal[hidden]{display:none}
.modal .box{background:var(--card);color:var(--ink);border-radius:10px;padding:14px 16px;max-width:560px;width:calc(100% - 32px);max-height:90vh;overflow:auto}
.modal h3{margin:0 0 4px;font-size:15px}
@media (max-width:520px){main{grid-template-columns:1fr;padding:12px}header{padding:8px 12px}form.rep{grid-template-columns:1fr}}
</style>
</head>
<body>
<header>
  <h1>AIoT 決策儀表板</h1><span id="modeBadge" class="badge"></span>
  <div class="ctrl"><button id="play">播放</button><select id="speed"><option value="400">慢</option><option value="120" selected>中</option><option value="25">快</option></select>
  <input id="slider" type="range" min="0" value="0"><span id="clock" class="badge"></span></div>
  <select id="siteFilter"><option value="">全部場域</option></select>
  <button id="theme" title="切換深淺色">深/淺</button>
</header>
<main>
  <section class="wide"><h2>1 燈號總覽<small>5.6 最差項覆寫;觸發中告警;資料覆蓋率</small></h2><div id="alertsNow"></div><div id="lights" class="lights"></div>
    <p class="muted" style="font-size:12px;margin:8px 0 0">色條為過去 48 小時;灰色為無資料或不在資料期間。空品為環境部六色(綠、黃、橘、紅、紫、褐紅),其他場域為四級。燈號只對應既有等級,不新增數值。河川卡片分列 DO 預警與 RPI,兩者以相同評估時點為準。</p>
    <div id="paused1"></div></section>
  <section class="wide"><h2>8 趨勢圖<small>分析結果逐小時趨勢,只顯示目前時刻以前</small></h2>
    <div class="trend-ctrl"><span class="muted">期間</span><select id="trWin"><option value="168">近 7 天</option><option value="720">近 30 天</option><option value="0">全部</option></select>
    <span class="muted" style="font-size:12px">虛線為既有分級門檻;斷線為缺值;紅色叉號為被感測器規則排除的實測值;紅色三角為達量測上限的讀值(不畫進數列)。河川 DO 畫取位值。場域篩選與上方相同。</span></div>
    <div id="trends" class="charts"></div></section>
  <section class="wide"><h2>9 匯出<small>報告與資料下載,截至目前時刻</small></h2>
    <div class="trend-ctrl"><span class="muted">範圍</span><span id="exScope" class="badge"></span><span class="muted">期間</span>
    <select id="exWin"><option value="168">近 7 天</option><option value="720">近 30 天</option><option value="0" selected>全部</option></select></div>
    <div class="trend-ctrl"><button data-ex="report">下載分析報告(HTML,可列印成 PDF)</button><button data-ex="hourly">下載逐小時分析結果(CSV)</button>
    <button data-ex="decisions">下載決策與通知(CSV)</button><button data-ex="tasks">下載處理任務(CSV)</button><button data-ex="json">下載完整紀錄(JSON)</button></div>
    <p class="muted" style="font-size:12px;margin:0">範圍依上方場域篩選;只匯出目前時刻以前的資料。檔名格式:場域代碼_資料起日-資料迄日_內容_批號_產生時間。CSV 為 UTF-8(含 BOM),可直接用 Excel 開啟。報告與檔案不含人名、金鑰與操作備註。</p></section>
  <section><h2>2 決策與通知<small>10.5 固定五段樣板;控制類卡片附一鍵回報</small></h2><div id="decisions" class="list"></div>
    <h3 class="sub">告警紀錄</h3><div class="trend-ctrl"><select id="alStatus"><option value="">全部狀態</option><option>觸發中</option><option>已解除</option><option>已作廢</option></select>
    <input id="alFrom" placeholder="起日 2026-01-01" size="12"><input id="alTo" placeholder="迄日" size="12"></div><div id="alertLog" class="list"></div></section>
  <section><h2>3 處理任務<small>優先級與 VED;回填、標記完成、不需處理</small></h2><div class="list"><table><thead><tr><th>任務</th><th>場域</th><th>類型</th><th>優先</th><th>VED 與現象</th><th>派給與狀態</th></tr></thead><tbody id="tasks"></tbody></table></div></section>
  <section><h2>4 每日自檢<small>14.3 九項;待確認參數及受影響功能</small></h2><div id="selfcheck" class="list"></div><div id="paused4"></div></section>
  <section><h2>5 待回報清單<small>10.9 回報單,與第 2 塊卡片共用</small></h2><div id="pending" class="list"></div></section>
  <section><h2>6 SCADA 指令預覽<small>只顯示,不送出,不連線</small></h2><div id="scada" class="list"></div></section>
  <section class="wide"><h2>7 上傳資料<small>3.8.2 選檔、預覽、確認匯入;3.8.7 替換與撤回</small></h2><div id="upload"></div></section>
  <section class="wide"><h2>10 資料來源<small>3.8.3 場域判斷、3.8.4 場域更正、互比配對</small></h2><div id="sources"></div></section>
</main>
<div id="modal" class="modal" hidden><div class="box" id="modalBody"></div></div>
<script id="data" type="application/json">__DATA__</script>
<script>
const LIVE=__LIVE__;const D=JSON.parse(document.getElementById('data').textContent);
const LN=['正常','注意','警告','危險','無法判斷','不在期間','無資料','綠燈','黃燈','橘燈','紅燈','紫燈','褐紅燈'];
const $=id=>document.getElementById(id);const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const siteName=Object.fromEntries(D.sites.map(s=>[s.id,s.name]));siteName['全域']='全域';
$('modeBadge').textContent=D.mode==='replay'?'回放示範 mode=replay':'live';if(D.mode==='replay')$('modeBadge').classList.add('replay');
// ---- 共用:寫入入口只有六項,只在本地伺服器
const post=async(path,body)=>{try{const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});return await r.json()}catch(e){return {accepted:false,error:'無法連線到本地伺服器'}}};
const nowLocal=()=>{const n=new Date(),p=v=>String(v).padStart(2,'0');return `${n.getFullYear()}-${p(n.getMonth()+1)}-${p(n.getDate())} ${p(n.getHours())}:${p(n.getMinutes())}:00`};
function modal(html){$('modalBody').innerHTML=html;$('modal').hidden=false}
function closeModal(){$('modal').hidden=true;$('modalBody').innerHTML=''}
$('modal').onclick=e=>{if(e.target.id==='modal')closeModal()};
const needLive=()=>{if(!LIVE){alert('此檔案為唯讀匯出;請使用本地伺服器(python -m agent serve)。');return false}return true};
const toB64=async file=>{const buf=new Uint8Array(await file.arrayBuffer());let bin='';for(let i=0;i<buf.length;i+=32768)bin+=String.fromCharCode.apply(null,buf.subarray(i,i+32768));return btoa(bin)};
const ADV={'是':'已照建議執行','部分':'部分執行','否':'執行其他動作','未執行':'未執行'};
const DEC=Object.fromEntries(D.decisions.map(d=>[d.id,d])),TASK=Object.fromEntries(D.tasks.map(t=>[t.id,t]));
const notesOf=ref=>{const n=(D.local_notes||{})[ref]||[];return n.length?`<div class="muted">備註:${n.map(x=>`${esc(x.time.slice(0,16))} ${esc(x.action)}:${esc(x.note)}`).join(';')}</div>`:''};
const LC={'正常':0,'注意':1,'警告':2,'危險':3};
// ---- 10.9 回報單(第 2 塊卡片與第 5 塊共用)
function reportForm(d,adv){const pre=adv||'';const RO=!LIVE||D.mode==='replay';
modal(`<h3>執行回報 ${esc(d.id)}</h3><div class="meta">${esc(d.time)} · ${esc(siteName[d.site])} · ${esc(d.lid)}</div>
<form id="repForm" class="rep"><label>as_advised</label><select name="as_advised"><option value="">請選擇</option>${Object.entries(ADV).map(([k,v])=>`<option value="${k}"${k===pre?' selected':''}>${k}(${v})</option>`).join('')}</select>
<label>executor</label><input name="executor" placeholder="由回報者填寫">
<label>executed_at</label><input name="executed_at" value="${pre&&pre!=='未執行'?nowLocal():''}" placeholder="2026-07-20 05:30:00">
<label></label><label class="chk"><input type="checkbox" name="confirm_at"> 已確認為實際執行時間</label>
<label>action_taken</label><input name="action_taken" value="${esc(d.advice||'')}">
<label>level_taken</label><input name="level_taken">
<span></span><div class="btns"><button type="submit"${RO?' disabled title="回放示範不接受回報"':''}>送出回報</button><button type="button" id="repCancel">${RO?'關閉':'取消'}</button></div></form>
${RO?'<p class="muted" style="font-size:12px"><b>回放示範:只供檢視回報單欄位,無法送出(第 16 節規則 4)。實際回報請用本機 python -m agent serve。</b></p>':''}<p class="muted" style="font-size:12px">只寫入 execution_report;execution_evidence 由系統依回報內容產生。「未執行」不需填執行時間。</p>`);
$('repCancel').onclick=closeModal;const f=$('repForm');
f.onsubmit=async e=>{e.preventDefault();if(RO)return;const a=f.as_advised.value;
if(!a){alert('請選擇 as_advised');return}if(!f.executor.value.trim()){alert('executor 須由回報者填寫');return}
const body={decision_id:d.id,as_advised:a,executor:f.executor.value.trim()};
if(a!=='未執行'){if(!f.executed_at.value.trim()||!f.confirm_at.checked){alert('請確認或修改為實際執行時間後再送出');return}
body.executed_at=f.executed_at.value.trim();if(f.action_taken.value.trim())body.action_taken=f.action_taken.value.trim();if(f.level_taken.value.trim())body.level_taken=f.level_taken.value.trim()}
const j=await post('/api/report',body);
alert(j.accepted?`已接受,狀態 ${j.status}`:`被拒絕:${j.error||j.note||('10.7 規則 '+(j.failed_rules||[]).join('、'))}`);if(j.accepted)location.reload()}}
// ---- 第 3 塊任務操作
function taskForm(t,op){if(!needLive())return;
const flds=t.required.map(x=>`<label>${esc(x.label)}${x.filled?'(已填)':''}</label><input name="f_${esc(x.k)}">`).join('');let body='';
if(op==='backfill')body=flds+'<label>設備或感測器編號</label><input name="f_device_id">';
if(op==='complete')body=`<label>實際完成時間</label><input name="completed_at" value="${nowLocal()}"><label></label><label class="chk"><input type="checkbox" name="confirmed"> 已確認為實際維護完成時間</label>`+flds;
if(op==='dismiss')body=`<label>原因</label><input name="reason"><label>角色</label><select name="role"><option value="">請選擇</option><option>場域主管</option><option>資料管理者</option></select><label></label><span class="muted" style="font-size:12px">角色僅供展示,本系統不設帳號與權限;P1 任務只能由場域主管結案。人工結案記為無法驗證,不進入 L1。</span>`;
const T={backfill:'回填',complete:'標記完成',dismiss:'標為不需處理'}[op];
modal(`<h3>${T} ${esc(t.id)}</h3><div class="meta">${esc(siteName[t.site]||t.site)} · ${esc(t.type)}(${esc(t.category)}) · ${esc(t.priority)}</div><form id="tkForm" class="rep">${body}<label>操作者</label><input name="operator" placeholder="只寫入本機操作紀錄"><span></span><div class="btns"><button type="submit">送出</button><button type="button" id="tkCancel">取消</button></div></form>${op==='complete'?'<p class="muted" style="font-size:12px">13.7 的觀察期自實際完成時間起算。</p>':''}`);
$('tkCancel').onclick=closeModal;const f=$('tkForm');
f.onsubmit=async e=>{e.preventDefault();const fields={};[...f.elements].forEach(x=>{if(x.name&&x.name.startsWith('f_')&&x.value.trim())fields[x.name.slice(2)]=x.value.trim()});
const b={op,task_id:t.id,fields,operator:f.operator.value.trim()};
if(op==='complete'){if(!f.completed_at.value.trim()||!f.confirmed.checked){alert('請確認或修改實際維護完成時間後再送出');return}b.completed_at=f.completed_at.value.trim();b.confirmed=true}
if(op==='dismiss'){if(!f.reason.value.trim()||!f.role.value||!b.operator){alert('請填寫原因、角色與操作者');return}b.reason=f.reason.value.trim();b.role=f.role.value}
const j=await post('/api/task',b);if(!j.accepted){alert('未接受:'+(j.error||''));return}alert(`已接受,狀態 ${j.status}`);location.reload()}}
// ---- 第 7 塊上傳資料
function renderUpload(){const el=$('upload');
if(!LIVE){el.innerHTML='<p class="muted">請使用本地伺服器(python -m agent serve);命令列另有 python -m agent import。</p>';return}
const ss=D.store_sites||[];
el.innerHTML=`<form id="upForm" class="rep"><label>檔案</label><input type="file" name="file" accept=".csv,.txt,.tsv">
<label>場域</label><select name="site"><option value="">依 3.8.3 自動判斷</option>${ss.map(s=>`<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('')}</select>
<label>操作者</label><input name="operator" placeholder="只寫入本機操作紀錄"><label>備註(選填)</label><input name="note" placeholder="資料更新的原因,不填也能送出">
<span></span><div class="btns"><button type="button" id="upPrev">預覽</button><button type="button" id="upConf" disabled>確認匯入</button></div></form>
<p class="muted" style="font-size:12px">接受 UTF-16 Tab 分隔(銘祥原格式)或 UTF-8 逗號 CSV。按「確認匯入」前不寫入任何資料;資料併入場域後與其他資料一起呈現在第 1 至 4、8、9 塊,不另產生報告。</p>
<div id="upMsg"></div><h3 class="sub">歷次上傳</h3><div class="trend-ctrl"><span class="muted">狀態</span><select id="bStatus"><option value="">全部</option><option value="active">有效</option><option value="withdrawn">已撤回</option><option value="replaced">已被取代</option></select></div><div id="bList" class="list"></div>`;
const f=$('upForm');let b64=null;f.file.onchange=f.site.onchange=()=>{$('upConf').disabled=true;b64=null};
$('upPrev').onclick=async()=>{const file=f.file.files[0];if(!file){alert('請選擇檔案');return}$('upMsg').innerHTML='<p class="muted">預覽中…</p>';b64=await toB64(file);
const j=await post('/api/upload/preview',{filename:file.name,site:f.site.value,content_b64:b64});
if(!j.accepted){$('upMsg').innerHTML=`<p class="p1">拒收:${esc(j.error)}</p>`;b64=null;return}
const i=j.info;$('upMsg').innerHTML=`<div class="item">預覽(尚未寫入):歸屬 ${esc(i.site_label)}(${esc(i.basis)})${i.type_warning?`<br><b class="p1">${esc(i.type_warning)}</b>`:''}<br>資料期間 ${esc(i.data_start)} 至 ${esc(i.data_end)};${esc(i.rows)} 小時,應有 ${esc(i.expected_hours)} 小時,缺 ${esc(i.missing_hours)} 小時<br>與既有資料重疊 ${esc(i.overlap_hours)} 小時、衝突 ${esc(i.conflict_cells)} 格、重複 ${esc(i.duplicate_hours)} 小時、格式錯誤 ${esc(i.format_error_rows)} 列${(i.unknown_headers||[]).length?`<br>未登記欄位(保留不判斷):${esc(i.unknown_headers.join('、'))}`:''}</div>`;
$('upConf').disabled=false};
$('upConf').onclick=async()=>{const file=f.file.files[0];if(!file||!b64){alert('請先預覽');return}
const j=await post('/api/upload/confirm',{filename:file.name,site:f.site.value,content_b64:b64,operator:f.operator.value,note:f.note.value});
if(!j.accepted){$('upMsg').innerHTML=`<p class="p1">拒收:${esc(j.error)}</p>`;return}alert('已匯入');location.reload()};
const SL={active:'有效',withdrawn:'已撤回',replaced:'已被取代'};
const bl=()=>{const st=$('bStatus').value;const rows=(D.batches||[]).filter(b=>!st||b.status===st).slice().reverse();
$('bList').innerHTML=rows.length?`<table><thead><tr><th>上傳編號</th><th>檔名</th><th>上傳時間</th><th>歸屬場域</th><th>品質摘要</th><th>狀態</th><th></th></tr></thead><tbody>${rows.map(b=>{const m=b.summary||{};
return `<tr><td>${esc(b.batch_id)}</td><td>${esc(b.filename)}</td><td>${esc(b.uploaded_at)}</td><td>${esc(b.site_label||'')}</td><td>${m.rows!=null?`${esc(m.data_start)} 至 ${esc(m.data_end)},${esc(m.rows)} 小時,缺 ${esc(m.missing_hours)} 小時`:'—'}</td><td>${esc(SL[b.status]||b.status)}${b.replaced_by?`(由 ${esc(b.replaced_by)} 取代)`:''}${notesOf(b.batch_id)}</td><td>${b.status==='active'?`<button data-brep="${esc(b.batch_id)}">替換</button> <button data-bwd="${esc(b.batch_id)}">撤回</button>`:''}</td></tr>`}).join('')}</tbody></table>`:'<p class="muted">沒有符合的上傳批次。</p>'};
$('bStatus').onchange=bl;bl()}
function batchForm(id,op){if(!needLive())return;
modal(`<h3>${op==='replace'?'替換':'撤回'}上傳批次 ${esc(id)}</h3><p class="muted" style="font-size:12px">${op==='replace'?'新檔須為同一場域且期間與原批次重疊;新舊資料不同的小時依 3.8.5 重新比對,不同者標記作廢。':'撤回後此批次的資料不再參與分析,依此批次產生的決策與處理任務標記作廢(3.8.7)。'}</p>
<form id="bForm" class="rep">${op==='replace'?'<label>新檔案</label><input type="file" name="file" accept=".csv,.txt,.tsv">':''}<label>操作者</label><input name="operator" placeholder="只寫入本機操作紀錄"><label>備註(選填)</label><input name="note"><span></span><div class="btns"><button type="submit">確認${op==='replace'?'替換':'撤回'}</button><button type="button" id="bCancel">取消</button></div></form>`);
$('bCancel').onclick=closeModal;const f=$('bForm');
f.onsubmit=async e=>{e.preventDefault();const b={op,batch_id:id,operator:f.operator.value,note:f.note.value};
if(op==='replace'){const file=f.file.files[0];if(!file){alert('請選擇新檔案');return}b.filename=file.name;b.content_b64=await toB64(file)}
const j=await post('/api/batch',b);if(!j.accepted){alert('未接受:'+(j.error||''));return}alert(`已完成;作廢決策 ${j.voided_decisions??j.voided??0} 筆`);location.reload()}}
// ---- 第 10 塊資料來源與互比配對
function renderSources(){const el=$('sources');const rows=D.sources;
if(!rows){el.innerHTML='<p class="muted">此檔案未附資料來源登錄表。</p>';return}
const ss=D.store_sites||[];
let h=`<p class="muted" style="font-size:12px">資料庫連線字串 AGENT_DB_DSN:${esc(D.db_status)}。${LIVE?'更改場域後按「更正」;選擇類型不符的場域時同格顯示缺少的必要欄位。':'唯讀匯出只顯示目前的對應,不能更改。'}</p>
<div class="list"><table><thead><tr><th>資料來源</th><th>入口</th><th>期間與筆數</th><th>判斷依據</th><th>場域</th></tr></thead><tbody>`;
rows.forEach(r=>{const un=!r.site;
const cell=LIVE?`<select data-src="${esc(r.source_id)}">${un?'<option value="" selected>(未歸屬)</option>':''}${ss.map(s=>`<option value="${esc(s.id)}"${s.id===r.site?' selected':''}>${esc(s.name)}</option>`).join('')}<option value="__new">新增場域</option></select><div class="warn" id="w_${esc(r.source_id)}">${r.site&&r.warn[r.site]?esc(r.warn[r.site]):''}</div><button data-reassign="${esc(r.source_id)}" hidden>更正</button>`:esc(r.site_label);
h+=`<tr class="${un?'unassigned':''}"><td>${esc(r.name)}<div class="muted">${esc(r.source_id)} · ${esc(r.status)}</div></td><td>${esc(r.entry)}${r.entry==='資料庫'?`<div class="muted">連線 ${esc(D.db_status)}${r.unused_ratio!=null?`;依 db_hourly_rule 未採用 ${(r.unused_ratio*100).toFixed(1)}%`:''}</div>`:''}</td><td>${esc(r.period)}<div class="muted">${esc(r.hours)} 小時</div></td><td>${esc(r.basis||'')}</td><td>${un?`<b class="p1">${esc(r.site_label)}</b><br>`:''}${cell}${notesOf(r.source_id)}</td></tr>`;
if(r.corrections&&r.corrections.length)h+=`<tr><td colspan="5"><details><summary>資料庫更正紀錄 ${r.corrections.length} 筆</summary><table><thead><tr><th>時間</th><th>欄位</th><th>原值</th><th>新值</th><th>更正時間</th></tr></thead><tbody>${r.corrections.map(c=>`<tr><td>${esc(c.t)}</td><td>${esc(c.field)}</td><td>${esc(c.old)}</td><td>${esc(c.new)}</td><td>${esc(c.changed_at)}</td></tr>`).join('')}</tbody></table>${LIVE?`<button data-note="${esc(r.source_id)}">補填備註</button>`:''}</details></td></tr>`});
h+='</tbody></table></div><h3 class="sub">互比配對</h3><div id="peer"></div>';el.innerHTML=h;renderPeer()}
function renderPeer(){const el=$('peer');const ss=D.store_sites||[];const byT={};ss.forEach(s=>(byT[s.type]=byT[s.type]||[]).push(s));
const multi=ss.filter(s=>byT[s.type].length>1),pairs=D.peer_pairs||[],nm=id=>(ss.find(s=>s.id===id)||{}).name||id;
let h=pairs.length?`<ul>${pairs.map(([a,b])=>`<li>${esc(nm(a))} 與 ${esc(nm(b))}${LIVE?` <button data-peerdel="${esc(a)}|${esc(b)}">刪除</button>`:''}</li>`).join('')}</ul>`:'<p class="muted">尚未選擇互比配對;未選擇時不執行互比(3.4 規則 9)。</p>';
if(!multi.length)h+='<p class="muted">同類型只有一個場域,不顯示互比選單。</p>';
else if(LIVE)h+=`<div class="trend-ctrl"><select id="pA"><option value="">選擇場域</option>${multi.map(s=>`<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('')}</select><select id="pB" hidden></select><input id="pOp" placeholder="操作者"><input id="pNote" placeholder="備註(選填)"><button id="pAdd" disabled>新增配對</button></div><p class="muted" style="font-size:12px">第二個選單只列同類型場域,不提供跨類型選擇。刪除配對時保留該配對的歷史比較紀錄。</p>`;
el.innerHTML=h;
if(LIVE&&multi.length){$('pA').onchange=()=>{const a=ss.find(s=>s.id===$('pA').value),B=$('pB');if(!a){B.hidden=true;$('pAdd').disabled=true;return}
B.innerHTML=byT[a.type].filter(s=>s.id!==a.id).map(s=>`<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('');B.hidden=false;$('pAdd').disabled=false};
$('pAdd').onclick=async()=>{const j=await post('/api/peer',{a:$('pA').value,b:$('pB').value,operator:$('pOp').value,note:$('pNote').value});if(!j.accepted){alert('未接受:'+(j.error||''));return}location.reload()}}}
function simpleForm(title,hint,fieldsHTML,onok){modal(`<h3>${title}</h3>${hint?`<p class="muted" style="font-size:12px">${hint}</p>`:''}<form id="sForm" class="rep">${fieldsHTML}<label>操作者</label><input name="operator" placeholder="只寫入本機操作紀錄"><span></span><div class="btns"><button type="submit">確認</button><button type="button" id="sCancel">取消</button></div></form>`);
$('sCancel').onclick=closeModal;const f=$('sForm');f.onsubmit=async e=>{e.preventDefault();await onok(f)}}
document.addEventListener('change',e=>{const s=e.target.closest('select[data-src]');if(!s)return;const id=s.dataset.src,r=D.sources.find(x=>x.source_id===id),btn=document.querySelector(`[data-reassign="${id}"]`),w=$('w_'+id);
if(s.value==='__new'){alert('新增場域請以 python -m agent setup 第 1 步登記(11.1),登記完成後再於此更正。');s.value=r.site||'';w.textContent='';btn.hidden=true;return}
w.textContent=(r.warn||{})[s.value]||'';btn.hidden=!s.value||s.value===r.site});
document.addEventListener('click',async e=>{const b=e.target.closest('button');if(!b)return;const ds=b.dataset;
if(ds.rep)return reportForm(DEC[ds.rep],ds.adv);
if(ds.repopen)return reportForm(DEC[ds.repopen],'');
if(ds.tk)return taskForm(TASK[ds.tk],ds.op);
if(ds.brep)return batchForm(ds.brep,'replace');
if(ds.bwd)return batchForm(ds.bwd,'withdraw');
if(ds.reassign){if(!needLive())return;const id=ds.reassign,site=document.querySelector(`select[data-src="${id}"]`).value;
return simpleForm(`更正場域 ${esc(id)}`,'更正後依 3.8.4 重新處理;依原場域產生的決策與處理任務標記作廢。','<label>備註(選填)</label><input name="note">',async f=>{const j=await post('/api/source',{source_id:id,site,operator:f.operator.value,note:f.note.value});if(!j.accepted){alert('未接受:'+(j.error||''));return}alert(`已更正;作廢決策 ${j.voided_decisions||0} 筆、任務 ${j.voided_tasks||0} 則`);location.reload()})}
if(ds.note){if(!needLive())return;const id=ds.note;return simpleForm(`補填備註 ${esc(id)}`,'備註只寫入本機操作紀錄,不出現在報告與匯出檔。','<label>備註</label><input name="note">',async f=>{const j=await post('/api/source',{op:'note',source_id:id,note:f.note.value,operator:f.operator.value});if(!j.accepted){alert('未接受:'+(j.error||''));return}location.reload()})}
if(ds.peerdel){if(!needLive())return;const [a,c]=ds.peerdel.split('|');if(!confirm('刪除此互比配對?歷史比較紀錄會保留。'))return;const j=await post('/api/peer',{op:'remove',a,b:c});if(!j.accepted){alert('未接受:'+(j.error||''));return}location.reload()}});
const pausedHTML=()=>(D.paused||[]).length?`<details><summary>功能暫停,參數待確認(${D.paused.length} 項參數)</summary><table><thead><tr><th>參數</th><th>受影響功能</th><th>狀態</th></tr></thead><tbody>${D.paused.map(p=>`<tr><td>${esc(p.param)}</td><td>${esc(p.functions.join('、')||'—')}</td><td>功能暫停,參數待確認</td></tr>`).join('')}</tbody></table></details>`:'<p class="muted" style="font-size:12px">沒有待確認參數。</p>';
$('paused1').innerHTML=pausedHTML();$('paused4').innerHTML='<h3 class="sub">待確認參數及受影響功能</h3>'+pausedHTML();
renderUpload();renderSources();
['alStatus','alFrom','alTo'].forEach(id=>$(id).addEventListener('input',()=>draw()));
if(LIVE)setInterval(()=>{if($('modal').hidden)location.reload()},300000);   // 儀表板開啟時自動更新
D.sites.forEach(s=>{const o=document.createElement('option');o.value=s.id;o.textContent=s.name;$('siteFilter').appendChild(o)});
const sl=$('slider');sl.max=D.hours.length-1;
try{const v=localStorage.getItem('dash_hour');if(v!==null&&+v<=sl.max)sl.value=v;else sl.value=D.mode==='replay'?0:sl.max}catch(e){sl.value=D.mode==='replay'?0:sl.max}
{const m=location.hash.match(/t=([0-9-]+)[T ]?([0-9]{2})?/);if(m){const key=m[1]+' '+(m[2]||'00')+':00';const i=D.hours.indexOf(key);if(i>=0)sl.value=i}}
try{const th=localStorage.getItem('dash_theme');if(th)document.documentElement.dataset.theme=th}catch(e){}
$('theme').onclick=()=>{const cur=document.documentElement.dataset.theme||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');const n=cur==='dark'?'light':'dark';document.documentElement.dataset.theme=n;try{localStorage.setItem('dash_theme',n)}catch(e){}};
let timer=null;$('play').onclick=()=>{if(timer){clearInterval(timer);timer=null;$('play').textContent='播放';return}
$('play').textContent='暫停';timer=setInterval(()=>{if(+sl.value>=+sl.max){clearInterval(timer);timer=null;$('play').textContent='播放';return}sl.value=+sl.value+1;draw()},+$('speed').value)};
$('speed').onchange=()=>{if(timer){$('play').click();$('play').click()}};
sl.oninput=draw;$('siteFilter').onchange=draw;$('trWin').onchange=draw;let rsz;addEventListener('resize',()=>{clearTimeout(rsz);rsz=setTimeout(draw,150)});
// ---- 8 趨勢圖(SVG)----
let TW=760;const LIGHTC={'--card':'#ffffff','--ink':'#1b2430','--muted':'#5b6675','--grid':'#e2e6eb','--s1':'#2a78d6','--s2':'#eb6834','--s3':'#1baf7a','--raw':'#8b94a1','--flag':'#c9342f'};
const TC=['--s1','--s2','--s3'],TH=220,ML=48,MR=12,MT=12,MB=26,TR=D.trends||{};let TCTX=[];
function niceTicks(lo,hi,n=5){const sp=(hi-lo)/n,p=Math.pow(10,Math.floor(Math.log10(sp))),m=sp/p,st=(m<1.5?1:m<3?2:m<7?5:10)*p;const out=[];for(let v=Math.ceil(lo/st)*st;v<=hi+1e-9;v+=st)out.push(+v.toFixed(6));return out}
function chartSVG(c,i0,i1,resolve,title){
const col=v=>resolve?LIGHTC[v]:`var(${v})`;   // 匯出(下載 SVG、報告)一律用淺色配色
let lo=Infinity,hi=-Infinity;c.series.forEach(s=>{for(let i=i0;i<=i1;i++)for(const v of [s.values[i],s.flagged?s.flagged[i]:null,s.upper?s.upper[i]:null])if(v!=null){if(v<lo)lo=v;if(v>hi)hi=v}});
if(lo===Infinity)return null;if(lo===hi){lo-=1;hi+=1}
const pad=(hi-lo)*.08;let y0=lo-pad,y1=hi+pad;if(lo>=0&&y0<0)y0=0;
const X=i=>ML+(i1===i0?0:(i-i0)/(i1-i0))*(TW-ML-MR),Y=v=>MT+(1-(v-y0)/(y1-y0))*(TH-MT-MB);
const top=title?22:0,f=n=>n.toFixed(1);let g='';
if(resolve)g+=`<rect x="0" y="${-top}" width="${TW}" height="${TH+top}" fill="${col('--card')}"/>`;
if(title)g+=`<text x="${ML}" y="-6" font-size="13" font-weight="600" fill="${col('--ink')}">${esc(title)}</text>`;
niceTicks(y0,y1).forEach(v=>{g+=`<line x1="${ML}" x2="${TW-MR}" y1="${f(Y(v))}" y2="${f(Y(v))}" stroke="${col('--grid')}" stroke-width="1"/><text x="${ML-6}" y="${f(Y(v)+4)}" font-size="11" text-anchor="end" fill="${col('--muted')}">${v}</text>`});
c.refs.filter(r=>r.v>y0&&r.v<y1).forEach(r=>{g+=`<line x1="${ML}" x2="${TW-MR}" y1="${f(Y(r.v))}" y2="${f(Y(r.v))}" stroke="${col('--muted')}" stroke-width="1" stroke-dasharray="5 4"/><text x="${TW-MR-2}" y="${f(Y(r.v)-3)}" font-size="10" text-anchor="end" fill="${col('--muted')}">${esc(r.label)}</text>`});
const n=i1-i0+1,k=Math.max(1,Math.ceil(n/1200));
c.series.forEach((s,si)=>{const color=s.raw?col('--raw'):col(TC[si%3]);let d='',pen=false,fl='';
for(let b=i0;b<=i1;b+=k){const e=Math.min(i1,b+k-1);let mn=null,mx=null,imn=b,imx=b,fv=null,fi=b;
for(let i=b;i<=e;i++){const v=s.values[i];if(v!=null){if(mn===null||v<mn){mn=v;imn=i}if(mx===null||v>mx){mx=v;imx=i}}const q=s.flagged?s.flagged[i]:null;if(q!=null&&fv===null){fv=q;fi=i}}
if(mn===null){pen=false}else{const pts=k===1?[[b,mn]]:(imn<=imx?[[imn,mn],[imx,mx]]:[[imx,mx],[imn,mn]]);pts.forEach(([i,v])=>{d+=`${pen?'L':'M'}${f(X(i))} ${f(Y(v))}`;pen=true})}
if(fv!==null){const x=X(fi),y=Y(fv);fl+=`<path d="M${f(x-3.5)} ${f(y-3.5)}L${f(x+3.5)} ${f(y+3.5)}M${f(x-3.5)} ${f(y+3.5)}L${f(x+3.5)} ${f(y-3.5)}" stroke="${col('--flag')}" stroke-width="1.6"/>`}}
if(n===1||!d.includes('L'))d.split('M').filter(Boolean).forEach(p=>{const[x,y]=p.split(' ');g+=`<circle cx="${x}" cy="${y}" r="2.5" fill="${color}"/>`});
g+=`<path d="${d}" fill="none" stroke="${color}" stroke-width="${s.raw?1.2:2}" stroke-linejoin="round" stroke-linecap="round"${s.raw?' stroke-dasharray="3 2"':''}/>`+fl;
if(s.upper){for(let b=i0;b<=i1;b+=k){let uv=null,ui=b;for(let j=b;j<=Math.min(i1,b+k-1);j++)if(s.upper[j]!=null){uv=s.upper[j];ui=j;break}
if(uv!=null){const x=X(ui),y=Y(uv);g+=`<path d="M${f(x)} ${f(y-5)}L${f(x+4.5)} ${f(y+3)}L${f(x-4.5)} ${f(y+3)}Z" fill="none" stroke="${col('--flag')}" stroke-width="1.4"/>`}}}});
g+=`<line x1="${ML}" x2="${TW-MR}" y1="${TH-MB}" y2="${TH-MB}" stroke="${col('--muted')}" stroke-width="1"/>`;
const span=n<=48;for(let j=0;j<=4;j++){const i=Math.round(i0+(i1-i0)*j/4),hs=D.hours[i]||'';g+=`<text x="${f(X(i))}" y="${TH-8}" font-size="11" text-anchor="${j===0?'start':j===4?'end':'middle'}" fill="${col('--muted')}">${span?hs.slice(5,16).replace('-','/'):hs.slice(5,10).replace('-','/')}</text>`}
if(!resolve)g+=`<line class="xh" x1="0" x2="0" y1="${MT}" y2="${TH-MB}" stroke="${col('--ink')}" stroke-width="1" visibility="hidden"/><rect class="hit" x="${ML}" y="${MT}" width="${TW-ML-MR}" height="${TH-MT-MB}" fill="transparent"/>`;
return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 ${-top} ${TW} ${TH+top}" font-family="Noto Sans TC, Microsoft JhengHei, sans-serif" role="img" aria-label="${esc(title||c.title)} 趨勢圖">${g}</svg>`}
function drawTrends(h,site){const win=+$('trWin').value;const i1=h,i0=win?Math.max(0,h-win+1):0;TCTX=[];let html='';
D.sites.filter(s=>!site||s.id===site).forEach(s=>(TR[s.id]||[]).forEach(c=>{const svg=chartSVG(c,i0,i1,false)?'<div class="svgbox"></div>':null;if(!svg&&!site)return;const idx=TCTX.length;TCTX.push({c,s,i0,i1,tw:760});
const leg=c.series.map((x,si)=>`<span><i style="background:var(${x.raw?'--raw':TC[si%3]})"></i>${esc(x.name)}</span>`).join('')+(c.series.some(x=>x.flagged&&x.flagged.slice(i0,i1+1).some(v=>v!=null))?'<span><b style="color:var(--flag)">×</b> 被旗標排除</span>':'')+(c.series.some(x=>x.upper&&x.upper.slice(i0,i1+1).some(v=>v!=null))?'<span><b style="color:var(--flag)">△</b> 達量測上限(≥上限值)</span>':'');
html+=`<div class="chart" data-i="${idx}"><h3>${esc(s.name)} · ${esc(c.title)}${c.unit?`<span class="muted" style="font-weight:normal">(${esc(c.unit)})</span>`:''}${svg?`<button data-dl="${idx}">下載 SVG</button>`:''}</h3><div class="legend">${leg}</div>${svg||'<p class="muted">此期間沒有可畫的資料。</p>'}<div class="tip"></div></div>`}));
$('trends').innerHTML=html||'<p class="muted">此期間沒有任何場域有資料。</p>';
document.querySelectorAll('#trends .chart').forEach(el=>{const ctx=TCTX[+el.dataset.i],box=el.querySelector('.svgbox');if(!box)return;
ctx.tw=Math.max(300,el.clientWidth-22);TW=ctx.tw;box.innerHTML=chartSVG(ctx.c,ctx.i0,ctx.i1,false);const svg=box.querySelector('svg');const hit=svg.querySelector('.hit'),xh=svg.querySelector('.xh'),tip=el.querySelector('.tip');
const move=ev=>{const W=ctx.tw,r=svg.getBoundingClientRect(),sx=(ev.clientX-r.left)/r.width*W;let i=Math.round(ctx.i0+(sx-ML)/(W-ML-MR)*(ctx.i1-ctx.i0));i=Math.max(ctx.i0,Math.min(ctx.i1,i));
const x=ML+(ctx.i1===ctx.i0?0:(i-ctx.i0)/(ctx.i1-ctx.i0))*(W-ML-MR);xh.setAttribute('x1',x);xh.setAttribute('x2',x);xh.setAttribute('visibility','visible');
const rows=ctx.c.series.map(s=>{const v=s.values[i],q=s.flagged?s.flagged[i]:null,u=s.upper?s.upper[i]:null;return `${esc(s.name)}:${v==null?(q!=null?`被旗標排除(實測 ${q})`:(u!=null?`≥${u}(達量測上限)`:'缺值')):v}`}).join('<br>');
const rv=ctx.c.rounded&&(D.river&&D.river[ctx.s.id]||[])[i];
tip.innerHTML=`<b>${esc(D.hours[i])}</b><br>${rows}${rv?`<br>原始 DO:${rv.raw??'缺測'}(${esc(rv.q)})`:''}`;tip.style.display='block';const er=el.getBoundingClientRect(),tw=tip.offsetWidth;let lx=ev.clientX-er.left+12;if(lx+tw>er.width)lx=ev.clientX-er.left-tw-12;tip.style.left=Math.max(0,lx)+'px';tip.style.top=(ev.clientY-er.top+12)+'px'};
hit.addEventListener('pointermove',move);hit.addEventListener('pointerleave',()=>{xh.setAttribute('visibility','hidden');tip.style.display='none'})});
document.querySelectorAll('#trends [data-dl]').forEach(b=>b.onclick=()=>{const ctx=TCTX[+b.dataset.dl],{c,s,i0,i1}=ctx;TW=760;
const svg=chartSVG(c,i0,i1,true,`${s.name} · ${c.title}${c.unit?'('+c.unit+')':''} · ${D.hours[i0]} 至 ${D.hours[i1]}`);
const ymd=x=>(x||'').slice(0,10).replace(/-/g,''),now=new Date(),p=v=>String(v).padStart(2,'0');
const batch=batchId();
const name=`${s.id}_${ymd(D.hours[i0])}-${ymd(D.hours[i1])}_${c.key}-trend_${batch}_${now.getFullYear()}${p(now.getMonth()+1)}${p(now.getDate())}-${p(now.getHours())}${p(now.getMinutes())}.svg`;
const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['<?xml version="1.0" encoding="UTF-8"?>\n'+svg],{type:'image/svg+xml'}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)})}
// ---- 9 匯出 ----
const EM=D.export_meta||{sites:{},item_names:{},forecast:{}};
const pad2=v=>String(v).padStart(2,'0');
function stamp(){const n=new Date();return `${n.getFullYear()}${pad2(n.getMonth()+1)}${pad2(n.getDate())}-${pad2(n.getHours())}${pad2(n.getMinutes())}`}
function batchId(){return D.mode==='replay'?'replay':'live'}
function exRange(){const h=+sl.value,site=$('siteFilter').value,ids=D.sites.filter(s=>!site||s.id===site).map(s=>s.id),win=+$('exWin').value;
let first=h;ids.forEach(id=>{const L=D.lights[id];for(let i=0;i<=h;i++)if(L[i]!==5){if(i<first)first=i;break}});
const i0=win?Math.max(first,h-win+1):first;return {h,i0,i1:h,ids,site}}
function exName(r,content,ext){const ymd=x=>(x||'').slice(0,10).replace(/-/g,'');return `${r.site||'all'}_${ymd(D.hours[r.i0])}-${ymd(D.hours[r.i1])}_${content}_${batchId()}_${stamp()}.${ext}`}
function download(name,text,type){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1500)}
const cq=v=>{v=v==null?'':String(v);return /[",\n\r]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v};
const toCSV=rows=>'﻿'+rows.map(r=>r.map(cq).join(',')).join('\r\n')+'\r\n';
function itemKeys(id){const out=[];(D.trends[id]||[]).forEach(c=>c.series.forEach(s=>{if(!s.raw)out.push(s)}));return out}
function exHourly(r){const keys=[];r.ids.forEach(id=>itemKeys(id).forEach(s=>{const k=(D.trends[id].find(c=>c.series.includes(s)).title)+'|'+s.name;if(!keys.includes(k))keys.push(k)}));
const head=['時間','場域代碼','場域','燈號','決定燈號的單項'];keys.forEach(k=>{const[t,n]=k.split('|');const nm=n===t?n:`${t} ${n}`;head.push(nm,nm+'(被旗標排除的實測值)')});head.push('Fallback');const rows=[head];
r.ids.forEach(id=>{const cs=D.trends[id]||[];for(let i=r.i0;i<=r.i1;i++){const c=D.lights[id][i];if(c===5)continue;const w=(D.worst[id]||[])[i];
const row=[D.hours[i],id,siteName[id],LN[c],w?(EM.item_names[w]||w):''];keys.forEach(k=>{const[t,n]=k.split('|');const ch=cs.find(x=>x.title===t);const s=ch&&ch.series.find(x=>!x.raw&&x.name===n);row.push(s?s.values[i]:'',s&&s.flagged?s.flagged[i]:'')});
row.push(D.fallbacks[id][i]||'');rows.push(row)}});return toCSV(rows)}
function exDecisions(r){const now=D.hours[r.i1],from=D.hours[r.i0];const rows=[['決策編號','時間','場域','動作庫編號','何時做','執行模式','風險','需人工確認','當時燈號','狀態','驗證','通知全文']];
D.decisions.filter(d=>d.time>=from&&d.time<=now&&r.ids.includes(d.site)).forEach(d=>rows.push([d.id,d.time,siteName[d.site],d.lid,d.when,d.mode,d.risk,d.confirm?'是':'否',d.light,d.status,(d.verification||{}).result||'',d.text]));
D.notes.filter(n=>n.time>=from&&n.time<=now&&(r.ids.includes(n.site)||n.site==='全域')).forEach(n=>rows.push(['',n.time,siteName[n.site]||n.site,'',n.when||'','','','','',n.type,'',n.text]));
rows.splice(1,rows.length-1,...rows.slice(1).sort((a,b)=>a[1]<b[1]?-1:1));return toCSV(rows)}
function exTasks(r){const now=D.hours[r.i1],from=D.hours[r.i0];const rows=[['任務編號','開啟時間','場域','類型','優先級','重要度','嚴重度','備品與 VED','派給','現象','觸發規則']];
D.tasks.filter(t=>t.opened>=from&&t.opened<=now&&r.ids.includes(t.site)).forEach(t=>rows.push([t.id,t.opened,siteName[t.site],t.type,t.priority,t.crit,t.sev,t.ved,t.role,t.phen,t.rules.join('、')]));return toCSV(rows)}
function exJSON(r){const now=D.hours[r.i1],from=D.hours[r.i0];return JSON.stringify({generated_at:new Date().toISOString(),spec_version:EM.spec_version,mode:D.mode,batch:batchId(),
alerts:(D.alerts||[]).filter(a=>a.first_time.slice(0,16)>=from&&a.first_time.slice(0,16)<=now&&r.ids.includes(a.site)),
period:{from,to:now},sites:r.ids.map(id=>({id,name:siteName[id],...(EM.sites[id]||{})})),
decisions:D.decisions.filter(d=>d.time>=from&&d.time<=now&&r.ids.includes(d.site)),tasks:D.tasks.filter(t=>t.opened>=from&&t.opened<=now&&r.ids.includes(t.site)),
selfchecks:D.selfchecks.filter(s=>s.time>=from&&s.time<=now),notes:D.notes.filter(n=>n.time>=from&&n.time<=now&&(r.ids.includes(n.site)||n.site==='全域'))},null,1)}
function exReport(r){const now=D.hours[r.i1],from=D.hours[r.i0],e=esc;let body='';const day=D.hours[Math.max(r.i0,r.i1-23)];
const typeOf=id=>(EM.sites[id]||{}).type;
// 現在
body+='<h2>1 現在發生什麼事</h2><table><thead><tr><th>場域</th><th>燈號</th><th>決定燈號的單項</th><th>各主指標數值</th></tr></thead><tbody>';
r.ids.forEach(id=>{const c=D.lights[id][r.i1],w=(D.worst[id]||[])[r.i1];const vals=itemKeys(id).map(s=>{const v=s.values[r.i1],q=s.flagged?s.flagged[r.i1]:null;const ch=D.trends[id].find(x=>x.series.includes(s));const nm=s.name===ch.title?s.name:`${ch.title} ${s.name}`;return `${e(nm)}:${v==null?(q!=null?`被旗標排除(實測 ${q})`:'缺值'):v}${ch.unit&&v!=null?' '+e(ch.unit):''}`}).join('<br>');
body+=`<tr><td>${e(siteName[id])}</td><td><span class="dot l${c}"></span>${e(LN[c])}${D.fallbacks[id][r.i1]?` <span class="badge">${e(D.fallbacks[id][r.i1])}</span>`:''}</td><td>${w?e(EM.item_names[w]||w):'—'}</td><td>${vals||'—'}</td></tr>`});
body+='</tbody></table><p class="note">燈號只對應規格既有等級(5.6);空品為依環境部即時 AQI 算法換算的參考等級,不是該地的官方 AQI。被感測器規則排除或缺值的單項不參與燈號。</p>';
// 接下來
body+='<h2>2 接下來可能發生什麼事</h2><ul>';const types=[...new Set(r.ids.map(typeOf))];
types.forEach(t=>{body+=`<li><b>${e(r.ids.filter(id=>typeOf(id)===t).map(id=>siteName[id]).join('、'))}</b>:${e(EM.forecast[t]||'無預測規則')}</li>`});
const fc=D.decisions.filter(d=>d.time>=day&&d.time<=now&&r.ids.includes(d.site)&&d.lid==='FP-03');
body+='</ul>'+(fc.length?`<p>近 24 小時夜間溶氧預測提醒 ${fc.length} 則,最近一則:</p><pre>${e(fc[fc.length-1].text)}</pre>`:'');
// 行動
const acts=D.decisions.filter(d=>d.time>=day&&d.time<=now&&r.ids.includes(d.site));const rk={'高':0,'中':1,'低':2};acts.sort((a,b)=>(rk[a.risk]??3)-(rk[b.risk]??3)||(a.time<b.time?1:-1));
body+=`<h2>3 現在應採取什麼行動</h2><p>近 24 小時(${e(day)} 至 ${e(now)})的建議,依風險排序。Agent 只提出建議,執行由現場人員決定(原則 2)。</p>`;
body+=acts.length?acts.slice(0,30).map(d=>`<div class="card"><div class="meta">${e(d.time)} · ${e(siteName[d.site])} · ${e(d.lid)} · 風險${e(d.risk)} · ${e(d.mode)}</div><pre>${e(d.text)}</pre></div>`).join('')+(acts.length>30?`<p class="note">另有 ${acts.length-30} 則,完整清單見決策 CSV。</p>`:''):'<p>近 24 小時沒有建議動作(正常時靜默,原則 5)。</p>';
const tk=D.tasks.filter(t=>t.opened>=day&&t.opened<=now&&r.ids.includes(t.site));
if(tk.length)body+='<h3>近 24 小時開啟的處理任務</h3><table><thead><tr><th>任務</th><th>場域</th><th>類型</th><th>優先級</th><th>現象</th></tr></thead><tbody>'+tk.map(t=>`<tr><td>${e(t.id)}<br><span class="note">${e(t.opened)}</span></td><td>${e(siteName[t.site])}</td><td>${e(t.type)}</td><td>${e(t.priority)}</td><td>${e(t.phen)}</td></tr>`).join('')+'</tbody></table>';
// 趨勢圖
body+=`<h2>4 趨勢圖(${e(from)} 至 ${e(now)})</h2>`;TW=760;
r.ids.forEach(id=>(D.trends[id]||[]).forEach(c=>{const svg=chartSVG(c,r.i0,r.i1,true,`${siteName[id]} · ${c.title}${c.unit?'('+c.unit+')':''}`);if(svg)body+=`<div class="chart">${svg}<div class="legend">${c.series.map(s=>`${s.raw?'灰色虛線':'實線'}:${e(s.name)}`).join(';')};虛線為既有分級門檻;叉號為被旗標排除的實測值</div></div>`}));
// 資料品質
body+='<h2>5 資料品質</h2><table><thead><tr><th>場域</th><th>來源檔案</th><th>資料期間</th><th>應有/實有小時(報告期間)</th><th>被旗標排除的小時</th><th>重複/衝突/格式錯誤</th></tr></thead><tbody>';
r.ids.forEach(id=>{const m=EM.sites[id]||{},L=D.lights[id];let exp=0,act=0;for(let i=r.i0;i<=r.i1;i++){if(L[i]===5)continue;exp++;if(L[i]!==6)act++}
let fl=0;for(let i=r.i0;i<=r.i1;i++)if(itemKeys(id).some(s=>s.flagged&&s.flagged[i]!=null))fl++;
body+=`<tr><td>${e(siteName[id])}</td><td>${e(m.file||'')}</td><td>${e(m.data_start||'')} 至 ${e(m.data_end||'')}</td><td>${exp} / ${act}</td><td>${fl}</td><td>${e(m.duplicate_hours??'')} / ${e(m.conflict_cells??'')} / ${e(m.format_error_rows??'')}</td></tr>`});
body+='</tbody></table><p class="note">缺小時不補值(3.3);同一小時多列時,數值相同採一筆、不同視為缺值(3.3);被硬旗標(R1 至 R5)的值不進入判斷(第 4 節)。</p>';
const rs=[];r.ids.forEach(id=>((D.retro||{})[id]||[]).forEach(x=>{if(x.trig<=now&&x.to>=from&&x.from<=now)rs.push({id,...x})}));
body+=rs.length?'<h3>R3 事後判定疑似停擺的時段</h3><table><thead><tr><th>場域</th><th>欄位</th><th>時段</th><th>小時</th><th>R3 觸發時間</th></tr></thead><tbody>'+rs.map(x=>`<tr><td>${e(siteName[x.id])}</td><td>${e(x.field)}</td><td>${e(x.from)} 至 ${e(x.to)}</td><td>${x.hours}</td><td>${e(x.trig)}</td></tr>`).join('')+'</tbody></table><p class="note">R3 觸發後,前 flat_hours 小時事後標記為疑似停擺,不納入歷史基準樣本;當時的燈號、告警與決策不改寫(第 4 節 R3)。</p>':'<p class="note">報告期間沒有 R3 事後判定疑似停擺的時段。</p>';
r.ids.filter(id=>typeOf(id)==='river').forEach(id=>{const RV=(D.river||{})[id]||[],rows=[];for(let i=r.i0;i<=r.i1;i++)rows.push([i,RV[i]]);
const valid=rows.filter(([,x])=>x&&x.pts!=null),n=valid.length,cur=RV[r.i1];
body+=`<h2>河川 ${e(siteName[id])}:DO 預警與 RPI(5.5.2、5.5.3)</h2><p>目前時刻 ${e(now)}。DO 預警:${cur?(cur.q==='有效'?`原始值 ${cur.raw} mg/L,取位值 ${cur.r.toFixed(1)},${cur.pts} 點,${e(cur.light)}`:`原始值 ${cur.raw??'缺測'}(${e(cur.q)}),無法判斷`):'無資料'}。RPI:${cur&&cur.rpi?`${e(cur.rpi)}(${e(cur.rpi_level)})`:`資料不足${cur&&cur.rpi_missing.length?`,缺 ${e(cur.rpi_missing.join('、'))}`:''}`}。兩者以相同評估時點為準,分開呈現。</p>`;
body+='<table><thead><tr><th>DO 點數帶</th><th>有效時數</th><th>比例</th></tr></thead><tbody>'+[1,3,6,10].map(b=>{const c=valid.filter(([,x])=>x.pts===b).length;return `<tr><td>${b} 點</td><td>${c}</td><td>${n?(c/n*100).toFixed(1)+'%':'—'}</td></tr>`}).join('')+`</tbody></table><p class="note">DO 有效小時 ${n};統計期間 ${e(from)} 至 ${e(now)}。</p>`;
const ev=[];let cv=null;rows.forEach(([i,x])=>{if(x&&x.pts===10){if(!cv){cv={a:i,b:i,h:0};ev.push(cv)}cv.b=i;cv.h++}else cv=null});
ev.forEach(x=>x.note=(x.a===r.i0||x.b===r.i1)?'完整起訖時間不明':'');
body+='<h3>低溶氧事件(取位後 DO 低於 2.0;遇缺值或被硬旗標排除的小時即中斷)</h3>'+(ev.length?`<p>共 ${ev.length} 件,合計 ${ev.reduce((a,x)=>a+x.h,0)} 小時,最長 ${Math.max(...ev.map(x=>x.h))} 小時。</p><table><thead><tr><th>開始</th><th>結束</th><th>小時</th><th>註記</th></tr></thead><tbody>${ev.map(x=>`<tr><td>${e(D.hours[x.a])}</td><td>${e(D.hours[x.b])}</td><td>${x.h}</td><td>${e(x.note)}</td></tr>`).join('')}</tbody></table>`:'<p>報告期間沒有低溶氧事件。</p>');
const days={};rows.forEach(([i,x])=>{if(!x||x.ph==null)return;const d=D.hours[i].slice(0,10);const o=days[d]||(days[d]={min:x.ph,mi:i,max:x.ph,ma:i,h:0});o.h++;if(x.ph<o.min){o.min=x.ph;o.mi=i}if(x.ph>o.max){o.max=x.ph;o.ma=i}});
const dk=Object.keys(days).sort();
body+='<h3>每日 pH 範圍(有效小時)</h3>'+(dk.length?'<table><thead><tr><th>日期</th><th>最低</th><th>時間</th><th>最高</th><th>時間</th><th>有效小時</th></tr></thead><tbody>'+dk.map(d=>{const o=days[d];return `<tr><td>${d}</td><td>${o.min}</td><td>${e(D.hours[o.mi].slice(11))}</td><td>${o.max}</td><td>${e(D.hours[o.ma].slice(11))}</td><td>${o.h}</td></tr>`}).join('')+'</tbody></table><p class="note">每日 pH 範圍只作摘要,不參與分級(5.5.2)。</p>':'<p>報告期間沒有有效的 pH 讀值。</p>')});
// 方法與限制
const pend=EM.params_pending,ad=EM.params_adopted_default;
body+=`<h2>6 分析方法與設定</h2><ul><li>方法規格:銘祥 AIoT 決策 Agent 製作流程與方法 ${e(EM.spec_version)}。所有判斷、等級與決策由程式依規格計算,語言模型不參與(原則 14)。</li>
<li>執行模式:${D.mode==='replay'?'回放(只用當下以前的資料,不使用即時外部資料,不改動任何設備,第 16 節)':'live'};資料來源 ${e((D.sources||[]).filter(x=>x.site&&r.ids.includes(x.site)).map(x=>`${x.name}(${x.entry})`).join('、')||'未附資料來源登錄表')};有效上傳批次 ${e((D.batches||[]).filter(b=>b.status==='active'&&(D.sources||[]).some(x=>x.source_id===b.source_id&&r.ids.includes(x.site))).map(b=>b.batch_id).join('、')||'無')}。</li>
<li>數值型預設值:使用者確認 ${e(EM.params_set)} 項、採用預設 ${e(ad)} 項、尚未確認 ${e(pend)} 項${EM.demo_confirm?';本次以示範方式採用全部預設值,未經使用者逐項確認(11.4)':''}${pend?';未確認的參數相關判斷輸出「數值尚未確認」':''}。</li>
<li>批號 ${e(batchId())};報告期間 ${e(from)} 至 ${e(now)};「現在」為報告期間的最後一個小時。</li></ul>
<h2>7 資料限制</h2><ul><li>${D.mode==='replay'?'回放只展示流程,不證明準確度;回放中外部資料不可用,成效驗證一律為無法驗證(第 17 節第 9 項)。':'外部資料需金鑰與場域座標,未設定時相關證據標「不可用」(3.4)。'}</li>
<li>趨勢預測的點預測在所有場域都輸給「維持現值」,所以不輸出預測數值;回測數字是這份資料上的表現,不是對未來的保證(第 17 節第 15、16 項)。</li>
<li>感測器異常占比描述過去被旗標的比例,不是故障機率(7.5)。</li>
<li>企業端資料(設備狀態對照表、成本、SCADA 介面等)未填時,決策一律為僅通知、幅度留空、成本不顯示(第 17 節第 28 項)。</li></ul>
<h2>8 主要來源</h2><ul><li>環境部空氣品質指標(即時 AQI 算法與 114 年分段):https://airtw.moenv.gov.tw/CHT/Information/Standard/AirQualityIndicatorNew.aspx</li><li>其餘門檻與來源等級見規格第 0 節與第 18 節;每則通知末段列出該則用到的來源等級。</li></ul>`;
const title=`${r.site?siteName[r.site]:'全部場域'} 決策分析報告`;
return `<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${e(title)}</title><style>
body{margin:0;background:#fff;color:#1b2430;font:14px/1.6 "Noto Sans TC","Microsoft JhengHei",sans-serif}main{max-width:900px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 8px;padding-bottom:4px;border-bottom:2px solid #e2e6eb}h3{font-size:15px;margin:16px 0 6px}
.sub{color:#5b6675;margin:0 0 8px}table{width:100%;border-collapse:collapse;font-size:13px;margin:6px 0}th,td{border:1px solid #e2e6eb;padding:5px 7px;text-align:left;vertical-align:top}th{background:#f6f7f9}
pre{white-space:pre-wrap;word-break:break-word;margin:4px 0;font-family:inherit;font-size:13px;line-height:1.55}.card{border:1px solid #e2e6eb;border-radius:8px;padding:8px 10px;margin:6px 0;break-inside:avoid}
.meta,.note,.legend{color:#5b6675;font-size:12px}.chart{margin:10px 0;break-inside:avoid}.chart svg{width:100%;height:auto}.badge{background:#e2e6eb;border-radius:8px;padding:0 6px;font-size:12px}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:5px;background:#8b94a1}.l0,.l7{background:#2e9e5b}.l1,.l8{background:#d8a400}.l2,.l9{background:#e0702a}.l3,.l10{background:#c9342f}.l11{background:#8e44ad}.l12{background:#7e1f2f}
.bar{display:flex;gap:8px;margin:12px 0}.bar button{font:inherit;padding:6px 12px;border:1px solid #c5ccd4;border-radius:6px;background:#f6f7f9;cursor:pointer}
@media print{.bar{display:none}main{padding:0}h2{break-after:avoid}}</style></head><body><main>
<div class="bar"><button onclick="print()">列印或另存 PDF</button></div>
<h1>${e(title)}</h1><p class="sub">資料截至 ${e(now)}(報告期間 ${e(from)} 起)· 批號 ${e(batchId())} · 規格 ${e(EM.spec_version)} · 產生時間 ${e(new Date().toLocaleString('zh-TW',{hour12:false}))}</p>
${D.mode==='replay'?'<p class="note">回放示範:所有輸出依第 16 節回放規則產生。</p>':''}${body}</main></body></html>`}
document.querySelectorAll('[data-ex]').forEach(b=>b.onclick=()=>{const r=exRange(),k=b.dataset.ex;
if(k==='report')download(exName(r,'report','html'),exReport(r),'text/html;charset=utf-8');
else if(k==='hourly')download(exName(r,'hourly','csv'),exHourly(r),'text/csv;charset=utf-8');
else if(k==='decisions')download(exName(r,'decisions','csv'),exDecisions(r),'text/csv;charset=utf-8');
else if(k==='tasks')download(exName(r,'tasks','csv'),exTasks(r),'text/csv;charset=utf-8');
else download(exName(r,'records','json'),exJSON(r),'application/json')});
function upTo(arr,now,key='time'){return arr.filter(x=>x[key]<=now)}
// 10.6 第 1 塊(v7.6):當日資料覆蓋率 = 實有小時 ÷ 應有小時,只列數字,不設偏低門檻
function dayCoverage(id,h){const L=D.lights[id],day=D.hours[h].slice(0,10);let exp=0,act=0;
for(let k=h;k>=0&&D.hours[k].slice(0,10)===day;k--){if(L[k]===5)continue;exp++;if(L[k]!==6)act++}
return exp?`當日資料覆蓋率 ${(act/exp*100).toFixed(1)}%(實有 ${act} 小時 ÷ 應有 ${exp} 小時)`:'當日無應有小時'}
function alStatusAt(a,now){if(a.status==='已作廢')return '已作廢';if(a.resolved_at&&a.resolved_at.slice(0,16)<=now)return '已解除';return '觸發中'}
function riverCard(id,h){const r=((D.river||{})[id]||[])[h];if(!r)return '';
const doTxt=r.q==='有效'?`<span class="dot l${LC[r.light]??4}"></span>DO 預警:原始 ${r.raw} mg/L,取位 ${r.r.toFixed(1)},${r.pts} 點,${esc(r.light)}`:`DO 預警:原始 ${r.raw??'缺測'}(${esc(r.q)}),無法判斷`;
const rpi=r.rpi?`RPI ${esc(r.rpi)}(${esc(r.rpi_level)})`:`RPI 資料不足${r.rpi_missing.length?`(缺 ${esc(r.rpi_missing.join('、'))})`:''}`;
return `<div class="rcard">${doTxt}<br>${rpi}</div>`}
function draw(){const h=+sl.value,now=D.hours[h],site=$('siteFilter').value;$('clock').textContent=now;
try{localStorage.setItem('dash_hour',h)}catch(e){}
// 1 總覽:觸發中的告警(回放與補登不混入正式運行的即時清單)
const act=(D.alerts||[]).filter(a=>a.mode===D.mode&&a.type!=='狀態通知'&&a.first_time.slice(0,16)<=now&&alStatusAt(a,now)==='觸發中'&&(!site||a.site===site));
$('alertsNow').innerHTML=act.length?`<div class="alert-now"><b>觸發中的告警 ${act.length} 則</b>${act.map(a=>`<div>${esc(siteName[a.site]||a.site)} · ${esc(a.type)} · 觸發時間 ${esc(a.first_time.slice(0,16))} · ${esc(a.reason)}${a.f4_merged?';探頭皆不可用,與 F4 合併呈現':''}</div>`).join('')}</div>`:'<p class="muted" style="margin:0 0 8px;font-size:12px">目前沒有觸發中的告警。</p>';
$('lights').innerHTML=D.sites.filter(s=>!site||s.id===site).map(s=>{const c=D.lights[s.id][h];const fb=D.fallbacks[s.id][h]||'';
let sp='';for(let k=Math.max(0,h-47);k<=h;k++)sp+=`<i class="l${D.lights[s.id][k]}"></i>`;
return `<div class="light"><div><span class="dot l${c}"></span><b>${esc(s.name)}</b></div><div>${LN[c]}${fb?` <span class="badge">${esc(fb)}</span>`:''}</div><div class="spark">${sp}</div><div class="cov muted">${dayCoverage(s.id,h)}</div>${s.type==='river'?riverCard(s.id,h):''}</div>`}).join('');
// 2 決策與通知、告警紀錄
const decs=upTo(D.decisions,now).filter(d=>!site||d.site===site);const notes=upTo(D.notes,now).filter(n=>!site||n.site===site);
const feed=[...decs.map(d=>({t:d.time,html:decItem(d)})),...notes.map(n=>({t:n.time,html:`<div class="item"><div class="meta">${esc(n.time)} · ${esc(siteName[n.site]||n.site)} · ${esc(n.type)} · ${esc(n.when||'')}</div>${esc(n.text)}</div>`}))].sort((a,b)=>a.t<b.t?1:-1).slice(0,150);
$('decisions').innerHTML=feed.map(x=>x.html).join('')||'<p class="muted">此時刻以前沒有決策或通知(正常時靜默)。</p>';
const fs=$('alStatus').value,f0=$('alFrom').value.trim(),f1=$('alTo').value.trim();
const al=(D.alerts||[]).filter(a=>a.first_time.slice(0,16)<=now&&(!site||a.site===site)&&(!fs||alStatusAt(a,now)===fs)&&(!f0||a.first_time.slice(0,10)>=f0)&&(!f1||a.first_time.slice(0,10)<=f1)).slice().reverse().slice(0,200);
$('alertLog').innerHTML=al.map(a=>{const st=alStatusAt(a,now);return `<details class="item"><summary>${esc(a.first_time.slice(0,16))} · ${esc(siteName[a.site]||a.site)} · ${esc(a.type)} · <b class="${st==='觸發中'?'p1':''}">${esc(st)}</b>${a.mode!==D.mode?` · ${esc(a.mode)}`:''}</summary>
<div class="meta">事件編號 ${esc(a.event_id)}${a.decision_id?` · 決策 ${esc(a.decision_id)}`:''}</div>原因:${esc(a.reason)}
來源等級:${esc((a.source_levels||[]).join('、'))}
首次觸發 ${esc(a.first_time)};最近一次 ${esc(a.last_time)}${st==='已解除'?`
解除時間 ${esc(a.resolved_at)};${esc(a.resolve_reason||'')}`:''}${(a.coverage&&(a.coverage.missing.length||a.coverage.flagged.length))?`
缺測探頭 ${esc(a.coverage.missing.join('、')||'無')};被旗標探頭 ${esc(a.coverage.flagged.join('、')||'無')}`:''}${a.f4_merged?'\n探頭皆不可用,與 F4 合併呈現':''}${(a.history||[]).length?`
變更歷程:${a.history.map(x=>`${esc(x.time)} ${esc(x.event)}`).join(';')}`:''}</details>`}).join('')||'<p class="muted">沒有符合的告警紀錄。</p>';
// 3 處理任務
const tk=D.tasks.filter(t=>t.opened<=now&&(!site||t.site===site)).sort((a,b)=>a.priority<b.priority?-1:a.priority>b.priority?1:(a.opened<b.opened?-1:1));
$('tasks').innerHTML=tk.map(t=>{const open=!['closed','voided'].includes(t.status);const v=t.verification||{};
const ops=LIVE&&open?`<div class="btns"><button data-tk="${esc(t.id)}" data-op="backfill">回填</button>${t.status!=='completed'?`<button data-tk="${esc(t.id)}" data-op="complete">標記完成</button>`:''}<button data-tk="${esc(t.id)}" data-op="dismiss">不需處理</button></div>`:'';
return `<tr><td>${esc(t.id)}<div class="muted">${esc(t.opened)}</div></td><td>${esc(siteName[t.site]||t.site)}</td><td>${esc(t.type)}<div class="muted">${esc(t.category)}</div></td><td class="${t.priority.toLowerCase()}">${esc(t.priority)}<div class="muted">${esc(t.crit)}×${esc(t.sev)}</div></td><td>${esc(t.ved)}<div class="muted">${esc(t.phen)}(${esc(t.rules.join('、'))})</div></td><td>${esc(t.role)}<div class="muted">${esc(t.status_label)}${v.result?` · ${esc(v.result)}`:''}</div>${(v.missing||[]).length?`<div class="warn">缺:${esc(v.missing.map(k=>(t.required.find(x=>x.k===k)||{}).label||k).join('、'))}</div>`:''}${ops}</td></tr>`}).join('')||'<tr><td colspan="6" class="muted">無任務</td></tr>';
// 4 每日自檢
const sc=upTo(D.selfchecks,now);$('selfcheck').innerHTML=sc.slice(-3).reverse().map(s=>`<div class="item"><div class="meta">${esc(s.time)}${s.failed?' · <b class="p1">失敗,F2</b>':''}</div>${esc(s.text)}</div>`).join('')||'<p class="muted">尚未執行每日自檢。</p>';
// 5 待回報清單
const pend=decs.filter(d=>d.kind==='control'&&!d.report.reported&&d.status!=='voided'&&(D.mode==='replay'||d.status!=='closed'));   // 回放的 status 為回放結束時的終態,依目前時刻列出未回報者
$('pending').innerHTML=(D.mode==='replay'?'<p class="muted">回放示範:可開啟回報單檢視,但不接受送出(第 16 節規則 4)。</p>':'')+
(pend.slice(-60).reverse().map(d=>`<div class="item"><div class="meta">${esc(d.time)} · ${esc(siteName[d.site])} · ${esc(d.lid)} · ${esc(d.status)}</div>${esc(d.id)}:${esc(d.advice||'')}<div class="btns"><button data-repopen="${esc(d.id)}">填寫回報</button></div></div>`).join('')||'<p class="muted">沒有待回報的控制類決策。</p>');
// 8
drawTrends(h,site);
// 9
$('exScope').textContent=site?siteName[site]:'全部場域';
// 6
$('scada').innerHTML=decs.slice(-12).reverse().map(d=>`<div class="item"><div class="meta">${esc(d.time)} · ${esc(siteName[d.site])} · ${esc(d.lid)} · ${esc(d.scada.gate)}</div><pre>${esc(JSON.stringify(d.scada,null,1))}</pre></div>`).join('')||'<p class="muted">無指令可預覽。</p>';
}
function decItem(d){const c=d.cost||{};const cost=c.total==null?`<div class="muted">成本:${esc(c.note||'成本資料未提供')}</div>`:
`<details><summary>預估成本 ${esc(c.total)} 元(${esc(c.completeness)})</summary><pre>${esc(JSON.stringify(c.breakdown,null,1))}</pre></details>`;
const v=d.verification||{};let foot='';
if(d.status==='voided')foot=`<div class="muted">已作廢:${esc((d.voided||{}).reason||v.reason||'')}</div>${notesOf((d.voided||{}).ref)}`;
else if(d.kind==='control'){
 if(d.report.reported)foot=`<div class="muted">已回報:${esc(d.report.as_advised)}(${esc((d.evidence||{}).outcome||'')})${d.report.late_report?',遲到補登':''}</div>`;
 else if(D.scada_connected&&(d.mode==='auto'||d.mode==='confirm'))foot='<div class="muted">此決策需在 SCADA 確認</div>';
 else foot=`${D.mode==='replay'?'<div class="muted">回放示範:按鈕只開啟回報單供檢視,無法送出(第 16 節規則 4)</div>':''}<div class="btns">${Object.entries(ADV).map(([k,x])=>`<button data-rep="${esc(d.id)}" data-adv="${k}">${x}</button>`).join('')}</div>`}
return `<div class="item"><div class="meta">${esc(d.time)} · ${esc(siteName[d.site])} · ${esc(d.lid)} · 風險${esc(d.risk)} · ${esc(d.mode)} · ${esc(d.status)}${v.result?` · 驗證 ${esc(v.result)}(${esc(v.reason)})`:''}</div>${esc(d.text)}${cost}${foot}</div>`}
draw();
</script>
</body>
</html>
"""
