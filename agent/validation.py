"""10.7 輸出驗證規則(13 條)。任一不過即拒絕輸出,規則編號記入 validation.failed_rules。"""
from __future__ import annotations

import json
import re
from datetime import datetime

from . import library

VALID_WHEN = {"immediate", "daily_digest", "scheduled_window", "before_crossing"}
VAGUE = ("儘快", "適當", "酌情", "視情況", "盡量")
CONTROL_MODES = {"auto", "confirm"}


def _num_without_source(text):
    """含數字但沒有任何來源等級標記時視為未標來源。"""
    if not text:
        return False
    if re.search(r"\d", text) and "【" not in text:
        return True
    return False


def _parse(ts):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts))
    except ValueError:
        return None


def validate(d, device_map_set=False, sunrise_cap_hour=None, key_components=None):
    failed = []
    act = d.get("action") or {}
    lid = act.get("library_id")
    # 1 動作庫
    if not lid or not library.exists(lid):
        failed.append(1)
    # 2 來源等級
    if not d.get("source_levels"):
        failed.append(2)
    # 3 when
    if act.get("when") not in VALID_WHEN:
        failed.append(3)
    # 4 level
    if not device_map_set:
        if act.get("level") or d.get("execution_mode") != "notify_only":
            failed.append(4)
    # 5 模糊詞
    blob = json.dumps({k: v for k, v in d.items() if k != "validation"}, ensure_ascii=False, default=str)
    if any(w in blob for w in VAGUE):
        failed.append(5)
    # 6 expected_effect
    ee = d.get("expected_effect")
    if not ee or _num_without_source(ee):
        failed.append(6)
    # 7 risk × execution_mode
    mode = d.get("execution_mode")
    if mode == "auto" and d.get("risk") != "低":
        failed.append(7)
    if mode not in ("auto", "confirm", "notify_only"):
        failed.append(7)
    # 8 關鍵感測器 failed
    trust = (d.get("state") or {}).get("sensor_trust") or {}
    keys = key_components if key_components is not None else list(trust)
    if mode in CONTROL_MODES and any(trust.get(k) == "failed" for k in keys):
        failed.append(8)
    # 9 燈號無法判斷
    light = ((d.get("state") or {}).get("light") or {}).get("overall")
    if light == "無法判斷" and mode in CONTROL_MODES:
        failed.append(9)
    # 10 executed_by_human
    rep = d.get("execution_report") or {}
    ev = d.get("execution_evidence") or {}
    if d.get("status") == "executed_by_human":
        # v7.9:executed_by_human 只用於照建議執行
        need = ["executor", "executed_at", "action_taken"]
        if not rep.get("reported") or any(not rep.get(k) for k in need) or rep.get("as_advised") != "是":
            failed.append(10)
        elif ev and ev.get("outcome") not in (None, "executed_as_advised"):
            failed.append(10)
        elif device_map_set and not rep.get("level_taken"):
            failed.append(10)
    elif rep.get("reported") and d.get("kind") == "control":
        adv = rep.get("as_advised")
        if not rep.get("executor") or adv not in ("是", "部分", "否", "未執行"):
            failed.append(10)
        elif adv in ("部分", "否") and (not rep.get("executed_at") or not rep.get("action_taken")):
            failed.append(10)
    # 11 verified/failed 必須有回報或 executed
    ver = d.get("verification") or {}
    if d.get("kind", "control") == "control":
        # v7.6 起只適用控制類決策;控制類不得用 pending;v7.8 需照建議執行的證明與實際執行時間
        if ver.get("result") == "pending":
            failed.append(11)
        if ver.get("result") in ("verified", "failed"):
            if ev:
                if ev.get("outcome") != "executed_as_advised" or not (ev.get("executed_at") or rep.get("executed_at")):
                    failed.append(11)
            elif not (rep.get("reported") or d.get("status") == "executed"):
                failed.append(11)
    # 12 日出上限:只套用於照建議執行的決策(execution_evidence.outcome 為 executed_as_advised);
    # 部分執行、執行其他動作、未執行依 10.9 的原因結案,不進入成效驗證。
    # 照建議執行、未回報與未帶 execution_evidence 的舊格式決策照舊檢查(未回報卻填 verified 仍擋下)。
    applies12 = ev.get("outcome") not in ("executed_partially", "executed_differently", "not_executed")
    if applies12 and sunrise_cap_hour is not None and ver.get("check_at") and d.get("sunrise_capped") and ver.get("result"):
        ca = _parse(ver.get("check_at"))
        if ca is not None:
            h, m = (int(x) for x in str(sunrise_cap_hour).split(":"))
            if (ca.hour, ca.minute) > (h, m) and ca.hour < 12:
                if ver.get("result") == "verified" or ver.get("reason") != "sunrise_confounded":
                    failed.append(12)
    # 13 成本出處
    cost = d.get("estimated_cost") or {}
    if cost.get("total") is not None:
        for b in cost.get("breakdown") or []:
            if b.get("subtotal") is not None:
                if any(b.get(k) in (None, "") for k in ("quantity", "unit", "unit_price", "price_basis", "effective_date")):
                    failed.append(13)
                    break
        if cost.get("completeness") == "部分" and not cost.get("missing"):
            if 13 not in failed:
                failed.append(13)
    return {"passed": not failed, "failed_rules": sorted(set(failed))}
