"""3.7 標準來源監測(第一層固定來源比對;第二層關鍵字搜尋預設關閉)。

硬規則:只開 P3 任務請人確認,不得自行更改任何門檻、等級表或動作庫(原則 10、15)。
來源抓不到時標「無法檢查」寫入每日自檢,不觸發任何 Fallback。回放模式不執行。
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from datetime import datetime, timedelta

SOURCES = [   # 3.7 第一層固定來源(v7.9,網址依第 18 節)
    ("環境部 AQI 副指標對照表", "https://airtw.moenv.gov.tw/CHT/Information/Standard/AirQualityIndicatorNew.aspx"),
    ("勞動部高氣溫戶外作業熱危害預防指引(第三版)熱指數分級",
     "https://www.osha.gov.tw/media/rbzjf2e3/%E9%AB%98%E6%B0%A3%E6%BA%AB%E4%BD%9C%E6%A5%AD%E7%86%B1%E5%8D%B1%E5%AE%B3%E9%A0%90%E9%98%B2%E6%8C%87%E5%BC%95-%E7%AC%AC%E4%B8%89%E7%89%88-_.pdf"),
    ("勞動部營造作業高氣溫專案檢查", "https://www.mol.gov.tw/1607/1632/1640/20464/"),
    ("環境部河川污染指數(RPI)", "https://wq.moenv.gov.tw/EWQP/zh/Encyclopedia/NounDefinition/Pedia_37.aspx"),
    ("國家環境研究院檢測報告位數表示規定",
     "https://www.nera.gov.tw/upload/old/8b3c04d9-c4b3-4e6a-baf0-276134e81c8c/%E6%AA%A2%E6%B8%AC%E5%A0%B1%E5%91%8A%E4%BD%8D%E6%95%B8%E8%A1%A8%E7%A4%BA%E8%A6%8F%E5%AE%9A.pdf"),
    ("地面水體分類及水質標準(含 115 年修正)", "https://oaout.moenv.gov.tw/law/LawContent.aspx?id=FL015490"),
    ("地面水體分類及水質標準附表一(106 年版)", "https://kmweb.moa.gov.tw/files/knowledge_discuss/34647/20180619171320428.pdf"),
    ("海域條文移列總說明(海域環境分類及海洋環境品質標準)", "https://topic.moenv.gov.tw/dl-1615-665cc1b50e81486da0fbe76aef2fad1d.html"),
    ("中央氣象署大雨與豪雨定義", "https://www.cwa.gov.tw/V8/C/P/Warning/W26.html"),
    ("噪音管制區劃定作業準則第 6 條(時段區分)", "https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=O0030016"),
    ("室內空氣品質標準", "https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=O0130005"),
    ("營建工程空氣污染防制設施管理辦法", "https://esh.pccu.edu.tw/var/file/19/1019/img/625/466110115.pdf"),
    ("畜產試驗所山羊圈飼調適(THI 85)", "https://www.angrin.tlri.gov.tw/goat/gfa68/gfa68p105.htm"),
    ("農業知識入口網畜禽舍 CO2 與 NH3 建議", "https://kmweb.moa.gov.tw/subject/subject.php?id=9344"),
    ("水產試驗所白蝦漁業問答", "https://www.tfrin.gov.tw/theme_data.php?theme=qa&sub_theme=fishery&id=236"),
]
TAIPOWER = ("台電電價表", "https://www.taipower.com.tw/")
STATE_PATH = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "data_store", "standards_state.json"))


def default_fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "aiot-decision-agent"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


class StandardsMonitor:
    def __init__(self, cfg, fetch=None, state_path=STATE_PATH, mode="live"):
        self.cfg = cfg
        self.fetch = fetch or default_fetch
        self.state_path = state_path
        self.mode = mode
        self.state = {}
        if state_path and os.path.exists(state_path):
            with open(state_path, encoding="utf-8") as fh:
                self.state = json.load(fh)

    def sources(self):
        src = list(SOURCES)
        if self.cfg.cost_table.get("status") != "unset":
            src.append(TAIPOWER)
        return src

    def due(self, now):
        days = self.cfg.get_or_none("standards_check_days")
        if days is None:
            return False, "standards_check_days 數值尚未確認,監測不啟用"
        last = self.state.get("_last_check")
        if last and now - datetime.fromisoformat(last) < timedelta(days=days):
            return False, "未到檢查週期"
        return True, ""

    def check(self, now, tasks=None, force=False):
        """回傳每個來源的狀態;偵測到變動時開 P3「標準更新確認」任務。"""
        if self.mode == "replay":
            return {"status": "回放模式不執行標準監測", "items": []}
        ok, why = self.due(now)
        if not ok and not force:
            return {"status": why, "items": []}
        items = []
        for name, url in self.sources():
            try:
                body = self.fetch(url)
                h = hashlib.sha256(body).hexdigest()
            except Exception as e:  # noqa: BLE001
                items.append({"name": name, "url": url, "result": "無法檢查", "reason": type(e).__name__})
                continue
            prev = self.state.get(url)
            if prev is None:
                res = "已建立比對基準"
            elif prev != h:
                res = "偵測到變動(內容雜湊改變)"
                if tasks is not None:
                    tasks.open_task(now, "全域", "global", "標準更新確認", name, ["3.7"],
                                    f"標準可能已更新,請確認:{name} {url} 偵測到內容雜湊改變",
                                    "低", key=("standards", url, now.date().isoformat()))
            else:
                res = "未變動"
            self.state[url] = h
            items.append({"name": name, "url": url, "result": res})
        self.state["_last_check"] = now.isoformat()
        if self.state_path:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            with open(self.state_path, "w", encoding="utf-8") as fh:
                json.dump(self.state, fh, ensure_ascii=False, indent=2)
        return {"status": "已檢查", "items": items}
