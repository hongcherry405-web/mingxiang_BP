"""階段 1:讀檔與缺小時對照表(v7.3 3.1 至 3.3)。

- 編碼 UTF-16LE,Tab 分隔。
- 工地微氣候.csv 前 2 列前置說明(HH、HI)原樣保留,不解讀(企業提供)。
- 日期與小時一律以數值解析(育成北側為 2026/06/01 與 08)。
- 缺小時標 missing,不插補。
"""
from __future__ import annotations

import csv
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta

DATA_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))

# 場域登記(11.1 第 1 步的預先登記)。key 為程式內場域代碼。
SITES = {
    "fishpond": {"file": "專家系統.csv", "type": "fishpond", "name": "魚塭(C22)"},
    "sheep": {"file": "羊舍.csv", "type": "sheep", "name": "羊舍"},
    "ne_corner": {"file": "東北角.csv", "type": "airquality", "name": "東北角"},
    "yucheng1": {"file": "育成一厰.csv", "type": "airquality", "name": "育成一廠"},  # 實際檔名用「厰」
    "yucheng_n": {"file": "育成北側.csv", "type": "airquality", "name": "育成北側"},
    "construction": {"file": "工地微氣候.csv", "type": "construction", "name": "工地微氣候"},
    "river": {"file": "三爺宮溪.csv", "type": "river", "name": "三爺宮溪"},
}

# 欄位標頭 → 程式欄位代碼。標頭去掉「裝置名稱 - 」前綴後比對。
FIELD_ALIASES = {
    "fishpond": {
        "pH1 即時值": "pH1", "pH2 即時值": "pH2", "pH3 即時值": "pH3",
        "DO1水溫": "DO1_temp",
        "ORP1 即時值": "ORP1", "ORP2 即時值": "ORP2", "ORP3 即時值": "ORP3",
        "SC1 即時值": "SC1", "SC2 即時值": "SC2", "SC3 即時值": "SC3",
        "DO1 即時值": "DO1", "DO2 即時值": "DO2", "DO3 即時值": "DO3",
        "OA4 溫度": "OA4_temp", "OA4 濕度": "OA4_rh", "OA4 大氣壓力": "OA4_pressure",
        "OA4 熱指數": "OA4_hi", "OA4 熱危害風險等級": "OA4_grade",
        "UW485 風速": "wind_speed", "UW485 風向": "wind_dir",
        "水位高度": "water_level",
        "CPM 平均相電壓": "cpm_voltage", "CPM 平均電流": "cpm_current_avg",
        "CPM 總電流": "cpm_current_total", "CPM 系統總和功率": "cpm_power",
        "CPM 總和視在功率": "cpm_apparent", "CPM 總和無功功率": "cpm_reactive",
        "CPM 總和功率因數": "cpm_pf", "CPM 頻率": "cpm_freq",
        "CPM 總用電度數": "cpm_kwh", "CPM 釋放有功電度": "cpm_kwh_export",
        "CPM 電感性無功電度": "cpm_kvarh_ind", "CPM 電容性無功電度": "cpm_kvarh_cap",
    },
    "sheep": {
        "南右帆布張 23/24": "canvas_sr_open", "南右帆布收 23/24": "canvas_sr_close",
        "南左帆布張 21/22": "canvas_sl_open", "南左帆布收 21/22": "canvas_sl_close",
        "北右帆布張 29/30": "canvas_nr_open", "北右帆布收 29/30": "canvas_nr_close",
        "北左帆布張 27/28": "canvas_nl_open", "北左帆布收 27/28": "canvas_nl_close",
        "西帆布張 31/32": "canvas_w_open", "西帆布收 31/32": "canvas_w_close",
        "南遮陽張 25/26": "shade_s_open", "南遮陽收 25/26": "shade_s_close",
        "風扇-07": "fan07", "風扇-08": "fan08", "風扇-04": "fan04", "風扇-03": "fan03",
        "ID4-溫度": "id4_temp", "ID4-濕度": "id4_rh", "ID4-CO2": "id4_co2",
        "ID4-NH3": "id4_nh3", "ID4-CH4": "id4_ch4",
        "瞬間雨量": "rain_inst", "10分鐘雨量": "rain_10m", "1小時雨量": "rain_1h",
        "成羊區平均溫度": "adult_temp", "成羊區平均濕度": "adult_rh",
        "成羊區平均CO2": "adult_co2", "成羊區平均NH3": "adult_nh3", "成羊區平均CH4": "adult_ch4",
        "風速": "wind_speed", "風向": "wind_dir",
        "成羊區THI": "adult_thi", "成羊區 加開": "adult_more", "成羊區 減開": "adult_less",
        "仔羊區THI": "kid_thi",
    },
    "airquality": {
        "風速": "wind_speed", "風向": "wind_dir",
        "TEMP": "temp", "溫度": "temp", "RH": "rh", "濕度": "rh",
        "PM2.5": "pm25", "PM10": "pm10", "HCHO": "hcho", "CO": "co",
        "TVOC": "tvoc", "TVOC(PID)": "tvoc", "TVOC PID": "tvoc",
        "訊號強度": "signal", "運轉時間(秒)": "uptime_s", "開機次數(次)": "boot_count",
        "送電時間(秒)": "power_on_s", "電池電壓(V)": "battery_v", "電壓(V)": "voltage_v",
        "4G訊號(CSQ)": "csq",
    },
    "construction": {
        "風速": "wind_speed", "風向": "wind_dir", "溫度": "temp", "濕度": "rh",
        "熱指數": "hi", "危害等級": "device_grade", "PM2.5": "pm25", "PM10": "pm10",
        "噪音": "noise",
    },
    "river": {
        "太陽能電壓": "solar_v", "太陽能電流": "solar_a", "充電電流": "charge_a",
        "電池電量": "battery_pct", "pH": "pH", "pH斜率": "pH_slope", "EC": "EC",
        "EC斜率": "EC_slope", "DO": "DO", "水溫": "water_temp", "DO飽和度": "DO_sat",
        "DO斜率": "DO_slope", "電池電壓(V)": "battery_v",
    },
}


@dataclass
class SiteData:
    site: str
    site_type: str
    name: str
    file: str
    fields: list                     # 程式欄位代碼(依檔案順序)
    headers: dict                    # 欄位代碼 → 原始標頭
    rows: dict                       # datetime → {欄位: float 或 None}
    preamble: list = field(default_factory=list)   # 前置說明列,原樣保留
    unknown_headers: list = field(default_factory=list)
    duplicates: list = field(default_factory=list)  # [{time, rows}] 同一時間出現多列
    conflicts: list = field(default_factory=list)   # [{time, field, values, reason}]
    format_errors: list = field(default_factory=list)  # [{line, reason}] 日期或小時無法解析的列(不進入計算)

    @property
    def times(self):
        return sorted(self.rows)

    @property
    def start(self):
        return min(self.rows)

    @property
    def end(self):
        return max(self.rows)

    def expected_hours(self, start=None, end=None):
        s = start or self.start
        e = end or self.end
        n = int((e - s).total_seconds() // 3600) + 1
        return [s + timedelta(hours=i) for i in range(n)]

    def missing_hours(self, start=None, end=None):
        return [t for t in self.expected_hours(start, end) if t not in self.rows]

    def value(self, t, f):
        r = self.rows.get(t)
        return None if r is None else r.get(f)

    def series(self, f):
        return [(t, self.rows[t].get(f)) for t in self.times]

    def truncated(self, until):
        """只保留 until(含)以前的資料;回放與擴大視窗驗收使用(原則 13)。"""
        return SiteData(self.site, self.site_type, self.name, self.file, self.fields,
                        self.headers, {t: r for t, r in self.rows.items() if t <= until},
                        list(self.preamble), list(self.unknown_headers),
                        [d for d in self.duplicates if d["time"] <= until],
                        [c for c in self.conflicts if c["time"] <= until],
                        list(self.format_errors))


def _parse_num(s):
    s = s.strip()
    if s == "":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _parse_time(date_s, hour_s):
    y, m, d = (int(x) for x in date_s.strip().replace("-", "/").split("/"))
    return datetime(y, m, d) + timedelta(hours=int(float(hour_s.strip())))


def load_site(site, data_dir=DATA_DIR):
    meta = SITES[site]
    path = os.path.join(data_dir, meta["file"])
    with open(path, encoding="utf-16") as fh:   # UTF-16LE(含 BOM)
        lines = fh.read().splitlines()
    return parse_lines(lines, site, meta, "\t")


def _split(line, delimiter):
    if delimiter == "\t":
        return line.split("\t")
    return next(csv.reader([line], delimiter=delimiter))


def find_header(lines, delimiter):
    """回傳標頭列位置(第一格為「日期」);找不到回傳 None。"""
    for i, l in enumerate(lines):
        cells = _split(l, delimiter) if l.strip() else [""]
        if cells and cells[0].strip().lstrip("﻿") == "日期":
            return i
    return None


def parse_lines(lines, site, meta, delimiter):
    """把已解碼的文字列解析成 SiteData。原始 7 份 CSV 與使用者上傳(v7.3 3.8)共用。"""
    hi = find_header(lines, delimiter)
    if hi is None:
        raise ValueError("找不到標頭列(第一欄須為「日期」、第二欄為「小時」)")
    preamble = lines[:hi]
    header = _split(lines[hi], delimiter)
    aliases = FIELD_ALIASES.get(meta["type"], {})
    fields, headers, unknown = [], {}, []
    for h in header[2:]:
        short = h.split(" - ", 1)[1].strip() if " - " in h else h.strip()
        key = aliases.get(short)
        if key is None:
            unknown.append(h)
            key = short
        fields.append(key)
        headers[key] = h
    # 重複與衝突(實作判斷,見實作說明 4 之 9):以「時間+欄位」判定。
    # 同一時間出現多列時逐欄比較:數值全相同只留一筆(duplicate);
    # 數值不同(含一列有值一列空白)即衝突,該欄該小時設為 None 不進入計算,
    # 原值與原因記入 conflicts。不同小時數值相同不是重複,一律保留。
    rows, dup_count, conflicts, seen, fmt_errors = {}, {}, [], {}, []
    for ln, l in enumerate(lines[hi + 1:], start=hi + 2):
        if not l.strip():
            continue
        parts = _split(l, delimiter)
        try:
            t = _parse_time(parts[0], parts[1])
        except (ValueError, IndexError):
            fmt_errors.append({"line": ln, "reason": "日期或小時無法解析,該列不進入計算"})
            continue
        rec = {f: _parse_num(parts[2 + i]) if 2 + i < len(parts) else None
               for i, f in enumerate(fields)}
        if t not in rows:
            rows[t] = rec
            seen[t] = {f: [(ln, v)] for f, v in rec.items()}
            continue
        dup_count[t] = dup_count.get(t, 1) + 1
        for f, v in rec.items():
            seen[t][f].append((ln, v))
    for t in dup_count:
        for f, obs in seen[t].items():
            if len({v for _, v in obs}) > 1:
                rows[t][f] = None
                conflicts.append({"time": t, "field": f,
                                  "values": [{"line": ln, "value": v} for ln, v in obs],
                                  "reason": "同一時間同一欄位有多個不同數值,排除於計算"})
    duplicates = [{"time": t, "rows": n} for t, n in sorted(dup_count.items())]
    return SiteData(site, meta["type"], meta["name"], meta["file"], fields, headers,
                    rows, preamble, unknown, duplicates, conflicts, fmt_errors)


def load_all(data_dir=DATA_DIR):
    return {s: load_site(s, data_dir) for s in SITES}


def completeness(sd: SiteData):
    exp = sd.expected_hours()
    miss = sd.missing_hours()
    return {"site": sd.site, "name": sd.name, "file": sd.file,
            "start": sd.start, "end": sd.end,
            "expected": len(exp), "actual": len(sd.rows), "missing": len(miss),
            "missing_ratio": len(miss) / len(exp) if exp else 0.0}


def missing_segments(sd: SiteData):
    """連續缺資料段:[(起, 迄, 長度小時)]。"""
    segs, cur = [], None
    for t in sd.missing_hours():
        if cur and t == cur[1] + timedelta(hours=1):
            cur[1] = t
        else:
            if cur:
                segs.append(cur)
            cur = [t, t]
    if cur:
        segs.append(cur)
    return [(a, b, int((b - a).total_seconds() // 3600) + 1) for a, b in segs]


def guess_site_type(fields):
    """11.1 第 1 步資料特徵辨識備援:只提示,不寫入登記。"""
    fs = set(fields)
    if {"DO1", "DO2", "DO3", "ORP1"} <= fs:
        return "fishpond"
    if {"adult_thi"} <= fs and any(f.startswith("canvas") for f in fs):
        return "sheep"
    if {"pH_slope", "DO_sat"} <= fs:
        return "river"
    if {"hi", "noise"} <= fs:
        return "construction"
    if {"pm25", "hcho"} <= fs:
        return "airquality"
    return None
