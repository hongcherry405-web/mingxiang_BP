"""階段 7:河川單項與綜合指標(v7.9 5.5)。

- DO 取位【設計】:有效 DO 由原始十進位讀值一次修整至小數一位,四捨六入五成雙;原始值低於 2.0 一律 10 點(安全側)
- DO 分數帶【官方端點,環境部 RPI】:D ≥ 6.5 為 1;4.6 ≤ D < 6.5 為 3;2.0 ≤ D ≤ 4.5 為 6;D < 2.0 為 10
- 單項稱「DO 預警」,RPI 另列;RPI 缺項顯示「資料不足」,以四項點數的原始平均判級,顯示兩位小數
- 地面水體分類 2017 版附表一【官方】,不指定類別,與甲至戊比較
- RPI【官方】、WQI【學術,溫氏】、GI【設計】:缺任一輸入即「無法計算」並列出缺項(原則 1)
"""
from __future__ import annotations

import math
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_EVEN

RIVER_CLASSES = [  # (類別, pH 下限, pH 上限, DO 下限)
    ("甲", 6.5, 8.5, 6.5),
    ("乙", 6.5, 9.0, 5.5),
    ("丙", 6.5, 9.0, 4.5),
    ("丁", 6.0, 9.0, 3.0),
    ("戊", 6.0, 9.0, 2.0),
]
STANDARD_NOTE = "依 2017 版附表一;2026 年修正涉及氨氮與大腸桿菌,本 Agent 未納入"


def do_round(raw):
    """5.5.2 河川 DO 取位(v7.7)【設計】:由原始十進位讀值一次修整至小數點後一位,四捨六入五成雙。
    以 repr 取得原始十進位字串,避免二進位浮點誤差及多次修整。"""
    if raw is None:
        return None
    return float(Decimal(repr(float(raw))).quantize(Decimal("0.1"), ROUND_HALF_EVEN))


def do_band(raw):
    """DO 點數(1、3、6、10)。2.0 界線採安全側判斷:原始讀值低於 2.0 一律 10 點,不因進位到 2.0 而降為 6 點。"""
    if raw is None:
        return None
    if raw < 2.0:
        return 10
    d = do_round(raw)
    if d >= 6.5:
        return 1
    if d >= 4.6:
        return 3
    return 6          # 2.0 ≤ D ≤ 4.5


BAND_LIGHT = {1: "正常", 3: "注意", 6: "警告", 10: "危險"}
BAND_COLOR = {1: "綠", 3: "黃", 6: "橘", 10: "紅"}
BAND_TEXT = {1: "1 點(D ≥ 6.5)", 3: "3 點(4.6 ≤ D < 6.5)", 6: "6 點(2.0 ≤ D ≤ 4.5)",
             10: "10 點(D < 2.0)"}


def ph_light(ph):
    if ph is None:
        return None
    return "正常" if 6.0 <= ph <= 9.0 else "警告"


def class_comparison(do=None, ph=None):
    """與甲至戊各類別比較(5.5.1)。"""
    ok, ng = [], []
    for c, plo, phi, dlo in RIVER_CLASSES:
        good = True
        if do is not None and do < dlo:
            good = False
        if ph is not None and not (plo <= ph <= phi):
            good = False
        (ok if good else ng).append(c)
    parts = []
    if ok:
        parts.append("符合" + "、".join(ok) + "類")
    if ng:
        parts.append("不符合" + "、".join(ng) + "類")
    what = "、".join(x for x, v in (("DO", do), ("pH", ph)) if v is not None)
    return {"meets": ok, "fails": ng,
            "text": f"{what}:" + ",".join(parts) + f"({STANDARD_NOTE})【官方】"}


# ---------------- RPI ----------------
def _band4(v, one, three, six):
    """依 5.5.3 表的明確不等式計分;落在兩帶之間(位數不符)回傳 None,視為無有效計分結果。"""
    if v is None:
        return None
    if one(v):
        return 1
    if three(v):
        return 3
    if six(v):
        return 6
    return None


def rpi_points(do=None, bod5=None, ss=None, nh3n=None):
    p = {}
    if do is not None:
        p["DO"] = do_band(do)
    if bod5 is not None:
        p["BOD5"] = _band4(bod5, lambda v: v <= 3.0, lambda v: 3.0 < v <= 4.9, lambda v: 5.0 <= v <= 15.0) \
            or (10 if bod5 > 15.0 else None)
    if ss is not None:
        p["SS"] = _band4(ss, lambda v: v <= 20.0, lambda v: 20.0 < v <= 49.9, lambda v: 50.0 <= v <= 100) \
            or (10 if ss > 100 else None)
    if nh3n is not None:
        p["NH3-N"] = _band4(nh3n, lambda v: v <= 0.50, lambda v: 0.50 < v <= 0.99, lambda v: 1.00 <= v <= 3.00) \
            or (10 if nh3n > 3.00 else None)
    return p


def rpi_level(r):
    """以四項點數的原始平均 S 判定(5.5.3)。3.0 < S < 3.1 不會出現(平均只落在 0.25 的倍數)。"""
    if r <= 2.0:
        return "未(稍)受污染"
    if r <= 3.0:
        return "輕度污染"
    if r <= 6.0:
        return "中度污染"
    return "嚴重污染"


def rpi(do=None, bod5=None, ss=None, nh3n=None, note=""):
    names = {"DO": do, "BOD5": bod5, "SS": ss, "氨氮": nh3n}
    missing = [k for k, v in names.items() if v is None]
    p = rpi_points(do, bod5, ss, nh3n)
    key = {"DO": "DO", "BOD5": "BOD5", "SS": "SS", "氨氮": "NH3-N"}
    invalid = [k for k, v in names.items() if v is not None and p.get(key[k]) is None]
    if missing or invalid:
        bad = missing + [f"{k}(無有效計分結果)" for k in invalid]
        return {"index": "RPI", "result": "資料不足", "missing": bad,
                "text": f"RPI 資料不足,缺 {'、'.join(bad)}(4 項中僅有 {4 - len(bad)} 項有效)【官方】"}
    val = sum(p.values()) / 4
    return {"index": "RPI", "result": val, "display": f"{val:.2f}", "points": p, "level": rpi_level(val),
            "text": f"RPI = {val:.2f}({rpi_level(val)})【官方】{note}"}


# ---------------- WQI(溫氏) ----------------
W7 = {"DO": 0.24, "BOD5": 0.18, "pH": 0.13, "NH3N": 0.15, "coliform": 0.12, "SS": 0.11, "TP": 0.07}
W6 = {"DO": 0.26, "BOD5": 0.19, "pH": 0.14, "NH3N": 0.16, "coliform": 0.13, "SS": 0.12}
WQI_NAMES = {"DO": "DO", "BOD5": "BOD5", "pH": "pH", "NH3N": "氨氮", "coliform": "大腸桿菌群",
             "SS": "SS", "TP": "總磷"}


def _clip(q):
    return max(0.0, min(100.0, q))


def q_do(x):  # 飽和度小數
    if x == 0:
        return 0.0
    if x > 1.4:
        return 50.0
    return _clip(200.5 * x**6 - 738.28 * x**5 + 1020.1 * x**4 - 811.71 * x**3
                 + 412.24 * x**2 + 15.521 * x - 0.0045)


def q_bod5(b):
    if b == 0:
        return 100.0
    if b > 30:
        return 0.0
    return _clip((-31.24 * b + 943.3) / (b + 9.337))


def q_ph(p):
    if p < 5 or p > 10:
        return 0.0
    if p <= 7.5:
        return _clip(-2.6667 * p**3 + 48 * p**2 - 255.33 * p + 440)
    return _clip(-2.3333 * p**3 + 60.5 * p**2 - 547.17 * p + 1785)


def q_nh3n(n):
    if n == 0:
        return 100.0
    if n >= 6:
        return 0.0
    if n < 1:
        return _clip(29.665 * n**2 - 88.871 * n + 99.339)
    return _clip(0.6667 * n**2 - 12.667 * n + 52)


def q_coliform(x):  # Log(MPN/100mL)
    if x > 6:
        return 0.0
    if x <= 3.7:
        return _clip(-0.0308 * x**2 - 5.8335 * x + 100)
    return _clip(10.836 * x**2 - 138.72 * x + 442.3)


def q_ss(s):
    if s > 1000:
        return 0.0
    return _clip((0.01161 * s**2 - 21.29 * s + 9594) / (s + 95.62))


def q_tp(p):
    if p > 3.0:
        return 0.0
    if p < 0.1:
        return _clip(100 * math.exp(-5.1382 * p))
    return _clip(1.2939 * p**3 - 4.199 * p**2 - 19.611 * p + 61.651)


QFUNC = {"DO": q_do, "BOD5": q_bod5, "pH": q_ph, "NH3N": q_nh3n, "coliform": q_coliform,
         "SS": q_ss, "TP": q_tp}


def wqi_level(w):
    """5.5.3 WQI 等級【設計】:先以十進位四捨五入至整數再套用分級。"""
    from decimal import ROUND_HALF_UP
    w = int(Decimal(repr(float(w))).quantize(Decimal(1), ROUND_HALF_UP))
    if w >= 86:
        return "優良"
    if w >= 71:
        return "良好"
    if w >= 51:
        return "中等"
    if w >= 31:
        return "中下"
    if w >= 16:
        return "不良"
    return "惡劣"


ALGO_NOTE = "演算法:通用加權平均,溫氏權重(桃園市政府轉引溫清光,民國 97 年)"


def wqi(do_sat=None, bod5=None, ph=None, nh3n=None, coliform_log_mpn=None, ss=None, tp=None,
        heavy_metal_exceed=None):
    vals = {"DO": do_sat, "BOD5": bod5, "pH": ph, "NH3N": nh3n, "coliform": coliform_log_mpn,
            "SS": ss, "TP": tp}
    six = [k for k in W6]
    missing6 = [WQI_NAMES[k] for k in six if vals[k] is None]
    if missing6:
        missing = missing6 + (["總磷"] if tp is None else [])
        have = [WQI_NAMES[k] for k, v in vals.items() if v is not None]
        return {"index": "WQI", "result": "無法計算", "missing": missing,
                "text": f"WQI 無法計算,缺 {'、'.join(missing)}(7 項中僅有 {'、'.join(have) or '無'});{ALGO_NOTE}【學術】"}
    if heavy_metal_exceed:
        return {"index": "WQI", "result": 0.0, "level": "惡劣", "text": "重金屬超過標準,WQI 為 0【學術】"}
    weights = W7 if tp is not None else W6
    q = {k: QFUNC[k](vals[k]) for k in weights}
    w = sum(weights[k] * q[k] for k in weights) / sum(weights.values())
    hm = "" if heavy_metal_exceed is False else ";重金屬條件未查核"
    return {"index": "WQI", "result": w, "subindex": q, "weights": "7 項" if tp is not None else "6 項(無總磷)",
            "level": wqi_level(w), "heavy_metal": "未查核" if heavy_metal_exceed is None else "已查核",
            "text": f"WQI = {w:.2f}({wqi_level(w)}{hm});{ALGO_NOTE}【學術】"}


GI_NUM = ["Achnanthes", "Cocconeis", "Cymbella"]
GI_DEN = ["Cyclotella", "Melosira", "Nitzschia"]


def gi(counts=None):
    counts = counts or {}
    missing = [g for g in GI_NUM + GI_DEN if counts.get(g) is None]
    if missing:
        return {"index": "GI", "result": "無法計算", "missing": ["六個藻屬的顯微鏡計數"] if len(missing) == 6 else missing,
                "text": "GI 無法計算,缺六個藻屬的顯微鏡計數(0/6);GI 定義為本專案設計假設【設計】"}
    den = sum(counts[g] for g in GI_DEN)
    if den == 0:
        return {"index": "GI", "result": "無法計算", "missing": [], "text": "GI 分母為 0,無法計算【設計】"}
    v = sum(counts[g] for g in GI_NUM) / den
    return {"index": "GI", "result": v, "text": f"GI 比值 = {v:.3f}(不給等級)【設計】"}


def composite_indices(do=None, do_sat=None, ph=None, lab=None):
    """現場只提供 DO 與 pH;實驗室回填值(5.5.4)可讓 RPI 計算。"""
    lab = lab or {}
    r = rpi(do, lab.get("BOD5"), lab.get("SS"), lab.get("NH3N"),
            note="(單次採樣值,非長期平均)" if lab else "")
    w = wqi(do_sat, lab.get("BOD5"), ph, lab.get("NH3N"), lab.get("coliform"), lab.get("SS"), lab.get("TP"))
    g = gi(lab.get("algae"))
    return [r, w, g]


# ---------------- 低溶氧事件與每日 pH 範圍(5.5.2,v7.6) ----------------
def low_do_events(flags, start=None, end=None, asof=None):
    """以修整後 DO 低於 2.0(10 點帶)為門檻;遇到缺值或被硬旗標排除的小時即中斷(與 R7 的計數規則不同)。
    回傳 [{start, end, hours, open_start, open_end}];事件延伸到統計期間起點或終點時標「完整起訖時間不明」。"""
    tl = [t for t in flags.timeline if (start is None or t >= start) and (end is None or t <= end)
          and (asof is None or t <= asof)]
    out, cur = [], None
    for t in tl:
        v = flags.usable(t, "DO", asof)
        low = v is not None and do_band(v) == 10
        if low:
            if cur is None:
                cur = {"start": t, "end": t, "hours": 0}
            cur["end"] = t
            cur["hours"] += 1
        elif cur is not None:
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    for e in out:
        e["open_start"] = bool(tl) and e["start"] == tl[0]
        e["open_end"] = bool(tl) and e["end"] == tl[-1]
        e["note"] = "完整起訖時間不明" if (e["open_start"] or e["open_end"]) else ""
    return out


def daily_ph(flags, start=None, end=None, asof=None):
    """每個日曆日的有效 pH 最低值、最高值、各自出現時間與有效小時數;被硬旗標排除的小時不列入。只作摘要。"""
    days = {}
    for t in flags.timeline:
        if (start and t < start) or (end and t > end) or (asof and t > asof):
            continue
        v = flags.usable(t, "pH", asof)
        if v is None:
            continue
        d = days.setdefault(t.date(), {"date": t.date().isoformat(), "min": v, "min_at": t, "max": v, "max_at": t, "hours": 0})
        d["hours"] += 1
        if v < d["min"]:
            d["min"], d["min_at"] = v, t
        if v > d["max"]:
            d["max"], d["max_at"] = v, t
    return [days[k] for k in sorted(days)]


# ---------------- 14.3 第 1、3 項的河川查核(v7.6) ----------------
def do_sat_zero_pending(sd, start=None, end=None):
    """14.3 第 3 項【設計】:同一小時原始 DO 達 2.0 mg/L 以上且 DO 飽和度回報 0% 時列為「待查」。
    依據:飽和度為實測 DO 除以依水溫、氣壓與鹽度計算的溶解度(USGS DOTABLES)【國外】。
    只作讀值一致性查核,不重算飽和度,不屬 R1 至 R8,不改變 sensor_trust、動作或等級。"""
    out = []
    for t in sd.times:
        if (start and t < start) or (end and t > end):
            continue
        do, sat = sd.value(t, "DO"), sd.value(t, "DO_sat")
        if do is not None and sat is not None and do >= 2.0 and sat == 0:
            out.append({"time": t, "DO": do, "water_temp": sd.value(t, "water_temp"), "DO_sat": sat})
    return out


POWER_FIELDS = (("battery_v", "電池電壓"), ("battery_pct", "電池電量"), ("charge_a", "充電電流"))


def power_around_gaps(sd, start, end):
    """14.3 第 1 項(v7.6):缺資料時段並列中斷前最後一筆、中斷後第一筆可取得的供電讀值與紀錄時間。
    欄位定義依 JNC CB 使用手冊與通訊總表【廠商】。只供人工查驗,不推論中斷原因。"""
    hours = [start + timedelta(hours=k) for k in range(int((end - start).total_seconds() // 3600) + 1)]
    gaps, cur = [], None
    for t in hours:
        if t < sd.start or t > sd.end:
            continue
        if t not in sd.rows:
            cur = [t, t] if cur is None else [cur[0], t]
        elif cur is not None:
            gaps.append(cur)
            cur = None
    if cur is not None:
        gaps.append(cur)
    out = []
    for a, b in gaps:
        before = max((t for t in sd.rows if t < a), default=None)
        after = min((t for t in sd.rows if t > b), default=None)

        def pick(t):
            if t is None:
                return "資料不足"
            vals = {lab: sd.value(t, f) for f, lab in POWER_FIELDS}
            if all(v is None for v in vals.values()):
                return "資料不足"
            return {"time": t.isoformat(sep=" "), **{k: ("資料不足" if v is None else v) for k, v in vals.items()}}
        out.append({"gap_start": a.isoformat(sep=" "), "gap_end": b.isoformat(sep=" "),
                    "before": pick(before), "after": pick(after)})
    return out
