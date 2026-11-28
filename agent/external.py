"""階段 3:外部資料連接器(v7.3 3.4)。

- 金鑰只從環境變數 CWA_API_KEY、MOENV_API_KEY 讀取;不寫入 config、程式碼、測試檔、日誌、輸出。
- 未設定金鑰或 site_location 時連接器不啟用,不阻擋其他功能(原則 11)。
- 外部資料只作 C 類證據;只有 FP-04 與 CS-08 兩條動作庫規則以它為觸發條件(原則 12)。
- 回放模式不使用即時抓取的外部資料(原則 13)。
- 只使用台灣政府開放資料(原則 14)。中央氣象署與環境部 API 為免費公開 API。
"""
from __future__ import annotations

import json
import math
import os
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

DATASETS = {
    "rain": {"id": "O-A0002-001", "name": "雨量觀測站-雨量資料", "agency": "中央氣象署", "key_field": "rain_24h"},
    "weather": {"id": "O-A0003-001", "name": "氣象觀測站-10分鐘綜觀氣象資料", "agency": "中央氣象署", "key_field": "Weather"},
    "aqi": {"id": "aqx_p_432", "name": "空氣品質指標(AQI)", "agency": "環境部", "key_field": "pm2.5"},
}
CWA_URL = "https://opendata.cwa.gov.tw/api/v1/rest/datastore/{id}"
MOENV_URL = "https://data.moenv.gov.tw/api/v2/aqx_p_432"
MISSING_MARKERS = {None, "", "-99", "-99.0", "-999", "-999.0", "X", "x", "null", "None", "-", "--"}

# 3.4 規則 9 比較配對(現場欄位 → 參考資料欄位)
COMPARISON_PAIRS = [
    ("fishpond", "OA4_temp", "weather", "AirTemperature"),
    ("airquality", "temp", "weather", "AirTemperature"),
    ("construction", "temp", "weather", "AirTemperature"),
    ("fishpond", "OA4_pressure", "weather", "AirPressure"),
    ("fishpond", "OA4_rh", "weather", "RelativeHumidity"),
    ("airquality", "rh", "weather", "RelativeHumidity"),
    ("construction", "rh", "weather", "RelativeHumidity"),
    ("sheep", "adult_rh", "weather", "RelativeHumidity"),
    ("fishpond", "wind_speed", "weather", "WindSpeed"),
    ("airquality", "wind_speed", "weather", "WindSpeed"),
    ("construction", "wind_speed", "weather", "WindSpeed"),
    ("sheep", "wind_speed", "weather", "WindSpeed"),
    ("airquality", "pm25", "aqi", "pm2.5"),
    ("airquality", "pm10", "aqi", "pm10"),
]


def is_missing(v):
    if v is None:
        return True
    if isinstance(v, str):
        if v.strip() in MISSING_MARKERS:
            return True
        try:
            f = float(v)
        except ValueError:
            return False
        return f in (-99, -999, -9999)
    if isinstance(v, (int, float)):
        return v in (-99, -999, -9999) or (isinstance(v, float) and math.isnan(v))
    return False


def num(v):
    if is_missing(v):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ---------------------------------------------------------------- 解析
def _coords(st):
    geo = st.get("GeoInfo") or {}
    for c in geo.get("Coordinates") or []:
        if c.get("CoordinateName") in ("WGS84", None):
            return num(c.get("StationLatitude")), num(c.get("StationLongitude"))
    if "latitude" in st:
        return num(st.get("latitude")), num(st.get("longitude"))
    return None, None


def parse_cwa_weather(payload):
    out = []
    for st in ((payload or {}).get("records") or {}).get("Station") or []:
        lat, lon = _coords(st)
        we = st.get("WeatherElement") or {}
        w = we.get("Weather")
        out.append({"name": st.get("StationName"), "id": st.get("StationId"), "lat": lat, "lon": lon,
                    "obs_time": (st.get("ObsTime") or {}).get("DateTime"),
                    "Weather": None if is_missing(w) else w,
                    "AirTemperature": num(we.get("AirTemperature")),
                    "RelativeHumidity": num(we.get("RelativeHumidity")),
                    "AirPressure": num(we.get("AirPressure")),
                    "WindSpeed": num(we.get("WindSpeed"))})
    return out


def parse_cwa_rain(payload):
    out = []
    for st in ((payload or {}).get("records") or {}).get("Station") or []:
        lat, lon = _coords(st)
        re_ = st.get("RainfallElement") or {}

        def g(k):
            return num((re_.get(k) or {}).get("Precipitation"))
        out.append({"name": st.get("StationName"), "id": st.get("StationId"), "lat": lat, "lon": lon,
                    "obs_time": (st.get("ObsTime") or {}).get("DateTime"),
                    "rain_10m": g("Past10Min"), "rain_1h": g("Past1hr"), "rain_3h": g("Past3hr"),
                    "rain_6h": g("Past6Hr"), "rain_12h": g("Past12hr"), "rain_24h": g("Past24hr")})
    return out


def parse_moenv_aqi(payload):
    recs = (payload or {}).get("records") if isinstance(payload, dict) else payload
    out = []
    for r in recs or []:
        out.append({"name": r.get("sitename"), "id": r.get("siteid"), "lat": num(r.get("latitude")),
                    "lon": num(r.get("longitude")), "obs_time": r.get("publishtime"),
                    "aqi": num(r.get("aqi")), "pm2.5": num(r.get("pm2.5")), "pm10": num(r.get("pm10"))})
    return out


PARSERS = {"weather": parse_cwa_weather, "rain": parse_cwa_rain, "aqi": parse_moenv_aqi}


def _parse_time(s):
    if not s:
        return None
    s = str(s).replace("/", "-")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.strptime(s, "%Y-%m-%d %H:%M")
        except ValueError:
            return None
    return dt.replace(tzinfo=None)


def select_station(records, lat, lon, key_field):
    """3.4 規則 3:有效測站(關鍵欄位有值)中 haversine 最近者。"""
    best = None
    for r in records:
        if r.get("lat") is None or r.get("lon") is None or r.get(key_field) is None:
            continue
        d = haversine_km(lat, lon, r["lat"], r["lon"])
        if best is None or d < best["distance_km"]:
            best = {"name": r["name"], "id": r["id"], "distance_km": round(d, 2), "lat": r["lat"], "lon": r["lon"]}
    return best


# ---------------------------------------------------------------- 抓取(真實 API)
def _http_json(url, params, timeout=15):
    q = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{url}?{q}", headers={"User-Agent": "aiot-decision-agent"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def live_fetch(kind):
    """以環境變數金鑰抓取;錯誤訊息不得含金鑰內容。"""
    if kind in ("weather", "rain"):
        key = os.environ.get("CWA_API_KEY")
        if not key:
            raise RuntimeError("CWA_API_KEY 未設定")
        try:
            return _http_json(CWA_URL.format(id=DATASETS[kind]["id"]), {"Authorization": key, "format": "JSON"})
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"{DATASETS[kind]['id']} 取得失敗:{type(e).__name__}") from None
    key = os.environ.get("MOENV_API_KEY")
    if not key:
        raise RuntimeError("MOENV_API_KEY 未設定")
    try:
        return _http_json(MOENV_URL, {"api_key": key, "format": "json", "limit": 1000})
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"aqx_p_432 取得失敗:{type(e).__name__}") from None


# ---------------------------------------------------------------- 連接器
SAVED_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data_store",
                          "external_records.jsonl")


class ExternalConnector:
    def __init__(self, cfg, fetcher=None, mode="live", saved_path=None):
        """fetcher(kind) → 原始 payload;測試時注入 fixtures。
        正式運行時每筆取得的觀測紀錄保存在本機(第 16 節規則 3);回放只用這些已保存的紀錄,
        不匯入外部機關的歷史資料集。"""
        self.cfg = cfg
        self.mode = mode
        self.saved_path = saved_path if saved_path is not None else SAVED_PATH
        self.saved = self._load_saved() if mode == "replay" else []
        self.fetcher = fetcher or live_fetch
        self.injected = fetcher is not None
        self.stations = {}           # (site, kind) → station
        self.weather_log = []        # [(time, station_id, weather or None)] 3.4 規則 8
        self.weather_values = set()
        self.diff_series = {}        # 規則 9 配對 → [差值]
        self.last = {}               # kind → (records, error)

    # 已保存的外部紀錄(第 16 節規則 3,v7.6)-------------------------
    def _load_saved(self):
        out = []
        if self.saved_path and os.path.exists(self.saved_path):
            with open(self.saved_path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
        return out

    def _save(self, site, kind, station, rec):
        if self.mode != "live" or self.injected or not self.saved_path:   # 測試注入的 fixtures 不保存
            return
        os.makedirs(os.path.dirname(self.saved_path), exist_ok=True)
        with open(self.saved_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"site": site, "kind": kind, "station": station, "record": rec,
                                 "fetched_at": datetime.now().isoformat(sep=" ", timespec="seconds")},
                                ensure_ascii=False, default=str) + "\n")

    def _replay_observe(self, site, kind, t, data_gap_hours):
        """只用正式運行時已保存、屬於選定測站、觀測時間介於 t − data_gap_hours 與 t 之間的紀錄。"""
        best = None
        for r in self.saved:
            if r.get("site") != site or r.get("kind") != kind:
                continue
            ot = _parse_time((r.get("record") or {}).get("obs_time"))
            if ot is None or ot > t or (data_gap_hours is not None and t - ot > timedelta(hours=data_gap_hours)):
                continue
            if best is None or ot > best[0]:
                best = (ot, r)
        if best is None:
            return {"status": "不可用", "reason": "回放期間無已保存的外部資料", "mode": "replay"}
        return {"status": "可用", "station": best[1]["station"], "record": best[1]["record"], "mode": "replay"}

    # 啟用狀態 ----------------------------------------------------
    def status(self, site):
        if self.mode == "replay":
            if any(r.get("site") == site for r in self.saved):
                return {"enabled": True, "reason": "", "mode": "replay"}
            return {"enabled": False, "reason": "回放期間無已保存的外部資料", "mode": "replay"}
        keys_ok = self.injected or (os.environ.get("CWA_API_KEY") and os.environ.get("MOENV_API_KEY"))
        loc = (self.cfg.raw("site_location") or {}).get(site) if self.cfg.status("site_location") == "set" else None
        reasons = []
        if not keys_ok:
            reasons.append("資料源不可用:API 金鑰未設定")
        if not loc:
            reasons.append("資料源不可用:site_location 未設定")
        return {"enabled": not reasons, "reason": ";".join(reasons), "location": loc}

    def fetch(self, kind):
        try:
            payload = self.fetcher(kind)
            recs = PARSERS[kind](payload)
            self.last[kind] = (recs, None)
        except Exception as e:  # noqa: BLE001  API 逾時、HTTP 錯誤或金鑰無效
            self.last[kind] = ([], f"不可用:{e}")
        return self.last[kind]

    def station_for(self, site, kind):
        manual = (self.cfg.raw("reference_stations") or {}).get(f"{site}:{kind}")
        if manual:
            return manual
        if (site, kind) in self.stations:
            return self.stations[(site, kind)]
        st = self.status(site)
        if not st["enabled"]:
            return None
        recs, err = self.last.get(kind) or self.fetch(kind)
        if err:
            return None
        lat, lon = st["location"]
        s = select_station(recs, lat, lon, DATASETS[kind]["key_field"] if kind != "rain" else "rain_24h")
        if s:
            self.stations[(site, kind)] = s   # 固定,不自動換站
        return s

    def observe(self, site, kind, t, data_gap_hours):
        """取觀測時間不晚於 t 的最近一筆;過時或缺值標不可用(規則 4、5、6)。"""
        if self.mode == "replay":
            return self._replay_observe(site, kind, t, data_gap_hours)
        st = self.status(site)
        if not st["enabled"]:
            return {"status": "不可用", "reason": st["reason"], "mode": st.get("mode")}
        station = self.station_for(site, kind)
        if not station:
            return {"status": "不可用", "reason": "無有效測站或取得失敗"}
        recs, err = self.last.get(kind) or self.fetch(kind)
        if err:
            return {"status": "不可用", "reason": err}
        rec = next((r for r in recs if r["id"] == station["id"]), None)
        if rec is None:
            return {"status": "不可用", "reason": f"測站 {station['name']} 無資料(不改用其他測站)"}
        ot = _parse_time(rec.get("obs_time"))
        if ot is None or ot > t:
            return {"status": "不可用", "reason": "觀測時間不明或晚於判斷時刻"}
        if data_gap_hours is not None and (t - ot) > timedelta(hours=data_gap_hours):
            return {"status": "不可用", "reason": f"觀測時間 {ot} 早於判斷時刻超過 data_gap_hours"}
        if kind == "weather":
            self.weather_log.append((t, station["id"], rec.get("Weather")))
            if rec.get("Weather"):
                self.weather_values.add(rec["Weather"])
        self._save(site, kind, station, rec)
        return {"status": "可用", "station": station, "record": rec, "obs_time": ot}

    # 規則 8 連續陰天 ----------------------------------------------
    def weather_fill_ratio(self, t, days=7):
        lo = t - timedelta(days=days)
        rows = [w for (tt, _, w) in self.weather_log if lo < tt <= t]
        if not rows:
            return None
        return sum(1 for w in rows if w) / len(rows)

    def cloudy_day(self, day):
        vals = [w for (tt, _, w) in self.weather_log if tt.date() == day and 6 <= tt.hour <= 18 and w]
        if not vals:
            return None
        return sum(1 for w in vals if "陰" in w) > len(vals) / 2

    def cloudy_condition(self, t, cloudy_days, min_ratio):
        """回傳 (成立與否或 None, 原因)。"""
        if cloudy_days is None or min_ratio is None:
            return None, "陰天參數數值尚未確認,陰天條件未啟用"
        ratio = self.weather_fill_ratio(t)
        if ratio is None or ratio < min_ratio:
            return None, "資料源無此欄位或有值比例不足,陰天條件未啟用"
        days = [(t - timedelta(days=k)).date() for k in range(1, cloudy_days + 1)]
        logged_days = {tt.date() for (tt, _, _) in self.weather_log}
        if not all(d in logged_days for d in days):
            return None, "累積天數不足,陰天條件未啟用"
        res = [self.cloudy_day(d) for d in days]
        return all(r is True for r in res), "Weather 連續陰天判定"

    # FP-04 ----------------------------------------------------------
    def fp04(self, site, t, cfg):
        st = self.status(site)
        if not st["enabled"]:
            return {"triggered": False, "output": "外部資料不可用", "reason": st["reason"]}
        r24, r1 = cfg.get_or_none("fp04_rain_24h_mm"), cfg.get_or_none("fp04_rain_1h_mm")
        rain_ok = rain = None
        notes = []
        if r24 is None or r1 is None:
            notes.append("暴雨門檻數值尚未確認,暴雨條件不判斷")
        else:
            ob = self.observe(site, "rain", t, cfg.get_or_none("data_gap_hours"))
            if ob["status"] == "可用":
                rec = ob["record"]
                rain_ok = True
                rain = (rec.get("rain_24h") or 0) >= r24 or (rec.get("rain_1h") or 0) >= r1
            else:
                notes.append("雨量資料不可用")
        cloudy, why = self.cloudy_condition(t, cfg.get_or_none("cloudy_days"), cfg.get_or_none("weather_fill_min_ratio"))
        if cloudy is None:
            notes.append(why)
        if rain_ok is None and cloudy is None:
            return {"triggered": False, "output": "外部資料不可用", "reason": ";".join(notes)}
        trig = bool(rain) or bool(cloudy)
        return {"triggered": trig, "rain": rain, "cloudy": cloudy, "reason": ";".join(notes)}

    # CS-08 ----------------------------------------------------------
    def cs08(self, site, t, cfg):
        ob = self.observe(site, "aqi", t, cfg.get_or_none("data_gap_hours"))
        if ob["status"] != "可用":
            return {"triggered": False, "output": "外部資料不可用", "reason": ob.get("reason")}
        aqi = ob["record"].get("aqi")
        return {"triggered": aqi is not None and aqi >= 101, "aqi": aqi, "station": ob["station"]}

    # 規則 9 比較 ------------------------------------------------------
    def compare(self, pair_key, site_value, ref_value, min_n, station=None):
        """回傳一致/不尋常差異/無法比較。結果只作證據,不觸發動作。"""
        if self.mode == "replay":
            return {"result": "無法比較", "note": "回放期間無已保存的外部資料"}
        if site_value is None or ref_value is None:
            return {"result": "無法比較", "note": "一端缺值"}
        series = self.diff_series.setdefault(pair_key, [])
        diff = site_value - ref_value
        out = {"site_value": site_value, "ref_value": ref_value,
               "station": station.get("name") if station else None,
               "distance_km": station.get("distance_km") if station else None,
               "note": "距離遠或海拔差異大時可比性有限"}
        if min_n is None or len(series) < min_n:
            out["result"] = "無法比較"
            out["note"] = "樣本不足,無法比較"
        else:
            s = sorted(series)
            q1 = _pct(s, 0.25)
            q3 = _pct(s, 0.75)
            iqr = q3 - q1
            out["result"] = "不尋常差異" if (diff < q1 - 1.5 * iqr or diff > q3 + 1.5 * iqr) else "一致"
        series.append(diff)
        return out

    def setup_report(self):
        return {"datasets": {k: v["id"] for k, v in DATASETS.items()},
                "stations": {f"{a}:{b}": v for (a, b), v in self.stations.items()},
                "weather_values_seen": sorted(self.weather_values),
                "weather_fill_ratio_recent": self.weather_fill_ratio(datetime.now()),
                "note": "代碼與欄位須以實際 API 回應再核對;金鑰只以已設定或未設定呈現"}


def _pct(s, q):
    n = len(s)
    pos = (n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)
