"""10.6 第 6 塊 SCADA 指令預覽:依第 20 節欄位對應轉出指令格式,只顯示,不送出,不連線。

本模組沒有任何網路或序列埠程式碼;回放模式輸出一律不得進入 SCADA 或 PLC(第 16 節規則 11)。
"""

ACTION_TYPE = {"開": "啟動", "啟動": "啟動", "停止": "停止", "減少": "調整", "遮陽": "調整", "噴霧": "啟動"}


def to_command(d):
    a = d.get("action") or {}
    text = a.get("action", "")
    ctype = next((v for k, v in ACTION_TYPE.items() if text.startswith(k) or k in text[:4]), "調整")
    mode = d.get("execution_mode")
    if not (d.get("validation") or {}).get("passed", False):
        gate = "不得送出(validation.passed 為 false)"
    elif mode == "notify_only":
        gate = "只產生通知,不得送出控制指令"
    elif mode == "confirm" or d.get("needs_human_confirm"):
        gate = "只能告警並等待人工確認,確認前不得送出"
    else:
        gate = "自動執行白名單內才可送出"
    return {
        "device_tag": "(待承包商填 20.5 表一)",
        "device": a.get("device"),
        "command_type": ctype if d.get("kind") == "control" else "通知",
        "magnitude": a.get("level") or "(設備狀態對照表未填,不指定)",
        "timing": a.get("when"),
        "execution_mode": mode,
        "alarm_level": d.get("risk"),
        "needs_human_confirm": d.get("needs_human_confirm"),
        "validation_passed": (d.get("validation") or {}).get("passed"),
        "fallback": d.get("fallback"),
        "trace": {"library_id": a.get("library_id"), "reason": d.get("reason"),
                  "evidence": (d.get("state") or {}).get("evidence", [])[:3]},
        "estimated_cost": d.get("estimated_cost"),
        "writable_back": "execution_report(唯一可回寫區塊)",
        "gate": gate,
        "replay_isolated": d.get("mode") == "replay",
        "preview_only": True,
    }
