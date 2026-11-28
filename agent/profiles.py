"""欄位屬性 field_profiles 與量測範圍 sensor_specs(v7.9 第 4 節、5.3、11.2)。

每個欄位有五項屬性:
- zero_policy:impossible(不可能為 0)、possible(可能為 0)、redundant(冗餘比對)
- field_kind:measurement(連續量測值)、state、grade、calibration、battery、low_resolution
- r1_group:R1 主機層級檢查群組(同一群組必要欄位同時為 0 才算全數歸零)
- module:同模組連動使用的實體感測元件(共用同一感測元件或同一台設備)
- redundancy_group:R2 第 (2) 款冗餘比對群組

預設值依 11.2 field_profiles 行尾註解;使用者可在首次設定第 2 步覆寫(config 的 field_profiles 為 dict 時)。
新欄位未登記時:zero_policy 視為 possible、field_kind 視為 measurement、不屬任何群組或模組(11.1 第 2 步)。
"""
from __future__ import annotations

# ---------- zero_policy 預設(11.2):大氣壓力與所有濕度欄位為 impossible;魚塭 DO1 至 DO3 為 redundant;其餘 possible
IMPOSSIBLE_ZERO = {
    "fishpond": {"OA4_pressure", "OA4_rh"},
    "sheep": {"adult_rh", "id4_rh"},
    "airquality": {"rh"},
    "construction": {"rh"},
    "river": set(),
}
REDUNDANT = {"fishpond": {"DO1", "DO2", "DO3"}}
REDUNDANCY_GROUPS = {"fishpond": {"DO": ["DO1", "DO2", "DO3"]}}

# ---------- field_kind 預設(11.2)
_STATE_SHEEP = {"canvas_sr_open", "canvas_sr_close", "canvas_sl_open", "canvas_sl_close",
                "canvas_nr_open", "canvas_nr_close", "canvas_nl_open", "canvas_nl_close",
                "canvas_w_open", "canvas_w_close", "shade_s_open", "shade_s_close",
                "fan07", "fan08", "fan04", "fan03", "adult_more", "adult_less"}
FIELD_KIND = {
    "sheep": {**{f: "state" for f in _STATE_SHEEP}, "adult_ch4": "low_resolution"},
    "fishpond": {"OA4_grade": "grade"},
    "construction": {"device_grade": "grade"},
    "river": {"pH_slope": "calibration", "EC_slope": "calibration", "DO_slope": "calibration",
              "battery_pct": "battery"},
    "airquality": {},
}

# ---------- R1 檢查群組(第 4 節 R1)
R1_GROUPS = {
    "fishpond": {
        "water": ["pH1", "pH2", "pH3", "DO1", "DO2", "DO3", "ORP1", "ORP2", "ORP3",
                  "SC1", "SC2", "SC3", "DO1_temp"],
        "OA4": ["OA4_temp", "OA4_rh", "OA4_pressure"],
    },
    "airquality": {"station": ["temp", "rh", "pm25", "pm10"]},
    "river": {"station": ["pH", "DO", "water_temp"]},
    "sheep": {"adult": ["adult_temp", "adult_rh", "adult_co2"]},
    "construction": {"station": ["temp", "rh", "noise"]},
}

# ---------- 同模組連動的 module(11.2;河川依 3.2【廠商】,工地依 CW9 選配代碼【廠商】,空品站與羊舍平均值【假設】)
MODULES = {
    "fishpond": {
        "DO1": ["DO1", "DO1_temp"], "DO2": ["DO2"], "DO3": ["DO3"],
        "pH1": ["pH1"], "pH2": ["pH2"], "pH3": ["pH3"],
        "ORP1": ["ORP1"], "ORP2": ["ORP2"], "ORP3": ["ORP3"],
        "SC1": ["SC1"], "SC2": ["SC2"], "SC3": ["SC3"],
        "OA4": ["OA4_temp", "OA4_rh", "OA4_pressure", "OA4_hi", "OA4_grade"],
    },
    "river": {
        "DO485": ["DO", "water_temp", "DO_sat", "DO_slope"],
        "pH485": ["pH", "pH_slope"],
        "EC485": ["EC", "EC_slope"],
        "CB": ["solar_v", "solar_a", "charge_a", "battery_pct", "battery_v"],
    },
    "construction": {
        "TRHI": ["temp", "rh", "hi", "device_grade"], "P2": ["pm25"], "P1": ["pm10"],
        "dB": ["noise"], "wind": ["wind_speed", "wind_dir"],
    },
    "airquality": {
        "THRH": ["temp", "rh"], "PM25": ["pm25"], "PM10": ["pm10"], "HCHO": ["hcho"],
        "CO": ["co"], "TVOC": ["tvoc"], "wind": ["wind_speed", "wind_dir"],
    },
    "sheep": {"ID4": ["id4_temp", "id4_rh", "id4_co2", "id4_nh3", "id4_ch4"]},
}

# 模組名稱的顯示用文字
MODULE_LABEL = {"DO485": "DO485", "pH485": "pH485", "EC485": "EC485", "CB": "CB 電源",
                "TRHI": "CW9 TRHI 溫濕度模組", "THRH": "溫濕度模組", "OA4": "OA4 氣象模組"}

# ---------- 量測範圍 sensor_specs(5.3)。每筆須附廠商文件出處
DEFAULT_SENSOR_SPECS = {
    "CW9": {"pm25": [0, 1000], "pm10": [0, 1200], "noise": [30, 120], "temp": [-40, 125], "rh": [0, 100],
            "source": "CW9 操作手冊 V1.10,2024/01/15,第 7 頁"},
}
# 只有 PM 欄位在讀值恰等於上限時標「達量測上限」(5.3、第 4 節 R4)
UPPER_LIMIT_FIELDS = ("pm25", "pm10")

# 熱指數欄位:為 0 時依 5.3 判讀(工地與魚塭 OA4 相同),不適用達量測下限
HEAT_INDEX = {"construction": ("hi", "temp", "device_grade"), "fishpond": ("OA4_hi", "OA4_temp", "OA4_grade")}


class FieldProfiles:
    """一個場域類型的欄位屬性查詢;overrides 為 config field_profiles 的 dict 值(可為 None)。"""

    def __init__(self, site_type, fields, overrides=None):
        self.site_type = site_type
        self.fields = list(fields)
        ov = (overrides or {}).get(site_type, {}) if isinstance(overrides, dict) else {}
        self._ov = ov.get("fields", {}) if isinstance(ov, dict) else {}
        r1 = ov.get("r1_groups") if isinstance(ov, dict) else None
        mods = ov.get("modules") if isinstance(ov, dict) else None
        red = ov.get("redundancy_groups") if isinstance(ov, dict) else None
        self.r1_groups = {g: [f for f in fs if f in self.fields]
                          for g, fs in (r1 or R1_GROUPS.get(site_type, {})).items()}
        self.r1_groups = {g: fs for g, fs in self.r1_groups.items() if fs}
        self.modules = {}
        for m, fs in (mods or MODULES.get(site_type, {})).items():
            for f in fs:
                if f in self.fields:
                    self.modules.setdefault(m, []).append(f)
        assigned = {f for fs in self.modules.values() for f in fs}
        for f in self.fields:            # 其他欄位各自一組
            if f not in assigned:
                self.modules[f] = [f]
        self.module_of = {f: m for m, fs in self.modules.items() for f in fs}
        self.redundancy_groups = {g: [f for f in fs if f in self.fields]
                                  for g, fs in (red or REDUNDANCY_GROUPS.get(site_type, {})).items()}
        self.redundancy_of = {f: g for g, fs in self.redundancy_groups.items() for f in fs}

    def zero_policy(self, f):
        o = self._ov.get(f, {}).get("zero_policy")
        if o:
            return o
        if f in IMPOSSIBLE_ZERO.get(self.site_type, set()):
            return "impossible"
        if f in REDUNDANT.get(self.site_type, set()):
            return "redundant"
        return "possible"

    def field_kind(self, f):
        o = self._ov.get(f, {}).get("field_kind")
        if o:
            return o
        return FIELD_KIND.get(self.site_type, {}).get(f, "measurement")

    def module_peers(self, f):
        m = self.module_of.get(f)
        return [g for g in self.modules.get(m, []) if g != f]

    def as_dict(self):
        return {f: {"zero_policy": self.zero_policy(f), "field_kind": self.field_kind(f),
                    "r1_group": next((g for g, fs in self.r1_groups.items() if f in fs), None),
                    "module": self.module_of.get(f),
                    "redundancy_group": self.redundancy_of.get(f)} for f in self.fields}


def resolve_specs(cfg, site_type):
    """回傳 {欄位: (下限, 上限, 出處)}。目前只有工地站依型號帶出 sensor_specs(5.3);
    pm_range_override 填寫時優先;型號不在規格表內也沒有直接填寫時,PM 不做量測範圍判斷。"""
    if site_type != "construction" or cfg is None:
        return {}
    specs = cfg.raw("sensor_specs") if cfg.has("sensor_specs") else DEFAULT_SENSOR_SPECS
    model = cfg.raw("construction_sensor_model") if cfg.has("construction_sensor_model") else "CW9"
    out = {}
    sp = (specs or {}).get(model) if model else None
    if sp:
        src = sp.get("source", "")
        for f, rng in sp.items():
            if f != "source" and isinstance(rng, (list, tuple)) and len(rng) == 2:
                out[f] = (rng[0], rng[1], f"{model}:{src}【廠商】")
    ov = cfg.raw("pm_range_override") if cfg.has("pm_range_override") else None
    if isinstance(ov, dict):
        for f in UPPER_LIMIT_FIELDS:
            if isinstance(ov.get(f), (list, tuple)) and len(ov[f]) == 2:
                out[f] = (ov[f][0], ov[f][1], "pm_range_override(使用者直接指定)")
    return out


def fmt_upper(v):
    return f"≥{v:g}(達量測上限)"


def fmt_lower(v=None):
    return "≤偵測下限(達量測下限)"
