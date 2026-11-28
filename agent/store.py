"""資料匯入(v7.9 3.8):本機時序儲存、資料來源登錄表、場域判斷、併入、更正與批次替換撤回。

- 本機儲存為 SQLite(Python 標準函式庫)。寫入、去重與游標提交在同一個本機交易內完成(3.8.1)。
- 每個資料來源(資料庫的一張資料表,或一份上傳檔案)有固定的 source_id;每個場域有固定的 site_id(3.8.3)。
- 場域判斷:先比資料前綴(最長者優先),再比欄位組合;結果作為預設值直接套用(3.8.3、3.8.4)。
- 併入:同一來源同一筆資料經更新而改變者為「更正」,採新值並保存舊值;
  不同來源同一小時同一欄位數值不同者為「衝突」,該欄該小時設為缺值(3.8.5)。
- 資料來源與場域的對應、同類型互比配對存於登錄表,不寫入 config(3.8.4 第 4 點)。
- 操作者姓名與備註只寫入本機操作紀錄,不出現在報告與匯出檔(3.8.7 第 1 點、10.6)。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from .loader import FIELD_ALIASES, SITES, SiteData

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
STORE_PATH = os.path.join(ROOT, "data_store", "store.sqlite")
TAIPEI = timezone(timedelta(hours=8))          # Asia/Taipei(1979 年後無日光節約時間)

# 3.8.3 資料前綴(11.1 第 1 步登記;以 3.1 的 7 份檔案實測)
DEFAULT_PREFIX = {
    "fishpond": "專家系統【C22】", "sheep": "DO22340", "ne_corner": "東北角", "yucheng1": "育成一廠",
    "yucheng_n": "育成一廠北側", "construction": "CB13505", "river": "仁德三爺宮溪",
}

# 3.8.3 欄位組合表【設計】:只比「 - 」後面的欄位名
TYPE_RULES = {
    "fishpond": [("以 DO1 開頭的欄位", lambda n: n.startswith("DO1")), ("以 DO2 開頭的欄位", lambda n: n.startswith("DO2")),
                 ("以 DO3 開頭的欄位", lambda n: n.startswith("DO3")), ("以 ORP 開頭的欄位", lambda n: n.startswith("ORP"))],
    "sheep": [("含 THI 的欄位", lambda n: "THI" in n), ("含「帆布」的欄位", lambda n: "帆布" in n)],
    "river": [("pH斜率", lambda n: n == "pH斜率"), ("DO飽和度", lambda n: n == "DO飽和度")],
    "construction": [("熱指數", lambda n: n == "熱指數"), ("噪音", lambda n: n == "噪音")],
    "airquality": [("PM2.5", lambda n: n == "PM2.5"), ("HCHO", lambda n: n == "HCHO")],
}
TYPE_NAME = {"fishpond": "魚塭", "sheep": "羊舍", "river": "河川", "construction": "工地", "airquality": "空品"}
UNASSIGNED = ("未指定站點", "未登記場域", "無法判斷場域")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sites(site_id TEXT PRIMARY KEY, key TEXT UNIQUE, name TEXT, type TEXT, prefix TEXT,
    registered_at TEXT);
CREATE TABLE IF NOT EXISTS sources(source_id TEXT PRIMARY KEY, kind TEXT, name TEXT, detected_type TEXT,
    detected_site TEXT, detected_label TEXT, basis TEXT, site_id TEXT, assigned_by TEXT, settings TEXT,
    status TEXT, availability TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS batches(batch_id TEXT PRIMARY KEY, source_id TEXT, filename TEXT, uploaded_at TEXT,
    entry TEXT, sha256 TEXT, encoding TEXT, delimiter TEXT, summary TEXT, status TEXT, replaced_by TEXT,
    raw_path TEXT);
CREATE TABLE IF NOT EXISTS readings(source_id TEXT, t TEXT, field TEXT, value REAL, batch_id TEXT,
    updated_at TEXT, row_key TEXT, rev INTEGER, PRIMARY KEY(source_id, t, field));
CREATE TABLE IF NOT EXISTS corrections(source_id TEXT, t TEXT, field TEXT, old_value REAL, new_value REAL,
    changed_at TEXT, reason TEXT, rev INTEGER);
CREATE TABLE IF NOT EXISTS headers(source_id TEXT, field TEXT, header TEXT, ord INTEGER,
    PRIMARY KEY(source_id, field));
CREATE TABLE IF NOT EXISTS cursors(source_id TEXT PRIMARY KEY, updated_at TEXT, row_key TEXT, last_t TEXT,
    unused INTEGER DEFAULT 0, total INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS peer_pairs(a TEXT, b TEXT, created_at TEXT, PRIMARY KEY(a, b));
CREATE TABLE IF NOT EXISTS oplog(time TEXT, action TEXT, ref TEXT, entry TEXT, detail TEXT, operator TEXT,
    note TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def now_iso():
    return datetime.now().isoformat(sep=" ", timespec="seconds")


def to_taipei(value):
    """3.8.1 時區:帶時區者換算至 Asia/Taipei,未帶時區者按 Asia/Taipei 解析。回傳 naive datetime(台北時間)。"""
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip().replace("/", "-")
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
    if dt.tzinfo is not None:
        dt = dt.astimezone(TAIPEI).replace(tzinfo=None)
    return dt


def short_name(header):
    return header.split(" - ", 1)[1].strip() if " - " in header else header.strip()


def prefix_of(header):
    return header.split(" - ", 1)[0].strip() if " - " in header else None


def detect_type(names):
    """3.8.3 第 2 點:回傳 (類型或 None, {類型: 缺少的必要欄位})。"""
    missing, hit = {}, []
    for typ, rules in TYPE_RULES.items():
        lack = [label for label, ok in rules if not any(ok(n) for n in names)]
        missing[typ] = lack
        if not lack:
            hit.append(typ)
    return (hit[0] if len(hit) == 1 else None), missing, hit


class Store:
    def __init__(self, path=STORE_PATH):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(path), exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)
        if not self.db.execute("SELECT 1 FROM sites").fetchone():
            self.register_defaults()

    # ------------------------------------------------------------ 場域登記(11.1 第 1 步)
    def register_defaults(self):
        with self.db:
            for i, (k, m) in enumerate(SITES.items(), 1):
                self.db.execute("INSERT OR IGNORE INTO sites VALUES(?,?,?,?,?,?)",
                                (f"S{i:03d}", k, m["name"], m["type"], DEFAULT_PREFIX[k], now_iso()))

    def register_site(self, key, name, typ, prefix):
        n = self.db.execute("SELECT COUNT(*) FROM sites").fetchone()[0] + 1
        sid = f"S{n:03d}"
        with self.db:
            self.db.execute("INSERT INTO sites VALUES(?,?,?,?,?,?)", (sid, key, name, typ, prefix, now_iso()))
            self._log("新增場域", sid, "本機", {"key": key, "type": typ, "prefix": prefix})
        return sid

    def sites(self):
        return [dict(zip(("site_id", "key", "name", "type", "prefix"), r))
                for r in self.db.execute("SELECT site_id, key, name, type, prefix FROM sites ORDER BY site_id")]

    def site(self, site_id_or_key):
        for s in self.sites():
            if site_id_or_key in (s["site_id"], s["key"]):
                return s
        return None

    # ------------------------------------------------------------ 3.8.3 場域判斷
    def detect(self, headers, table_name=None):
        """回傳 {site_id, label, type, basis, missing}。site_id 為 None 時屬三種未歸屬之一。"""
        sites = self.sites()
        pres = [prefix_of(h) for h in headers]
        if all(pres) and pres:
            cands = [s for s in sites if s["prefix"] and all(p.startswith(s["prefix"]) for p in pres)]
        elif table_name:
            cands = [s for s in sites if s["prefix"] and table_name.startswith(s["prefix"])]
        else:
            cands = []
        names = [short_name(h) for h in headers]
        typ, missing, hits = detect_type(names)
        if cands:
            best = max(cands, key=lambda s: len(s["prefix"]))
            return {"site_id": best["site_id"], "label": best["name"], "type": best["type"],
                    "basis": f"前綴相符({best['prefix']})", "missing": missing}
        if typ:
            same = [s for s in sites if s["type"] == typ]
            if len(same) == 1:
                return {"site_id": same[0]["site_id"], "label": same[0]["name"], "type": typ,
                        "basis": "欄位組合", "missing": missing}
            label = f"未指定站點({TYPE_NAME[typ]})" if same else f"未登記場域(判斷為{TYPE_NAME[typ]})"
            return {"site_id": None, "label": label, "type": typ, "basis": "欄位組合", "missing": missing}
        return {"site_id": None, "label": "無法判斷場域", "type": None,
                "basis": "符合兩種以上類型:" + "、".join(TYPE_NAME[h] for h in hits) if hits else "欄位組合皆不符",
                "missing": missing}

    def type_warning(self, site_id, headers):
        """3.8.4 第 3 點:所選場域類型與判斷類型不同時,列出該場域類型缺少的必要欄位。"""
        s = self.site(site_id)
        if not s:
            return None
        _t, missing, _h = detect_type([short_name(h) for h in headers])
        lack = missing.get(s["type"], [])
        return f"所選場域類型({TYPE_NAME[s['type']]})缺少必要欄位:" + "、".join(lack) if lack else None

    # ------------------------------------------------------------ 資料來源
    def new_source(self, kind, name, headers, settings=None, site_id=None, table_name=None):
        det = self.detect(headers, table_name)
        n = self.db.execute("SELECT COUNT(*) FROM sources").fetchone()[0] + 1
        src = f"{'D' if kind == 'db' else 'U'}{n:05d}"
        assigned = site_id or det["site_id"]
        by = "user" if site_id else ("default" if det["site_id"] else None)
        self.db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (src, kind, name, det["type"], det["site_id"], det["label"], det["basis"], assigned, by,
                         json.dumps(settings or {}, ensure_ascii=False), "active", "可用", now_iso()))
        for i, h in enumerate(headers):
            self.db.execute("INSERT OR REPLACE INTO headers VALUES(?,?,?,?)", (src, short_name(h), h, i))
        return src, det

    def sources(self):
        cols = ("source_id", "kind", "name", "detected_type", "detected_site", "detected_label", "basis", "site_id",
                "assigned_by", "settings", "status", "availability", "created_at")
        out = []
        for r in self.db.execute("SELECT * FROM sources ORDER BY source_id"):
            d = dict(zip(cols, r))
            d["settings"] = json.loads(d["settings"] or "{}")
            out.append(d)
        return out

    def source(self, source_id):
        return next((s for s in self.sources() if s["source_id"] == source_id), None)

    def source_period(self, source_id):
        a, b, n = self.db.execute("SELECT MIN(t), MAX(t), COUNT(DISTINCT t) FROM readings WHERE source_id=?",
                                  (source_id,)).fetchone()
        return a, b, n

    def assign(self, source_id, site_id, operator="", note=""):
        """3.8.4 第 2 點:使用者更正場域。回傳 (原場域, 新場域);重算與作廢由 Service 處理。"""
        old = self.source(source_id)["site_id"]
        with self.db:
            self.db.execute("UPDATE sources SET site_id=?, assigned_by='user', basis='使用者更正' WHERE source_id=?",
                            (site_id, source_id))
            self._log("更正場域", source_id, "本機", {"from": old, "to": site_id}, operator, note)
        return old, site_id

    # ------------------------------------------------------------ 併入(3.8.5)
    def merge_rows(self, source_id, rows, batch_id=None, updated_at=None, row_keys=None, cursor=None,
                   reason="更新"):
        """rows: {datetime: {field: value}}。同一來源已存在且數值不同者為更正。
        與游標提交在同一個交易內完成。回傳 {inserted, corrected, unchanged, changed_hours}。"""
        rev = self.revision() + 1
        ins = cor = same = 0
        changed = set()
        with self.db:
            for t, rec in rows.items():
                ts = t.isoformat(sep=" ")
                for f, v in rec.items():
                    old = self.db.execute("SELECT value FROM readings WHERE source_id=? AND t=? AND field=?",
                                          (source_id, ts, f)).fetchone()
                    rk = (row_keys or {}).get((t, f))
                    if old is None:
                        self.db.execute("INSERT INTO readings VALUES(?,?,?,?,?,?,?,?)",
                                        (source_id, ts, f, v, batch_id, updated_at, rk, rev))
                        ins += 1
                        changed.add(t)
                    elif old[0] != v:
                        self.db.execute("INSERT INTO corrections VALUES(?,?,?,?,?,?,?,?)",
                                        (source_id, ts, f, old[0], v, now_iso(), reason, rev))
                        self.db.execute("UPDATE readings SET value=?, batch_id=?, updated_at=?, row_key=?, rev=? "
                                        "WHERE source_id=? AND t=? AND field=?",
                                        (v, batch_id, updated_at, rk, rev, source_id, ts, f))
                        cor += 1
                        changed.add(t)
                    else:
                        same += 1
            if cursor is not None:
                self.db.execute("INSERT OR REPLACE INTO cursors VALUES(?,?,?,?,?,?)",
                                (source_id, cursor.get("updated_at"), cursor.get("row_key"), cursor.get("last_t"),
                                 cursor.get("unused", 0), cursor.get("total", 0)))
            if ins or cor:
                self.db.execute("INSERT OR REPLACE INTO meta VALUES('revision', ?)", (str(rev),))
        return {"inserted": ins, "corrected": cor, "unchanged": same, "changed_hours": sorted(changed)}

    def revision(self):
        r = self.db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()
        return int(r[0]) if r else 0

    def cursor(self, source_id):
        r = self.db.execute("SELECT updated_at, row_key, last_t, unused, total FROM cursors WHERE source_id=?",
                            (source_id,)).fetchone()
        return dict(zip(("updated_at", "row_key", "last_t", "unused", "total"), r)) if r else None

    # ------------------------------------------------------------ 3.8.7 批次
    def add_batch(self, batch_id, source_id, info, raw_path, entry="上傳"):
        with self.db:
            self.db.execute("INSERT INTO batches VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (batch_id, source_id, info["filename"], now_iso(), entry, info["sha256"],
                             info["encoding"], info["delimiter"], json.dumps(info.get("summary", {}), ensure_ascii=False,
                                                                             default=str),
                             "active", None, raw_path))

    def batches(self):
        cols = ("batch_id", "source_id", "filename", "uploaded_at", "entry", "sha256", "encoding", "delimiter",
                "summary", "status", "replaced_by", "raw_path")
        return [dict(zip(cols, r)) for r in self.db.execute("SELECT * FROM batches ORDER BY uploaded_at, batch_id")]

    def batch(self, batch_id):
        return next((b for b in self.batches() if b["batch_id"] == batch_id), None)

    def replace_batch_rows(self, old_batch, new_batch, rows):
        """替換:以新檔的資料取代原批次的資料(同一資料來源)。回傳變動的小時與新舊不同的格子。"""
        src = self.batch(old_batch)["source_id"]
        old = {}
        for ts, f, v in self.db.execute("SELECT t, field, value FROM readings WHERE source_id=?", (src,)):
            old[(ts, f)] = v
        new = {(t.isoformat(sep=" "), f): v for t, rec in rows.items() for f, v in rec.items()}
        diff = [{"time": k[0], "field": k[1], "old": old.get(k), "new": new.get(k)}
                for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)]
        rev = self.revision() + 1
        with self.db:
            self.db.execute("DELETE FROM readings WHERE source_id=?", (src,))
            for (ts, f), v in new.items():
                self.db.execute("INSERT INTO readings VALUES(?,?,?,?,?,?,?,?)", (src, ts, f, v, new_batch, None, None, rev))
            for d in diff:
                self.db.execute("INSERT INTO corrections VALUES(?,?,?,?,?,?,?,?)",
                                (src, d["time"], d["field"], d["old"], d["new"], now_iso(), "上傳批次替換", rev))
            self.db.execute("UPDATE batches SET status='replaced', replaced_by=? WHERE batch_id=?", (new_batch, old_batch))
            self.db.execute("UPDATE batches SET source_id=? WHERE batch_id=?", (src, new_batch))
            self.db.execute("INSERT OR REPLACE INTO meta VALUES('revision', ?)", (str(rev),))
        return src, diff

    def withdraw_batch(self, batch_id):
        """撤回:原檔保留不刪,該批次排除於所有分析之外(3.8.7 第 3 點)。"""
        b = self.batch(batch_id)
        with self.db:
            self.db.execute("UPDATE batches SET status='withdrawn' WHERE batch_id=?", (batch_id,))
            self.db.execute("UPDATE sources SET status='withdrawn' WHERE source_id=?", (b["source_id"],))
            self.db.execute("INSERT OR REPLACE INTO meta VALUES('revision', ?)", (str(self.revision() + 1),))
        return b["source_id"]

    # ------------------------------------------------------------ 同類型互比配對(3.4 規則 9)
    def add_peer_pair(self, a, b, operator="", note=""):
        sa, sb = self.site(a), self.site(b)
        if not sa or not sb or sa["site_id"] == sb["site_id"]:
            raise ValueError("須選擇兩個不同的已登記場域")
        if sa["type"] != sb["type"]:
            raise ValueError("互比只限同類型場域")
        x, y = sorted((sa["site_id"], sb["site_id"]))
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO peer_pairs VALUES(?,?,?)", (x, y, now_iso()))
            self._log("新增互比配對", f"{x}-{y}", "本機", {}, operator, note)

    def remove_peer_pair(self, a, b, operator="", note=""):
        x, y = sorted((self.site(a)["site_id"], self.site(b)["site_id"]))
        with self.db:
            self.db.execute("DELETE FROM peer_pairs WHERE a=? AND b=?", (x, y))
            self._log("移除互比配對", f"{x}-{y}", "本機", {}, operator, note)

    def peer_pairs(self):
        key = {s["site_id"]: s["key"] for s in self.sites()}
        return [(key[a], key[b]) for a, b in self.db.execute("SELECT a, b FROM peer_pairs ORDER BY a, b")]

    # ------------------------------------------------------------ 時序資料 → SiteData
    def site_data(self, until=None):
        """依已歸屬且未撤回的資料來源組成各場域 SiteData。跨來源同小時同欄位數值不同為衝突,設為缺值。"""
        out = {}
        by_site = {}
        for s in self.sources():
            if s["status"] != "active" or not s["site_id"]:
                continue
            by_site.setdefault(s["site_id"], []).append(s["source_id"])
        for sid, srcs in by_site.items():
            site = self.site(sid)
            aliases = FIELD_ALIASES.get(site["type"], {})
            rows, origin, conflicts, headers, order = {}, {}, [], {}, []
            for src in srcs:
                for f, h, _o in self.db.execute("SELECT field, header, ord FROM headers WHERE source_id=? ORDER BY ord", (src,)):
                    key = aliases.get(f, f)
                    if key not in headers:
                        headers[key] = h
                        order.append(key)
                q = "SELECT t, field, value FROM readings WHERE source_id=?" + (" AND t<=?" if until else "")
                args = (src, until.isoformat(sep=" ")) if until else (src,)
                for ts, f, v in self.db.execute(q, args):
                    t = datetime.fromisoformat(ts)
                    key = aliases.get(f, f)
                    rec = rows.setdefault(t, {})
                    if (t, key) in origin and origin[(t, key)][0] != src:
                        if origin[(t, key)][1] != v:
                            conflicts.append({"time": t, "field": key, "reason": "不同資料來源同一小時同一欄位數值不同,排除於計算",
                                              "values": [{"source": origin[(t, key)][0], "value": origin[(t, key)][1]},
                                                         {"source": src, "value": v}]})
                            rec[key] = None
                        continue
                    origin[(t, key)] = (src, v)
                    rec[key] = v
            if not rows:
                continue
            for rec in rows.values():
                for k in order:
                    rec.setdefault(k, None)
            unknown = [headers[k] for k in order if k not in aliases.values()]
            out[site["key"]] = SiteData(site["key"], site["type"], site["name"], "、".join(srcs), order, headers,
                                        rows, [], unknown, [], conflicts, [])
        return out

    # ------------------------------------------------------------ 操作紀錄
    def _log(self, action, ref, entry, detail=None, operator="", note=""):
        self.db.execute("INSERT INTO oplog VALUES(?,?,?,?,?,?,?)",
                        (now_iso(), action, ref, entry, json.dumps(detail or {}, ensure_ascii=False, default=str),
                         operator or "", note or ""))

    def log(self, action, ref, entry, detail=None, operator="", note=""):
        with self.db:
            self._log(action, ref, entry, detail, operator, note)

    def source_headers(self, source_id):
        return [h for (h,) in self.db.execute("SELECT header FROM headers WHERE source_id=? ORDER BY ord", (source_id,))]

    def corrections(self, source_id=None):
        cols = ("source_id", "t", "field", "old_value", "new_value", "changed_at", "reason", "rev")
        q = "SELECT * FROM corrections" + (" WHERE source_id=?" if source_id else "") + " ORDER BY changed_at, t"
        return [dict(zip(cols, r)) for r in self.db.execute(q, (source_id,) if source_id else ())]

    def oplog(self, include_private=False):
        cols = ("time", "action", "ref", "entry", "detail", "operator", "note")
        rows = [dict(zip(cols, r)) for r in self.db.execute("SELECT * FROM oplog ORDER BY rowid")]
        if not include_private:
            for r in rows:
                r.pop("operator")
                r.pop("note")
        return rows


def file_hash(raw: bytes):
    return hashlib.sha256(raw).hexdigest()
