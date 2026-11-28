"""11.1 首次使用設定流程(20 步)。

使用方式:
  python -m agent setup                 互動式逐步設定
  python -m agent setup --answers a.json 依答案檔設定(未列出的步驟一律略過,維持預設行為)
  python -m agent setup --defaults       只建立 config,企業端資料全部未填,數值型預設值維持 default_pending

標示「企業提供」或「承包商提供」的項目,一律由使用者向企業確認後填入;未取得時略過,
依 9.9 的預設行為運作,不阻擋後續步驟。Agent 不自行猜測或代入任何值(原則 1)。
金鑰只檢查是否存在,不顯示、不記錄、不要求貼出。
"""
from __future__ import annotations

import json
from datetime import datetime

from .config import (CONFIRM_LIST, DATA_IMPACT, DEFAULT_PARAMS, Config, env_key_status)
from .forecast import BACKTEST_NOTE
from .loader import SITES, load_all
from .species import SPECIES

STEPS = [
    (1, "場域登記與資料來源", "資料庫設定需向企業確認"),
    (2, "感測器清單與單位", "需向企業確認"),
    (3, "設備狀態對照表與額定功率", "需向企業確認"),
    (4, "目標與可選項", None),
    (5, "魚塭設定", "需向企業確認"),
    (6, "羊舍設定", None),
    (7, "工地設定", "需向企業確認"),
    (8, "河川設定", None),
    (9, "感測器可信度參數", None),
    (10, "趨勢與學習參數", None),
    (11, "最小判斷集", None),
    (12, "自動執行白名單", None),
    (13, "角色設定", "需向企業確認"),
    (14, "Fallback 參數", None),
    (15, "驗證參數", None),
    (16, "外部資料與場域座標", "需向企業確認"),
    (17, "基準與外部資料參數", None),
    (18, "標準監測與呈現層", None),
    (19, "執行回報與成本設定", "需向企業確認"),
    (20, "逐項確認與啟用", None),
]


class Wizard:
    def __init__(self, cfg=None, answers=None, interactive=False, by="", out=print, inp=input):
        self.cfg = cfg or Config()
        self.ans = answers or {}
        self.interactive = interactive
        self.by = by or self.ans.get("confirmed_by", "")
        self.out = out
        self.inp = inp
        self.log = []

    # ----------------------------------------------------------------
    def ask(self, key, prompt, default=None):
        if key in self.ans:
            return self.ans[key]
        if self.interactive:
            v = self.inp(f"{prompt}(Enter 略過){' [' + str(default) + ']' if default is not None else ''}:").strip()
            if v == "":
                return None
            try:
                return json.loads(v)
            except ValueError:
                return v
        return None

    def record(self, step, text):
        self.log.append({"step": step, "text": text})
        self.out(f"  {text}")

    def setp(self, name, value, basis):
        self.cfg.set_param(name, value, by=self.by, basis=basis)

    # ----------------------------------------------------------------
    def run(self, data=None):
        data = data or load_all()
        for n, title, mark in STEPS:
            self.out(f"\n第 {n} 步 {title}" + (f"({mark};未取得時略過,依 9.9 預設行為運作)" if mark else ""))
            getattr(self, f"step{n}")(data)
            self.cfg.data["setup"]["steps"][str(n)] = {"title": title, "done_at": datetime.now().isoformat(timespec="seconds")}
        self.cfg.data["setup"]["completed_at"] = datetime.now().isoformat(timespec="seconds")
        self.cfg.data["setup"]["confirmed_by"] = self.by
        return self.cfg

    def step1(self, data):
        """11.1 第 1 步(v7.4 修訂):每個場域選擇類型、對應的資料來源,並記錄資料前綴(3.8.3)。
        資料特徵辨識的結果作為預設值直接套用;使用者可在儀表板第 10 塊更正(3.8.4)。"""
        from .dbsource import dsn_status
        from .store import DEFAULT_PREFIX, Store
        st = Store(":memory:")
        reg = {}
        for s, sd in data.items():
            heads = [sd.headers[f] for f in sd.fields]
            det = st.detect(heads)
            hit = st.site(det["site_id"]) if det["site_id"] else None
            prefix = self.ask(f"site_prefix_{s}", f"{SITES[s]['name']} 的資料前綴") or DEFAULT_PREFIX.get(s)
            reg[s] = {"file": SITES[s]["file"], "type": SITES[s]["type"], "name": SITES[s]["name"], "prefix": prefix}
            self.record(1, f"{SITES[s]['name']}:類型 {SITES[s]['type']},資料前綴「{prefix}」;"
                           f"資料特徵辨識為 {hit['name'] if hit else det['label']}({det['basis']}),作為預設值直接套用")
        self.cfg.data["setup"]["site_registry"] = reg
        for k in ("db_type", "db_hourly_rule", "db_reread_period"):
            v = self.ask(k, k)
            if v is not None:
                self.cfg.set_param(k, v, by=self.by, basis="企業提供")
        self.record(1, f"環境變數 AGENT_DB_DSN:{dsn_status()}(只顯示已設定或未設定,不得顯示、記錄或要求貼出內容)")
        if self.cfg.get_or_none("db_type") is None or dsn_status() == "未設定":
            self.record(1, "資料庫入口(入口一)未啟用:db_type 或 AGENT_DB_DSN 未設定,資料由入口二上傳(3.8)")
        if self.cfg.get_or_none("db_hourly_rule") is None:
            self.record(1, "db_hourly_rule 未提供:只取整點時間戳記的紀錄,其餘不採用並顯示比例(3.8.1)")
        if self.cfg.get_or_none("db_reread_period") is None:
            self.record(1, "db_reread_period 未提供:只讀新資料,不回讀(9.9)")

    def step2(self, data):
        for k, name in (("ec_unit", "三爺宮溪 EC 單位"), ("hh_hi_meaning", "工地檔 HH=4、HI=3 的意義"),
                        ("id4_sensor_location", "羊舍 ID4 感測器位置")):
            v = self.ask(k, f"{name}")
            if v is not None:
                self.setp(k, v, "企業提供")
                self.record(2, f"{name} 已填入")
            else:
                self.record(2, f"{name} 未取得:{DEFAULT_PARAMS[k][3]}")
        # v7.6 工地站型號與量測範圍;v7.8、v7.9 欄位屬性;v7.9 設備錯誤碼
        model = self.ask("construction_sensor_model", "工地站感測器型號(預設 CW9【假設】)")
        if model:
            self.setp("construction_sensor_model", model, "企業提供")
        rng = self.ask("pm_range_override", "工地 PM2.5、PM10 上下限(JSON,例如 {\"pm25\":[0,1000],\"pm10\":[0,1200]};略過則依型號)")
        if rng:
            self.setp("pm_range_override", rng, "企業提供")
        specs = self.cfg.raw("sensor_specs") or {}
        m = self.cfg.raw("construction_sensor_model")
        if m in specs:
            sp = specs[m]
            self.record(2, f"工地站型號 {m}:PM2.5 {sp['pm25'][0]} 至 {sp['pm25'][1]}、PM10 {sp['pm10'][0]} 至 {sp['pm10'][1]} µg/m³(出處:{sp['source']})【廠商】")
        elif not self.cfg.raw("pm_range_override"):
            self.record(2, f"工地站型號 {m} 不在規格表內,也沒有直接填寫上下限:PM 不做量測範圍判斷(5.3)")
        self.record(2, "工地熱指數為 0 的裝置計算規則未取得:依 5.3 判讀(溫度有效且不高於 26.7°C 為未達第 1 級)")
        fp = self.ask("field_profiles", "欄位屬性覆寫(JSON;略過則採 11.2 預設的 zero_policy、field_kind、r1_group、module、redundancy_group)")
        if fp:
            self.setp("field_profiles", fp, "承包商設定")
        from .profiles import FieldProfiles
        for s_, sd in data.items():
            pr = FieldProfiles(sd.site_type, sd.fields, fp if isinstance(fp, dict) else None)
            mods = [f"{m_}({'、'.join(fs)})" for m_, fs in pr.modules.items() if len(fs) > 1]
            self.record(2, f"{SITES[s_]['name']}:R1 群組 {list(pr.r1_groups)};多欄位模組 " + ("、".join(mods) or "無")
                        + ";新欄位未登記時 zero_policy 視為可能為 0、field_kind 視為連續量測值")
        ec = self.ask("device_error_codes", "設備錯誤碼對照(JSON,企業提供)")
        if ec:
            self.setp("device_error_codes", ec, "企業提供")
        else:
            self.record(2, "設備錯誤碼對照未取得:不因錯誤碼排除讀值(R2 第 (3) 款)")

    def step3(self, data):
        v = self.ask("device_state_map", "設備狀態對照表(JSON;含各設備現有控制級別與額定功率 kW)")
        if v:
            self.setp("device_state_map", v, "企業提供")
            self.record(3, "設備狀態對照表已填入")
        else:
            self.record(3, "設備狀態對照表未取得:所有需要指定幅度的動作一律降為 notify_only")

    def step4(self, data):
        opt = self.ask("optional_actions_enabled", "要開啟的可選動作清單(例如 [\"FP-05\",\"FP-08\",\"CS-07\"])")
        if opt is not None:
            self.setp("optional_actions_enabled", opt, "承包商設定")
        self.record(4, f"主次目標全部啟用(9.2);可選動作:{self.cfg.raw('optional_actions_enabled') or '全部關閉'};RV-03、RV-04 預設開啟,RV-05 預設關閉")

    def step5(self, data):
        sp = self.ask("fish_species", f"養殖魚種(可選:{'、'.join(SPECIES)}、其他)")
        if sp:
            self.setp("fish_species", sp, "企業提供")
            if sp in SPECIES:
                row = SPECIES[sp]
                self.cfg.params["species_do_confirmed"]["status"] = "default_pending"
                self.record(5, f"魚種 {sp}:DO 正常 ≥{row['do'][0]}、警告 <{row['do'][1] or '通用 3'}、危險 <{row['do'][2] or '通用 1.5'};來源 {row['src']};須於第 20 步確認")
            else:
                self.record(5, f"魚種 {sp} 無對照表資料,使用 5.4.1 通用預設")
        else:
            self.record(5, "魚種未填:使用 5.4.1 通用預設(國外文獻值),第 20 步確認門檻")
        dev = self.ask("aeration_devices", "曝氣設備清單與級別(JSON)")
        if dev:
            self.setp("aeration_devices", dev, "企業提供")
        else:
            self.record(5, "曝氣設備清單未取得:曝氣建議只寫「啟動曝氣設備」,needs_human_confirm=true")
        self.record(5, "資料事實:DO2、DO3 中位數 3.44、3.55,低於預設曝氣門檻 4 mg/L,會頻繁達到門檻【資料】")

    def step6(self, data):
        self.record(6, "NH3、CO2 參考值預設 7 ppm 與 1500 ppm【台灣研究】,第 20 步確認;措辭固定為「高於台灣機關建議參考值,台灣無羊舍法定標準」")

    def step7(self, data):
        for k, name in (("noise_zone_class", "噪音管制區類別"), ("noise_limit_db", "噪音分貝限值")):
            v = self.ask(k, name)
            if v is not None:
                self.setp(k, v, "企業提供")
            else:
                self.record(7, f"{name} 未取得:{DEFAULT_PARAMS[k][3]}")

    def step8(self, data):
        rc = self.ask("river_class", "三爺宮溪水體類別(預設不指定)")
        if rc:
            self.setp("river_class", rc, "承包商取得主管機關說明")
        self.record(8, f"河川類別 {self.cfg.raw('river_class')}、標準版本 {self.cfg.raw('river_standard_version')};RV-03 與 RV-04 數值於第 20 步確認")

    def step9(self, data):
        self.record(9, "flat_hours 24、sensor_gap 2 mg/L、sensor_gap_hours 6(只適用魚塭 DO 群組);其他冗餘群組未校準,R7 不啟用")

    def step10(self, data):
        self.record(10, "forecast_hours 6;只有魚塭夜間預設啟用預測。其餘場域回測:" + ";".join(BACKTEST_NOTE.values()))
        for k in ("sample_threshold", "promote_criteria", "failure_event_threshold"):
            v = self.ask(k, k)
            if v is not None:
                self.setp(k, v, "企業與承包商設定")
            else:
                self.record(10, f"{k} 無預設:{DEFAULT_PARAMS[k][3]}")

    def step11(self, data):
        self.record(11, "最小判斷集採第 6 節預設:羊舍溫度加濕度;空品 PM2.5 或 PM10 前 12 小時 6 筆且前 4 小時 2 筆;工地熱指數;魚塭任一未被旗標的 DO;河川 DO 或 pH")

    def step12(self, data):
        """自動執行白名單預設全部關閉。核准須完成第 10 節「已驗證」三段:迴路測試、確認模式紀錄
        (至少 1 次 verified 且沒有 failed)、人工核准。核准由 whitelist.approve() 檢查,首次設定時不直接寫入。"""
        req = self.ask("auto_execute_whitelist", "自動執行白名單(預設全部關閉)")
        if req:
            self.record(12, "白名單申請已記錄;須完成迴路測試與確認模式紀錄後,由企業或承包商人工核准才列入(第 10 節)")
            self.cfg.data["setup"]["whitelist_requests"] = req
        self.record(12, f"自動執行白名單:{self.cfg.raw('auto_execute_whitelist') or '全部關閉'}")

    def step13(self, data):
        rm = self.ask("role_map", "四個角色對應人員(JSON;例如 {\"現場維運人員\":\"學員 A\"})")
        if rm:
            self.setp("role_map", rm, "企業提供")
        else:
            self.record(13, "角色未對應:任務只標角色名稱")
        self.record(13, "告警與通知只在本機儀表板顯示,不對外寄送(10.1,v7.7)")
        od = self.ask("task_overdue_days", "各優先級逾期提醒天數(JSON,例如 {\"P1\":1,\"P2\":3,\"P3\":7,\"P4\":14};可略過)")
        if od:
            self.setp("task_overdue_days", od, "承包商設定")
        else:
            self.record(13, "task_overdue_days 未填:每日自檢只列出未結案任務的已開立天數")

    def step14(self, data):
        self.record(14, "data_gap_hours 3 小時【設計】,第 20 步確認(正式運行的基礎設定)")

    def step15(self, data):
        self.record(15, "check_after:魚塭夜間曝氣類 2 小時並套用 sunrise_cap_hour 06:00,其餘 3 小時【資料】佐證的【設計】")

    def step16(self, data):
        keys = env_key_status()
        self.record(16, f"CWA_API_KEY {keys['CWA_API_KEY']}、MOENV_API_KEY {keys['MOENV_API_KEY']}(不顯示內容)")
        loc = self.ask("site_location", "各場域緯度經度(JSON,例如 {\"fishpond\":[23.0,120.2]})")
        if loc:
            self.setp("site_location", loc, "企業提供")
            self.record(16, "場域座標已填入;測站依 3.4 規則 3 於首次連線時選定並寫入設定報告")
        else:
            self.record(16, "場域座標未取得:外部資料連接器不啟用,C 類證據標「資料源不可用」,FP-04 與 CS-08 不觸發")
        self.record(16, f"outdoor_temp_source={self.cfg.raw('outdoor_temp_source')};規則 9 比較配對採預設清單")

    def step17(self, data):
        self.record(17, "baseline_min_n 30、baseline_refresh_days 1、weather_fill_min_ratio 0.8、cloudy_days 3、fp04 暴雨 80/40 mm、anomaly_ratio_min_hours 12,第 20 步確認")
        ro = self.ask("readonly_export_enabled", "是否開啟唯讀匯出(true/false)")
        if ro is not None:
            self.setp("readonly_export_enabled", bool(ro), "承包商設定")

    def step18(self, data):
        keys = env_key_status()
        qa = self.ask("qa_interface_enabled", "是否開啟問答介面(true/false,預設關閉;啟用會呼叫付費 API)")
        if qa is not None:
            self.setp("qa_interface_enabled", bool(qa), "承包商設定")
        self.record(18, f"standards_check_days 90、standards_search_enabled 關閉、selfcheck_hour 06:00;問答介面 {self.cfg.raw('qa_interface_enabled')};ANTHROPIC_API_KEY {keys['ANTHROPIC_API_KEY']}")

    def step19(self, data):
        self.record(19, "execution_report_enabled 開啟;report_gap_days 3、report_gap_ratio 50% 於第 20 步確認")
        ct = self.ask("cost_table", "成本資料(JSON;電價只問用電種類、是否時間電價、契約容量)")
        if ct:
            self.cfg.cost_table.update(ct)
            self.cfg.cost_table["status"] = "set"
            self.record(19, "cost_table 已填入;費率須由 Agent 依用電種類自台電電價表查取並記錄 effective_date")
        else:
            self.record(19, "cost_table 維持 unset:所有成本規則不啟用,estimated_cost 為 null")

    def step20(self, data):
        conf = self.ans.get("confirm", {})
        items = list(CONFIRM_LIST)
        if self.cfg.params["species_do_confirmed"]["status"] == "default_pending":
            items.append("species_do_confirmed")
        for name in items:
            p = self.cfg.params[name]
            if p["status"] != "default_pending":
                continue
            choice = conf.get(name)
            if choice is None and self.interactive:
                v = self.inp(f"  {name} 預設 {p['value']}【{p['source_level']}】{p['note']};資料影響:{DATA_IMPACT.get(name, '')}。"
                             "輸入 y 採用預設、輸入數值改為自訂、Enter 暫不確認:").strip()
                choice = None if v == "" else ("default" if v.lower() == "y" else v)
            if choice == "default" or choice is True:
                self.cfg.set_param(name, by=self.by, basis="採用預設值", adopt_default=True)
            elif choice is not None:
                try:
                    val = json.loads(choice) if isinstance(choice, str) else choice
                except ValueError:
                    val = choice
                self.cfg.set_param(name, val, by=self.by, basis="改為自訂值")
        cats = {"已確認": [], "預設設定尚未確認": [], "仍未設定": []}
        for k, v in self.cfg.params.items():
            if k == "cost_table":
                continue
            cats["已確認" if v["status"] == "set" else "預設設定尚未確認" if v["status"] in ("default_adopted", "default_pending") else "仍未設定"].append(k)
        pend = [k for k, v in self.cfg.params.items() if k != "cost_table" and v["status"] == "default_pending"]
        self.record(20, f"已確認 {len(cats['已確認'])} 項;預設設定尚未確認 {len(cats['預設設定尚未確認'])} 項;仍未設定 {len(cats['仍未設定'])} 項")
        base = self.cfg.pending_base_settings()
        if base:
            self.record(20, f"正式運行的基礎設定尚未確認:{'、'.join(base)};確認前不得切換為 mode: live(11.1 第 20 步)")
        else:
            self.record(20, "四個基礎設定(flat_hours、data_gap_hours、anomaly_ratio_min_hours、selfcheck_hour)已確認,可進入正式運行")
        if pend:
            self.record(20, f"其餘 {len(pend)} 項數值型預設值未確認,依 11.3 只暫停相依功能,顯示「功能暫停,參數待確認」:{'、'.join(pend)}")
        self.categories = cats


def tools_report():
    """10.8 / 原則 14:列出實作用到的所有模型與工具及其來源與國別。"""
    return [
        {"name": "Python 3.12(CPython)與標準函式庫", "source": "Python Software Foundation,python.org", "country": "美國", "use": "全部計算、判斷與決策"},
        {"name": "SQLite(Python 標準函式庫 sqlite3 內附)", "source": "SQLite 專案(Hwaci),sqlite.org", "country": "美國",
         "use": "本機時序儲存與資料來源登錄表(3.8);企業資料庫只以唯讀方式開啟(mode=ro)"},
        {"name": "中央氣象署開放資料 API(O-A0002-001、O-A0003-001)", "source": "中央氣象署", "country": "台灣", "use": "外部資料 C 類證據;需金鑰,未設定不啟用"},
        {"name": "環境部開放資料 API(aqx_p_432)", "source": "環境部", "country": "台灣", "use": "外部資料 C 類證據;需金鑰,未設定不啟用"},
        {"name": "Anthropic Claude Haiku 5.5(claude-haiku-5-5)與官方 anthropic Python SDK", "source": "Anthropic", "country": "美國",
         "use": "選配問答介面,預設關閉;只改寫已驗證的決策資料;付費 API,啟用前先告知專案負責人"},
        {"name": "winget(安裝 Python 用)", "source": "Microsoft", "country": "美國", "use": "開發環境安裝,不參與推論"},
    ]
