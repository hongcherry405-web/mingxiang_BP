"""自動執行白名單的「已驗證」三段定義(v7.9 第 10 節、11.1 第 12 步、11.3)【設計】。

一個動作在某一台設備上視為已驗證,須依序完成:
(1) 迴路測試:承包商在現場確認指令能到達設備,且每個現有控制級別都有對應反應(第 20 節表一)。
(2) 確認模式紀錄:先以 confirm 模式運作;最低條件為至少 1 次 verified 且沒有 failed,未達時不得核准。
(3) 人工核准:企業或承包商檢視紀錄後核准,記錄核准者、時間與依據。

核准畫面須列出紀錄涵蓋與未涵蓋的月份,並列出無執行標註期間的自然改善比例,提醒 verified 可能含自然改善。
驗證為 failed 一次時回到人工確認;設備更換或韌體更新時該設備的白名單自動取消,從 (1) 重新開始。
系統只呈現紀錄,最低條件以外不以次數自動判定。本版不介接 SCADA,白名單預設全部關閉。
"""
from __future__ import annotations

from datetime import datetime

UNCOVERED_NOTE = "尚未涵蓋的月份,效果未經確認模式驗證,建議在該期間繼續以 confirm 模式累積紀錄"
NATURAL_NOTE = "verified 可能含自然改善(14.2.2 無執行標註期間的指標改善比例)"


def confirm_record(decisions, library_id, device=None):
    """(2) 確認模式紀錄:人工核准與改動次數、執行回報、驗證結果與 F5 次數。"""
    ds = [d for d in decisions if d.get("kind") == "control" and d["action"]["library_id"] == library_id
          and d["status"] != "voided" and (device is None or d["action"].get("device") == device)]
    res = [d["verification"].get("result") for d in ds]
    months = sorted({d["time"][:7] for d in ds if d["verification"].get("result") in ("verified", "failed")})
    return {"decisions": len(ds),
            "reported": sum(1 for d in ds if d["execution_report"]["reported"]),
            "changed": sum(1 for d in ds if (d.get("execution_evidence") or {}).get("outcome")
                           in ("executed_partially", "executed_differently")),
            "verified": res.count("verified"), "failed": res.count("failed"), "covered_months": months}


def approval_screen(decisions, library_id, device=None, natural_rate=None):
    rec = confirm_record(decisions, library_id, device)
    all_months = [f"{m:02d}" for m in range(1, 13)]
    covered = {m[5:7] for m in rec["covered_months"]}
    rec["uncovered_months"] = [m for m in all_months if m not in covered]
    rec["uncovered_note"] = UNCOVERED_NOTE
    rec["natural_improvement"] = natural_rate if natural_rate is not None else "無資料"
    rec["natural_note"] = NATURAL_NOTE
    rec["eligible"] = rec["verified"] >= 1 and rec["failed"] == 0
    return rec


def approve(cfg, decisions, library_id, device, loop_test, by, basis, natural_rate=None):
    """(3) 人工核准。迴路測試未通過或確認模式紀錄未達最低條件時拒絕。"""
    if not (loop_test or {}).get("passed"):
        raise PermissionError("迴路測試未完成或未通過,不得核准(第 10 節「已驗證」第 1 段)")
    scr = approval_screen(decisions, library_id, device, natural_rate)
    if not scr["eligible"]:
        raise PermissionError(f"確認模式紀錄未達最低條件(verified {scr['verified']} 次、failed {scr['failed']} 次;"
                              "須至少 1 次 verified 且沒有 failed),不得核准")
    wl = [w for w in (cfg.raw("auto_execute_whitelist") or []) if not _same(w, library_id, device)]
    wl.append({"library_id": library_id, "device": device, "loop_test": loop_test, "approved_by": by,
               "approved_at": datetime.now().isoformat(timespec="seconds"), "basis": basis,
               "covered_months": scr["covered_months"], "uncovered_months": scr["uncovered_months"]})
    cfg.set_param("auto_execute_whitelist", wl, by=by, basis=basis)
    return scr


def _same(w, library_id, device):
    if isinstance(w, str):
        return w == library_id
    return w.get("library_id") == library_id and (device is None or w.get("device") == device)


def revoke(cfg, library_id=None, device=None, reason=""):
    """failed 一次時回到人工確認;設備更換或韌體更新時該設備的白名單自動取消。"""
    wl = cfg.raw("auto_execute_whitelist") or []
    keep = [w for w in wl if not ((library_id and _same(w, library_id, device))
                                  or (library_id is None and device and isinstance(w, dict) and w.get("device") == device))]
    if len(keep) != len(wl):
        cfg.params["auto_execute_whitelist"]["value"] = keep
        cfg.params["auto_execute_whitelist"].setdefault("history", []).append(
            {"time": datetime.now().isoformat(timespec="seconds"), "event": f"白名單取消:{reason}"})
    return keep


def whitelisted(cfg, library_id):
    wl = (cfg.raw("auto_execute_whitelist") or []) if cfg.has("auto_execute_whitelist") else []
    return any(_same(w, library_id, None) for w in wl)
