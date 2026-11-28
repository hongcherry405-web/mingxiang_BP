"""魚塭魚種對照表與通用基準(v7.3 5.4.1 至 5.4.4)。

所有數值都是數值型預設值,須 11.4 確認後啟用。None 表示表上無值,回退通用基準並標明。
"""

SPECIES = {
    # DO:normal_min(正常下限)、warn_lt(低於為警告)、danger_lt(低於為危險)
    "午仔魚": {"do": (5, 3, 2), "do_src": "業界", "src": "農傳媒【業界】",
             "ph": (7.0, 8.5), "temp_note": "25 至 30;低於 20 不適;14 以下凍死",
             "temp_alerts": [(20, "低於 20°C 不適"), (14, "14°C 以下凍死")], "water_use": None},
    "白蝦": {"do": (4, 2, None), "do_src": "台灣研究", "src": "水試所漁業問答【台灣研究】",
           "ph": (8.0, None), "ph_note": "8.0 最佳;低於 7.0 受影響",
           "temp_note": "25 至 30;15 攝食停頓;9 死亡",
           "temp_alerts": [(15, "15°C 攝食停頓"), (9, "9°C 死亡")], "water_use": None},
    "吳郭魚": {"do": (5, None, 1), "do_src": "台灣研究", "src": "獸醫研究所【台灣研究】",
            "ph": (6.8, 8.5), "temp_note": "24 至 35;容忍 16 至 35",
            "temp_alerts": [(16, "低於容忍下限 16°C")], "water_use": None},
    "石斑": {"do": (4, None, None), "do_src": "台灣研究", "src": "石斑魚主題館【台灣研究】",
           "ph": (8.0, 9.0), "temp_note": "適合 25 至 29(另載 22 至 28,並列取聯集 22 至 29);忍受 15 至 36",
           "temp_alerts": [(15, "低於忍受下限 15°C")], "water_use": None},
    "七星鱸": {"do": (5, None, None), "do_src": "台灣研究", "src": "水試所特刊第 13 號【台灣研究】",
            "ph": None, "temp_note": "攝食 12 至 32;最適成長 23 至 28;生存限界 3.5 至 35.5",
            "temp_alerts": [(12, "低於攝食水溫 12°C"), (3.5, "低於生存限界 3.5°C")], "water_use": "一級"},
    "金目鱸": {"do": (5.5, None, None), "do_src": "台灣研究", "src": "水試所科研櫥窗【台灣研究】",
            "ph": None, "temp_note": "15 開始異常行為;持續 14 為死亡門閥",
            "temp_alerts": [(15, "15°C 開始異常行為"), (14, "持續 14°C 為死亡門閥")], "water_use": "一級"},
    "虱目魚": {"do": (4.5, 3.7, None), "do_src": "官方/台灣研究", "src": "法規【官方】與水試所漁業問答【台灣研究】",
            "ph": (7.5, 9.5), "temp_note": "無機關值", "temp_alerts": [], "water_use": "二級"},
    "泰國蝦": {"do": (5, 3.7, None), "do_src": "台灣研究", "src": "水試所漁業問答與水產用水探討【台灣研究】",
            "ph": (6.5, 7.2), "temp_note": "22 至 26(蓄養條件,非警戒值)", "temp_alerts": [], "water_use": None},
    "文蛤": {"do": (3.7, 1.5, 0.25), "do_src": "台灣研究/業界", "src": "水試所漁業問答【台灣研究】與農傳媒【業界】",
           "ph": None, "temp_note": "活存 3 至 39;最適 25 至 32 與 16 至 27 成長較快(並列)",
           "temp_alerts": [(3, "低於活存下限 3°C")], "water_use": "二級"},
    "烏魚": {"do": (4.5, None, None), "do_src": "官方", "src": "法規【官方】",
           "ph": None, "temp_note": "無機關值", "temp_alerts": [], "water_use": "二級"},
}

WATER_USE_STD = {"一級": 5.5, "二級": 4.5}   # 2017 版附表一【官方】


def do_thresholds(cfg):
    """回傳 (thresholds, notes, source_levels)。

    thresholds: {"normal_min", "warn_lt", "danger_lt"},依 5.6:
      >= normal_min 正常;< normal_min 注意;< warn_lt 警告;< danger_lt 危險
    數值未確認時丟出 ParamNotActive(由呼叫端轉為「數值尚未確認」)。
    """
    sp = cfg.raw("fish_species") if cfg.status("fish_species") == "set" else None
    notes, levels = [], set()
    pend = [n for n in ("aeration_trigger_mgL", "do_stress_mgL", "do_critical_mgL",
                        "generic_do_warn_mgL") if not cfg.active(n)]
    if pend and (not sp or sp not in SPECIES):
        pend = [n for n in pend if n != "generic_do_warn_mgL"]
    if pend:
        from .config import ParamNotActive
        e = ParamNotActive(pend[0], cfg)
        e.names = pend
        raise e
    if not sp:
        # 5.4.1 通用預設【國外】
        trig = cfg.get("aeration_trigger_mgL")
        stress = cfg.get("do_stress_mgL")
        crit = cfg.get("do_critical_mgL")
        notes.append("魚種未填,使用 5.4.1 通用預設(國外文獻值)")
        levels.add("國外")
        return {"normal_min": trig, "warn_lt": stress, "danger_lt": crit,
                "aeration_lt": trig, "species": None}, notes, levels
    if sp not in SPECIES:
        trig = cfg.get("aeration_trigger_mgL")
        notes.append("該魚種無對照表資料,使用通用預設")
        levels.add("國外")
        return {"normal_min": trig, "warn_lt": cfg.get("do_stress_mgL"),
                "danger_lt": cfg.get("do_critical_mgL"), "aeration_lt": trig, "species": sp}, notes, levels
    # 魚種表數值須確認(species_do_confirmed)
    if cfg.params.get("species_do_confirmed", {}).get("status") != "set":
        from .config import ParamNotActive
        raise ParamNotActive("species_do_confirmed", cfg)
    nm, w, d = SPECIES[sp]["do"]
    levels.update(x for x in SPECIES[sp]["do_src"].split("/"))
    if w is None:
        w = cfg.get("generic_do_warn_mgL")
        notes.append("警告線為通用基準,非魚種專屬(5.4.3)")
        levels.add("業界")
    if d is None:
        d = cfg.get("do_critical_mgL")
        notes.append("危險線無政府來源,回退 5.4.1 do_critical_mgL(國外)")
        levels.add("國外")
    return {"normal_min": nm, "warn_lt": w, "danger_lt": d, "aeration_lt": w if sp == "午仔魚" else nm,
            "species": sp}, notes, levels


def do_light(v, th):
    if v < th["danger_lt"]:
        return "危險"
    if v < th["warn_lt"]:
        return "警告"
    if v < th["normal_min"]:
        return "注意"
    return "正常"


def water_use_compare(cfg, do):
    """5.4.4:只作證據,不觸發動作。"""
    sp = cfg.raw("fish_species") if cfg.status("fish_species") == "set" else None
    if not sp:
        return {"class": "不適用", "do_standard_mgL": None, "result": "無法比較",
                "note": "魚種未填,不做水產用水基準比較"}
    cls = SPECIES.get(sp, {}).get("water_use")
    if not cls:
        return {"class": "不適用", "do_standard_mgL": None, "result": "無法比較",
                "note": "法規未點名該魚種,不做水產用水基準比較"}
    std = WATER_USE_STD[cls]
    if do is None:
        return {"class": cls, "do_standard_mgL": std, "result": "無法比較", "note": "DO 無可用讀值"}
    res = "符合" if do >= std else "不符合"
    return {"class": cls, "do_standard_mgL": std, "result": res,
            "note": f"{res}{cls}水產用水 DO 基準({std} mg/L 以上,官方);只作證據"}
