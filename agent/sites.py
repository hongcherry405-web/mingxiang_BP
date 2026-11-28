"""階段 6:各場域單項判斷與燈號(v7.9 5.1 至 5.6、第 6 節)。

只用現場實測值;被硬旗標或缺值的單項不參與燈號(5.6 配套規則 2)。
燈號 = 所有可判斷單項中最差的一個(最差項覆寫,依環境部 AQI 取最大副指標的官方算法)。
"""
from __future__ import annotations

import math
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from .config import ParamNotActive
from .river import (BAND_COLOR, BAND_LIGHT, BAND_TEXT, class_comparison, composite_indices, do_band, do_round,
                    ph_light)
from .profiles import fmt_upper
from .sensor import HI_CALC_TEMP, heat_index_grade
from . import species as SP

# 四級燈號(空品以外)與空品六色燈號(環境部狀態色塊【官方】)。
# 兩套的順位對應屬【設計】(v7.3 5.6 說明 4):綠至紅與正常至危險同順位,紫、褐紅再往上。
LIGHT_ORDER = {"正常": 0, "注意": 1, "警告": 2, "危險": 3,
               "綠燈": 0, "黃燈": 1, "橘燈": 2, "紅燈": 3, "紫燈": 4, "褐紅燈": 5}


def is_normal_light(light):
    """燈號是否為最低一級(正常或綠燈);「無法判斷」不算。"""
    return LIGHT_ORDER.get(light, -1) == 0

# 各場域判斷用欄位(coverage.used / missing 的範圍)
SITE_FIELDS = {
    "sheep": ["adult_temp", "adult_rh", "adult_thi", "kid_thi", "adult_co2", "adult_nh3", "adult_ch4"],
    "airquality": ["pm25", "pm10", "temp", "rh"],
    "construction": ["hi", "temp", "rh", "noise", "pm25", "pm10"],
    "fishpond": ["DO1", "DO2", "DO3", "pH1", "pH2", "pH3", "DO1_temp", "OA4_temp"],
    "river": ["DO", "pH", "water_temp", "DO_sat"],
}
KEY_COMPONENTS = {  # 13.3 「關鍵」元件(安全或主目標指標來源)
    "sheep": ["adult_temp", "adult_rh", "adult_thi", "kid_thi"],
    "airquality": ["pm25", "pm10"],
    "construction": ["hi", "temp", "rh"],
    "fishpond": ["DO1", "DO2", "DO3"],
    "river": ["DO", "pH"],
}


def worst(lights):
    ls = [l for l in lights if l in LIGHT_ORDER]
    if not ls:
        return None
    return max(ls, key=lambda l: LIGHT_ORDER[l])


def _trunc(x, nd):
    f = 10 ** nd
    return math.floor(x * f + 1e-9) / f


def _round_half_up(x, nd):
    """環境部即時 AQI 的位數處理:PM2.5 計算至小數第二位後四捨五入至第一位;PM10 計算至小數第一位後四捨五入至整數。"""
    # 先四捨五入到下一位,再四捨五入到有效位數。此做法重現 9.5 CS-07 的 1,028 小時與 53 個事件;
    # 9.5 所寫「最長 91 小時」與此不一致(程式為 92 小時,3/21 21:00 至 3/25 16:00),已列入實作說明待確認。
    d = Decimal(repr(x)).quantize(Decimal(1).scaleb(-(nd + 1)), ROUND_HALF_UP)
    return float(d.quantize(Decimal(1).scaleb(-nd), ROUND_HALF_UP))


# 環境部空氣品質指標(114 年 1 月 1 日起適用)【官方】。六級,燈號直接採環境部狀態色塊【官方】(v7.3 5.6)
AQI_LEVELS = ("良好", "普通", "對敏感族群不健康", "對所有族群不健康", "非常不健康", "危害")
AQI_LIGHT = {"良好": "綠燈", "普通": "黃燈", "對敏感族群不健康": "橘燈",
             "對所有族群不健康": "紅燈", "非常不健康": "紫燈", "危害": "褐紅燈"}
PM25_UPPER = (12.4, 30.4, 50.4, 125.4, 225.4)   # 超過 225.4 為危害
PM10_UPPER = (30, 75, 190, 354, 424)            # 超過 424 為危害


def _aqi_level(v, uppers):
    for name, up in zip(AQI_LEVELS, uppers):
        if v <= up:
            return name, AQI_LIGHT[name]
    return "危害", AQI_LIGHT["危害"]


def aqi_pm25_level(v):
    return _aqi_level(v, PM25_UPPER)


def aqi_pm10_level(v):
    return _aqi_level(v, PM10_UPPER)


def realtime_pm(vals12, vals4, nd):
    """即時 AQI 濃度:0.5 × 前 12 小時平均 + 0.5 × 前 4 小時平均(前 12 小時 6 筆有效、前 4 小時 2 筆有效)【官方】。
    不足時回傳 None。"""
    if len(vals12) < 6 or len(vals4) < 2:
        return None
    return _round_half_up(0.5 * sum(vals12) / len(vals12) + 0.5 * sum(vals4) / len(vals4), nd)


AQ_ITEMS = (("pm25", "PM2.5", 1), ("pm10", "PM10", 0))


def aq_windows(flags, t, asof=None):
    """5.2 兩窗有效筆數與當小時有效讀值(PM2.5、PM10 各自判斷),AQ-04 與空品判斷共用。
    回傳 {欄位: {n12, n4, sufficient, current}};只計未被硬旗標的有效值。"""
    out = {}
    for key, label, _nd in AQ_ITEMS:
        hist = [flags.usable(t - timedelta(hours=k), key, asof) for k in range(12)]
        n12 = sum(1 for v in hist if v is not None)
        n4 = sum(1 for v in hist[:4] if v is not None)
        out[key] = {"label": label, "n12": n12, "n4": n4, "sufficient": n12 >= 6 and n4 >= 2,
                    "current": hist[0] is not None}
    return out


def pm_realtime(flags, t, asof, key, nd, cs07=False):
    """PM 即時濃度(5.2)與達量測上限的處理(5.3)。

    回傳 {value, level, light, n12, n4, status, saturated, at_least_red}:
    - status:ok(可分級)、insufficient(樣本不足)、no_current(當下無有效讀值)、
      saturated(窗口內有達量測上限讀值,無法計算分級濃度)、saturated_lb(CS-07 保守下限,至少達紅色)、
      saturated_far(CS-07:飽和只落在第 5 至 12 小時,PM10 無法由飽和分支判定)
    """
    fn = aqi_pm25_level if key == "pm25" else aqi_pm10_level
    hist = [flags.usable(t - timedelta(hours=k), key, asof) for k in range(12)]
    sat = [flags.limit_state(t - timedelta(hours=k), key, asof) == "upper" for k in range(12)]
    v12 = [v for v in hist if v is not None]
    v4 = [v for v in hist[:4] if v is not None]
    out = {"value": None, "level": None, "light": None, "n12": len(v12), "n4": len(v4), "status": "ok",
           "saturated": any(sat), "at_least_red": False}
    if any(sat):
        spec = flags.specs.get(key)
        if cs07 and any(sat[:4]) and spec:
            cap = spec[1]
            lb = _round_half_up(0.5 * cap / 12 + 0.5 * cap / 4, nd)
            lv, li = fn(lb)
            out.update(value=lb, level=lv, light=li, status="saturated_lb", at_least_red=LIGHT_ORDER[li] >= 3)
            return out
        out["status"] = "saturated_far" if cs07 else "saturated"
        return out
    val = realtime_pm(v12, v4, nd)
    if val is None:
        out["status"] = "insufficient"
        return out
    if hist[0] is None:
        out["status"] = "no_current"
        return out
    lv, li = fn(val)
    out.update(value=val, level=lv, light=li)
    return out


def aq_windows_text(w):
    return ";".join(f"{x['label']} 前 12 小時有效 {x['n12']} 筆、前 4 小時有效 {x['n4']} 筆" for x in w.values())


HI_LIGHT = {0: "正常", 1: "注意", 2: "警告", 3: "危險", 4: "危險"}


class SiteState(dict):
    pass


class Judge:
    def __init__(self, sd, cfg, flags):
        self.sd, self.cfg, self.flags = sd, cfg, flags
        self.type = sd.site_type

    # ------------------------------------------------------------
    def _cov_base(self, t, asof):
        used, missing, flagged = [], [], []
        for f in SITE_FIELDS[self.type]:
            if f not in self.sd.fields:
                continue
            v = self.sd.value(t, f)
            if v is None:
                missing.append({"field": f, "reason": "缺資料(R6)" if t not in self.sd.rows else "缺值"})
                continue
            rules = self.flags.hard_rules(t, f, asof) if f in self.flags.components else []
            if rules:
                flagged.append({"field": f, "rules": rules})
            else:
                used.append(f)
        return {"used": used, "missing": missing, "flagged": flagged, "unset_params": [],
                "external": [], "baseline": {}, "judgeable": True}

    def judge(self, t, asof=None):
        asof = asof or t
        cov = self._cov_base(t, asof)
        st = SiteState(site=self.sd.site, site_name=self.sd.name, site_type=self.type,
                       time=t, items={}, notes=[], evidence=[], coverage=cov, source_levels=set(),
                       indices=None, water_use_class=None)
        getattr(self, "_" + self.type)(t, asof, st)
        lights = {k: v["light"] for k, v in st["items"].items() if v.get("light")}
        overall = worst(lights.values())
        if not st["coverage"]["judgeable"] or overall is None:
            st["coverage"]["judgeable"] = False
            st["light"] = {"overall": "無法判斷", "worst_item": None, "items": lights}
        else:
            wi = max((k for k in lights), key=lambda k: LIGHT_ORDER[lights[k]])
            st["light"] = {"overall": overall, "worst_item": f"{wi}={st['items'][wi]['value']}",
                           "items": lights}
        # sensor_trust
        st["sensor_trust"] = {f: self.flags.trust(t, f, asof) for f in KEY_COMPONENTS[self.type]
                              if f in self.sd.fields and f in self.flags.components}
        if self.type == "sheep":
            st["notes"].append("THI 分級無危險級依據,羊舍整體燈號最高只到警告")
        return st

    def _pending(self, st, e):
        from .config import ParamNotActive
        for n in getattr(e, "names", [e.name]):
            if n not in st["coverage"]["unset_params"]:
                st["coverage"]["unset_params"].append(n)
            st["notes"].append(f"{n}:{ParamNotActive(n, self.cfg).message}")
            from .config import PARAM_FUNCTIONS
            for fn in PARAM_FUNCTIONS.get(n, []):
                p = {"function": fn, "param": n, "text": "功能暫停,參數待確認"}
                if p not in st.setdefault("paused", []):
                    st["paused"].append(p)

    # ------------------------------------------------------------ 羊舍 5.1
    def _sheep(self, t, asof, st):
        f = self.flags
        temp, rh = f.usable(t, "adult_temp", asof), f.usable(t, "adult_rh", asof)
        if temp is None or rh is None:
            st["coverage"]["judgeable"] = False
            st["notes"].append("最小判斷集(溫度加濕度)不足,無法判斷")
            return
        try:
            nmax = self.cfg.get("sheep_thi_normal_max")
            sgt = self.cfg.get("sheep_thi_severe_gt")
        except ParamNotActive as e:
            e.names = [n for n in ("sheep_thi_normal_max", "sheep_thi_severe_gt") if not self.cfg.active(n)]
            self._pending(st, e)
            st["coverage"]["judgeable"] = False
            return
        for key, name in (("adult_thi", "成羊區 THI"), ("kid_thi", "仔羊區 THI")):
            v = f.usable(t, key, asof)
            if v is None:
                continue
            if v < nmax:
                lv, li, src = "正常", "正常", "國外"
            elif v <= sgt:
                lv, li, src = "中度", "注意", "國外"
            else:
                lv, li, src = "嚴重", "警告", "台灣研究"
            st["items"][key] = {"name": name, "value": v, "level": lv, "light": li,
                                "source": src,
                                "text": f"{name} {v},{lv}熱緊迫【{src}】" if lv != "正常" else f"{name} {v},正常【國外】"}
            st["source_levels"].add(src)
        # 氣體:只作比較,不進燈號
        co2 = f.usable(t, "adult_co2", asof)
        try:
            ref = self.cfg.get("sheep_co2_ref")
            if co2 is not None:
                rel = "高於" if co2 > ref else "低於"
                st["evidence"].append({"class": "A", "text": f"成羊區平均 CO2 {co2} ppm,{rel}台灣機關建議參考值 {ref} ppm【台灣研究】;台灣無羊舍法定標準;畜產試驗所實測羊舍 500 至 650 ppmv"})
        except ParamNotActive as e:
            self._pending(st, e)
        if f.usable(t, "adult_nh3", asof) is None:
            low = f.limit_state(t, "adult_nh3", asof) == "lower"
            st["notes"].append("NH3 無法比較參考值,缺有效的舍內 NH3 讀值(成羊區平均 NH3 "
                               + ("為 0,≤偵測下限(達量測下限,5.3)" if low else "無有效讀值")
                               + ";ID4-NH3 位置未提供)")

    # ------------------------------------------------------------ 空品 5.2
    def _airquality(self, t, asof, st):
        f = self.flags
        any_ok = False
        st["aq_windows"] = aq_windows(f, t, asof)
        for key, label, fn, nd in (("pm25", "PM2.5", aqi_pm25_level, 1),
                                   ("pm10", "PM10", aqi_pm10_level, 0)):
            name = f"{label} 即時濃度"
            hist = [f.usable(t - timedelta(hours=k), key, asof) for k in range(24)]  # hist[0] 為 t
            v12 = [v for v in hist[:12] if v is not None]
            v4 = [v for v in hist[:4] if v is not None]
            val = realtime_pm(v12, v4, nd)
            sat12 = [f.limit_state(t - timedelta(hours=k), key, asof) == "upper" for k in range(12)]
            if any(sat12):
                # 5.3 空品站的保護規則(v7.6)【設計】:窗口內有達量測上限的讀值,不計算分級濃度,不參與燈號,立即通知
                st["notes"].append(f"{name}:讀值達量測上限,無法計算分級濃度(5.3)【設計】")
                st["evidence"].append({"class": "B", "text": f"{label} 分級窗口內有達量測上限的讀值,真實濃度不低於上限值"})
                st.setdefault("aq_saturated", []).append(key)
                continue
            # 24 小時平均只作日均參考,不進燈號、不觸發動作(v7.3 5.2)
            v24 = [v for v in hist if v is not None]
            if len(v24) == 24:
                st["evidence"].append({"class": "A", "text": f"{label} 24 小時平均 {sum(v24) / 24:.1f}(日均參考,不進燈號)"})
            if val is None:
                st["notes"].append(f"{name}:樣本不足(前 12 小時有效 {len(v12)} 筆、前 4 小時有效 {len(v4)} 筆;"
                                   f"需各 6 筆與 2 筆),不下等級")
                continue
            if hist[0] is None:
                # 5.2 當小時缺少有效讀值(v7.6)【設計】:兩窗筆數足夠也不顯示該項當小時的參考等級
                st["notes"].append(f"{name}:當下無有效讀值,不顯示該項當小時的參考等級(5.2)【設計】")
                continue
            lv, li = fn(val)
            any_ok = True
            st["items"][key + "_rt"] = {"name": name, "value": val, "level": lv, "light": li, "source": "官方",
                                        "n12": len(v12), "n4": len(v4),
                                        "text": f"{name} {val},{lv}【官方,環境部即時 AQI 算法換算的參考等級】"}
            st["source_levels"].add("官方")
        if not any(w["sufficient"] for w in st["aq_windows"].values()):
            st["notes"].append("樣本不足:" + aq_windows_text(st["aq_windows"]))
        if not any_ok:
            st["coverage"]["judgeable"] = False
        st["notes"].append("HCHO、CO、TVOC 無戶外官方門檻,不判斷等級,只做感測器可信度檢查")

    # ------------------------------------------------------------ 工地 5.3
    def _construction(self, t, asof, st):
        f = self.flags
        for key, label in (("pm25", "PM2.5"), ("pm10", "PM10")):
            if f.limit_state(t, key, asof) == "upper":
                cap = f.specs[key][1]
                st["evidence"].append({"class": "B", "text": f"{label} {fmt_upper(cap)},原始讀值保留;真實值可能高於上限,"
                                                            f"不作確切數值參與計算(5.3)【設計】;量測範圍依 {f.specs[key][2]}"})
                other = "pm25" if key == "pm10" else "pm10"
                ov = f.usable(t, other, asof)
                if ov is not None:
                    st["evidence"].append({"class": "B", "text": f"{'PM2.5' if other == 'pm25' else 'PM10'} {ov},"
                                                                f"單筆尖峰,同一小時 {label} 達量測上限,不直接當作空污事件"})
        # CS-07 揚塵事件(9.5,v7.6)的輸入:工地 PM2.5、PM10 即時濃度(5.2 算法),以工地自身微型感測器觸發屬【設計】
        if self.cfg.has("construction_sensor_model") and not f.specs.get("pm10"):
            st["notes"].append("PM 量測範圍未設定(型號不在規格表內且未直接填寫),PM 不做量測範圍判斷(5.3)")
        st["pm_rt"] = {k: pm_realtime(f, t, asof, k, nd, cs07=True) for k, _l, nd in AQ_ITEMS}
        hi = self.sd.value(t, "hi")
        if hi is None:
            st["coverage"]["judgeable"] = False
            st["notes"].append("最小判斷集(熱指數)不足,無法判斷")
            return
        hi_rules = f.hard_rules(t, "hi", asof) if "hi" in f.components else []
        if hi_rules:
            st["coverage"]["judgeable"] = False
            st["notes"].append(f"熱指數 {hi} 被旗標({'、'.join(hi_rules)})排除,最小判斷集(熱指數)不足,無法判斷"
                               + (";同一小時溫度高於 26.7°C 而熱指數為 0(5.3)【設計】" if hi == 0 else ""))
            return
        if hi == 0:
            # 5.3(v7.6)熱指數 0 判讀為裝置未計算熱指數,不是量測值【資料推論】
            temp = f.usable(t, "temp", asof)
            if temp is None or temp > HI_CALC_TEMP:
                st["coverage"]["judgeable"] = False
                st["notes"].append("熱指數為 0,同一小時溫度缺值或被硬旗標,熱指數 0 無法判讀,無法判斷(5.3、第 6 節)【設計】")
                return
            st["items"]["hi"] = {"name": "熱指數", "value": hi, "level": "未達第 1 級", "light": HI_LIGHT[0],
                                 "grade": 0, "source": "設計",
                                 "text": (f"熱指數 0,同一小時溫度 {temp}°C 不高於 26.7°C,判讀為裝置未計算熱指數,"
                                          "未達第 1 級【資料推論】【設計】;裝置實際計算規則屬【企業提供】,首次設定第 2 步確認")}
            st["source_levels"].update({"資料推論", "設計"})
        else:
            g = heat_index_grade(hi)
            lv = "未達第 1 級" if g == 0 else f"第 {g} 級"
            st["items"]["hi"] = {"name": "熱指數", "value": hi, "level": lv, "light": HI_LIGHT[g],
                                 "grade": g, "source": "官方",
                                 "text": f"熱指數 {hi},{lv}【官方,勞動部熱危害預防指引】"}
            st["source_levels"].add("官方")
        r8 = f.r8(t, asof)
        if r8:
            st["evidence"].append({"class": "B", "text": f"裝置自報等級 {r8['device_grade']} 與重新分級 {r8['reclassified']} 不一致(R8),不採信裝置等級"})
        noise = f.usable(t, "noise", asof)
        if noise is not None:
            lim = self.cfg.get_or_none("noise_limit_db")
            if lim is None:
                st["notes"].append(f"噪音 {noise} dB;管制區類別與限值未提供,只輸出數值與趨勢")
            else:
                st["notes"].append(f"噪音 {noise} dB" + (",疑似超標(現場感測器未確認符合法定量測規格)" if noise > lim else ""))

    # ------------------------------------------------------------ 魚塭 5.4
    def _fishpond(self, t, asof, st):
        f = self.flags
        dos = {k: f.usable(t, k, asof) for k in ("DO1", "DO2", "DO3")}
        if all(v is None for v in dos.values()):
            st["coverage"]["judgeable"] = False
            st["f4"] = True
            st["notes"].append("DO1 至 DO3 全部失效(旗標或缺值),不給等級與燈號(F4)")
            return
        try:
            th, notes, levels = SP.do_thresholds(self.cfg)
        except ParamNotActive as e:
            self._pending(st, e)
            st["coverage"]["judgeable"] = False
            st["notes"].append("魚塭 DO 門檻數值尚未確認,不給燈號(5.6 說明 3)")
            return
        st["thresholds"] = th
        st["notes"].extend(notes)
        st["source_levels"].update(levels)
        src = "/".join(sorted(levels))
        for k, v in dos.items():
            if v is None:
                continue
            li = SP.do_light(v, th)
            st["items"][k] = {"name": k, "value": v, "level": li, "light": li, "source": src,
                              "text": f"{k} {v} mg/L,{li}【{src}】"}
        valid = [v for v in dos.values() if v is not None]
        st["water_use_class"] = SP.water_use_compare(self.cfg, min(valid) if valid else None)
        # pH 參考線 5.4.3(只作參考,不進燈號)
        for k in ("pH1", "pH2", "pH3"):
            v = f.usable(t, k, asof)
            if v is not None and not (6.5 <= v <= 8.5):
                st["evidence"].append({"class": "A", "text": f"{k} {v} 在通用參考線 6.5 至 8.5 之外(通用基準,非魚種專屬)【業界】"})
        r8 = f.r8(t, asof)
        if r8:
            st["evidence"].append({"class": "B", "text": f"OA4 熱危害等級自報 {r8['device_grade']} 與熱指數 {r8['hi']} 重新分級 {r8['reclassified']} 不一致(R8)"})

    # ------------------------------------------------------------ 河川 5.5
    def _river(self, t, asof, st):
        f = self.flags
        do = f.usable(t, "DO", asof)
        ph = f.usable(t, "pH", asof)
        if do is None and ph is None:
            st["coverage"]["judgeable"] = False
            st["notes"].append("最小判斷集(DO 或 pH)不足,無法判斷")
        if do is not None:
            b = do_band(do)
            d = do_round(do)
            safe = "(原始值低於 2.0,依安全側判斷為 10 點)" if do < 2.0 and d >= 2.0 else ""
            st["items"]["DO"] = {"name": "DO 預警", "value": do, "rounded": d, "level": BAND_TEXT[b], "light": BAND_LIGHT[b],
                                 "band": b, "points": b, "source": "官方",
                                 "text": (f"DO 預警:原始值 {do} mg/L,取位值 {d:.1f}{safe},{b} 點,"
                                          f"{BAND_COLOR[b]}/{BAND_LIGHT[b]}【官方端點,取位屬【設計】】")}
            st["source_levels"].add("設計")
        elif f.sd.value(t, "DO") is not None or t in f.sd.rows:
            st["notes"].append("DO 預警:無法判斷(DO 缺測或被硬旗標排除),不給燈色")
        if ph is not None:
            li = ph_light(ph)
            st["items"]["pH"] = {"name": "pH", "value": ph, "level": "6.0 至 9.0 內" if li == "正常" else "超出 6.0 至 9.0",
                                 "light": li, "source": "官方",
                                 "text": f"pH {ph}," + ("在各類別最寬鬆範圍 6.0 至 9.0 內" if li == "正常" else "超出各類別最寬鬆範圍 6.0 至 9.0") + "【官方】"}
        if do is not None or ph is not None:
            st["evidence"].append({"class": "A", "text": class_comparison(do=do, ph=ph)["text"]})
            st["source_levels"].add("官方")
        sat = f.sd.value(t, "DO_sat")
        st["indices"] = composite_indices(do=do, do_sat=(sat / 100 if sat is not None else None), ph=ph)
        st["notes"].append("EC 單位未提供,不參與判斷")
