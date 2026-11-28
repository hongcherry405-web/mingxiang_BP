"""階段 9a:趨勢預測(v7.3 第 7 節)。

- 只做簡單外推:窗口 forecast_hours 筆有效值的最小平方線性回歸。
- 不輸出預測數值,只輸出「是否將跨越門檻」與預計跨越時間、可靠度(7.2、7.4)。
- 窗口內有旗標或缺值時不預測;旗標或缺值消失後要再累積滿 forecast_hours 的乾淨資料
  (窗口本身即為最近 forecast_hours 小時,條件自然成立)。
- 啟用範圍依 forecast_enabled_by_site:只有魚塭夜間預設啟用。
"""
from __future__ import annotations

from datetime import timedelta

BACKTEST_NOTE = {  # 7.2 回測數字【資料】,其餘場域開啟時必須附上
    "river": "本場域回測表現不佳:河川 DO 門檻 2.0 的召回率 0.13;+6h 外推 MAE 1.908,持續值 1.000【資料】",
    "sheep": "本場域回測表現不佳:羊舍 THI 門檻 85 精確率 0.52、召回率 0.39;+6h 外推 MAE 4.143,持續值 2.577【資料】",
    "construction": "本場域回測表現不佳:工地熱指數門檻 26.7 精確率 0.23、召回率 0.02;+6h 外推 MAE 4.224,持續值 1.841【資料】",
    "airquality": "本場域回測表現不佳:空品即時 PM2.5 的 +1h 外推 MAE 東北角 0.921、育成一廠 1.296,皆輸給持續值 0.628、0.835;"
                  "橘色(30.5)+6h 預警精確率 0.24 至 0.30、召回率 0.30 至 0.54【資料】",
}
NIGHT_HOURS = (20, 21, 22, 23, 0, 1, 2, 3)
DAWN_HOUR = 7


def linfit(ys):
    n = len(ys)
    xs = range(n)
    mx = (n - 1) / 2
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - b * mx, b


def window(flags, t, f, n):
    """最近 n 小時(含 t)的有效值;任一缺值或旗標回傳 None。每小時以當下判定(只用當下以前資料)。"""
    vals = []
    for k in range(n - 1, -1, -1):
        tt = t - timedelta(hours=k)
        v = flags.usable(tt, f, asof=t)
        if v is None:
            return None
        vals.append(v)
    return vals


def reliability(vals, direction):
    """direction=-1 表示朝門檻下降。單調朝門檻方向為高,否則中(7.4)。"""
    diffs = [b - a for a, b in zip(vals, vals[1:])]
    if direction < 0:
        mono = all(d <= 0 for d in diffs) and any(d < 0 for d in diffs)
    else:
        mono = all(d >= 0 for d in diffs) and any(d > 0 for d in diffs)
    return "高" if mono else "中"


def predict_crossing(vals, threshold, horizon, direction=-1):
    """回傳第一個外推點跨越門檻的步數(1..horizon),沒有則 None。"""
    a, b = linfit(vals)
    n = len(vals)
    for k in range(1, horizon + 1):
        y = a + b * (n - 1 + k)
        if (direction < 0 and y < threshold) or (direction > 0 and y > threshold):
            return k
    return None


def fishpond_night(flags, t, f, threshold, n=6):
    """7.3 魚塭夜間溶氧:20:00 至 03:00 外推至 07:00,預測是否低於門檻。"""
    base = {"method": "extrapolation", "model_version": None, "crossing_time": None,
            "reliability": "不預測", "note": ""}
    if t.hour not in NIGHT_HOURS:
        base["note"] = "非夜間預測時段(20:00 至 03:00)"
        return base
    vals = window(flags, t, f, n)
    if vals is None:
        base["note"] = "窗口內有旗標或缺值,不預測"
        return base
    if vals[-1] < threshold:
        base["note"] = "目前已低於門檻,不做跨越預測"
        return base
    dawn = (t + timedelta(days=1) if t.hour >= 20 else t).replace(hour=DAWN_HOUR)
    horizon = int((dawn - t).total_seconds() // 3600)
    k = predict_crossing(vals, threshold, horizon, -1)
    base["reliability"] = reliability(vals, -1)
    if k is None:
        base["note"] = f"外推至 07:00 未低於門檻 {threshold} mg/L"
        base["crosses"] = False
    else:
        base["crossing_time"] = (t + timedelta(hours=k)).isoformat(sep=" ")
        base["crosses"] = True
        base["note"] = f"外推預計於天亮前低於門檻 {threshold} mg/L(只輸出跨越時間,不輸出預測數值)"
    return base


def generic(flags, t, f, threshold, n, site_type, direction=1):
    """其他場域(預設不啟用);開啟時附回測表現不佳說明。"""
    base = {"method": "extrapolation", "model_version": None, "crossing_time": None,
            "reliability": "不預測", "note": BACKTEST_NOTE.get(site_type, "")}
    vals = window(flags, t, f, n)
    if vals is None:
        base["note"] += ";窗口內有旗標或缺值,不預測"
        return base
    k = predict_crossing(vals, threshold, n, direction)
    base["reliability"] = reliability(vals, direction)
    if k:
        base["crossing_time"] = (t + timedelta(hours=k)).isoformat(sep=" ")
        base["crosses"] = True
    return base


def backtest_fishpond_night(sd, flags, f, threshold, n=6):
    """7.2 回測結果二的重現:回傳 (TP, FP, FN, TN)。"""
    tp = fp = fn = tn = 0
    for t in sd.times:
        if t.hour not in NIGHT_HOURS:
            continue
        vals = window(flags, t, f, n)
        if vals is None or vals[-1] < threshold:
            continue
        dawn = (t + timedelta(days=1) if t.hour >= 20 else t).replace(hour=DAWN_HOUR)
        horizon = int((dawn - t).total_seconds() // 3600)
        pred = predict_crossing(vals, threshold, horizon, -1) is not None
        actual_vals = [flags.usable(t + timedelta(hours=k), f, asof=t + timedelta(hours=k))
                       for k in range(1, horizon + 1)]
        actual_vals = [v for v in actual_vals if v is not None]
        if not actual_vals:
            continue
        act = min(actual_vals) < threshold
        if pred and act:
            tp += 1
        elif pred:
            fp += 1
        elif act:
            fn += 1
        else:
            tn += 1
    return tp, fp, fn, tn
