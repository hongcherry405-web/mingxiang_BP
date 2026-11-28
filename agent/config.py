"""階段 2:config 讀寫與參數狀態規則(v7.9 11.2、11.3)。

狀態:
- default_pending:數值型預設值,確認前不啟用。
- default_adopted:非數值預設設定,照常使用,輸出帶「預設值,尚未確認」。
- set:使用者已確認或填寫。
- unset:沒有值,依各參數的預設行為運作。

設定檔以 JSON 儲存(結構與 11.2 的 YAML 範例一一對應;只用標準函式庫)。
金鑰不屬於 config,只以「已設定/未設定」呈現。
"""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime

CONFIG_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "config"))
DEFAULT_CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

ENV_KEYS = ("CWA_API_KEY", "MOENV_API_KEY", "ANTHROPIC_API_KEY", "AGENT_DB_DSN")

# 11.1 第 20 步:正式運行的基礎設定(v7.7)。四項確認前不得切換為 mode: live
BASE_PARAMS = ("flat_hours", "data_gap_hours", "anomaly_ratio_min_hours", "selfcheck_hour")

# 舊版參數,v7.6 起(pm10_cap_confirmed)與 v7.7 起(notify_timeout_min、F6)刪除
REMOVED_PARAMS = ("pm10_cap_confirmed", "notify_timeout_min")

# (預設值, 狀態, 來源等級, 說明 / 未設定時的預設行為)
DEFAULT_PARAMS = {
    "flat_hours": (24, "default_pending", "假設", "R3 連續相同讀數門檻,也是感測器異常占比窗口"),
    "forecast_hours": (6, "default_pending", "假設", "趨勢外推窗口"),
    "sensor_gap": (2, "default_pending", "設計", "R7 魚塭 DO 群組差距門檻 mg/L"),
    "sensor_gap_hours": (6, "default_pending", "設計", "R7 魚塭 DO 群組連續小時數"),
    "fish_species": (None, "unset", "企業提供", "未填:使用 5.4.1 通用預設門檻並標明國外來源"),
    "do_stress_mgL": (3, "default_pending", "國外", "DO 壓力門檻(魚種未填時)"),
    "do_critical_mgL": (1.5, "default_pending", "國外", "DO 危險門檻"),
    "aeration_trigger_mgL": (4, "default_pending", "國外", "建議曝氣門檻(魚種未填時)"),
    # 選定魚種時由設定流程改為 default_pending,第 20 步確認後為 set
    "species_do_confirmed": (False, "unset", "台灣研究", "未選魚種:不適用;選定後 5.4.2 該列 DO 四級門檻須逐項確認"),
    "species_table_enabled": (True, "default_adopted", "設計", "5.4.2 選定魚種後套用對照表"),
    "generic_do_normal_mgL": (5, "default_pending", "業界", "5.4.3 通用基準正常下限"),
    "generic_do_warn_mgL": (3, "default_pending", "業界", "5.4.3 通用基準警告線"),
    "water_use_compare_enabled": (True, "default_adopted", "官方", "5.4.4 水產用水基準比較,只作證據"),
    "aeration_devices": (None, "unset", "企業提供", "未填:不指定設備,needs_human_confirm=true"),
    "river_class": ("unspecified", "default_adopted", "官方", "不指定,與甲至戊比較"),
    "river_standard_version": ("2017", "default_adopted", "官方", "2017 版附表一"),
    "water_temp_jump_C": (8, "default_pending", "設計", "RV-03 水溫急升門檻"),
    "water_temp_cooldown_days": (3, "default_pending", "設計", "RV-03 冷卻期"),
    "sampling_cooldown_days": (7, "default_pending", "設計", "RV-04 附帶採樣最短間隔"),
    "sampling_items": (["BOD5", "SS", "NH3N"], "default_adopted", "設計", "可選加大腸桿菌群、總磷"),
    "standalone_sampling_task": (False, "default_adopted", "設計", "RV-05 預設關閉"),
    "noise_zone_class": (None, "unset", "企業提供", "未填:只輸出數值與趨勢"),
    "noise_limit_db": (None, "unset", "企業提供", "未填:只輸出數值與趨勢"),
    "sheep_nh3_ref": (7, "default_pending", "台灣研究", "羊舍 NH3 參考值 ppm"),
    "sheep_co2_ref": (1500, "default_pending", "台灣研究", "羊舍 CO2 參考值 ppm"),
    "sheep_thi_normal_max": (82, "default_pending", "國外", "THI 小於此值為正常"),
    "sheep_thi_severe_gt": (85, "default_pending", "台灣研究", "THI 大於此值為嚴重"),
    "ec_unit": (None, "unset", "企業提供", "未填:EC 不參與判斷"),
    "field_profiles": ("default", "default_adopted", "設計",
                       "第 4 節:每欄 zero_policy、field_kind、r1_group、module、redundancy_group(預設值見 agent/profiles.py)"),
    "device_error_codes": (None, "unset", "企業提供", "未填:不因錯誤碼排除讀值(R2 第 (3) 款)"),
    "construction_sensor_model": ("CW9", "default_adopted", "假設", "工地站感測器型號;量測範圍依 sensor_specs 帶出(5.3)"),
    "pm_range_override": (None, "unset", "企業提供", "使用者直接指定的 PM2.5、PM10 上下限,填寫時優先於型號規格"),
    "sensor_specs": ({"CW9": {"pm25": [0, 1000], "pm10": [0, 1200], "noise": [30, 120], "temp": [-40, 125],
                              "rh": [0, 100], "source": "CW9 操作手冊 V1.10,2024/01/15,第 7 頁"}},
                     "default_adopted", "廠商", "每筆須附廠商文件出處;不得自行填入沒有出處的規格"),
    "hh_hi_meaning": (None, "unset", "企業提供", "未填:原樣保留不解讀"),
    "device_state_map": (None, "unset", "企業提供", "未填:不指定設備級別,動作降為 notify_only"),
    "id4_sensor_location": (None, "unset", "企業提供", "未填:ID4 只做趨勢"),
    "min_judgement_sets": ("default", "default_adopted", "假設", "第 6 節預設最小判斷集"),
    "goals_enabled": ("default", "default_adopted", "設計", "9.2 主次目標全部啟用"),
    "optional_actions_enabled": ([], "set", "設計", "可選動作預設全部關閉"),
    "auto_execute_whitelist": ([], "set", "設計", "自動執行白名單預設全部關閉"),
    "data_gap_hours": (3, "default_pending", "設計", "F1 資料中斷判定"),
    "backup_role": ("site_manager", "default_adopted", "設計", "備援角色;13.7 逾期提醒對象"),
    "check_after_by_action": ({"fishpond_night_aeration": 2, "default": 3}, "default_pending", "設計", "14.2.2 成效歸因檢查窗口(小時)"),
    "role_map": ({}, "unset", "企業提供", "未填:任務只標角色名稱"),
    "task_overdue_days": (None, "unset", "設計", "13.7 逾期提醒,依 P1 至 P4 各一個天數;未填:只列已開立天數"),
    "forecast_enabled_by_site": ({"fishpond_night": True, "river": False, "sheep": False,
                                  "construction": False, "airquality": False},
                                 "default_adopted", "資料", "7.2 回測結果"),
    "sample_threshold": (None, "unset", "企業提供", "未填:停留 L0 或 L1"),
    "promote_criteria": (None, "unset", "企業提供", "未填:不進入 L4"),
    "failure_event_threshold": (None, "unset", "企業提供", "未填:感測器健康度只使用方法 1"),
    "site_location": (None, "unset", "企業提供", "未填:外部資料連接器不啟用"),
    "db_type": (None, "unset", "企業提供", "3.8.1 sqlite/sqlserver/postgresql/mysql;未填:資料庫入口不啟用"),
    "db_hourly_rule": (None, "unset", "企業提供", "3.8.1 未填:只取整點時間戳記的紀錄"),
    "db_reread_period": (None, "unset", "企業提供", "3.8.1 無更新時間欄位時每次同步回讀的期間(小時);未填:只讀新資料,不回讀"),
    "reference_stations": ({}, "default_adopted", "設計", "空表示依 3.4 規則 3 自動選最近有效測站"),
    "comparison_pairs": ("default", "default_adopted", "設計", "3.4 規則 9 比較配對清單"),
    "outdoor_temp_source": ("site_sensor", "default_adopted", "設計", "site_sensor 或 cwa_station"),
    "weather_fill_min_ratio": (0.8, "default_pending", "設計", "3.4 規則 8 Weather 有值比例下限"),
    "cloudy_days": (3, "default_pending", "設計", "連續陰天天數"),
    "fp04_rain_24h_mm": (80, "default_pending", "設計", "FP-04 暴雨 24 小時累積雨量"),
    "fp04_rain_1h_mm": (40, "default_pending", "設計", "FP-04 暴雨 1 小時累積雨量"),
    "baseline_min_n": (30, "default_pending", "設計", "基準小時桶最小樣本數"),
    "baseline_refresh_days": (1, "default_pending", "設計", "基準重算頻率"),
    "anomaly_ratio_min_hours": (12, "default_pending", "設計", "感測器異常占比最少有資料小時數"),
    "readonly_export_enabled": (False, "default_adopted", "設計", "10.4 選配唯讀匯出"),
    "standards_check_days": (90, "default_pending", "設計", "3.7 標準來源監測頻率"),
    "standards_search_enabled": (False, "default_adopted", "設計", "3.7 第二層關鍵字搜尋"),
    "selfcheck_hour": ("06:00", "default_pending", "設計", "14.3 每日自檢時刻"),
    "qa_interface_enabled": (False, "default_adopted", "設計", "10.8 問答介面"),
    "execution_report_enabled": (True, "default_adopted", "設計", "10.9 人工執行回報"),
    "sunrise_cap_hour": ("06:00", "default_pending", "設計", "14.2.2 魚塭夜間類動作檢查上限"),
    "report_gap_days": (3, "default_pending", "假設", "10.9 未回報率連續天數"),
    "report_gap_ratio": (0.5, "default_pending", "假設", "10.9 未回報率門檻"),
}

DEFAULT_COST_TABLE = {
    "status": "unset",
    "electricity": {"tariff_class": "", "time_of_use": "", "contract_capacity_kw": None,
                    "summer_period": "", "rates": {}, "source_url": "", "effective_date": ""},
    "labor_hours_by_task": {},
    "labor_hourly": {"value": None, "effective_date": ""},
    "parts_unit_price": {},
}

# 11.4 數值型預設值確認清單(順序依規格)
CONFIRM_LIST = [
    "flat_hours", "forecast_hours", "check_after_by_action", "sunrise_cap_hour",
    "report_gap_days", "report_gap_ratio", "sensor_gap", "sensor_gap_hours",
    "do_stress_mgL", "do_critical_mgL", "aeration_trigger_mgL", "generic_do_normal_mgL",
    "generic_do_warn_mgL", "water_temp_jump_C", "water_temp_cooldown_days",
    "sampling_cooldown_days", "sheep_nh3_ref", "sheep_co2_ref", "sheep_thi_normal_max",
    "sheep_thi_severe_gt", "data_gap_hours", "weather_fill_min_ratio",
    "cloudy_days", "fp04_rain_24h_mm", "fp04_rain_1h_mm", "baseline_min_n",
    "baseline_refresh_days", "anomaly_ratio_min_hours", "standards_check_days", "selfcheck_hour",
]

# 11.4 的「資料影響」欄(Agent 在確認時呈現給使用者)
DATA_IMPACT = {
    "flat_hours": "魚塭 OA4 正常最長 23 小時,異常固定 357 小時(R3 標旗 333 小時);三爺宮溪 DO 4 段固定區段共 232 小時都超過 24 小時(R3 標旗 136 小時)",
    "forecast_hours": "回測以 6 小時窗口進行(7.2)",
    "check_after_by_action": "魚塭 DO2 自然改善率 2h 6.4%、3h 6.7%;羊舍 THI 2h 12.4%、3h 19.5%、6h 38.0%",
    "sunrise_cap_hour": "7.3 夜間預測以 07:00 為天亮參考,日出後光合作用使 DO 自然回升",
    "report_gap_days": "無資料可驗證,確認前只列數字不開任務",
    "report_gap_ratio": "無資料可驗證,確認前只列數字不開任務",
    "sensor_gap": "魚塭 4 個月內 9 次事件;1.5 為 13 次,1 為 21 次",
    "sensor_gap_hours": "同上",
    "do_stress_mgL": "魚種未知;DO2、DO3 中位數 3.44 與 3.55,已接近此值",
    "do_critical_mgL": "DO1 最小 1.93",
    "aeration_trigger_mgL": "DO2、DO3 中位數低於 4,會頻繁達到門檻",
    "generic_do_normal_mgL": "三探頭中位數都低於 5,通用基準會頻繁進入注意級",
    "generic_do_warn_mgL": "同上",
    "water_temp_jump_C": "回歸資料 22 則任務(約 4 個月)",
    "water_temp_cooldown_days": "同上",
    "sampling_cooldown_days": "17 趟;3 天為 39 趟,14 天為 9 趟",
    "sheep_nh3_ref": "台灣羊舍實測 25 至 35 ppmv 高於此線;現有資料無有效舍內 NH3 讀值",
    "sheep_co2_ref": "成羊區平均 CO2 最大 681.1,低於此線",
    "sheep_thi_normal_max": "成羊區正常 46.5%、中度 35.2%、嚴重 18.3%",
    "sheep_thi_severe_gt": "同上",
    "data_gap_hours": "魚塭 4 段缺資料(10、63、43、64 小時)回放時都會觸發 F1",
    "weather_fill_min_ratio": "各測站實際填值率撰寫時未能驗證;不足時 FP-04 只以暴雨觸發",
    "cloudy_days": "累積不足時 FP-04 只以暴雨觸發",
    "fp04_rain_24h_mm": "本專案沒有雨量歷史可估算觸發次數",
    "fp04_rain_1h_mm": "同上",
    "baseline_min_n": "羊舍只有 36 天資料,多數小時桶不足;魚塭與河川約 108 至 121 天",
    "baseline_refresh_days": "只更新基準,不改門檻或動作",
    "anomaly_ratio_min_hours": "魚塭缺資料段(最長 64 小時)期間輸出資料不足",
    "standards_check_days": "地面水體標準於 2026 年 3 月修正,說明監測有必要",
    "selfcheck_hour": "清晨為魚塭 DO 最低時段,自檢時剛好涵蓋夜間",
}


# 14.3 第 6 項與 11.3(v7.7):每項待確認參數影響的功能(相依判定、通知及動作建議)【設計】
PARAM_FUNCTIONS = {
    "flat_hours": ["R3 長時間不變", "13.7 觀察期"],
    "data_gap_hours": ["F1 資料中斷", "外部資料時效", "3.8.5 補登界線"],
    "anomaly_ratio_min_hours": ["感測器異常占比(7.5)", "13.7 觀察期下限"],
    "selfcheck_hour": ["每日自檢", "每日彙整"],
    "do_stress_mgL": ["魚塭低氧判定", "低氧燈號與通知", "FP-02 停餵建議"],
    "do_critical_mgL": ["魚塭低氧判定", "低氧燈號與通知", "危急低氧告警"],
    "aeration_trigger_mgL": ["魚塭低氧判定", "FP-01 曝氣建議", "FP-03 夜間預測"],
    "generic_do_normal_mgL": ["魚塭 DO 通用燈號"], "generic_do_warn_mgL": ["魚塭 DO 通用燈號"],
    "forecast_hours": ["FP-03 夜間預測"], "check_after_by_action": ["14.2 成效驗證", "10.9 回報期限"],
    "sunrise_cap_hour": ["14.2 日出上限判定"], "report_gap_days": ["回報率偏低任務"],
    "report_gap_ratio": ["回報率偏低任務"], "sensor_gap": ["R7 漂移"], "sensor_gap_hours": ["R7 漂移"],
    "water_temp_jump_C": ["RV-03 水溫跳升"], "water_temp_cooldown_days": ["RV-03 水溫跳升"],
    "sampling_cooldown_days": ["RV-04 附帶採樣"], "sheep_nh3_ref": ["羊舍 NH3 比較"],
    "sheep_co2_ref": ["羊舍 CO2 比較"], "sheep_thi_normal_max": ["羊舍 THI 燈號", "SH-01 至 SH-05"],
    "sheep_thi_severe_gt": ["羊舍 THI 燈號", "SH-01 至 SH-05"],
    "weather_fill_min_ratio": ["FP-04 連續陰天"], "cloudy_days": ["FP-04 連續陰天"],
    "fp04_rain_24h_mm": ["FP-04 暴雨"], "fp04_rain_1h_mm": ["FP-04 暴雨"],
    "baseline_min_n": ["歷史基準比較(3.5)"], "baseline_refresh_days": ["歷史基準更新(3.5)"],
    "standards_check_days": ["標準來源監測(3.7)"],
}


class ParamNotActive(Exception):
    """依賴的參數尚未確認(default_pending)或未設定且無預設行為。"""

    def __init__(self, name, cfg):
        self.name = name
        p = cfg.params.get(name, {})
        self.status = p.get("status")
        self.value = p.get("value")
        level = DEFAULT_PARAMS.get(name, (None, None, "", ""))[2]
        if self.status == "default_pending":
            msg = f"功能暫停,參數待確認(數值尚未確認,建議預設值 {self.value}【{level}】,請確認)"
        else:
            msg = "參數未設定"
        super().__init__(f"{name}:{msg}")
        self.message = msg


class Config:
    def __init__(self, data=None, path=None):
        self.path = path
        if data is None:
            data = default_config_dict()
        self.data = data

    # ---- 基本存取 ----
    @property
    def params(self):
        return self.data["params"]

    @property
    def cost_table(self):
        return self.data["params"]["cost_table"]

    def status(self, name):
        return self.params[name]["status"]

    def raw(self, name):
        return self.params[name]["value"]

    def has(self, name):
        return name in self.params

    def base_settings_confirmed(self):
        """11.1 第 20 步:四個基礎設定參數是否都已確認(set)。"""
        return all(self.params.get(k, {}).get("status") == "set" for k in BASE_PARAMS)

    def pending_base_settings(self):
        return [k for k in BASE_PARAMS if self.params.get(k, {}).get("status") != "set"]

    def active(self, name):
        """參數是否可被判斷使用(11.3)。"""
        st = self.status(name)
        if st in ("set", "default_adopted"):
            return True
        if st == "default_pending":
            return False
        return False  # unset

    def get(self, name):
        """取得已啟用的參數值;default_pending 或 unset 時丟出 ParamNotActive。"""
        if not self.active(name):
            raise ParamNotActive(name, self)
        return self.raw(name)

    def get_or_none(self, name):
        return self.raw(name) if self.active(name) else None

    def label(self, name):
        st = self.status(name)
        if st == "default_adopted":
            return "預設值,尚未確認"
        if st == "default_pending":
            return "功能暫停,參數待確認"
        if st == "unset":
            return "未設定"
        return "已確認"

    def unset_params(self):
        return [k for k, v in self.params.items()
                if k != "cost_table" and v.get("status") in ("unset", "default_pending")]

    # ---- 寫入 ----
    def set_param(self, name, value=None, by="", basis="", adopt_default=False):
        p = self.params[name]
        if adopt_default:
            value = p["value"]
        p["value"] = value
        p["status"] = "set"
        p["confirmed_by"] = by
        p["confirmed_at"] = datetime.now().isoformat(timespec="seconds")
        p["basis"] = basis
        p["adopted_default"] = bool(adopt_default)

    def confirm_all_defaults(self, by="regression_test"):
        """回歸測試用:把所有 default_pending 數值預設設為已確認(第 15 節末段)。"""
        for k, v in self.params.items():
            if k != "cost_table" and v.get("status") == "default_pending":
                self.set_param(k, by=by, basis="採用預設值(回歸測試)", adopt_default=True)
        return self

    def save(self, path=None):
        path = path or self.path or DEFAULT_CONFIG_PATH
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, ensure_ascii=False, indent=2)
        self.path = path
        return path

    @classmethod
    def load(cls, path=DEFAULT_CONFIG_PATH):
        if not os.path.exists(path):
            return cls(default_config_dict(), path)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        # 補上新版增加的參數
        base = default_config_dict()
        for k, v in base["params"].items():
            data["params"].setdefault(k, v)
        for k in REMOVED_PARAMS:
            data["params"].pop(k, None)
        return cls(data, path)

    def copy(self):
        return Config(copy.deepcopy(self.data), self.path)


def default_config_dict():
    params = {}
    for k, (v, st, lvl, note) in DEFAULT_PARAMS.items():
        params[k] = {"value": copy.deepcopy(v), "status": st, "source_level": lvl, "note": note}
    params["cost_table"] = copy.deepcopy(DEFAULT_COST_TABLE)
    return {"setup": {"version": 1, "confirmed_by": "", "confirmed_at": "", "completed_at": "",
                      "steps": {}, "site_registry": {}},
            "params": params}


def env_key_status():
    """只回傳已設定/未設定,不得讀出內容到任何輸出(3.4 規則 1)。"""
    return {k: ("已設定" if os.environ.get(k) else "未設定") for k in ENV_KEYS}


def regression_config():
    """回歸測試用 config:數值型預設值全部採用預設並設為已確認。"""
    return Config().confirm_all_defaults()
