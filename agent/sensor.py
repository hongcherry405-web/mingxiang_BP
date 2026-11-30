"""階段 5:感測器可信度模組 R1 至 R8、同模組連動、sensor_trust 與感測器異常占比(v7.9 第 4 節、5.3、7.5)。

硬旗標:R1 至 R5 與同模組連動。軟旗標:R7。R6 為缺資料,R8 只在診斷證據標註。
達量測上限與達量測下限不是硬旗標,只使讀值不作確切數值參與計算(5.3)。

「截至 t 的檢視」(asof):所有旗標只用 t(含)以前的資料判定,
因此把 t 之後的資料截掉,t 以前的旗標完全不變(原則 13、第 16 節)。
"""
from __future__ import annotations

from datetime import timedelta

from .profiles import HEAT_INDEX, UPPER_LIMIT_FIELDS, FieldProfiles, resolve_specs

HARD_RULES = ("R1", "R2", "R3", "R4", "R5")
LINK_PREFIX = "同模組連動"

RULE_TEXT = {
    "R1": "全數歸零停擺", "R2": "單一感測器歸零", "R3": "長時間不變",
    "R4": "超出欄位有效範圍", "R5": "校正斜率偏離", "R6": "缺小時",
    "R7": "感測器間矛盾(疑似漂移或位置差異)", "R8": "裝置自報等級不一致",
}


def link_name(src):
    """同模組連動旗標名稱(v7.9):「同模組連動(來源 Rx)」。"""
    return f"{LINK_PREFIX}(來源 {src})"


# 5.3 熱指數 0 的判讀(v7.6,v7.9 擴及魚塭 OA4)【資料推論】:溫度有效且不高於 26.7°C 時判「未達第 1 級」;
# 26.7°C 為勞動部第 1 級起點【官方】,美國國家氣象局氣溫高於 80°F(26.7°C)才計算熱指數【國外】
HI_CALC_TEMP = 26.7


def hi_zero_r2(row, temp_point_flagged, temp_field="temp"):
    """熱指數為 0 時是否依 R2 旗標:同一小時溫度有效(未被點狀硬旗標)且高於 26.7°C 才旗標。"""
    t = row.get(temp_field)
    return t is not None and not temp_point_flagged and t > HI_CALC_TEMP


# R4 物理限制(未知量程時只套用有依據的物理限制,第 4 節 R4)
RH_FIELDS = ("rh", "OA4_rh", "adult_rh", "id4_rh")
PH_FIELDS = ("pH", "pH1", "pH2", "pH3")
DO_FIELDS = ("DO", "DO1", "DO2", "DO3")
NONNEG_FIELDS = ("pm25", "pm10", "noise", "adult_co2", "adult_nh3", "adult_ch4", "id4_co2", "id4_nh3",
                 "id4_ch4", "hcho", "co", "tvoc")


def _r4_check(site_type, f, v, prev=None, specs=None):
    """R4 超出欄位有效範圍(v7.8)。回傳原因字串或 None。量程內的負溫為有效讀值。
    PM 讀值恰等於上限屬「達量測上限」,不在此判。"""
    if v is None:
        return None
    sp = (specs or {}).get(f)
    if sp:
        lo, hi, src = sp
        if v < lo or v > hi:
            return f"超出量測範圍 {lo:g} 至 {hi:g}({src})"
    if f in DO_FIELDS:
        if v < 0:
            return "負值(DO 不得為負)"
        if v > 20:
            return "超出 DO485 量測範圍 0 至 20 mg/L【廠商】"
    if f in PH_FIELDS and (v < 0 or v > 14):
        return "超出 pH 0 至 14"
    if f in RH_FIELDS and (v < 0 or v > 100):
        return "超出相對濕度 0 至 100%"
    if f in NONNEG_FIELDS and v < 0:
        return "負值(濃度不得為負)"
    if f == "cpm_kwh" and prev is not None and v != 0 and v < prev:
        return "累積用電度數比前一小時小(13.5)"
    return None


# R5:斜率欄位 → 對應感測器;70% 至 130% 外才旗標【廠商】JNC 型錄
R5_SLOPES = {"river": {"pH_slope": "pH", "DO_slope": "DO"}}
R5_RANGE = (70.0, 130.0)

# R7:冗餘感測器群組(只有魚塭 DO 三探頭已校準;其他群組未校準不啟用)
R7_GROUPS = {"fishpond": ["DO1", "DO2", "DO3"]}


def heat_index_grade(hi):
    """勞動部熱指數分級【官方】。回傳 0 表示未達第 1 級,輸出一律寫「未達第 1 級」(v7.5)。"""
    if hi is None:
        return None
    if hi < 26.7:
        return 0
    if hi < 32.2:
        return 1
    if hi < 40.6:
        return 2
    if hi < 54.4:
        return 3
    return 4


R8_PAIRS = {"fishpond": ("OA4_hi", "OA4_grade"), "construction": ("hi", "device_grade")}


class SensorFlags:
    """一個場域的全部旗標。內部以「應有小時」時間軸索引。

    旗標計算順序(v7.8 第 4 節):缺測 → R1 → R4 → 達量測上限或下限 → R2、R5 → 同模組連動 → R3 → R7、R8。
    除 R4 累積電度比較前一小時外,所有點狀規則只看當小時;R3 只用到當小時以前的資料,
    因此「截至 t 的檢視」與整份資料的檢視對 t 以前的小時完全相同(原則 13)。
    """

    def __init__(self, sd, flat_hours=None, sensor_gap=None, sensor_gap_hours=None,
                 profiles=None, specs=None, error_codes=None):
        self.sd = sd
        self.site_type = sd.site_type
        self.flat_hours = flat_hours          # None 表示 R3 未啟用(參數未確認)
        self.sensor_gap = sensor_gap
        self.sensor_gap_hours = sensor_gap_hours
        self.profiles = profiles or FieldProfiles(sd.site_type, sd.fields)
        self.specs = specs or {}
        self.error_codes = error_codes or {}
        self.timeline = sd.expected_hours()
        self.idx = {t: i for i, t in enumerate(self.timeline)}
        n = len(self.timeline)
        self.present = [t in sd.rows for t in self.timeline]
        st = self.site_type
        self.components = list(sd.fields)
        self.r3_fields = [f for f in self.components if self.profiles.field_kind(f) == "measurement"]
        # 點狀硬旗標(R1、R2、R4、R5、同模組連動):欄位 → 每小時規則清單或 None
        self.point = {f: [None] * n for f in self.components}
        self.r4_reason = {}
        self.link_source = {}        # (i, f) → 來源欄位;(i, f, "nolink") → 該 R2 不觸發連動
        # 達量測上限或下限(不是硬旗標):欄位 → 每小時 "upper" / "lower" / None
        self.limit = {f: [None] * n for f in self.components}
        # 熱指數 0 的判讀:(i, 欄位) → "below_grade1"(未達第 1 級)或 "unknown"(無法判讀)
        self.hi_zero = {}
        self._compute_point()
        # R3:連續有效小時的計數(只看當小時以前)
        self.r3 = {f: [False] * n for f in self.r3_fields}
        self.r3_count = {f: [0] * n for f in self.r3_fields}
        self.r3_retro = {f: {} for f in self.r3_fields}   # 事後判定疑似停擺:索引 → 觸發 R3 的索引
        self._compute_r3()
        # R7
        self.r7_hours = {}       # 欄位 → {索引: (run_id, 在 run 中的序號 1 起算)}
        self.r7_runs = {}        # 欄位 → [(起索引, 迄索引, 長度)]
        if st in R7_GROUPS and sensor_gap is not None and sensor_gap_hours is not None:
            self._compute_r7()

    # ---------- 點狀規則 ----------
    def _add(self, f, i, rule):
        cur = self.point[f][i]
        if cur is None:
            self.point[f][i] = [rule]
        elif rule not in cur:
            cur.append(rule)

    def _compute_point(self):
        st, sd, pr = self.site_type, self.sd, self.profiles
        slopes = R5_SLOPES.get(st, {})
        hi_cfg = HEAT_INDEX.get(st)
        prev_kwh = None
        for i, t in enumerate(self.timeline):
            row = sd.rows.get(t)
            if row is None:
                continue
            # 1. R1:同一檢查群組的必要欄位都有原始數值且同時為 0
            for g, fs in pr.r1_groups.items():
                if fs and all(row.get(f) is not None for f in fs) and all(row.get(f) == 0 for f in fs):
                    for f in fs:
                        self._add(f, i, "R1")
            # 2. R4 量程與物理限制
            for f in self.components:
                v = row.get(f)
                reason = _r4_check(st, f, v, prev_kwh if f == "cpm_kwh" else None, self.specs)
                if reason:
                    self._add(f, i, "R4")
                    self.r4_reason[(i, f)] = reason
            # 3. 達量測上限或下限(只對未被 R1、R4 旗標的連續量測值)
            for f in self.components:
                v = row.get(f)
                if v is None or self.point[f][i]:
                    continue
                sp = self.specs.get(f)
                if sp and f in UPPER_LIMIT_FIELDS and v == sp[1]:
                    self.limit[f][i] = "upper"
                    continue
                if hi_cfg and f == hi_cfg[0]:
                    continue      # 熱指數 0 依 5.3 判讀,不適用達量測下限
                if pr.field_kind(f) != "measurement":
                    continue
                at_lower = v == 0 or (sp is not None and v == sp[0])
                if pr.zero_policy(f) == "possible" and at_lower:
                    self.limit[f][i] = "lower"
            # 4. R2(用已清理的同一小時欄位)
            for f in self.components:
                v = row.get(f)
                if v is None or self.point[f][i]:
                    continue
                zp = pr.zero_policy(f)
                if hi_cfg and f == hi_cfg[0]:
                    if v == 0:
                        temp_f = hi_cfg[1]
                        temp_bad = bool(self.point.get(temp_f, [None] * (i + 1))[i]) or row.get(temp_f) is None
                        if hi_zero_r2(row, temp_bad, temp_f):
                            self._add(f, i, "R2")
                            self.link_source[(i, f, "nolink")] = True     # 5.3 判為 R2:不觸發連動
                        elif temp_bad:
                            self.hi_zero[(i, f)] = "unknown"
                        else:
                            self.hi_zero[(i, f)] = "below_grade1"
                    continue
                if v != 0:
                    continue
                if zp == "impossible":
                    self._add(f, i, "R2")
                elif zp == "redundant":
                    grp = pr.redundancy_groups.get(pr.redundancy_of.get(f), [])
                    others = [g for g in grp if g != f]
                    ok = bool(others) and all(row.get(g) is not None and not self.point[g][i] and row.get(g) != 0
                                              for g in others)
                    if ok:
                        self._add(f, i, "R2")
                    else:
                        self.limit[f][i] = "lower"
                else:
                    # (3) 可能為 0:已設定設備錯誤碼對照且當小時回報錯誤碼時才排除
                    ec = self.error_codes.get(f)
                    if ec and row.get(ec.get("code_field")) in set(ec.get("codes", [])):
                        self._add(f, i, "R2")
                        self.link_source[(i, f, "nolink")] = True     # 第 (3) 款不屬連動來源
                        self.limit[f][i] = None
            # 5. R5 校正斜率
            for sf, target in slopes.items():
                sv = row.get(sf)
                if target in self.point and sv is not None and not (R5_RANGE[0] <= sv <= R5_RANGE[1]):
                    self._add(target, i, "R5")
            # 6. 同模組連動:R1、R2 第 (1)(2) 款、R4 → 同模組其他欄位
            for f in self.components:
                rules = self.point[f][i]
                if not rules:
                    continue
                srcs = [r for r in rules
                        if r in ("R1", "R4") or (r == "R2" and (i, f, "nolink") not in self.link_source)]
                if not srcs:
                    continue
                for g in pr.module_peers(f):
                    if row.get(g) is None:
                        continue
                    own = [r for r in (self.point[g][i] or []) if not r.startswith(LINK_PREFIX)]
                    if own:
                        continue
                    self._add(g, i, link_name(srcs[0]))
                    self.link_source.setdefault((i, g), f)
            for f in self.components:   # 被旗標的小時不再標達量測上下限;熱指數被連動時無法判讀
                if self.point[f][i]:
                    self.limit[f][i] = None
                    if (i, f) in self.hi_zero:
                        self.hi_zero[(i, f)] = "unknown"
            kwh = row.get("cpm_kwh")
            if kwh:  # 0 為主機停擺(R1 同列),不作為比較基準
                prev_kwh = kwh

    # ---------- R3 ----------
    def _compute_r3(self):
        """v7.8:同一欄位、同一原始數值的連續有效小時數嚴格大於 flat_hours 才標旗,不回頭補標。
        缺測、達量測上限或下限及其他硬旗標的小時不延長、也不中斷計數;只有數值改變才歸零。"""
        if self.flat_hours is None:
            return
        for f in self.r3_fields:
            cur, cnt, members = None, 0, []
            flags, counts, retro = self.r3[f], self.r3_count[f], self.r3_retro[f]
            for i, t in enumerate(self.timeline):
                row = self.sd.rows.get(t)
                v = None if row is None else row.get(f)
                # 熱指數 0 依 5.3 不是量測值,與達量測上下限相同:不延長也不中斷
                if v is None or self.limit[f][i] or self.point[f][i] or (i, f) in self.hi_zero:
                    counts[i] = 0
                    continue
                if cnt and v == cur:
                    cnt += 1
                else:
                    cur, cnt, members = v, 1, []
                members.append(i)
                counts[i] = cnt
                if cnt > self.flat_hours:
                    flags[i] = True
                    if cnt == self.flat_hours + 1:
                        for j in members[:-1]:
                            retro[j] = i

    def _r3(self, f, i, asof_i=None):
        return f in self.r3 and self.r3[f][i]

    def _r3_causal(self, f, i):
        return self._r3(f, i)

    # ---------- R7 ----------
    def _hard_causal(self, f, i):
        if not self.present[i]:
            return True
        if self.point.get(f, [None] * (i + 1))[i]:
            return True
        return self._r3(f, i)

    def _compute_r7(self):
        grp = R7_GROUPS[self.site_type]
        if not all(f in self.sd.fields for f in grp):
            return  # v7.9 §4：只在三支探頭同時有效時比較
        valid_idx = []
        for i, t in enumerate(self.timeline):
            row = self.sd.rows.get(t)
            if row is None or any(row.get(f) is None for f in grp):
                continue
            if any(self._hard_causal(f, i) or self.limit[f][i] for f in grp):
                continue
            valid_idx.append(i)
        for f in grp:
            others = [g for g in grp if g != f]
            runs, cur = [], []
            for i in valid_idx:
                row = self.sd.rows[self.timeline[i]]
                dev = abs(row[f] - sum(row[g] for g in others) / len(others))
                if dev >= self.sensor_gap:
                    cur.append(i)
                else:
                    if cur:
                        runs.append(cur)
                    cur = []
            if cur:
                runs.append(cur)
            self.r7_runs[f] = [(r[0], r[-1], len(r)) for r in runs if len(r) >= self.sensor_gap_hours]
            hm = {}
            for rid, r in enumerate(runs):
                for k, i in enumerate(r, 1):
                    hm[i] = (rid, k, r)
            self.r7_hours[f] = hm

    def r7_events(self, f, asof=None):
        runs = self.r7_runs.get(f, [])
        if asof is None:
            return runs
        ai = self._asof_i(asof)
        out = []
        hm = self.r7_hours.get(f, {})
        for s, e, L in runs:
            if s > ai:
                continue
            k = sum(1 for i in hm[s][2] if i <= ai)
            if k >= self.sensor_gap_hours:
                out.append((s, min(e, ai), k))
        return out

    def _r7_flag(self, f, i, asof_i):
        hm = self.r7_hours.get(f)
        if not hm or i not in hm:
            return False
        _, _, run = hm[i]
        k = sum(1 for j in run if j <= asof_i)
        return k >= self.sensor_gap_hours

    # ---------- 查詢 ----------
    def _asof_i(self, asof):
        if asof is None:
            return len(self.timeline) - 1
        if asof in self.idx:
            return self.idx[asof]
        if asof < self.timeline[0]:
            return -1
        return len(self.timeline) - 1

    def hard_rules(self, t, f, asof=None):
        """t 時刻欄位 f 的硬旗標規則清單(截至 asof 的檢視)。連動旗標名稱為「同模組連動(來源 Rx)」。"""
        i = self.idx.get(t)
        if i is None or not self.present[i]:
            return []
        if i > self._asof_i(asof):
            return []
        rules = list(self.point.get(f, [None] * (i + 1))[i] or [])
        if self._r3(f, i):
            rules.append("R3")
        return rules

    def soft_rules(self, t, f, asof=None):
        i = self.idx.get(t)
        if i is None:
            return []
        ai = self._asof_i(asof)
        if i > ai:
            return []
        return ["R7"] if self._r7_flag(f, i, ai) else []

    def is_hard(self, t, f, asof=None):
        return bool(self.hard_rules(t, f, asof))

    def limit_state(self, t, f, asof=None):
        """回傳 upper(達量測上限)、lower(達量測下限)或 None。不是硬旗標。"""
        i = self.idx.get(t)
        if i is None or f not in self.limit or i > self._asof_i(asof):
            return None
        return self.limit[f][i]

    def hi_zero_state(self, t, f):
        """熱指數為 0 的判讀:below_grade1、unknown 或 None(不是 0 或已被 R2 旗標)。"""
        i = self.idx.get(t)
        return self.hi_zero.get((i, f)) if i is not None else None

    def retro_stall(self, t, f, asof=None):
        """R3 觸發後,前 flat_hours 小時標「事後判定疑似停擺」;只在觸發時刻不晚於 asof 時成立。"""
        i = self.idx.get(t)
        if i is None or f not in self.r3_retro:
            return False
        trig = self.r3_retro[f].get(i)
        return trig is not None and trig <= self._asof_i(asof)

    def usable(self, t, f, asof=None):
        """值存在、未被硬旗標,且不是達量測上限或下限(可作為確切數值進入狀態辨識與計算)。"""
        v = self.sd.value(t, f)
        if v is None:
            return None
        if f in self.point:
            if self.is_hard(t, f, asof) or self.limit_state(t, f, asof):
                return None
        return v

    def present_value(self, t, f, asof=None):
        """只看有無的用途(例如風速 0 表示無風):未被硬旗標即可使用,達量測下限照常採用。"""
        v = self.sd.value(t, f)
        if v is None or (f in self.point and self.is_hard(t, f, asof)):
            return None
        return v

    def trust(self, t, f, asof=None):
        if self.hard_rules(t, f, asof):
            return "failed"
        if self.soft_rules(t, f, asof):
            return "suspect"
        if self.sd.value(t, f) is None:
            return "failed"  # 缺資料:無可信讀值
        return "normal"

    def r8(self, t, asof=None):
        pair = R8_PAIRS.get(self.site_type)
        if not pair:
            return None
        hi = self.sd.value(t, pair[0])
        dev = self.sd.value(t, pair[1])
        if hi is None or dev is None:
            return None
        if self.hard_rules(t, pair[0], asof):
            return None
        if hi == 0 and self.hi_zero_state(t, pair[0]) != "below_grade1":
            # 5.3(v7.6,v7.9 擴及 OA4):溫度缺值或被硬旗標時無法重新分級,不做 R8 比對
            return None
        g = heat_index_grade(hi)
        if g != int(dev):
            return {"rule": "R8", "reclassified": g, "device_grade": int(dev), "hi": hi}
        return None

    # ---------- 感測器異常占比 7.5 ----------
    def anomaly_ratio(self, t, f, window=24, min_hours=12):
        i = self.idx.get(t)
        if i is None:
            return None
        lo = max(0, i - window + 1)
        have = flagged = 0
        episodes, in_ep, last = 0, False, None
        for j in range(lo, i + 1):
            if not self.present[j] or self.sd.rows[self.timeline[j]].get(f) is None:
                continue
            have += 1
            if self.hard_rules(self.timeline[j], f):
                flagged += 1
                last = self.timeline[j]
                if not in_ep:
                    episodes += 1
                in_ep = True
            else:
                in_ep = False
        cur = bool(self.hard_rules(t, f))
        res = {"component": f, "anomaly_ratio": None, "current_flag": cur,
               "episodes": episodes, "last_flag_time": last.isoformat(sep=" ") if last else None,
               "hours_with_data": have, "note": ""}
        if have < min_hours:
            res["note"] = "資料不足"
        else:
            res["anomaly_ratio"] = flagged / have
        return res

    # ---------- 批次統計(回歸驗收用) ----------
    def count_rule(self, rule, f=None):
        """計數;rule 為 LINK_PREFIX 時計所有同模組連動旗標。"""
        n = 0
        fields = [f] if f else self.components
        for t in self.timeline:
            for g in fields:
                rs = self.hard_rules(t, g)
                if rule in rs or (rule == LINK_PREFIX and any(r.startswith(LINK_PREFIX) for r in rs)):
                    n += 1
        return n

    def count_limit(self, kind, f):
        return sum(1 for x in self.limit.get(f, []) if x == kind)

    def r3_runs(self, f):
        """整份資料中觸發 R3 的固定區段:[(起, 迄, 區段有效小時數, 值, R3 標旗小時數)]。"""
        if f not in self.r3:
            return []
        flags, counts = self.r3[f], self.r3_count[f]
        starts = {}
        for j, trig in self.r3_retro[f].items():
            starts[trig] = min(j, starts.get(trig, j))
        out = []
        for trig, s in sorted(starts.items()):
            e, k, flagged = trig, trig, 0
            while k < len(flags):
                if flags[k]:
                    e, flagged = k, flagged + 1
                elif counts[k]:          # 有效小時且數值改變:區段結束
                    break
                k += 1
            out.append((self.timeline[s], self.timeline[e], flagged + self.flat_hours,
                        self.sd.value(self.timeline[s], f), flagged))
        return out

    def flag_summary(self, start, end):
        """每日自檢第 2 項(v7.9):依規則分列次數,同模組連動以「同模組連動(來源 Rx)」另列。"""
        out = {}
        for t in self.timeline:
            if t < start or t > end:
                continue
            for f in self.components:
                for r in self.hard_rules(t, f) + self.soft_rules(t, f):
                    out.setdefault(f, {}).setdefault(r, 0)
                    out[f][r] += 1
        return out


def build_flags(sd, cfg):
    """依 config 建立旗標;未確認的參數使對應規則不啟用(11.3)。"""
    fh = cfg.get_or_none("flat_hours")
    gap = cfg.get_or_none("sensor_gap")
    gaph = cfg.get_or_none("sensor_gap_hours")
    fp = cfg.raw("field_profiles") if cfg.has("field_profiles") else None
    prof = FieldProfiles(sd.site_type, sd.fields, fp if isinstance(fp, dict) else None)
    specs = resolve_specs(cfg, sd.site_type)
    ec = cfg.raw("device_error_codes") if cfg.has("device_error_codes") and cfg.active("device_error_codes") else None
    site_ec = {}
    if isinstance(ec, dict):
        site_ec = ec.get(getattr(sd, "site", None)) or ec.get(sd.site_type) or {}
    return SensorFlags(sd, fh, gap, gaph, profiles=prof, specs=specs, error_codes=site_ec)
