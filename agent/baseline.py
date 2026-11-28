"""階段 4:時序儲存與歷史基準(v7.3 3.5)。

- 每個場域主指標,逐小時(0 至 23 時)分桶:中位數、Q1、Q3、n;百分位線性插值。
- 只用未被硬旗標的實測值;缺小時與被旗標的值不納入。
- n < baseline_min_n:「基準資料不足」;Q3 - Q1 = 0:「基準無離散度,不比較」。
- 擴大視窗:只用 t(含)以前的資料(回放與正式運行)。
- 用途:A 類證據補充說明與每日自檢第 4 項;不作門檻、不觸發通知或動作(原則 12)。
"""
from __future__ import annotations

import hashlib
import json

# 主指標(EC 單位不明,不納入)
MAIN_INDICATORS = {
    "sheep": ["adult_thi"],
    "fishpond": ["DO1", "DO2", "DO3"],
    "construction": ["hi"],
    "airquality": ["pm25"],
    "river": ["DO", "pH", "water_temp"],
}


def baseline_value(site_type, f, v):
    """3.5(v7.6):工地熱指數只用大於 0 的值;熱指數 0 依 5.3 不是量測值,不納入樣本也不比較。"""
    if v is not None and site_type == "construction" and f == "hi" and v <= 0:
        return None
    return v


def percentile(sorted_vals, q):
    """線性插值百分位(與常見統計軟體預設相同)。"""
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return sorted_vals[0]
    pos = (n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def bucket_stats(vals):
    v = sorted(vals)
    return {"n": len(v), "median": percentile(v, 0.5), "q1": percentile(v, 0.25),
            "q3": percentile(v, 0.75)}


class Baseline:
    def __init__(self, sd, flags, asof=None, min_n=None, indicators=None):
        """asof=None 表示用整份資料(只用於估算報告工作量)。"""
        self.sd = sd
        self.flags = flags
        self.asof = asof
        self.min_n = min_n
        self.indicators = indicators or MAIN_INDICATORS.get(sd.site_type, [])
        self.buckets = {f: {h: [] for h in range(24)} for f in self.indicators}
        for t in sd.times:
            if asof is not None and t > asof:
                break
            for f in self.indicators:
                v = flags.usable(t, f, asof=asof) if f in flags.components else sd.value(t, f)
                v = baseline_value(sd.site_type, f, v)
                if v is not None:
                    self.buckets[f][t.hour].append(v)
        self.stats = {f: {h: bucket_stats(vs) for h, vs in hb.items()}
                      for f, hb in self.buckets.items()}
        self.version = self._version()

    def _version(self):
        ns = {f: [self.stats[f][h]["n"] for h in range(24)] for f in self.indicators}
        digest = hashlib.sha1(json.dumps(ns, sort_keys=True).encode()).hexdigest()[:10]
        stamp = self.asof.isoformat(sep=" ") if self.asof else "full"
        return f"{stamp}#{digest}"

    def compare(self, f, t, v):
        """回傳 {status, deviation, fence}。min_n 為 None(未確認)時狀態為「未啟用」。"""
        if self.min_n is None:
            return {"version": self.version, "status": "未啟用", "deviation": None}
        st = self.stats.get(f, {}).get(t.hour)
        if not st or st["n"] < self.min_n:
            return {"version": self.version, "status": "基準資料不足", "deviation": None}
        iqr = st["q3"] - st["q1"]
        if iqr == 0:
            return {"version": self.version, "status": "基準無離散度,不比較", "deviation": None}
        lo, hi = st["q1"] - 1.5 * iqr, st["q3"] + 1.5 * iqr
        dev = None
        if v is not None and (v < lo or v > hi):
            dev = f"{f}={v} 落在同小時基準圍籬外({lo:.2f} 至 {hi:.2f},n={st['n']})【業界】Tukey 圍籬;只作證據,不等於異常"
        return {"version": self.version, "status": "可比較", "deviation": dev,
                "fence": (lo, hi), "n": st["n"]}


def workload(sd, flags, min_n=30, asof=None):
    """以基準計算圍籬外的小時比例與天數(3.5 報告工作量表 / 每日自檢第 4 項)。"""
    bl = Baseline(sd, flags, asof=None, min_n=min_n)
    out = {}
    for f in bl.indicators:
        outside, judged, days, alldays = 0, 0, set(), set()
        for t in sd.times:
            v = flags.usable(t, f) if f in flags.components else sd.value(t, f)
            v = baseline_value(sd.site_type, f, v)
            if v is None:
                continue
            alldays.add(t.date())
            c = bl.compare(f, t, v)
            if c["status"] != "可比較":
                continue
            judged += 1
            if c["deviation"]:
                outside += 1
                days.add(t.date())
        out[f] = {"outside_hours": outside, "judged_hours": judged,
                  "ratio": outside / judged if judged else None,
                  "days_with_deviation": len(days), "days": len(alldays)}
    return out
