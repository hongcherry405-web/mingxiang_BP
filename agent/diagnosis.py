"""階段 9b:異常診斷與可信度(v7.3 第 8 節)。

候選原因只取自 8.2 的表,不得自創;至少列 2 個(原則 3)。
證據類別:A 其他變數;B 設備與感測器健康;C 外部資料。
可信度(8.3):
  高:兩類以上一致支持,且關鍵感測器 sensor_trust 為 normal
  中:只有一類證據,或多類僅部分一致
  低:證據互相矛盾,或關鍵感測器 sensor_trust 為 failed
基準比較與規則 9 比較不增加類別數(8.1 補充規則 2、4)。
外部資料(C 類)不計入可信度與風險(原則 12、8.3,v7.8):通知第 2 段另以「外部佐證」呈現。
"""
from __future__ import annotations

from .sites import LIGHT_ORDER

NIGHT_TO_DAWN = set(range(20, 24)) | set(range(0, 8))   # 7.3 夜間至天亮(07:00)


def _confidence(support, contra, key_trust):
    support = [s for s in support if s != "C"]      # 外部佐證不改變可信度等級(v7.8)
    if contra or key_trust == "failed":
        return "低"
    if len(support) >= 2 and key_trust == "normal":
        return "高"
    if len(support) >= 1:
        return "中"
    return "低"


def _cand(cause, basis, support, contra=False, key_trust="normal", evidence=None):
    return {"cause": cause, "evidence_class": sorted(support), "confidence": _confidence(support, contra, key_trust),
            "basis": basis, "evidence": evidence or [], "supported": bool(support)}


def _rank(cands):
    order = {"高": 0, "中": 1, "低": 2}
    return sorted(cands, key=lambda c: (order[c["confidence"]], -len(c["evidence_class"])))


def external_status(ext):
    """ext:None 表示不可用;回傳 coverage.external 文字。"""
    if ext is None:
        return "不可用"
    return ext.get("status", "不可用")


def diagnose(st, flags, ext=None, peers=None, asof=None):
    """依場域狀態產生候選原因。st 為 Judge.judge 的結果。回傳 (anomaly_name, candidates) 或 (None, [])."""
    typ = st["site_type"]
    t = st["time"]
    asof = asof or t
    fn = {"fishpond": _fishpond, "river": _river, "sheep": _sheep,
          "airquality": _air, "construction": _construction}[typ]
    return fn(st, flags, t, asof, ext, peers or {})


def _ext_note(ext):
    if ext is None:
        return "C 類證據缺席:外部資料不可用"
    if ext.get("mode") == "replay":
        return "C 類證據缺席:回放期間無已保存的外部資料"
    return ""


# ---------------------------------------------------------------- 魚塭
def _fishpond(st, flags, t, asof, ext, peers):
    items = st["items"]
    lows = [k for k, v in items.items() if k.startswith("DO") and LIGHT_ORDER.get(v["light"], 0) >= 1]
    flagged = [f for f in ("DO1", "DO2", "DO3") if flags.hard_rules(t, f, asof)]
    soft = [f for f in ("DO1", "DO2", "DO3") if flags.soft_rules(t, f, asof)]
    if not lows and not flagged and not soft:
        return None, []
    trusts = st.get("sensor_trust", {})
    key = "failed" if all(trusts.get(f) == "failed" for f in ("DO1", "DO2", "DO3")) else \
          ("suspect" if soft else "normal")
    multi = len(lows) >= 2
    single = len(lows) == 1
    night = t.hour in NIGHT_TO_DAWN
    c = []
    sup = set()
    ev = []
    if night and multi:
        sup.add("A"); ev.append(f"A:時刻 {t:%H:%M} 在夜間至清晨,{'、'.join(lows)} 同步偏低")
    if not flagged:
        sup.add("B"); ev.append("B:關鍵探頭無硬旗標")
    if not lows:
        sup = set()
    c.append(_cand("夜間與清晨耗氧(日週期)", "【國外】Boyd:池塘每日最低 DO 最受關注", sup, key_trust=key, evidence=ev))
    sup, ev = set(), []
    if multi:
        sup.add("A"); ev.append("A:多探頭同步偏低")
    cloudy = (ext or {}).get("cloudy")
    if cloudy:
        sup.add("C"); ev.append("C:Weather 連續陰天成立")
    else:
        ev.append(_ext_note(ext) or "C:連續陰天條件未成立或未啟用")
    c.append(_cand("連續陰天後缺氧", "【國外】兩三天陰天可能造成隔天缺氧(9.4 FP-04)",
                   sup if lows else set(), key_trust=key, evidence=ev))
    sup, ev = set(), []
    oa4 = flags.usable(t, "OA4_temp", asof)
    if oa4 is None:
        ev.append("B:OA4 溫度被旗標或缺值,無法佐證")
    else:
        ev.append(f"A:OA4 溫度 {oa4}°C(無高溫門檻依據,僅供參考,不計入支持)")
    c.append(_cand("高溫降低溶氧", "【國外】高溫水中溶氧降低(9.4 FP-04)", sup, key_trust=key, evidence=ev))
    sup, ev = set(), []
    if single:
        sup.add("A"); ev.append(f"A:僅 {lows[0]} 偏低,其他探頭正常")
    ev.append("B:無維護紀錄或人工回報可佐證(不得用 CPM 功率判斷曝氣故障)")
    c.append(_cand("曝氣設備異常", "【國外】備用曝氣機文獻(9.4)", sup, key_trust=key, evidence=ev))
    sup, ev = set(), []
    if single or flagged or soft:
        if single:
            sup.add("A"); ev.append(f"A:僅單一探頭 {lows[0]} 偏低")
        if flagged or soft:
            sup.add("B")
            for f in flagged:
                ev.append(f"B:{f} 硬旗標 {'、'.join(flags.hard_rules(t, f, asof))}")
            for f in soft:
                ev.append(f"B:{f} R7 軟旗標(疑似漂移或位置差異)")
    c.append(_cand("探頭異常(假性偏低)", "【資料】DO3 歸零 146 列;R7 事件 DO1 3 次、DO2 5 次、DO3 1 次",
                   sup, contra=bool(multi and not flagged and not soft), key_trust="normal" if sup else key, evidence=ev))
    return "魚塭 DO 偏低或探頭旗標", _rank(c)


# ---------------------------------------------------------------- 河川
def _river(st, flags, t, asof, ext, peers):
    do_item = st["items"].get("DO")
    flagged = flags.hard_rules(t, "DO", asof)
    low = do_item and LIGHT_ORDER[do_item["light"]] >= 2
    temp_jump = st.get("rv03")
    if temp_jump:
        afternoon = 12 <= t.hour <= 18
        ev = [f"A:時刻 {t:%H:%M}" + ("(午後)" if afternoon else ""), "B:尚無現場確認任務回填"]
        sup = {"A"} if afternoon else set()
        c = [_cand("探頭露出水面", "【設計,依據 9.7】", sup, evidence=ev),
             _cand("日照直射或外殼受熱", "【設計,依據 9.7】", sup, evidence=ev),
             _cand("感測器故障", "【設計,依據 9.7】", set(), evidence=["B:尚無現場確認任務回填"])]
        return "河川水溫急升", _rank(c)
    if not low and not flagged:
        return None, []
    c = []
    sup, ev = set(), []
    if low and t.hour <= 7:
        ph_ok = st["items"].get("pH", {}).get("light") == "正常"
        if ph_ok:
            sup.add("A"); ev.append(f"A:清晨時段 {t:%H:%M},pH 走勢正常")
    if not flagged:
        sup.add("B"); ev.append("B:DO 無硬旗標")
    c.append(_cand("真實低氧(日週期)", "【資料】河川 DO 午後中位數約 3.8、清晨約 1.2 至 1.4",
                   sup if low else set(), key_trust="failed" if flagged else "normal", evidence=ev))
    sup, ev = set(), []
    if flagged:
        sup.update({"A", "B"})
        ev.append(f"B:DO 硬旗標 {'、'.join(flagged)}")
        ev.append("A:DO 長時間完全不變或出現負值")
    c.append(_cand("探頭髒污或故障", "【資料】5.5.2、第 4 節;【國外】USGS、NETLAKE", sup,
                   key_trust="normal", evidence=ev))
    return "河川 DO 偏低或長時間不變", _rank(c)


# ---------------------------------------------------------------- 羊舍
def _sheep(st, flags, t, asof, ext, peers):
    items = st["items"]
    hot = [k for k, v in items.items() if LIGHT_ORDER.get(v["light"], 0) >= 1]
    if not hot:
        return None, []
    trust = "failed" if any(v == "failed" for v in st.get("sensor_trust", {}).values()) else "normal"
    c = []
    temp = flags.usable(t, "adult_temp", asof)
    rh = flags.usable(t, "adult_rh", asof)
    sup, ev = set(), []
    if temp is not None and rh is not None:
        sup.add("A"); ev.append(f"A:成羊區溫度 {temp}°C、濕度 {rh}%,THI 偏高(THI 與溫度 R² 0.956)")
    sup.add("B") if trust == "normal" else None
    ev.append(_ext_note(ext) or "")
    c.append(_cand("高溫高濕天氣", "【資料】THI 與溫度 R² 0.956、與濕度 0.708", sup, key_trust=trust, evidence=ev))
    fans = {f: flags.sd.value(t, f) for f in ("fan07", "fan08", "fan04", "fan03")}
    c.append(_cand("通風不足", "【資料】「加開」幾乎恆為 1,不能單獨當設備有反應的證據",
                   set(), key_trust=trust,
                   evidence=[f"A:風扇狀態值 {fans}(設備狀態對照表未填,只能建議檢查)"]))
    c.append(_cand("感測器異常", "第 4 節", {"B"} if trust == "failed" else set(), key_trust="normal",
                   evidence=["B:R 規則與 sensor_trust"]))
    return "羊舍 THI 偏高", _rank(c)


# ---------------------------------------------------------------- 空品
def _air(st, flags, t, asof, ext, peers):
    items = st["items"]
    high = [k for k, v in items.items() if LIGHT_ORDER.get(v["light"], 0) >= 2]
    r4 = [f for f in ("pm25", "pm10") if "R4" in flags.hard_rules(t, f, asof)]
    if not high and not r4:
        return None, []
    peer_high = [p for p, ps in peers.items()
                 if any(LIGHT_ORDER.get(v, 0) >= 2 for v in (ps.get("items") or {}).values())]
    c = []
    sup = {"A"} if (high and peer_high) else set()
    c.append(_cand("區域性污染", "5.2 與 3.4 規則 9", sup,
                   evidence=[f"A:鄰近站同步偏高:{'、'.join(peer_high) or '無'}", _ext_note(ext)]))
    sup = {"A"} if (high and not peer_high) else set()
    c.append(_cand("局部污染源或揚塵", "5.2 與 3.4 規則 9", sup,
                   evidence=["A:僅本站偏高" if sup else "A:不符合", _ext_note(ext)]))
    c.append(_cand("感測器異常", "【資料】5.3", {"B"} if r4 else set(),
                   evidence=[f"B:{'、'.join(r4)} R4" if r4 else "B:無旗標"]))
    return "空品 PM 偏高", _rank(c)


# ---------------------------------------------------------------- 工地
def _construction(st, flags, t, asof, ext, peers):
    hi = st["items"].get("hi")
    if not hi or hi.get("grade", 0) < 1:
        return None, []
    r8 = flags.r8(t, asof)
    temp = flags.usable(t, "temp", asof)
    rh = flags.usable(t, "rh", asof)
    c = [_cand("天氣炎熱", "5.3", {"A"} if temp is not None and rh is not None else set(),
               evidence=[f"A:溫度 {temp}°C、濕度 {rh}%", _ext_note(ext)]),
         _cand("感測器異常", "5.3 與第 4 節(R8)", {"B"} if r8 else set(),
               evidence=["B:裝置自報等級與重新分級不一致(R8)" if r8 else "B:R8 一致"])]
    return "工地熱指數偏高", _rank(c)


def unknown_cause(cands):
    """證據都不支持表內任何原因時:原因不明,建議現場確認(8.2)。"""
    return not any(c["supported"] for c in cands)
