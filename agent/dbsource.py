"""入口一:資料庫自動讀取(v7.9 3.8.1)。

- 連線字串只放環境變數 AGENT_DB_DSN;程式不顯示、不記錄其內容,只回報「已設定」或「未設定」。
- 只讀不寫:SQLite 以唯讀模式(mode=ro)開啟,Agent 不對企業資料庫執行任何寫入。
- 本版只實作 SQLite(Python 標準函式庫);SQL Server、PostgreSQL、MySQL 須另裝驅動程式,列入工具清單後再加。
- 續讀:游標依 (updated_at, source_row_id) 排序;同一時間戳可跨頁。寫入、去重與游標提交在同一個本機交易內完成。
  無更新時間欄位時,依 db_reread_period 回讀;未填時以量測時間增量讀取,同時間戳保留邊界重讀與去重,
  並標示「無法偵測較早更正」。
- 時間對應:整點時間戳記對應該小時;細於 1 小時者依 db_hourly_rule,未提供時只取整點並顯示未採用比例。
"""
from __future__ import annotations

import os
import sqlite3
from datetime import timedelta
from urllib.parse import quote

from .store import short_name, to_taipei

TIME_COLS = ("時間", "量測時間", "time", "timestamp", "datetime", "measured_at")
UPDATED_COLS = ("updated_at", "更新時間", "update_time")
ROWKEY_COLS = ("source_row_id", "row_id", "id", "列鍵")
ITEM_COLS = ("項目", "項目名稱", "item", "name", "tag")
VALUE_COLS = ("數值", "value", "val")
SITE_MAP_COLS = ("場域", "site", "station", "站點")


class DBUnavailable(RuntimeError):
    pass


def dsn_status():
    return "已設定" if os.environ.get("AGENT_DB_DSN") else "未設定"


def _sqlite_path():
    dsn = os.environ.get("AGENT_DB_DSN") or ""
    if dsn.startswith("sqlite:///"):
        return dsn[len("sqlite:///"):]
    if dsn.endswith((".db", ".sqlite", ".sqlite3")):
        return dsn
    raise DBUnavailable("AGENT_DB_DSN 不是 SQLite 連線字串(本版只支援 SQLite)")


def connect_readonly(cfg):
    """以唯讀模式開啟。db_type 未設定或 AGENT_DB_DSN 未設定時入口一不啟用(原則 11)。"""
    if cfg.get_or_none("db_type") is None:
        raise DBUnavailable("db_type 未設定,資料庫入口不啟用")
    if dsn_status() == "未設定":
        raise DBUnavailable("AGENT_DB_DSN 未設定,資料庫入口不啟用")
    if str(cfg.get_or_none("db_type")).lower() != "sqlite":
        raise DBUnavailable(f"{cfg.get_or_none('db_type')} 需另裝驅動程式套件,本版未安裝(3.8.1)")
    path = _sqlite_path()
    if not os.path.exists(path):
        raise DBUnavailable("資料庫檔案不存在")
    try:
        return sqlite3.connect(f"file:{quote(os.path.abspath(path))}?mode=ro", uri=True)
    except sqlite3.Error as e:
        raise DBUnavailable(f"連線失敗:{type(e).__name__}")


def _pick(cols, names):
    low = {c.lower(): c for c in cols}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    return None


def describe(con, table, mapping=None):
    """判斷表格形狀:寬表或長表;同步欄位(更新時間、穩定列鍵、場域對照)不當作感測值。"""
    cols = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
    m = dict(mapping or {})
    tc = m.get("time") or _pick(cols, TIME_COLS)
    uc = m.get("updated_at") or _pick(cols, UPDATED_COLS)
    rk = m.get("row_key") or _pick(cols, ROWKEY_COLS)
    ic = m.get("item") or _pick(cols, ITEM_COLS)
    vc = m.get("value") or _pick(cols, VALUE_COLS)
    sc = m.get("site_map") or _pick(cols, SITE_MAP_COLS)
    if tc is None:
        return {"shape": None, "reason": "找不到時間欄"}
    sync = {c for c in (tc, uc, rk, sc) if c}
    rest = [c for c in cols if c not in sync]
    if ic and vc and set(rest) <= {ic, vc}:
        return {"shape": "long", "time": tc, "updated_at": uc, "row_key": rk, "item": ic, "value": vc}
    if ic and vc and not m:
        # 同時像寬表與長表:多解時先用欄位對照設定,未提供時標無法判斷
        others = [c for c in rest if c not in (ic, vc)]
        if others:
            return {"shape": None, "reason": "表格形狀無法判斷(寬表與長表皆可能),請提供欄位對照"}
    return {"shape": "wide", "time": tc, "updated_at": uc, "row_key": rk, "fields": rest}


def table_headers(con, table, desc):
    if desc["shape"] == "wide":
        return list(desc["fields"])
    return [r[0] for r in con.execute(f'SELECT DISTINCT "{desc["item"]}" FROM "{table}"')]


def _hour(ts, rule):
    """時間對應(3.8.1):整點者對應該小時;其餘依 db_hourly_rule,未提供時不採用。"""
    t = to_taipei(ts)
    if t.minute == 0 and t.second == 0 and t.microsecond == 0:
        return t
    if rule in ("floor", "取該小時第一筆"):
        return t.replace(minute=0, second=0, microsecond=0)
    return None


def read_table(con, table, desc, cursor=None, reread_hours=None, hourly_rule=None):
    """讀取新增與更正。回傳 (rows, row_keys, new_cursor, note)。rows: {datetime: {欄位: 值}}。"""
    tc, uc, rk = desc["time"], desc.get("updated_at"), desc.get("row_key")
    cols = [tc] + ([uc] if uc else []) + ([rk] if rk else [])
    if desc["shape"] == "wide":
        cols += desc["fields"]
    else:
        cols += [desc["item"], desc["value"]]
    sel = ", ".join(f'"{c}"' for c in cols)
    note = ""
    args = []
    if uc:
        order = f'"{uc}"' + (f', "{rk}"' if rk else "")
        where = ""
        if cursor and cursor.get("updated_at"):
            if rk:
                where = f' WHERE ("{uc}" > ? OR ("{uc}" = ? AND "{rk}" > ?))'
                args = [cursor["updated_at"], cursor["updated_at"], cursor.get("row_key") or ""]
            else:
                where = f' WHERE "{uc}" >= ?'
                args = [cursor["updated_at"]]
    else:
        order = f'"{tc}"' + (f', "{rk}"' if rk else "")
        where = ""
        if cursor and cursor.get("last_t"):
            start = cursor["last_t"]
            if reread_hours:
                start = (to_taipei(start) - timedelta(hours=float(reread_hours))).isoformat(sep=" ")
                note = f"依 db_reread_period 回讀 {reread_hours} 小時"
            else:
                note = "無更新時間欄位且未設定回讀期間:以量測時間增量讀取,無法偵測較早更正"
            where = f' WHERE "{tc}" >= ?'          # 同時間戳保留邊界重讀,併入時去重
            args = [start]
        elif not reread_hours:
            note = "無更新時間欄位且未設定回讀期間:以量測時間增量讀取,無法偵測較早更正"
    q = f'SELECT {sel} FROM "{table}"{where} ORDER BY {order}'
    rows, keys = {}, {}
    total = unused = 0
    last_u, last_k, last_t = (cursor or {}).get("updated_at"), (cursor or {}).get("row_key"), (cursor or {}).get("last_t")
    for rec in con.execute(q, args):
        rec = dict(zip(cols, rec))
        total += 1
        if uc:
            last_u = str(rec[uc])
            last_k = str(rec[rk]) if rk else last_k
        t = _hour(rec[tc], hourly_rule)
        if t is None:
            unused += 1
            continue
        last_t = max(last_t or "", t.isoformat(sep=" "))
        dst = rows.setdefault(t, {})
        if desc["shape"] == "wide":
            for c in desc["fields"]:
                v = rec[c]
                f = short_name(c)        # 欄位以「 - 」後的原始欄位名保存,與入口二相同
                dst[f] = None if v is None else float(v)
                keys[(t, f)] = str(rec[rk]) if rk else None
        else:
            f = short_name(str(rec[desc["item"]]))
            v = rec[desc["value"]]
            dst[f] = None if v is None else float(v)
            keys[(t, f)] = str(rec[rk]) if rk else None
    prev = cursor or {}
    cur = {"updated_at": last_u, "row_key": last_k, "last_t": last_t,
           "unused": (prev.get("unused") or 0) + unused, "total": (prev.get("total") or 0) + total}
    return rows, keys, cur, note


def list_tables(con):
    return [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
