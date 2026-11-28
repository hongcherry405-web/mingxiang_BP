"""10.8 選配問答介面(預設關閉)。

- 模型:Anthropic Claude Haiku 級(claude-haiku-5-5,美國,非中資),透過官方 anthropic SDK 呼叫。
- 金鑰只放環境變數 ANTHROPIC_API_KEY;config 與輸出只顯示已設定或未設定。
- 語言模型只能改寫已通過 10.7 驗證的標準決策資料,不參與任何判斷或計算(原則 14)。
- 硬規則:回答中出現的每個數值都必須能在該筆決策資料中找到,找不到就改為「該項資料不在本次決策紀錄中」。
- 付費 API:實際呼叫前須先告知專案負責人。本模組只在 qa_interface_enabled 為 set 且為 true 時才會呼叫。
"""
from __future__ import annotations

import json
import os
import re

MODEL = "claude-haiku-5-5"
NOT_IN_RECORD = "該項資料不在本次決策紀錄中"
SYSTEM = ("你是銘祥 AIoT 決策 Agent 的說明助理。只能用繁體中文,把使用者提供的標準決策資料改寫成白話。"
          "不得加入資料中沒有的任何數字、動作、原因或判斷;資料中沒有的內容,回答「該項資料不在本次決策紀錄中」。"
          "不使用破折號。")

NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _numbers_in(obj):
    s = json.dumps(obj, ensure_ascii=False, default=str)
    out = set()
    for m in NUM_RE.findall(s):
        out.add(m)
        try:
            f = float(m)
            out.add(str(f))
            out.add(f"{f:g}")
        except ValueError:
            pass
    return out


def enforce_numbers(answer, decision):
    """把回答中不在決策資料內的數值所在句子替換為固定句(10.8 硬規則)。"""
    allowed = _numbers_in(decision)
    sentences = re.split(r"(?<=[。!?\n])", answer)
    fixed = []
    for s in sentences:
        nums = NUM_RE.findall(s)
        bad = [n for n in nums if n not in allowed and f"{float(n):g}" not in allowed]
        fixed.append(NOT_IN_RECORD + "。" if bad else s)
    return "".join(fixed)


def enabled(cfg):
    return (cfg.status("qa_interface_enabled") == "set" and cfg.raw("qa_interface_enabled") is True
            and bool(os.environ.get("ANTHROPIC_API_KEY")))


def answer(cfg, question, decision, client=None):
    """client 可注入測試替身;未啟用時不呼叫任何 API。"""
    if not (decision.get("validation") or {}).get("passed"):
        return "此筆決策未通過 10.7 輸出驗證,問答介面不得引用。"
    if client is None:
        if not enabled(cfg):
            return "問答介面未啟用(qa_interface_enabled 未開啟或 ANTHROPIC_API_KEY 未設定);請參考 10.5 通知樣板。"
        try:
            import anthropic  # 官方 SDK;只在啟用時載入
        except ImportError:
            return "問答介面未啟用:未安裝 anthropic 官方 SDK。"
        client = anthropic.Anthropic()
    resp = client.messages.create(
        model=MODEL,
        max_tokens=2000,
        system=SYSTEM,
        messages=[{"role": "user", "content":
                   "標準決策資料(JSON):\n" + json.dumps(decision, ensure_ascii=False, default=str)
                   + "\n\n使用者提問:" + question}],
    )
    if getattr(resp, "stop_reason", None) == "refusal":
        return NOT_IN_RECORD
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return enforce_numbers(text, decision)
