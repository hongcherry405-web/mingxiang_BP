"""第 15 節 14 個開發階段的回歸驗收。數字對不上就是 bug。

執行:python -m unittest discover -s tests -v
回歸測試時數值型預設值先設為已確認(set),否則依 11.3 不會啟用。
"""
import copy
import json
import os
import re
import sys
import unittest
from datetime import datetime as D, timedelta as TD

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

from agent import library  # noqa: E402
from agent.baseline import Baseline, workload  # noqa: E402
from agent.config import Config, ParamNotActive, regression_config  # noqa: E402
from agent.dashboard import build_payload, write_html  # noqa: E402
from agent.diagnosis import diagnose  # noqa: E402
from agent.engine import Agent  # noqa: E402
from agent.external import ExternalConnector, haversine_km, is_missing, select_station, parse_cwa_weather  # noqa: E402
from agent.forecast import backtest_fishpond_night, fishpond_night  # noqa: E402
from agent.loader import DATA_DIR, SITES, completeness, load_all, load_site, missing_segments  # noqa: E402
from agent.notify import render  # noqa: E402
from agent.qa import NOT_IN_RECORD, answer, enforce_numbers  # noqa: E402
from agent.river import class_comparison, composite_indices, do_band, rpi, wqi  # noqa: E402
from agent.sensor import build_flags  # noqa: E402
from agent.sites import Judge  # noqa: E402
from agent.standards import StandardsMonitor  # noqa: E402
from agent.validation import validate  # noqa: E402
from agent.wizard import STEPS, Wizard  # noqa: E402

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
DATA = load_all()
CFG = regression_config()
FLAGS = {s: build_flags(sd, CFG) for s, sd in DATA.items()}
_REPLAY = {}


def replay():
    if "a" not in _REPLAY:
        _REPLAY["a"] = Agent(CFG, data=DATA, mode="replay").run()
    return _REPLAY["a"]


def fake_standards(cfg, mode="live"):
    return StandardsMonitor(cfg, fetch=lambda url: b"same", state_path=None, mode=mode)


# ============================================================ 階段 1
class Stage01Load(unittest.TestCase):
    def test_completeness(self):
        exp = {"fishpond": (2878, 2698), "sheep": (871, 871), "ne_corner": (2026, 2026),
               "yucheng1": (2208, 2204), "yucheng_n": (2200, 387), "construction": (2249, 2219),
               "river": (2881, 2881)}
        for s, (e, a) in exp.items():
            c = completeness(DATA[s])
            self.assertEqual((c["expected"], c["actual"]), (e, a), s)
        self.assertAlmostEqual(completeness(DATA["yucheng_n"])["missing_ratio"] * 100, 82.4, places=1)
        self.assertAlmostEqual(completeness(DATA["fishpond"])["missing_ratio"] * 100, 6.3, places=1)

    def test_fishpond_gaps(self):
        segs = missing_segments(DATA["fishpond"])
        self.assertEqual([s[2] for s in segs], [10, 63, 43, 64])
        self.assertTrue(all(D(2026, 6, 24) <= s[0] and s[1] <= D(2026, 7, 1, 23) for s in segs))

    def test_filename_and_numeric_parse(self):
        self.assertEqual(DATA["yucheng1"].file, "育成一厰.csv")
        self.assertEqual(DATA["yucheng1"].name, "育成一廠")
        self.assertEqual(DATA["yucheng_n"].start, D(2026, 6, 1, 8))
        self.assertEqual(DATA["construction"].preamble[0].split("\t")[0], "HH")

    def test_no_duplicates_in_project_data(self):
        for s, sd in DATA.items():
            self.assertEqual((sd.duplicates, sd.conflicts), ([], []), s)

    def test_duplicate_and_conflict(self):
        import tempfile
        lines = ["日期\t小時\tPM2.5\tPM10",
                 "2026/6/1\t0\t15.2\t30",
                 "2026/6/1\t1\t15.2\t30",      # 不同小時數值相同:正常保留
                 "2026/6/1\t1\t15.2\t30",      # 同小時完全相同:重複,留一筆
                 "2026/6/1\t2\t10\t20",
                 "2026/6/1\t2\t12\t20"]        # 同小時 PM2.5 不同:衝突
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "東北角.csv"), "w", encoding="utf-16") as fh:
                fh.write("\n".join(lines) + "\n")
            sd = load_site("ne_corner", d)
        t0, t1, t2 = D(2026, 6, 1, 0), D(2026, 6, 1, 1), D(2026, 6, 1, 2)
        self.assertEqual(len(sd.rows), 3)
        self.assertEqual((sd.value(t0, "pm25"), sd.value(t1, "pm25")), (15.2, 15.2))
        self.assertEqual(sd.duplicates, [{"time": t1, "rows": 2}, {"time": t2, "rows": 2}])
        self.assertIsNone(sd.value(t2, "pm25"))
        self.assertEqual(sd.value(t2, "pm10"), 20)
        self.assertEqual(len(sd.conflicts), 1)
        c = sd.conflicts[0]
        self.assertEqual((c["time"], c["field"], [v["value"] for v in c["values"]]),
                         (t2, "pm25", [10, 12]))
        self.assertEqual(sd.truncated(t1).conflicts, [])


# ============================================================ 階段 2
class Stage02Config(unittest.TestCase):
    def test_pending_not_used(self):
        cfg = Config()
        self.assertRaises(ParamNotActive, cfg.get, "flat_hours")
        st = Judge(DATA["fishpond"], cfg, build_flags(DATA["fishpond"], cfg)).judge(D(2026, 6, 2, 3))
        self.assertEqual(st["light"]["overall"], "無法判斷")
        self.assertTrue(any("數值尚未確認" in n for n in st["notes"]))
        f = build_flags(DATA["fishpond"], cfg)
        self.assertIsNone(f.flat_hours)            # R3 未啟用
        self.assertEqual(f.r7_events("DO1"), [])   # R7 未啟用

    def test_adopted_and_unset_labels(self):
        cfg = Config()
        self.assertEqual(cfg.label("river_class"), "預設值,尚未確認")
        self.assertEqual(cfg.get("river_class"), "unspecified")
        self.assertIn("device_state_map", cfg.unset_params())
        self.assertIn("未設定", ParamNotActive("sample_threshold", cfg).message)

    def test_wizard_20_steps(self):
        self.assertEqual(len(STEPS), 20)
        self.assertEqual(STEPS[15][1], "外部資料與場域座標")
        self.assertEqual(STEPS[16][1], "基準與外部資料參數")
        self.assertEqual(STEPS[17][1], "標準監測與呈現層")
        self.assertEqual(STEPS[18][1], "執行回報與成本設定")
        self.assertEqual(STEPS[19][1], "逐項確認與啟用")
        w = Wizard(Config(), answers={"confirmed_by": "承包商 A", "confirm": {"flat_hours": "default", "data_gap_hours": 4}},
                   out=lambda *a: None)
        cfg = w.run(DATA)
        self.assertEqual(cfg.status("flat_hours"), "set")
        self.assertTrue(cfg.params["flat_hours"]["adopted_default"])
        self.assertEqual(cfg.raw("data_gap_hours"), 4)
        self.assertEqual(cfg.params["data_gap_hours"]["confirmed_by"], "承包商 A")
        self.assertEqual(cfg.status("sensor_gap"), "default_pending")
        self.assertEqual(cfg.status("device_state_map"), "unset")   # 企業端資料未取得維持預設行為
        self.assertEqual(len(cfg.data["setup"]["steps"]), 20)
        # 第 1 步(v7.4):資料特徵辨識結果作為預設值直接套用,並記錄每個場域的資料前綴
        s1 = [e["text"] for e in w.log if e["step"] == 1]
        self.assertTrue(any("作為預設值直接套用" in x for x in s1))
        self.assertEqual(cfg.data["setup"]["site_registry"]["yucheng_n"]["prefix"], "育成一廠北側")
        self.assertTrue(any("AGENT_DB_DSN" in x and ("已設定" in x or "未設定" in x) for x in s1))


# ============================================================ 階段 3
FIX_WEATHER = {"records": {"Station": [
    {"StationName": "近站", "StationId": "A1", "GeoInfo": {"Coordinates": [{"CoordinateName": "WGS84", "StationLatitude": 23.01, "StationLongitude": 120.21}]},
     "ObsTime": {"DateTime": "2026-11-17T10:00:00+08:00"},
     "WeatherElement": {"Weather": "陰", "AirTemperature": 25.1, "RelativeHumidity": 80, "AirPressure": 1010.2, "WindSpeed": 2.0}},
    {"StationName": "遠站", "StationId": "A2", "GeoInfo": {"Coordinates": [{"CoordinateName": "WGS84", "StationLatitude": 24.0, "StationLongitude": 121.0}]},
     "ObsTime": {"DateTime": "2026-11-17T10:00:00+08:00"},
     "WeatherElement": {"Weather": "-99", "AirTemperature": -99, "RelativeHumidity": 70, "AirPressure": 1011, "WindSpeed": 1.0}},
    {"StationName": "最近但無值", "StationId": "A3", "GeoInfo": {"Coordinates": [{"CoordinateName": "WGS84", "StationLatitude": 23.0, "StationLongitude": 120.2}]},
     "ObsTime": {"DateTime": "2026-11-17T10:00:00+08:00"},
     "WeatherElement": {"Weather": None, "AirTemperature": None}}]}}
FIX_RAIN = {"records": {"Station": [
    {"StationName": "雨站", "StationId": "R1", "GeoInfo": {"Coordinates": [{"CoordinateName": "WGS84", "StationLatitude": 23.02, "StationLongitude": 120.2}]},
     "ObsTime": {"DateTime": "2026-11-17T10:00:00+08:00"},
     "RainfallElement": {"Past1hr": {"Precipitation": 45.0}, "Past24hr": {"Precipitation": 60.0}}}]}}


def ext_cfg():
    cfg = regression_config()
    cfg.set_param("site_location", {"fishpond": [23.0, 120.2]}, by="test")
    return cfg


class Stage03External(unittest.TestCase):
    def test_no_key_in_sources(self):
        pat = re.compile(r"(CWA-[0-9A-F]{8}|api_key\s*=\s*['\"][A-Za-z0-9-]{8,})")
        for base in ("agent", "tests", "config"):
            d = os.path.join(ROOT, base)
            if not os.path.isdir(d):
                continue
            for fn in os.listdir(d):
                if fn.endswith((".py", ".json", ".md")):
                    with open(os.path.join(d, fn), encoding="utf-8") as fh:
                        self.assertIsNone(pat.search(fh.read()), fn)

    def test_disabled_without_key_or_location(self):
        c = ExternalConnector(Config())
        st = c.status("fishpond")
        self.assertFalse(st["enabled"])
        self.assertIn("不可用", st["reason"])

    def test_missing_and_station_selection(self):
        self.assertTrue(is_missing("-99") and is_missing(None) and is_missing(-99) and not is_missing("陰"))
        recs = parse_cwa_weather(FIX_WEATHER)
        s = select_station(recs, 23.0, 120.2, "Weather")
        self.assertEqual(s["id"], "A1")       # A3 較近但關鍵欄位無值,不是有效測站
        self.assertAlmostEqual(s["distance_km"], round(haversine_km(23.0, 120.2, 23.01, 120.21), 2))

    def test_errors_and_staleness(self):
        def boom(kind):
            raise TimeoutError("timeout")
        c = ExternalConnector(ext_cfg(), fetcher=boom)
        ob = c.observe("fishpond", "weather", D(2026, 11, 17, 10), 3)
        self.assertEqual(ob["status"], "不可用")
        c2 = ExternalConnector(ext_cfg(), fetcher=lambda k: FIX_WEATHER)
        self.assertEqual(c2.observe("fishpond", "weather", D(2026, 11, 17, 12), 3)["status"], "可用")
        self.assertEqual(c2.observe("fishpond", "weather", D(2026, 11, 17, 14), 3)["status"], "不可用")  # 早於判斷時刻超過 3 小時

    def test_external_unavailable_does_not_trigger_f1(self):
        a = Agent(CFG, data={"fishpond": DATA["fishpond"]}, mode="live",
                  external=ExternalConnector(ext_cfg(), fetcher=lambda k: (_ for _ in ()).throw(TimeoutError())),
                  standards=fake_standards(CFG))
        a.run(D(2026, 6, 1), D(2026, 6, 3))
        self.assertNotIn("F1", a.fallback["fishpond"])
        self.assertFalse(a.f2_active)

    def test_fp04_rain_and_cloudy(self):
        c = ExternalConnector(ext_cfg(), fetcher=lambda k: FIX_RAIN if k == "rain" else FIX_WEATHER)
        r = c.fp04("fishpond", D(2026, 11, 17, 10), ext_cfg())
        self.assertTrue(r["triggered"] and r["rain"])        # 1 小時 45 mm >= 40
        self.assertIn("陰天條件未啟用", r["reason"])
        # 累積 Weather 3 天皆陰 → 連續陰天成立
        for day in range(14, 17):
            for h in range(6, 19):
                c.weather_log.append((D(2026, 11, day, h), "A1", "陰"))
        cl, why = c.cloudy_condition(D(2026, 11, 17, 10), 3, 0.8)
        self.assertTrue(cl, why)
        # 有值比例不足
        c.weather_log += [(D(2026, 11, 16, 20) + TD(minutes=i), "A1", None) for i in range(200)]
        cl, why = c.cloudy_condition(D(2026, 11, 17, 10), 3, 0.8)
        self.assertIsNone(cl)
        self.assertIn("有值比例不足", why)
        # 兩條件都不可用
        c3 = ExternalConnector(ext_cfg(), fetcher=lambda k: (_ for _ in ()).throw(OSError()))
        r3 = c3.fp04("fishpond", D(2026, 11, 17, 10), ext_cfg())
        self.assertFalse(r3["triggered"])
        self.assertEqual(r3["output"], "外部資料不可用")

    def test_rule9_three_outputs(self):
        c = ExternalConnector(ext_cfg())
        self.assertEqual(c.compare("p", 25, None, 30)["result"], "無法比較")
        self.assertIn("樣本不足", c.compare("p", 25, 24, 30)["note"])
        for i in range(40):
            c.compare("p", 25 + (i % 3) * 0.1, 24, 30)
        self.assertEqual(c.compare("p", 25.1, 24, 30)["result"], "一致")
        self.assertEqual(c.compare("p", 35, 24, 30, station={"name": "近站", "distance_km": 1.2})["result"], "不尋常差異")
        # 比較結果不出現在任何動作的觸發條件
        self.assertFalse(any("規則 9" in v["action"] for v in library.LIB.values()))

    def test_standards_monitor(self):
        cfg = regression_config()
        snapshot = json.dumps(cfg.params, sort_keys=True, default=str)
        bodies = {"v": b"A"}
        sm = StandardsMonitor(cfg, fetch=lambda u: bodies["v"], state_path=None)
        from agent.workorders import TaskManager
        tm = TaskManager(cfg)
        sm.check(D(2026, 1, 1), tm, force=True)
        bodies["v"] = b"B"
        sm.check(D(2026, 4, 2), tm, force=True)
        self.assertTrue(tm.tasks and all(t["priority"] == "P3" and t["type"] == "標準更新確認" for t in tm.tasks))
        self.assertEqual(snapshot, json.dumps(cfg.params, sort_keys=True, default=str))
        sm2 = StandardsMonitor(cfg, fetch=lambda u: (_ for _ in ()).throw(OSError()), state_path=None)
        self.assertTrue(all(i["result"] == "無法檢查" for i in sm2.check(D(2026, 1, 1), force=True)["items"]))
        self.assertFalse(StandardsMonitor(Config(), fetch=lambda u: b"", state_path=None).due(D(2026, 1, 1))[0])


# ============================================================ 階段 4
class Stage04Baseline(unittest.TestCase):
    def test_workload_table(self):
        exp = {("fishpond", "DO1"): 0.7, ("fishpond", "DO2"): 5.2, ("fishpond", "DO3"): 8.8,
               ("river", "pH"): 5.8, ("river", "DO"): 0.0, ("river", "water_temp"): 0.0}
        for (s, f), pct in exp.items():
            w = workload(DATA[s], FLAGS[s], 30)[f]
            self.assertLess(abs(w["ratio"] * 100 - pct), 1.0, (s, f))
        self.assertEqual(workload(DATA["fishpond"], FLAGS["fishpond"], 30)["DO1"]["days_with_deviation"], 10)

    def test_insufficient_and_zero_iqr(self):
        bl = Baseline(DATA["sheep"], FLAGS["sheep"], asof=D(2026, 7, 20), min_n=30)
        self.assertEqual(bl.compare("adult_thi", D(2026, 7, 20, 12), 85)["status"], "基準資料不足")
        bc = Baseline(DATA["construction"], FLAGS["construction"], min_n=30)
        # v7.6:工地熱指數只用大於 0 的值,多數小時桶輸出「基準資料不足」
        self.assertEqual(bc.compare("hi", D(2026, 1, 5, 3), 0)["status"], "基準資料不足")
        self.assertNotIn("EC", Baseline(DATA["river"], FLAGS["river"], min_n=30).indicators)

    def test_expanding_window_truncation(self):
        t = D(2026, 8, 1, 5)
        full = Baseline(DATA["fishpond"], FLAGS["fishpond"], asof=t, min_n=30)
        tr = DATA["fishpond"].truncated(t)
        cut = Baseline(tr, build_flags(tr, CFG), asof=t, min_n=30)
        self.assertEqual(full.stats, cut.stats)


# ============================================================ 階段 5
class Stage05Sensor(unittest.TestCase):
    def test_counts(self):
        fp, rv = FLAGS["fishpond"], FLAGS["river"]
        self.assertEqual(sum(1 for t in fp.timeline if "R1" in fp.hard_rules(t, "DO1")), 10)
        self.assertEqual(fp.count_rule("R2", "DO3"), 146)
        self.assertEqual([r[2] for r in fp.r3_runs("OA4_temp") if r[3] == 29.6], [357])
        self.assertEqual(rv.count_rule("R4", "DO"), 3)
        self.assertEqual(sum(r[2] for r in rv.r3_runs("DO")), 232)
        self.assertEqual(len(rv.r3_runs("DO")), 4)
        self.assertEqual(rv.count_rule("R5"), 0)
        # v7.8 R3 從第 25 小時起標旗,不回頭補標:OA4 溫度 333 小時、河川 DO 136 小時
        self.assertEqual(fp.count_rule("R3", "OA4_temp"), 333)
        self.assertEqual(rv.count_rule("R3", "DO"), 136)
        self.assertEqual(sum(r[4] for r in rv.r3_runs("DO")), 136)
        self.assertEqual(sum(1 for t in fp.timeline if "R1" in fp.hard_rules(t, "OA4_temp")), 140)
        # v7.8:成羊區平均 NH3 屬「可能為 0」,871 筆標達量測下限,不是 R2
        sh = FLAGS["sheep"]
        self.assertEqual(sh.count_limit("lower", "adult_nh3"), 871)
        self.assertEqual(sh.count_rule("R2", "adult_nh3"), 0)

    def test_r7(self):
        self.assertEqual({f: len(FLAGS["fishpond"].r7_events(f)) for f in ("DO1", "DO2", "DO3")},
                         {"DO1": 3, "DO2": 5, "DO3": 1})

    def test_anomaly_ratio(self):
        fp = FLAGS["fishpond"]
        r = fp.anomaly_ratio(D(2026, 9, 19, 8), "DO3")
        self.assertAlmostEqual(r["anomaly_ratio"], 0.04, places=2)
        self.assertTrue(r["current_flag"])
        for t, v in ((D(2026, 9, 20, 0), 0.625), (D(2026, 9, 20, 11), 1.0), (D(2026, 9, 25, 12), 0.96), (D(2026, 9, 26, 11), 0.0)):
            self.assertAlmostEqual(fp.anomaly_ratio(t, "DO3")["anomaly_ratio"], v, places=2, msg=str(t))
        self.assertAlmostEqual(max(fp.anomaly_ratio(t, "DO1")["anomaly_ratio"] or 0 for t in fp.timeline), 0.44, places=2)
        self.assertAlmostEqual(max(fp.anomaly_ratio(t, "DO2")["anomaly_ratio"] or 0 for t in fp.timeline), 0.83, places=2)
        full = [fp.anomaly_ratio(t, "OA4_temp") for t in fp.timeline]
        # 7.5(v7.8)實測統一採 anomaly_ratio_min_hours 口徑:占比 1.0 的小時共 429,硬旗標 473 小時
        self.assertEqual(sum(1 for x in full if x["anomaly_ratio"] == 1.0), 429)
        self.assertEqual(sum(1 for t in fp.timeline if fp.hard_rules(t, "OA4_temp")), 473)
        self.assertEqual(fp.anomaly_ratio(D(2026, 6, 26, 12), "DO1")["note"], "資料不足")   # 缺資料段
        # 無故障資料的設備(風扇)不計算感測器異常占比,也不套用 R3(field_kind 為 state)
        self.assertEqual(FLAGS["sheep"].profiles.field_kind("fan07"), "state")
        self.assertNotIn("fan07", FLAGS["sheep"].r3_fields)

    def test_trust(self):
        fp = FLAGS["fishpond"]
        self.assertEqual(fp.trust(D(2026, 9, 20, 0), "DO3"), "failed")
        ev = fp.r7_events("DO2")[0]
        self.assertEqual(fp.trust(fp.timeline[ev[1]], "DO2"), "suspect")
        self.assertEqual(fp.trust(D(2026, 7, 10, 12), "DO1"), "normal")


# ============================================================ 階段 6
def _dist(site, key=None):
    from collections import Counter
    j = Judge(DATA[site], CFG, FLAGS[site])
    end = DATA[site].end
    c = Counter()
    for t in DATA[site].times:
        st = j.judge(t, asof=end)
        if key:
            if key in st["light"]["items"]:
                c[st["light"]["items"][key]] += 1
        else:
            c[st["light"]["overall"]] += 1
    return c


class Stage06Lights(unittest.TestCase):
    def test_sheep(self):
        c = _dist("sheep", "adult_thi")
        self.assertEqual((c["正常"], c["注意"], c["警告"], c["危險"]), (405, 307, 159, 0))

    def test_construction(self):
        c = _dist("construction", "hi")
        self.assertEqual((c["正常"], c["注意"], c["警告"], c["危險"]), (2143, 61, 15, 0))
        self.assertEqual(sum(1 for t in DATA["construction"].times if DATA["construction"].value(t, "noise") is not None), 2219)

    def test_river(self):
        c = _dist("river", "DO")
        # v7.8:有效 DO 2,742 小時,1、3、6、10 點為 585、353、369、1,435(DO 預警綠、黃、橘、紅)
        self.assertEqual((c["正常"], c["注意"], c["警告"], c["危險"]), (585, 353, 369, 1435))

    def test_worst_override_and_flag_exclusion(self):
        j = Judge(DATA["fishpond"], CFG, FLAGS["fishpond"])
        for t in DATA["fishpond"].times:
            st = j.judge(t)
            if "危險" in st["light"]["items"].values():
                self.assertEqual(st["light"]["overall"], "危險")
                break
        st = j.judge(D(2026, 9, 20, 3))
        self.assertNotIn("DO3", st["light"]["items"])      # 被旗標不參與燈號
        self.assertTrue(any(x["field"] == "DO3" for x in st["coverage"]["flagged"]))

    def test_species(self):
        cfg = regression_config()
        cfg.set_param("fish_species", "白蝦", by="t")
        cfg.set_param("species_do_confirmed", True, by="t")
        st = Judge(DATA["fishpond"], cfg, FLAGS["fishpond"]).judge(D(2026, 7, 10, 5))
        self.assertEqual(st["thresholds"]["normal_min"], 4)
        self.assertTrue(any("回退" in n for n in st["notes"]))
        self.assertEqual(st["water_use_class"]["class"], "不適用")
        cfg.set_param("fish_species", "虱目魚", by="t")
        st = Judge(DATA["fishpond"], cfg, FLAGS["fishpond"]).judge(D(2026, 7, 10, 5))
        self.assertEqual(st["water_use_class"]["class"], "二級")


# ============================================================ 階段 7
class Stage07River(unittest.TestCase):
    def test_counts(self):
        rv = FLAGS["river"]
        usable = [rv.usable(t, "DO") for t in DATA["river"].times]
        usable = [v for v in usable if v is not None]
        self.assertEqual(len(usable), 2742)               # v7.8:R3 136 小時與 R4 3 筆排除後
        self.assertEqual(sum(1 for v in usable if do_band(v) == 10), 1435)
        ph = [rv.usable(t, "pH") for t in DATA["river"].times]
        self.assertEqual(sum(1 for v in ph if v is not None and not 6.0 <= v <= 9.0), 97)

    def test_indices(self):
        r, w, g = composite_indices(do=3.0, do_sat=0.4, ph=7.0)
        self.assertEqual(r["result"], "資料不足")          # v7.7:RPI 缺項顯示「資料不足」
        self.assertEqual(set(r["missing"]), {"BOD5", "SS", "氨氮"})
        self.assertEqual(set(w["missing"]), {"BOD5", "氨氮", "SS", "大腸桿菌群", "總磷"})
        self.assertIn("六個藻屬", g["missing"][0])

    def test_wqi_rpi_vectors(self):
        w = wqi(0.8, 2, 7, 0.3, 3, 20, 0.05)
        exp = {"DO": 89.12, "BOD5": 77.69, "pH": 90.01, "NH3N": 75.35, "coliform": 82.22, "SS": 79.34, "TP": 77.34}
        for k, v in exp.items():
            self.assertAlmostEqual(w["subindex"][k], v, places=1, msg=k)
        self.assertAlmostEqual(w["result"], 82.39, places=1)
        self.assertAlmostEqual(wqi(0.8, 2, 7, 0.3, 3, 20)["result"], 82.80, places=1)
        r = rpi(5.0, 2.0, 30, 0.6)
        self.assertEqual(list(r["points"].values()), [3, 1, 3, 3])
        self.assertEqual(r["result"], 2.5)
        self.assertIn("符合丁、戊類", class_comparison(do=3.8)["text"])


# ============================================================ 階段 8
class Stage08Library(unittest.TestCase):
    def test_library_reject(self):
        self.assertRaises(KeyError, library.get, "XX-99")
        self.assertNotIn("大氣壓力", library.LIB["FP-04"]["action"] + library.LIB["FP-04"]["basis"])

    def test_rv03_rv04(self):
        a = replay()
        rv03 = [t for t in a.tasks.tasks if t["type"] == "現場確認" and t["site"] == "river"]
        self.assertEqual(len(rv03), 22)
        self.assertEqual(len([t for t in a.tasks.tasks if t["type"] == "附帶採樣"]), 17)
        for cd, n in ((3, 39), (14, 9)):
            cfg = regression_config()
            cfg.set_param("sampling_cooldown_days", cd, by="t")
            b = Agent(cfg, data={"river": DATA["river"]}, mode="replay").run()
            self.assertEqual(len([t for t in b.tasks.tasks if t["type"] == "附帶採樣"]), n, cd)

    def test_all_actions_in_library_and_fp08_off(self):
        a = replay()
        self.assertTrue(all(library.exists(d["action"]["library_id"]) for d in a.decisions))
        self.assertFalse(any(d["action"]["library_id"] == "FP-08" for d in a.decisions))


# ============================================================ 階段 9
class Stage09ForecastDiagnosis(unittest.TestCase):
    def test_backtest(self):
        exp = {("DO2", 4): (42, 12, 54, 187), ("DO2", 3): (72, 21, 109, 423), ("DO3", 4): (47, 22, 50, 66),
               ("DO3", 3): (47, 35, 59, 513), ("DO1", 4): (64, 56, 129, 219), ("DO1", 3): (20, 53, 47, 671)}
        for (f, th), v in exp.items():
            self.assertEqual(backtest_fishpond_night(DATA["fishpond"], FLAGS["fishpond"], f, th), v, (f, th))

    def test_no_forecast_when_flagged_and_recovery(self):
        fp = FLAGS["fishpond"]
        self.assertEqual(fishpond_night(fp, D(2026, 9, 21, 22), "DO3", 4)["reliability"], "不預測")
        # 6/23 09:00 至 14:00 全零;20:00 的窗口 15:00 至 20:00 已乾淨,22:00 窗口亦乾淨
        r = fishpond_night(fp, D(2026, 6, 23, 20), "DO2", 4)
        self.assertNotIn("crossing_value", r)
        self.assertIn(r["reliability"], ("高", "中", "不預測"))
        self.assertTrue(all(k not in r for k in ("value", "predicted")))

    def test_forecast_scope(self):
        self.assertEqual(CFG.raw("forecast_enabled_by_site"),
                         {"fishpond_night": True, "river": False, "sheep": False, "construction": False, "airquality": False})

    def test_diagnosis(self):
        a = replay()
        ds = [d for d in a.decisions if d["diagnosis"]]
        self.assertTrue(ds)
        for d in ds:
            self.assertGreaterEqual(len(d["diagnosis"]), 2)
            for c in d["diagnosis"]:
                if len(c["evidence_class"]) <= 1:
                    self.assertNotEqual(c["confidence"], "高")
        self.assertTrue(all(d["state"]["coverage"]["external"] == "回放期間無已保存的外部資料" for d in a.decisions))


# ============================================================ 階段 10
def _base_decision():
    a = replay()
    d = copy.deepcopy(next(x for x in a.decisions if x["action"]["library_id"] == "SH-01"))
    d["validation"] = {"passed": True, "failed_rules": []}
    return d


class Stage10Validation(unittest.TestCase):
    def v(self, d, **kw):
        return validate(d, sunrise_cap_hour="06:00", **kw)["failed_rules"]

    def test_valid(self):
        self.assertEqual(self.v(_base_decision()), [])

    def test_13_rules(self):
        cases = []
        d = _base_decision(); d["action"]["library_id"] = "XX-1"; cases.append((d, 1, {}))
        d = _base_decision(); d["source_levels"] = []; cases.append((d, 2, {}))
        d = _base_decision(); d["action"]["when"] = "soon"; cases.append((d, 3, {}))
        d = _base_decision(); d["action"]["level"] = "第 3 段"; cases.append((d, 4, {}))
        d = _base_decision(); d["reason"] += "請儘快處理"; cases.append((d, 5, {}))
        d = _base_decision(); d["expected_effect"] = ""; cases.append((d, 6, {}))
        d = _base_decision(); d["execution_mode"] = "auto"; d["risk"] = "高"; cases.append((d, 7, {"device_map_set": True}))
        d = _base_decision(); d["execution_mode"] = "confirm"; d["state"]["sensor_trust"]["adult_thi"] = "failed"; cases.append((d, 8, {"device_map_set": True}))
        d = _base_decision(); d["execution_mode"] = "confirm"; d["state"]["light"]["overall"] = "無法判斷"; cases.append((d, 9, {"device_map_set": True}))
        d = _base_decision(); d["status"] = "executed_by_human"; d["execution_report"]["reported"] = True; cases.append((d, 10, {}))
        d = _base_decision(); d["verification"]["result"] = "verified"; cases.append((d, 11, {}))
        d = _base_decision(); d["sunrise_capped"] = True; d["verification"]["check_at"] = "2026-07-01 07:00:00"
        d["verification"]["result"] = "verified"; d["execution_report"]["reported"] = True; cases.append((d, 12, {}))
        d = _base_decision(); d["estimated_cost"] = {"total": 6.8, "completeness": "完整", "breakdown": [{"item": "電費", "subtotal": 6.8, "quantity": 3}], "missing": []}
        cases.append((d, 13, {}))
        for d, rule, kw in cases:
            self.assertIn(rule, self.v(d, **kw), rule)

    def test_tasks_dedup_priority_ved(self):
        a = replay()
        keys = [(t["site"], t["component"], t["type"]) for t in a.tasks.tasks if t["type"] in ("清潔與校正", "資料中斷")]
        self.assertEqual(len(keys), len(set(keys)))
        f4 = [t for t in a.tasks.tasks if t["type"] == "人工巡查"]
        self.assertTrue(f4 and all(t["priority"] == "P1" for t in f4))
        self.assertTrue(all(t["spare_parts"][0]["ved"] in "VED" for t in a.tasks.tasks))
        self.assertEqual(len([t for t in a.tasks.tasks if t["site"] == "yucheng_n" and t["type"] == "資料中斷"]), 1)

    def test_decision_fields_and_expected_effect(self):
        a = replay()
        for d in a.decisions:
            for k in ("mode", "state", "verification", "validation"):
                self.assertIn(k, d)
            for k in ("light", "sensor_trust", "baseline", "sensor_health", "water_use_class"):
                self.assertIn(k, d["state"])
            self.assertIn("reason", d["verification"])
            self.assertIn(d["action"]["when"], ("immediate", "daily_digest", "scheduled_window", "before_crossing"))
            self.assertIn("【設計】", d["expected_effect"])
            self.assertEqual(d["execution_mode"], "notify_only")   # device_state_map 未填

    def test_no_control_in_f4_hours(self):
        a = replay()
        f4h = {D(2026, 6, 23, h) for h in range(9, 15)}
        self.assertFalse([d for d in a.decisions if D.fromisoformat(d["time"]) in f4h and d.get("kind") == "control"])
        self.assertEqual(a.state_log["fishpond"][D(2026, 6, 23, 10)]["light"], "無法判斷")

    def test_operational_risk_and_export(self):
        a = replay()
        risk = a.selfchecks[-1]["items"]["7"]["operational_risk"]
        self.assertEqual(set(risk), {"date", "highest_risk", "counts", "active_fallbacks", "open_tasks"})
        self.assertFalse(CFG.raw("readonly_export_enabled"))


# ============================================================ 階段 11
class Stage11Presentation(unittest.TestCase):
    def test_template(self):
        d = replay().decisions[0]
        lines = render(d).split("\n")
        self.assertEqual(len(lines), 5)
        self.assertTrue(lines[0].startswith("回放示範"))
        self.assertTrue(lines[3].startswith("資料品質") and lines[4].startswith("依據"))

    def test_dashboard(self):
        a = replay()
        p = os.path.join(ROOT, "output", "test", "dash.html")
        write_html(build_payload(a), p)
        with open(p, encoding="utf-8") as fh:
            html = fh.read()
        for h in ("1 燈號總覽", "2 決策與通知", "3 處理任務", "4 每日自檢", "5 待回報清單", "6 SCADA 指令預覽",
                  "7 上傳資料", "8 趨勢圖", "9 匯出", "10 資料來源"):
            self.assertIn(h, html)
        self.assertNotIn("ANTHROPIC_API_KEY=", html)
        self.assertIn("只顯示,不送出", html)
        self.assertTrue(all(d["scada"]["preview_only"] for d in build_payload(a)["decisions"][:20]))

    def test_trends(self):
        """10.6 第 8 塊趨勢圖資料:與時間軸對齊、分級值與燈號同源、被旗標的實測值另列、參考線只取既有門檻。"""
        a = replay()
        pl = build_payload(a)
        tl, tr = a.timeline(), pl["trends"]
        self.assertEqual({c["key"] for c in tr["yucheng1"]}, {"pm25", "pm10"})
        pm25 = next(c for c in tr["yucheng1"] if c["key"] == "pm25")
        self.assertEqual([r["v"] for r in pm25["refs"]], [12.4, 30.4, 50.4, 125.4, 225.4])
        rt, raw = pm25["series"]
        self.assertTrue(all(len(s["values"]) == len(tl) for s in (rt, raw)))
        i = tl.index(D(2026, 8, 20, 14))
        self.assertEqual(rt["values"][i], a.state_log["yucheng1"][tl[i]]["values"]["pm25_rt"])
        self.assertEqual(raw["values"][i], DATA["yucheng1"].value(tl[i], "pm25"))
        do3 = next(s for s in tr["fishpond"][0]["series"] if s["name"] == "DO3")
        j = tl.index(D(2026, 9, 20, 3))                       # DO3 歸零被 R2 旗標(第 4 節)
        self.assertIsNone(do3["values"][j])
        self.assertEqual(do3["flagged"][j], 0.0)

    def test_export_meta(self):
        """10.6 第 9 塊匯出:報告所需資訊齊全、決定燈號的單項與 state 一致、不含金鑰與確認者姓名。"""
        a = replay()
        pl = build_payload(a)
        em, tl = pl["export_meta"], a.timeline()
        self.assertEqual(em["spec_version"], "v7.9")
        self.assertEqual(set(em["sites"]), set(a.data))
        self.assertIn("不輸出預測數值", em["forecast"]["airquality"])
        self.assertIn("0.57 至 0.78", em["forecast"]["fishpond"])
        i = tl.index(D(2026, 8, 20, 14))
        self.assertEqual(pl["worst"]["yucheng1"][i], a.state_log["yucheng1"][tl[i]]["worst_item"].split("=")[0])
        txt = json.dumps(em, ensure_ascii=False)
        self.assertNotIn("confirmed_by", txt)
        self.assertNotIn("API_KEY", txt)
        with open(write_html(pl, os.path.join(ROOT, "output", "test", "dash.html")), encoding="utf-8") as fh:
            html = fh.read()
        for k in ("下載分析報告", "下載逐小時分析結果", "下載決策與通知", "下載處理任務", "下載完整紀錄", "9 匯出"):
            self.assertIn(k, html)

    def test_qa_numbers(self):
        d = replay().decisions[0]
        self.assertIn("未啟用", answer(CFG, "現在怎樣?", d))

        class Fake:
            class messages:
                @staticmethod
                def create(**kw):
                    class B:
                        type = "text"
                        text = "DO 為 7.79。預計明天會升到 99.9。"

                    class R:
                        stop_reason = "end_turn"
                        content = [B()]
                    return R()
        out = answer(CFG, "?", d, client=Fake())
        self.assertIn(NOT_IN_RECORD, out)
        self.assertNotIn("99.9", out)


# ============================================================ 階段 12 與 13(live 模式模擬情境)
def live_agent(cfg=None, end=D(2026, 7, 20, 12)):
    cfg = cfg or regression_config()
    a = Agent(cfg, data={"fishpond": DATA["fishpond"], "sheep": DATA["sheep"]}, mode="live",
              standards=fake_standards(cfg))
    return a.run(None, end)


class Stage12FallbackVerification(unittest.TestCase):
    def test_f1_on_gap(self):
        # 14.1 F1 邊界(v7.8):末筆 6/24 00:00、閾值 3 小時時 03:00 觸發
        self.assertEqual(max(t for t in DATA["fishpond"].rows if t < D(2026, 6, 24, 3)), D(2026, 6, 24, 0))
        a = live_agent(end=D(2026, 6, 24, 3))
        self.assertIn("F1", a.fallback["fishpond"])
        self.assertIn("F4", a.fallback["fishpond"])                                 # 與 F4 合併呈現
        f4 = next(t for t in a.tasks.tasks if t["type"] == "人工巡查" and "F1" in t["rules"])
        self.assertIn("F1", f4["trigger_contents"])                                 # 保存 F1 與 F4 兩個原因
        b = live_agent(end=D(2026, 6, 24, 2))
        self.assertNotIn("F1", b.fallback["fishpond"])

    def test_check_after_and_unverifiable(self):
        a = live_agent()
        ctl = [d for d in a.decisions if d.get("kind") == "control"]
        fp = [d for d in ctl if d["action"]["library_id"] == "FP-01"]
        sh = [d for d in ctl if d["action"]["library_id"] == "SH-01"]
        self.assertTrue(fp and sh)
        self.assertTrue(all(d["verification"]["check_after"] == 3 for d in sh))
        night = [d for d in fp if d["sunrise_capped"]]
        self.assertTrue(all(d["verification"]["check_after"] == 2 for d in night))
        closed = [d for d in ctl if d["verification"]["result"]]
        self.assertTrue(closed and all(d["verification"]["result"] == "unverifiable" and d["verification"]["reason"] == "未收到執行回報" for d in closed))
        self.assertFalse(a.f5)
        self.assertFalse([r for r in a.l1_records if r["type"] == "verification"])
        self.assertTrue(any(d["verification"]["state_recovered"] in ("true", "false", "無法判斷") for d in ctl))

    def test_report_flow(self):
        a = live_agent()
        d = next(x for x in a.decisions if x["action"]["library_id"] == "SH-01")
        self.assertRaises(PermissionError, a.report, d["decision_id"], {"risk": "低"})
        bad = a.report(d["decision_id"], {"executor": "學員 A", "action_taken": "開風扇"}, now=D(2026, 7, 21))
        self.assertFalse(bad["accepted"])
        self.assertIn(10, bad["failed_rules"])
        ex = D.fromisoformat(d["time"]) + TD(minutes=30)
        ok = a.report(d["decision_id"], {"executor": "學員 A", "executed_at": ex.isoformat(sep=" "),
                                         "action_taken": "開風扇", "as_advised": "是"}, now=D(2026, 7, 21))
        self.assertTrue(ok["accepted"])
        self.assertTrue(d["execution_report"]["late_report"])
        self.assertIn(d["verification"]["result"], ("verified", "failed", "unverifiable"))
        self.assertTrue(d["verification"]["reason"])
        self.assertEqual(d["verification"]["check_at"], (ex + TD(hours=3)).isoformat(sep=" "))

    def test_sunrise_confounded(self):
        a = live_agent(end=D(2026, 7, 20, 12))
        d = next(x for x in a.decisions if x["action"]["library_id"] == "FP-01" and x["sunrise_capped"])
        ok = a.report(d["decision_id"], {"executor": "學員 B", "executed_at": "2026-07-20 05:00:00",
                                         "action_taken": "啟動曝氣", "as_advised": "是"}, now=D(2026, 7, 20, 12))
        self.assertTrue(ok["accepted"])
        self.assertEqual(d["verification"]["result"], "unverifiable")
        self.assertEqual(d["verification"]["reason"], "sunrise_confounded")

    def test_f6_removed(self):
        # v7.7 刪除 F6 與 notify_timeout_min:告警與通知只在本機儀表板顯示
        self.assertFalse(hasattr(Agent, "check_f6"))
        self.assertNotIn("notify_timeout_min", Config().params)

    def test_f2_injection_and_selfcheck(self):
        cfg = regression_config()
        a = Agent(cfg, data={"sheep": DATA["sheep"]}, mode="live", standards=fake_standards(cfg),
                  inject={"selfcheck_fail_item": 3})
        a.run(None, D(2026, 7, 10, 7))
        self.assertTrue(a.f2_active)
        d = [x for x in a.decisions if x.get("kind") == "control" and D.fromisoformat(x["time"]) > D(2026, 7, 9, 6)]
        self.assertTrue(all(x["needs_human_confirm"] for x in d))
        ok = live_agent(end=D(2026, 7, 10, 7))
        sc = ok.selfchecks[-1]
        self.assertFalse(sc["failed"])
        self.assertEqual(len(sc["items"]), 9)
        self.assertIn("pending_days", sc["items"]["6"]["params"][0] if sc["items"]["6"]["params"] else {"pending_days": 0})
        self.assertIn("未回報率", sc["items"]["9"]["summary"])
        self.assertIn("只列數字不開任務", Agent(Config(), data={"sheep": DATA["sheep"]}, mode="replay",
                                             standards=fake_standards(Config(), mode="replay"))._sc9(D(2026, 7, 10, 6)).get("note", ""))

    def test_module_error_f2_path(self):
        cfg = regression_config()
        a = Agent(cfg, data={"sheep": DATA["sheep"]}, mode="live", standards=fake_standards(cfg),
                  inject={"module_error": ("sheep", "2026-07-09 03:00:00")})
        a.run(None, D(2026, 7, 9, 7))
        self.assertTrue(a.errors)
        self.assertIn("模組錯誤", a.selfchecks[-1]["items"]["8"]["summary"])

    def test_yucheng_n_only_item1(self):
        a = replay()
        self.assertFalse(any(sc["failed"] for sc in a.selfchecks))


class Stage13Learning(unittest.TestCase):
    def test_l1(self):
        self.assertEqual(replay().l1_records, [])          # replay 不進 L1
        a = live_agent(end=D(2026, 7, 10))
        self.assertTrue(a.l1_records)
        r = a.l1_records[0]
        for k in ("decision_id", "light", "diagnosis", "action", "approved", "verification"):
            self.assertIn(k, r)
        self.assertEqual(CFG.status("sample_threshold"), "unset")       # 不進入 L2
        self.assertEqual(CFG.status("failure_event_threshold"), "unset")  # 只用方法 1


# ============================================================ 階段 14
class Stage14Replay(unittest.TestCase):
    def test_truncation_invariance(self):
        t = D(2026, 7, 15, 4)
        full = Agent(CFG, data={"fishpond": DATA["fishpond"]}, mode="replay").run(None, t)
        cut = Agent(CFG, data={"fishpond": DATA["fishpond"].truncated(t)}, mode="replay").run(None, t)
        strip = lambda ds: [json.dumps({k: v for k, v in d.items()}, sort_keys=True, default=str) for d in ds]
        self.assertEqual(strip(full.decisions), strip(cut.decisions))
        self.assertEqual(full.state_log["fishpond"][t], cut.state_log["fishpond"][t])
        self.assertEqual(full.baselines["fishpond"].stats, cut.baselines["fishpond"].stats)

    def test_replay_rules(self):
        a = replay()
        self.assertTrue(all(d["mode"] == "replay" for d in a.decisions))
        ctl = [d for d in a.decisions if d.get("kind") == "control" and d["verification"]["result"]]
        self.assertTrue(ctl and all(d["verification"]["result"] == "unverifiable" and d["verification"]["reason"] == "replay" for d in ctl))
        d = next(x for x in a.decisions if x.get("kind") == "control")
        self.assertRaises(PermissionError, a.report, d["decision_id"], {"executor": "x"})
        self.assertRaises(PermissionError, a.tasks.complete, a.tasks.tasks[0]["task_id"], D(2026, 7, 1), {})
        self.assertTrue(all(n["text"].startswith("回放示範") for n in a.notifications if n["type"] in ("decision", "task")))

    def test_real_f1_f4(self):
        a = replay()
        log = a.state_log["fishpond"]
        f1_hours = [t for t, v in log.items() if "F1" in v.get("fallback", [])]
        for start in (D(2026, 6, 24, 4), D(2026, 6, 24, 15), D(2026, 6, 27, 7), D(2026, 6, 29, 3)):
            self.assertIn(start, f1_hours)
        self.assertTrue(all("F4" in log[D(2026, 6, 23, h)]["fallback"] for h in range(9, 15)))

    def test_baseline_insufficient_sheep(self):
        a = replay()
        d = [x for x in a.decisions if x["site"] == "sheep"]
        self.assertTrue(any(x["state"]["baseline"]["status"] == "基準資料不足" for x in d))


# ============================================================ v7.3 即時 AQI
class V73RealtimeAQI(unittest.TestCase):
    def test_formula_and_minimums(self):
        from agent.sites import realtime_pm
        self.assertEqual(realtime_pm([10] * 8 + [20] * 4, [20] * 4, 1), 16.7)   # 0.5*13.333+0.5*20
        self.assertIsNone(realtime_pm([10] * 5, [10] * 4, 1))                   # 前 12 小時不足 6 筆
        self.assertIsNone(realtime_pm([10] * 12, [10], 1))                      # 前 4 小時不足 2 筆
        self.assertEqual(realtime_pm([30.45] * 6, [30.45] * 2, 1), 30.5)        # 四捨五入,30.45 → 30.5

    def test_six_levels_2025(self):
        from agent.sites import aqi_pm25_level, aqi_pm10_level
        exp = [(12.4, "良好"), (12.5, "普通"), (30.4, "普通"), (30.5, "對敏感族群不健康"),
               (50.5, "對所有族群不健康"), (125.5, "非常不健康"), (225.5, "危害")]
        for v, lv in exp:
            self.assertEqual(aqi_pm25_level(v)[0], lv, v)
        self.assertEqual(aqi_pm10_level(191)[0], "對所有族群不健康")
        self.assertEqual(aqi_pm10_level(425)[0], "危害")

    def test_six_color_lights(self):
        """空品燈號直接採環境部六色,不併級(v7.3 5.6)。"""
        from agent.sites import aqi_pm25_level, aqi_pm10_level, worst, is_normal_light, LIGHT_ORDER
        exp = [(12.4, "綠燈"), (12.5, "黃燈"), (30.5, "橘燈"), (50.5, "紅燈"), (125.5, "紫燈"), (225.5, "褐紅燈")]
        for v, li in exp:
            self.assertEqual(aqi_pm25_level(v)[1], li, v)
        self.assertEqual(aqi_pm10_level(355)[1], "紫燈")
        self.assertEqual(aqi_pm10_level(425)[1], "褐紅燈")
        self.assertEqual(worst(["黃燈", "紫燈", "橘燈"]), "紫燈")          # 最差項覆寫
        self.assertEqual([LIGHT_ORDER[x] for x in ("綠燈", "橘燈", "紅燈")], [LIGHT_ORDER[x] for x in ("正常", "警告", "危險")])
        self.assertTrue(is_normal_light("綠燈") and is_normal_light("正常"))
        self.assertFalse(is_normal_light("無法判斷"))

    def test_air_overall_uses_colors(self):
        for site in ("ne_corner", "yucheng1"):
            j = Judge(DATA[site], CFG, FLAGS[site])
            seen = {j.judge(t)["light"]["overall"] for t in DATA[site].times}
            self.assertTrue(seen <= {"綠燈", "黃燈", "橘燈", "紅燈", "紫燈", "褐紅燈", "無法判斷"}, seen)
            self.assertIn("橘燈", seen)

    def test_orange_hours_in_data(self):
        """即時 PM2.5 達 30.5 的小時數【資料】:東北角 33、育成一廠 31(24 小時平均為 0)。"""
        for site, n in (("ne_corner", 33), ("yucheng1", 31)):
            j = Judge(DATA[site], CFG, FLAGS[site])
            cnt = sum(1 for t in DATA[site].times
                      if (j.judge(t)["items"].get("pm25_rt") or {}).get("value", 0) >= 30.5)
            self.assertEqual(cnt, n, site)


# ============================================================ v7.4 至 v7.8 3.8 資料匯入(第 15 節階段 1)
class V74Import(unittest.TestCase):
    """入口二(上傳)與入口一(SQLite 資料庫)併入同一份時序儲存,依 3.8.3 判斷場域。"""

    def setUp(self):
        import tempfile
        from agent import upload as UP
        from agent.service import Service
        self.UP = UP
        self.tmp = tempfile.mkdtemp()
        self._old = UP.UPLOAD_DIR
        UP.UPLOAD_DIR = os.path.join(self.tmp, "uploads")
        self.cfg = regression_config()
        self.svc = Service(self.cfg, store_path=os.path.join(self.tmp, "store.sqlite"),
                           standards=fake_standards(self.cfg))
        with open(os.path.join(DATA_DIR, "育成一厰.csv"), "rb") as fh:
            self.raw = fh.read()
        self.text = self.raw.decode("utf-16")
        self._env = os.environ.get("AGENT_DB_DSN")

    def tearDown(self):
        import shutil
        self.UP.UPLOAD_DIR = self._old
        self.svc.store.db.close()
        if self._env is None:
            os.environ.pop("AGENT_DB_DSN", None)
        else:
            os.environ["AGENT_DB_DSN"] = self._env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _utf8_csv(self, text):
        import csv as _csv, io
        buf = io.StringIO()
        w = _csv.writer(buf, lineterminator="\n")
        for line in text.splitlines():
            w.writerow(line.split("\t"))
        return buf.getvalue().encode("utf-8-sig")

    def test_seven_files_default_sites(self):
        infos = self.svc.seed_from_csv()
        got = {i["filename"]: (i["site"], i["basis"].split("(")[0]) for i in infos}
        for k, m in SITES.items():
            self.assertEqual(got[m["file"]], (k, "前綴相符"), m["file"])
        self.assertEqual(next(i for i in infos if i["filename"] == "工地微氣候.csv")["header_row"], 3)
        data = self.svc.store.site_data()
        for k, sd in DATA.items():
            self.assertEqual(data[k].rows, sd.rows, k)
            self.assertEqual(completeness(data[k])["actual"], completeness(sd)["actual"], k)
        # 同一份檔案匯入兩次,資料筆數不變
        self.svc.confirm_upload(self.raw, "育成一厰.csv")
        d2 = self.svc.store.site_data()["yucheng1"]
        self.assertEqual((len(d2.rows), len(d2.conflicts)), (2204, 0))

    def test_field_combination_and_sheep_not_fishpond(self):
        st = self.svc.store
        sheep = [DATA["sheep"].headers[f] for f in DATA["sheep"].fields]
        self.assertEqual(st.detect(sheep)["type"], "sheep")
        bare = [h.split(" - ", 1)[1] for h in sheep]           # 沒有前綴:只比欄位組合
        self.assertEqual((st.detect(bare)["type"], st.detect(bare)["basis"]), ("sheep", "欄位組合"))
        aq = [h.split(" - ", 1)[1] for h in (DATA["yucheng1"].headers[f] for f in DATA["yucheng1"].fields)]
        self.assertTrue(st.detect(aq)["label"].startswith("未指定站點"))
        self.assertEqual(st.detect(["甲", "乙"])["label"], "無法判斷場域")
        n = [DATA["yucheng_n"].headers[f] for f in DATA["yucheng_n"].fields]
        self.assertEqual(st.site(st.detect(n)["site_id"])["key"], "yucheng_n")     # 最長前綴優先

    def test_both_formats_and_type_warning(self):
        a = self.svc.preview(self.raw, "a.csv")
        b = self.svc.preview(self._utf8_csv(self.text), "a.csv")
        self.assertEqual((a["encoding"], b["encoding"]), ("UTF-16", "UTF-8"))
        self.assertEqual((a["rows"], a["missing_hours"], b["rows"]), (2204, 4, 2204))
        w = self.svc.preview(self.raw, "a.csv", site="fishpond")       # 類型不符:不拒收,同一格提醒
        self.assertIn("缺少必要欄位", w["type_warning"])

    def test_rejections(self):
        for args in ((self.raw, "a.xlsx"), (b"", "a.csv"), ("甲,乙\n1,2\n".encode("utf-8"), "a.csv"),
                     ("日期,小時,甲\n".encode("utf-8"), "a.csv"), (b"\x81\xfe\xff\x00garbage", "a.csv")):
            with self.assertRaises(self.UP.UploadError, msg=args[1]):
                self.svc.preview(*args)
        self.assertFalse(os.path.exists(self.UP.UPLOAD_DIR))
        self.assertTrue(any(r["action"] == "拒收" for r in self.svc.store.oplog()))

    def test_backfill_boundary(self):
        self.svc.seed_from_csv()
        st = self.svc.store
        for s in st.sources():
            if s["site_id"] != st.site("ne_corner")["site_id"]:
                st.withdraw_batch(next(b["batch_id"] for b in st.batches() if b["source_id"] == s["source_id"]))
        full = self.svc._run(DATA["ne_corner"].end, full=True)
        d0 = next(d for d in full.decisions if d["action"]["library_id"] == "AQ-01")
        now = D.fromisoformat(d0["time"]) + TD(hours=1)
        a = self.svc.process(now)
        gap = self.cfg.get_or_none("data_gap_hours")
        self.assertTrue(a.decisions)
        for x in a.decisions + [n for n in a.notifications if n.get("time")]:
            self.assertGreater(D.fromisoformat(x["time"]), now - TD(hours=gap))
        for t in a.tasks.tasks:
            self.assertGreater(D.fromisoformat(t["opened_at"]), now - TD(hours=gap))
        self.assertEqual(d0["trigger"]["input_from"], (D.fromisoformat(d0["time"]) - TD(hours=11)).isoformat(sep=" "))

    def _db(self):
        import sqlite3
        sd = DATA["ne_corner"]
        y1 = DATA["yucheng1"]
        path = os.path.join(self.tmp, "corp.sqlite")
        con = sqlite3.connect(path)
        cols = [sd.headers[f] for f in sd.fields]
        con.execute('CREATE TABLE aq_ne (時間 TEXT, updated_at TEXT, source_row_id TEXT, '
                    + ", ".join(f'"{c}" REAL' for c in cols) + ")")
        for i, t in enumerate(sd.times):
            con.execute("INSERT INTO aq_ne VALUES (?,?,?," + ",".join("?" * len(cols)) + ")",
                        [t.isoformat(sep=" "), "2026-11-01 00:00:00", f"{i:06d}"] + [sd.rows[t][f] for f in sd.fields])
        con.execute("CREATE TABLE 育成一廠_long (時間 TEXT, 項目 TEXT, 數值 REAL)")
        for t in y1.times[:48]:
            for f in y1.fields:
                con.execute("INSERT INTO 育成一廠_long VALUES (?,?,?)",
                            ((t - TD(hours=8)).isoformat() + "+00:00", y1.headers[f], y1.rows[t][f]))
        con.commit()
        con.close()
        os.environ["AGENT_DB_DSN"] = "sqlite:///" + path
        self.cfg.set_param("db_type", "sqlite", by="測試")
        return path

    def test_db_wide_long_readonly_and_correction(self):
        import hashlib
        import sqlite3
        path = self._db()

        def digest():
            with open(path, "rb") as fh:
                return hashlib.sha256(fh.read()).hexdigest()
        h0 = digest()
        out = self.svc.sync_db()
        self.assertEqual((out["aq_ne"]["shape"], out["育成一廠_long"]["shape"]), ("wide", "long"))
        rows = {r["name"]: r for r in self.svc.source_rows()}
        self.assertEqual((rows["aq_ne"]["site"], rows["育成一廠_long"]["site"]), ("ne_corner", "yucheng1"))
        data = self.svc.store.site_data()
        self.assertEqual(data["ne_corner"].rows, DATA["ne_corner"].rows)
        t0 = DATA["yucheng1"].times[0]
        self.assertEqual(data["yucheng1"].rows[t0], DATA["yucheng1"].rows[t0])       # UTC 換算回台北時間
        self.assertEqual(digest(), h0)     # 對資料庫沒有任何寫入
        self.assertEqual(self.svc.sync_db()["aq_ne"]["inserted"], 0)                  # 續讀:游標之後沒有新資料
        # 更正:燈號改變 → 決策作廢;已歸屬的同一來源沿用原場域
        full = self.svc._run(DATA["ne_corner"].end, full=True)
        d0 = next(d for d in full.decisions if d["action"]["library_id"] == "AQ-01")
        now = D.fromisoformat(d0["time"])
        a = self.svc.process(now)
        target = next(d for d in a.decisions if d["decision_id"] == d0["decision_id"])
        con = sqlite3.connect(path)
        pm, pm10 = DATA["ne_corner"].headers["pm25"], DATA["ne_corner"].headers["pm10"]
        con.execute(f'UPDATE aq_ne SET "{pm}"=1, "{pm10}"=1, updated_at="2026-11-02 00:00:00" WHERE 時間>=? AND 時間<=?',
                    ((now - TD(hours=11)).isoformat(sep=" "), d0["time"]))
        con.commit()
        con.close()
        self.assertGreater(self.svc.sync_db(now=now)["aq_ne"]["corrected"], 0)
        self.assertEqual((target["status"], target["verification"]["reason"]), ("voided", "資料更正"))
        self.assertNotIn(target["decision_id"], [r["decision_id"] for r in a.l1_records])
        self.assertEqual(self.svc.store.site(self.svc.store.source("D00001")["site_id"])["key"], "ne_corner")

    def test_reassign_and_withdraw_void(self):
        self._db()
        self.svc.sync_db()
        full = self.svc._run(DATA["ne_corner"].end, full=True)
        d0 = next(d for d in full.decisions if d["action"]["library_id"] == "AQ-01")
        a = self.svc.process(D.fromisoformat(d0["time"]))
        mine = [d for d in a.decisions if d["site"] == "ne_corner"]
        self.assertTrue(mine)
        res = self.svc.reassign("D00001", "yucheng_n", operator="學員 A", note="測試更正")
        self.assertEqual(res["voided_decisions"], len(mine))
        self.assertTrue(all(d["status"] == "voided" and d["verification"]["reason"] == "場域歸屬更正" for d in mine))
        self.assertFalse({d["decision_id"] for d in mine} & {r["decision_id"] for r in a.l1_records})
        log = self.svc.store.oplog()
        self.assertTrue(log and "operator" not in log[-1] and "note" not in log[-1])   # 姓名與備註不出現在匯出
        # 上傳批次撤回:一律作廢,原檔保留
        info = self.svc.confirm_upload(self.raw, "育成一厰.csv")
        self.svc.process(self.svc.now)
        self.svc.withdraw_batch(info["batch_id"])
        b = self.svc.store.batch(info["batch_id"])
        self.assertEqual(b["status"], "withdrawn")
        self.assertTrue(os.path.exists(os.path.join(self.UP.ROOT, b["raw_path"])))
        self.assertTrue(all(d["status"] == "voided" for d in self.svc.agent.decisions if d["site"] == "yucheng1"
                            and D.fromisoformat(d["time"]) <= DATA["yucheng1"].end))

    def test_replace_checks(self):
        info = self.svc.confirm_upload(self.raw, "育成一厰.csv")
        with open(os.path.join(DATA_DIR, "東北角.csv"), "rb") as fh:
            other = fh.read()
        with self.assertRaises(self.UP.UploadError):
            self.svc.replace_batch(info["batch_id"], other, "東北角.csv")          # 場域不同
        lines = self.text.splitlines()
        hdr = next(i for i, l in enumerate(lines) if l.startswith("日期"))
        row = lines[hdr + 1].split("\t")
        row[2] = "999"
        new = "\n".join(lines[:hdr + 1] + ["\t".join(row)] + lines[hdr + 2:]).encode("utf-16")
        res = self.svc.replace_batch(info["batch_id"], new, "育成一厰_v2.csv")
        self.assertEqual(len(res["diff"]), 1)
        self.assertEqual(self.svc.store.batch(info["batch_id"])["status"], "replaced")

    def test_peer_pairs_same_type_only(self):
        st = self.svc.store
        st.add_peer_pair("ne_corner", "yucheng1")
        self.assertEqual(st.peer_pairs(), [("ne_corner", "yucheng1")])
        with self.assertRaises(ValueError):
            st.add_peer_pair("ne_corner", "river")
        self.assertNotIn("peer_pairs", json.dumps(self.cfg.data, ensure_ascii=False))


# ============================================================ v7.6 第 1 步小規則
class V76Step1SmallRules(unittest.TestCase):
    """v7.6 5.5 第 1 步:熱指數 0、當小時規則、AQ-04、FP-07、【資料推論】、R1 驗收(第 15 節階段 4、5、6、8)。"""

    def test_hi_zero_not_r2_and_counts(self):
        sd, fl = DATA["construction"], FLAGS["construction"]
        hi0 = [t for t in sd.times if sd.value(t, "hi") == 0]
        pos = [sd.value(t, "hi") for t in sd.times if (sd.value(t, "hi") or 0) > 0]
        self.assertEqual(len(hi0), 2143)
        self.assertFalse(any("R2" in fl.hard_rules(t, "hi") for t in hi0))      # 不被 R2 旗標
        self.assertEqual((len(pos), min(pos)), (76, 27.8))
        self.assertFalse(any(fl.r8(t, sd.end) for t in hi0))                    # 不觸發 R8

    def test_hi_zero_light_and_wording(self):
        sd, fl = DATA["construction"], FLAGS["construction"]
        j = Judge(sd, CFG, fl)
        for t in [t for t in sd.times if sd.value(t, "hi") == 0][:50]:
            st = j.judge(t, asof=t)
            self.assertEqual(st["items"]["hi"]["light"], "正常")
            self.assertEqual(st["items"]["hi"]["level"], "未達第 1 級")
            self.assertIn("資料推論", st["source_levels"])
            blob = json.dumps(st, ensure_ascii=False, default=str)
            self.assertNotIn("第 0 級", blob)
            self.assertNotIn("低於 26.7", blob)

    def test_hi_zero_simulated_rows(self):
        sim = copy.deepcopy(DATA["construction"])
        t1, t2 = [t for t in sim.times if sim.value(t, "hi") == 0][:2]
        sim.rows[t1]["temp"] = 27.0                       # 模擬列:溫度 27.0°C、熱指數 0
        sim.rows[t2]["temp"] = None                       # 模擬列:溫度缺值、熱指數 0
        fl = build_flags(sim, CFG)
        self.assertIn("R2", fl.hard_rules(t1, "hi"))
        self.assertNotIn("R2", fl.hard_rules(t2, "hi"))
        j = Judge(sim, CFG, fl)
        for t in (t1, t2):
            st = j.judge(t, asof=t)
            self.assertEqual(st["light"]["overall"], "無法判斷")
            self.assertNotIn("hi", st["items"])
        self.assertIsNone(fl.r8(t1, t1))

    def test_hi_baseline_only_positive(self):
        b = Baseline(DATA["construction"], FLAGS["construction"], min_n=30)
        self.assertEqual(sum(b.stats["hi"][h]["n"] for h in range(24)), 76)
        self.assertTrue(all(v > 0 for h in range(24) for v in b.buckets["hi"][h]))
        st = [b.compare("hi", D(2026, 1, 5, h), 30.0)["status"] for h in range(24)]
        self.assertGreater(st.count("基準資料不足"), 12)                          # 多數小時桶

    def test_r1_yucheng_n_16_rows(self):
        fl = FLAGS["yucheng_n"]
        r1 = [t for t in fl.timeline if "R1" in fl.hard_rules(t, "pm25")]
        self.assertEqual(r1, [D(2026, 8, 31, h) for h in range(8, 24)])

    def test_air_current_hour_rule(self):
        exp = {"ne_corner": (2021, 2021), "yucheng1": (2198, 2197), "yucheng_n": (344, 344)}
        for s, (n25, n10) in exp.items():
            j = Judge(DATA[s], CFG, FLAGS[s])
            c25 = c10 = 0
            noted = False
            for t in DATA[s].expected_hours():
                st = j.judge(t, asof=t)
                c25 += "pm25_rt" in st["items"]
                c10 += "pm10_rt" in st["items"]
                noted = noted or any("當下無有效讀值" in n for n in st["notes"])
            self.assertEqual((c25, c10), (n25, n10), s)
            self.assertEqual(noted, s != "ne_corner", s)

    def test_aq04_both_items_short(self):
        from agent.sites import aq_windows
        a = Agent(CFG, data={"yucheng1": DATA["yucheng1"]}, mode="replay")
        fl = a.flags["yucheng1"]
        ok_t = DATA["yucheng1"].times[50]
        self.assertIsNone(a._aq04("yucheng1", "airquality", ok_t, aq_windows(fl, ok_t, ok_t)))
        short = {"pm25": {"label": "PM2.5", "n12": 3, "n4": 1, "sufficient": False, "current": False},
                 "pm10": {"label": "PM10", "n12": 7, "n4": 2, "sufficient": True, "current": True}}
        self.assertIsNone(a._aq04("yucheng1", "airquality", ok_t, short))     # 只有一項不足不開任務
        short["pm10"].update(n12=3, n4=1, sufficient=False)
        task = a._aq04("yucheng1", "airquality", ok_t, short)
        self.assertEqual(task["library_id"], "AQ-04")
        self.assertIn("PM2.5 前 12 小時有效 3 筆、前 4 小時有效 1 筆", task["trigger_contents"]["AQ-04"])
        self.assertIn("PM10 前 12 小時有效 3 筆", task["trigger_contents"]["AQ-04"])

    def test_aq04_separate_from_f1_in_replay(self):
        a = replay()
        for t in a.tasks.tasks:
            if t["type"] != "資料中斷":
                continue
            tc = t.get("trigger_contents") or {}
            if "F1" in t["rules"]:
                self.assertIn("F1", tc)
                self.assertNotIn("AQ-04", tc["F1"])
            if "AQ-04" in t["rules"]:
                self.assertEqual(a.data[t["site"]].site_type, "airquality")
                self.assertIn("檢查感測與傳輸", tc["AQ-04"])
        yn = [t for t in a.tasks.tasks if t["site"] == "yucheng_n" and t["type"] == "資料中斷"]
        self.assertEqual(len(yn), 1)                                             # 長期資料中斷合併為一則
        self.assertIn("AQ-04", yn[0]["rules"])

    def test_aq04_startup_exemption(self):
        # 啟動期豁免【設計】(使用者 2026-11-28 核准):前 12 小時窗口含資料開始以前的時間時不檢查 AQ-04
        a = replay()
        self.assertFalse([t for t in a.tasks.tasks if t["site"] == "ne_corner" and "AQ-04" in t["rules"]])
        for t in a.tasks.tasks:
            if "AQ-04" in t["rules"]:
                first = a.data[t["site"]].start
                self.assertGreaterEqual(D.fromisoformat(t["aq04_first_time"]), first + TD(hours=11))
        # 開頭斷線仍由 F1 處理:只留第 1 小時資料,之後 12 小時缺資料
        sim = copy.deepcopy(DATA["ne_corner"])
        t0 = sim.start
        for k in range(1, 13):
            sim.rows.pop(t0 + TD(hours=k), None)
        b = Agent(CFG, data={"ne_corner": sim}, mode="replay")
        b.run(None, t0 + TD(hours=8))
        dt = [t for t in b.tasks.tasks if t["type"] == "資料中斷"]
        self.assertEqual(len(dt), 1)
        self.assertEqual(dt[0]["rules"], ["F1"])
        b.run(t0 + TD(hours=9), t0 + TD(hours=12))
        self.assertIn("AQ-04", dt[0]["rules"])                                   # 豁免期過後照常檢查

    def test_fp07_not_for_missing_data(self):
        a = replay()
        for t in a.tasks.tasks:
            if t.get("library_id") == "FP-07":
                self.assertTrue(set(t["rules"]) <= {"R2", "R3", "R5", "R7"}, t["rules"])
            if t["site"] == "fishpond" and t["type"] == "資料中斷":
                self.assertNotEqual(t.get("library_id"), "FP-07")
        self.assertNotIn("缺小時", library.get("FP-07")["indicator"].split(";")[0])

    def test_data_inference_level(self):
        from agent.engine import ALL_LEVELS_ORDER, _levels
        self.assertIn("資料推論", ALL_LEVELS_ORDER)
        self.assertEqual(ALL_LEVELS_ORDER.index("資料推論"), ALL_LEVELS_ORDER.index("資料") + 1)
        self.assertEqual(_levels(["設計"], ["資料推論", "官方"]), ["官方", "資料推論", "設計"])

    def test_dashboard_daily_coverage(self):
        from agent.dashboard import TEMPLATE
        self.assertIn("當日資料覆蓋率", TEMPLATE)
        self.assertIn("實有 ${act} 小時 ÷ 應有 ${exp} 小時", TEMPLATE)


# ============================================================ v7.9 第 15 節新增驗收
class V79Acceptance(unittest.TestCase):
    def test_dashboard_ten_blocks_six_writes(self):
        from agent.__main__ import _Handler
        from agent.dashboard import TEMPLATE
        for h in ("1 燈號總覽", "2 決策與通知", "3 處理任務", "4 每日自檢", "5 待回報清單", "6 SCADA 指令預覽",
                  "7 上傳資料", "8 趨勢圖", "9 匯出", "10 資料來源", "告警紀錄", "互比配對"):
            self.assertIn(h, TEMPLATE)
        entries = {re.sub(r"(預覽)|(確認匯入)", "", v) for v in _Handler.WRITE_PATHS.values()}
        self.assertEqual(len(entries), 6)
        posts = set(re.findall(r"post\('(/api/[a-z/]+)'", TEMPLATE))
        self.assertEqual(posts, set(_Handler.WRITE_PATHS))
        self.assertNotIn("D.upload", TEMPLATE)
        for k in ("已照建議執行", "部分執行", "執行其他動作", "未執行", "此決策需在 SCADA 確認", "角色僅供展示",
                  "已確認為實際執行時間", "已確認為實際維護完成時間", "請使用本地伺服器", "功能暫停,參數待確認",
                  "完整起訖時間不明", "事後判定疑似停擺", "達量測上限"):
            self.assertIn(k, TEMPLATE)

    def test_payload_river_alerts_paused(self):
        a = replay()
        pl = build_payload(a)
        tl = a.timeline()
        i = next(k for k, x in enumerate(pl["river"]["river"]) if x and x["raw"] == 4.55)
        r = pl["river"]["river"][i]
        self.assertEqual((r["r"], r["pts"], r["light"], r["q"]), (4.6, 3, "注意", "有效"))
        self.assertIsNone(r["rpi"])
        self.assertEqual(set(r["rpi_missing"]), {"BOD5", "SS", "氨氮"})
        do = next(c for c in pl["trends"]["river"] if c["key"] == "do")
        self.assertEqual(do["series"][0]["values"][i], 4.6)                       # 趨勢圖畫取位值
        valid = [x for x in pl["river"]["river"] if x and x["pts"] is not None]
        self.assertEqual(len(valid), 2742)
        self.assertEqual([sum(1 for x in valid if x["pts"] == b) for b in (1, 3, 6, 10)], [585, 353, 369, 1435])
        self.assertEqual(sum(s["hours"] for s in pl["retro"]["river"] if s["field"] == "DO"), 4 * CFG.get("flat_hours"))
        self.assertTrue(pl["alerts"])
        for al in pl["alerts"]:
            self.assertTrue(al["source_levels"])
            self.assertFalse(any(w in al["reason"] for w in ("儘快", "適當", "酌情", "視情況", "盡量")))
            if al["status"] == "已解除":
                self.assertTrue(al["resolved_at"])
        self.assertEqual(len({al["event_id"] for al in pl["alerts"]}), len(pl["alerts"]))
        self.assertIn("危急低氧", {al["type"] for al in pl["alerts"]})
        self.assertIn("燈號跨級", {al["type"] for al in pl["alerts"]})
        self.assertEqual(pl["paused"], [])
        b = Agent(Config(), data={"fishpond": DATA["fishpond"]}, mode="replay").run(None, D(2026, 6, 2))
        self.assertTrue(any("FP-01 曝氣建議" in p["functions"] for p in build_payload(b)["paused"]))
        self.assertEqual(len(pl["hours"]), len(tl))

    def test_live_refused_without_base_settings(self):
        with self.assertRaises(PermissionError):
            Agent(Config(), data={"sheep": DATA["sheep"]}, mode="live")

    def test_whitelist_approve_rejected(self):
        from agent.whitelist import approve, whitelisted
        cfg = regression_config()
        a = live_agent(cfg)
        with self.assertRaises(PermissionError):
            approve(cfg, a.decisions, "FP-01", None, None, "測試", "迴路測試未做")
        with self.assertRaises(PermissionError):
            approve(cfg, a.decisions, "FP-01", None, {"passed": True}, "測試", "沒有 verified")
        self.assertFalse(whitelisted(cfg, "FP-01"))

    def test_four_reports(self):
        a = live_agent()
        cs = [d for d in a.decisions if d.get("kind") == "control" and not d["execution_report"]["reported"]]
        now = D.fromisoformat(cs[-1]["time"]) + TD(days=2)
        at = (D.fromisoformat(cs[0]["time"]) + TD(hours=1)).isoformat(sep=" ")
        base = {"executor": "學員 A", "executed_at": at, "action_taken": "開啟曝氣"}
        r1 = a.report(cs[0]["decision_id"], {**base, "as_advised": "是"}, now=now)
        self.assertTrue(r1["accepted"])
        self.assertEqual(r1["execution_evidence"]["outcome"], "executed_as_advised")
        r2 = a.report(cs[1]["decision_id"], {**base, "as_advised": "部分"}, now=now)
        self.assertEqual((r2["status"], r2["verification"]["result"], r2["execution_evidence"]["outcome"]),
                         ("closed", "unverifiable", "executed_partially"))
        self.assertIn(r2["verification"]["reason"], ("部分執行,原建議成效無法驗證", "sunrise_confounded"))
        r3 = a.report(cs[2]["decision_id"], {**base, "as_advised": "否", "action_taken": "改為換水"}, now=now)
        self.assertEqual(r3["execution_evidence"]["outcome"], "executed_differently")
        r4 = a.report(cs[3]["decision_id"], {"executor": "學員 A", "as_advised": "未執行"}, now=now)
        self.assertEqual((r4["status"], r4["execution_evidence"]["outcome"]), ("closed", "not_executed"))
        d4 = next(d for d in a.decisions if d["decision_id"] == cs[3]["decision_id"])
        self.assertTrue(d4["execution_report"]["reported"])
        self.assertEqual(d4["execution_report"]["executed_at"], "")
        self.assertFalse(a.report(cs[4]["decision_id"], {"executor": "學員 A", "as_advised": "部分"}, now=now)["accepted"])
        fut = (now + TD(hours=1)).isoformat(sep=" ")
        self.assertFalse(a.report(cs[5]["decision_id"], {**base, "executed_at": fut, "as_advised": "是"}, now=now)["accepted"])
        with self.assertRaises(PermissionError):
            a.report(cs[6]["decision_id"], {**base, "as_advised": "是", "status": "closed"}, now=now)
        import tempfile
        out = tempfile.mkdtemp()
        with open(a.export(out), encoding="utf-8") as fh:
            self.assertNotIn("學員 A", fh.read())                                  # 匯出檔不含回報者姓名

    def test_when_rule_no_auto(self):
        a = replay()
        for d in a.decisions:
            self.assertNotEqual(d["execution_mode"], "auto")                     # 白名單預設全部關閉
            if d["risk"] in ("中", "高") and not a._own_notice_rule(d["action"]["library_id"]):
                self.assertNotEqual(d["action"]["when"], "daily_digest", d["decision_id"])

    def test_river_selfcheck_items(self):
        from agent.river import do_sat_zero_pending, power_around_gaps
        sd = DATA["river"]
        rows = do_sat_zero_pending(sd)
        fl = FLAGS["river"]
        self.assertEqual(len(rows), 601)
        self.assertEqual(len({r["time"].date() for r in rows}), 50)
        self.assertEqual(sum(1 for r in rows if fl.r3["DO"][fl.idx[r["time"]]]), 136)
        cut = copy.copy(sd)
        cut.rows = {t: v for t, v in sd.rows.items() if not (D(2026, 2, 1, 0) <= t <= D(2026, 2, 1, 2))}
        g = power_around_gaps(cut, sd.start, sd.end)
        self.assertEqual([(x["gap_start"], x["gap_end"]) for x in g], [("2026-02-01 00:00:00", "2026-02-01 02:00:00")])

    def test_task_observation_and_record_class(self):
        from agent.workorders import TaskManager
        cfg = regression_config()
        tm = TaskManager(cfg, mode="live")
        t0 = D(2026, 7, 1, 8)
        tr3, _ = tm.open_task(t0, "fishpond", "fishpond", "清潔與校正", "DO1", ["R3"], "DO1 長時間不變", "中")
        self.assertEqual(tm.observation_hours(tr3), 2 * cfg.get("flat_hours"))
        tr, _ = tm.open_task(t0, "river", "river", "附帶採樣", "river", ["RV-04"], "附帶採樣", "低")
        tm.complete(tr["task_id"], t0 + TD(hours=2), completed_at=(t0 + TD(hours=1)).isoformat(sep=" "), confirmed=True)
        self.assertEqual(tr["status"], "awaiting_backfill")
        tm.backfill(tr["task_id"], {"work_order_no": "WO-1", "maintained_at": "2026-07-01 09:00", "personnel": "學員 A",
                                    "sampled_at": "2026-07-01 09:00", "BOD5": "2.0", "SS": "30", "NH3N": "0.6"})
        self.assertEqual(tr["status"], "closed")
        with self.assertRaises(ValueError):
            tm.complete(tr3["task_id"], t0, confirmed=False)
        p1, _ = tm.open_task(t0, "fishpond", "fishpond", "設備故障", "DO1", ["F5"], "安全", "高", safety=True)
        with self.assertRaises(PermissionError):
            tm.dismiss(p1["task_id"], "誤報", "學員 A", "資料管理者", t0)
        tm.dismiss(p1["task_id"], "誤報", "學員 A", "場域主管", t0)
        self.assertTrue(p1["verification"]["excluded_from_l1"])

    def test_dashboard_sources_payload(self):
        import tempfile
        from agent.store import Store
        from agent.dashboard import build_sources
        tmp = tempfile.mkdtemp()
        st = Store(os.path.join(tmp, "s.sqlite"))
        st.register_defaults()
        hdr = [f"育成一廠 - {k}" for k in ("PM2.5", "PM10")]
        src, _det = st.new_source("upload", "x.csv", hdr)
        st.log("更正場域", src, "本機", {}, "學員 A", "原因含人名 學員 A")
        pub = build_sources(st, private=False)
        self.assertNotIn("local_notes", pub)
        self.assertNotIn("學員 A", json.dumps(pub, ensure_ascii=False))
        row = next(r for r in pub["sources"] if r["source_id"] == src)
        self.assertTrue(row["warn"]["sheep"])                                    # 類型不符時列出缺少的必要欄位
        self.assertIn(src, build_sources(st, private=True)["local_notes"])
        st.db.close()


# ============================================================ v7.9 修補(2026-11-28 核定,待寫入 v7.10)
class V79Patch(unittest.TestCase):
    """【1】10.7 規則 12 只套用照建議執行;【2】原因不明現場確認改歸紀錄驗證類。"""

    def _capped(self, a, n):
        cs = [d for d in a.decisions if d.get("sunrise_capped") and d.get("kind") == "control"
              and not d["execution_report"]["reported"]]
        self.assertGreaterEqual(len(cs), n)
        return cs[:n]

    def test_rule12_as_advised_sunrise_confounded(self):
        """(a) 照建議執行且檢查點晚於 sunrise_cap_hour:unverifiable、sunrise_confounded。"""
        a = live_agent()
        d = self._capped(a, 1)[0]
        t0 = D.fromisoformat(d["time"])
        ex = t0.replace(hour=5, minute=0)                                         # 05:00 執行,check_after 2 小時 → 07:00
        r = a.report(d["decision_id"], {"executor": "學員 A", "executed_at": ex.isoformat(sep=" "),
                                        "action_taken": "開啟曝氣", "as_advised": "是"}, now=t0 + TD(days=2))
        self.assertTrue(r["accepted"], r)
        self.assertEqual(d["verification"]["check_at"], (ex + TD(hours=2)).isoformat(sep=" "))
        self.assertEqual((d["verification"]["result"], d["verification"]["reason"]), ("unverifiable", "sunrise_confounded"))
        self.assertEqual(d["execution_evidence"]["outcome"], "executed_as_advised")
        self.assertNotIn("note", d["verification"])

    def test_rule12_other_outcomes_keep_10_9_reason(self):
        """(b)(c) 未執行、部分執行、執行其他動作且檢查時間晚於 sunrise_cap_hour:reason 為 10.9 的原因。"""
        from agent.engine import ADVISED_REASON
        a = live_agent()
        cases = [("未執行", "not_executed"), ("部分", "executed_partially"), ("否", "executed_differently")]
        for d, (adv, outcome) in zip(self._capped(a, 3), cases):
            t0 = D.fromisoformat(d["time"])
            d["verification"]["check_at"] = t0.replace(hour=7, minute=0).isoformat(sep=" ")   # 晚於 06:00
            form = {"executor": "學員 A", "as_advised": adv}
            if adv != "未執行":
                form.update({"executed_at": t0.isoformat(sep=" "), "action_taken": "改為換水"})
            r = a.report(d["decision_id"], form, now=t0 + TD(days=2))
            self.assertTrue(r["accepted"], (adv, r))
            self.assertEqual(d["execution_evidence"]["outcome"], outcome)
            self.assertEqual(d["verification"]["result"], "unverifiable")
            self.assertEqual(d["verification"]["reason"], ADVISED_REASON[outcome])
            self.assertNotEqual(d["verification"]["reason"], "sunrise_confounded")
            self.assertNotIn("note", d["verification"])
            self.assertEqual(d["status"], "closed")
        self.assertEqual(ADVISED_REASON["not_executed"], "回報未執行")                # 10.9 指定文字

    def test_rule12_validation_still_blocks_verified(self):
        """10.7 仍擋下照建議執行、檢查點晚於日出上限卻填 verified;其他結果不套用規則 12。"""
        d = _base_decision()
        d.update({"sunrise_capped": True, "kind": "control", "status": "closed"})
        d["execution_report"].update({"reported": True, "executor": "學員 A", "executed_at": "2026-06-02 05:00:00",
                                      "action_taken": "開啟曝氣", "as_advised": "是"})
        d["execution_evidence"] = {"outcome": "executed_as_advised", "source": "人工回報",
                                   "executed_at": "2026-06-02 05:00:00", "reason": None}
        d["verification"].update({"check_at": "2026-06-02 07:00:00", "result": "verified", "reason": "主指標回到正常級"})
        self.assertIn(12, validate(d, sunrise_cap_hour="06:00")["failed_rules"])
        d["verification"].update({"result": "unverifiable", "reason": "sunrise_confounded"})
        self.assertNotIn(12, validate(d, sunrise_cap_hour="06:00")["failed_rules"])
        d["execution_report"].update({"as_advised": "未執行", "executed_at": "", "action_taken": ""})
        d["execution_evidence"] = {"outcome": "not_executed", "source": "人工回報", "executed_at": None, "reason": None}
        d["verification"].update({"result": "unverifiable", "reason": "回報未執行"})
        self.assertNotIn(12, validate(d, sunrise_cap_hour="06:00")["failed_rules"])

    def _unknown_task(self):
        from agent.workorders import TaskManager
        tm = TaskManager(regression_config(), mode="live")
        t0 = D(2026, 7, 1, 8)
        task, _ = tm.open_task(t0, "sheep", "sheep", "原因不明現場確認", "adult_thi", ["8.2"],
                               "感測器異常占比偏高:證據不支持表內任何原因,原因不明,建議現場確認", "低")
        return tm, task, t0

    def test_unknown_cause_is_record_class(self):
        from agent.workorders import task_category, required_fields, RECORD_TYPES
        tm, task, t0 = self._unknown_task()
        self.assertIn("原因不明現場確認", RECORD_TYPES)
        self.assertEqual(task_category(task), "record")
        self.assertEqual(required_fields(task), ["work_order_no", "maintained_at", "personnel",
                                                 "confirmed_at", "site_observation", "actual_cause"])
        self.assertEqual(task["expected_effect"], "必填回填欄位齊全")
        self.assertEqual(task["verification"]["result"], "pending")                   # 未標記完成
        row = next(r for r in tm.open_age(t0 + TD(days=1)) if r["task_id"] == task["task_id"])
        self.assertEqual((row["category"], row["result"]), ("紀錄驗證類", "pending"))

    def test_unknown_cause_missing_actual_cause(self):
        tm, task, t0 = self._unknown_task()
        fields = {"work_order_no": "WO-9", "maintained_at": "2026-07-01 10:00", "personnel": "學員 A",
                  "confirmed_at": "2026-07-01 10:00", "site_observation": "探頭表面附著汙泥"}
        tm.complete(task["task_id"], t0 + TD(hours=3), fields, completed_at="2026-07-01 10:00:00", confirmed=True)
        v = task["verification"]
        self.assertEqual((v["result"], v["missing"]), ("unverifiable", ["actual_cause"]))
        self.assertIn("判定的實際原因", v["reason"])
        self.assertEqual(task["status"], "awaiting_backfill")
        self.assertNotEqual(v["result"], "failed")
        self.assertFalse([x for x in tm.tasks if x["type"] == "資料中斷"])               # 不另開資料中斷任務
        row = next(r for r in tm.open_age(t0 + TD(days=1)) if r["task_id"] == task["task_id"])
        self.assertEqual(row["missing"], ["判定的實際原因"])
        tm.backfill(task["task_id"], {"actual_cause": "探頭髒汙"})
        self.assertEqual((task["verification"]["result"], task["status"]), ("verified", "closed"))

    def test_unknown_cause_all_fields_verified(self):
        tm, task, t0 = self._unknown_task()
        fields = {"work_order_no": "WO-9", "maintained_at": "2026-07-01 10:00", "personnel": "學員 A",
                  "confirmed_at": "2026-07-01 10:00", "site_observation": "探頭表面附著汙泥", "actual_cause": "探頭髒汙"}
        tm.complete(task["task_id"], t0 + TD(hours=3), fields, completed_at="2026-07-01 10:00:00", confirmed=True)
        self.assertEqual((task["verification"]["result"], task["verification"]["reason"]), ("verified", "必填回填欄位齊全"))
        self.assertEqual(task["status"], "closed")

    def test_unknown_cause_dashboard_form(self):
        a = replay()
        pl = build_payload(a)
        from agent.dashboard import TEMPLATE
        self.assertIn("t.required.map", TEMPLATE)                                      # 第 3 塊回填表單依必填欄位產生
        for t in pl["tasks"]:
            if t["type"] == "原因不明現場確認":
                self.assertEqual(t["category"], "紀錄驗證類")
                self.assertEqual([x["label"] for x in t["required"]][-3:], ["確認時間", "現場觀察結果", "判定的實際原因"])
                self.assertEqual(t["expected_effect"], "必填回填欄位齊全")


if __name__ == "__main__":
    unittest.main()
