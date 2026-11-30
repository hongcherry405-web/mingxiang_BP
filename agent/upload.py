"""入口二:手動上傳 CSV(v7.9 3.8.2、3.8.7)。

流程:選檔、預覽、確認匯入三步。預覽不寫入任何資料;確認匯入才保存原檔並併入場域時序儲存(3.8.5)。
- 接受 UTF-16 加 Tab(銘祥原格式)或 UTF-8 加逗號;其他編碼拒收。副檔名 .csv、.txt、.tsv,單檔 20 MB 以內。
- 標頭列為第一欄「日期」、第二欄「小時」的那一列,不一定是第一列;前置說明列原樣保留。
- 場域依 3.8.3 自動判斷,結果作為預設值;使用者可在預覽時更改。欄位特徵與所選場域不符時不拒收,只提醒。
- 拒收:編碼無法辨識、找不到標頭列、沒有可解析的資料列、檔案為空或超過大小上限。拒收時不保存檔案,只寫操作紀錄。
- 不再另起回放 Agent 產生獨立報告(v7.4 起併入同一套流程)。
"""
from __future__ import annotations

import os
from datetime import datetime

from .loader import FIELD_ALIASES, _split, find_header, parse_lines
from .store import ROOT, file_hash, short_name

UPLOAD_DIR = os.path.join(ROOT, "data_store", "uploads")
MAX_BYTES = 20 * 1024 * 1024        # 單檔上限 20 MB【設計】
ALLOWED_EXT = (".csv", ".txt", ".tsv")


class UploadError(ValueError):
    """上傳被拒收;訊息直接顯示給使用者。"""


def decode(raw: bytes):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16"), "UTF-16"
        except UnicodeDecodeError:
            raise UploadError("檔案標示為 UTF-16 但內容無法解碼")
    try:
        return raw.decode("utf-8-sig"), "UTF-8"
    except UnicodeDecodeError:
        raise UploadError("無法辨識編碼:只接受 UTF-16(銘祥原格式)或 UTF-8 的 CSV")


def _delimiter(lines):
    for l in lines:
        cell = l.lstrip("﻿")
        if cell.startswith("日期"):
            return "\t" if "\t" in cell else ","
    raise UploadError("找不到標頭列(第一欄須為「日期」、第二欄為「小時」)")


def parse_upload(raw: bytes, filename: str, *, max_cells=None):
    """檢查並解析上傳檔(不指定場域);回傳 (SiteData, info)。欄位以原始欄位名(「 - 」後)保存,
    場域歸屬後才依該場域類型對應程式欄位代碼,所以更正場域不必重新解析。不寫入任何檔案。"""
    if not raw:
        raise UploadError("檔案是空的")
    if len(raw) > MAX_BYTES:
        raise UploadError(f"檔案超過 {MAX_BYTES // 1024 // 1024} MB 上限")
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in ALLOWED_EXT:
        raise UploadError(f"副檔名須為 {'、'.join(ALLOWED_EXT)}")
    text, enc = decode(raw)
    lines = text.splitlines()
    delim = _delimiter(lines)
    if max_cells is not None:
        header = find_header(lines, delim)
        if header is not None and len(_split(lines[header], delim)) * (len(lines) - header) > max_cells:
            raise UploadError("資料欄列數超過線上分析上限")
    try:
        sd = parse_lines(lines, "upload", {"type": "raw", "name": filename, "file": filename}, delim)
    except ValueError as e:
        raise UploadError(str(e))
    if not sd.rows:
        raise UploadError("沒有任何可解析的資料列")
    sd.file = filename
    info = {"filename": filename, "encoding": enc, "delimiter": "Tab" if delim == "\t" else "逗號",
            "sha256": file_hash(raw), "bytes": len(raw), "header_row": len(sd.preamble) + 1,
            "preamble": sd.preamble}
    return sd, info


def full_headers(sd):
    return [sd.headers[f] for f in sd.fields]


def preview(store, raw, filename, site=None):
    """預覽(3.8.2):判定場域、判斷依據、資料期間、小時數、缺小時數、重疊小時、衝突格數、格式錯誤列數與未登記欄位。"""
    sd, info = parse_upload(raw, filename)
    heads = full_headers(sd)
    det = store.detect(heads)
    chosen = store.site(site) if site else (store.site(det["site_id"]) if det["site_id"] else None)
    if site and not chosen:
        raise UploadError(f"未登記的場域「{site}」")
    warn = store.type_warning(chosen["site_id"], heads) if chosen else None
    overlap = conflicts = 0
    unknown = []
    if chosen:
        aliases = FIELD_ALIASES.get(chosen["type"], {})
        unknown = [sd.headers[f] for f in sd.fields if f not in aliases]
        cur = store.site_data().get(chosen["key"])
        if cur:
            for t, rec in sd.rows.items():
                old = cur.rows.get(t)
                if old is None:
                    continue
                overlap += 1
                for f, v in rec.items():
                    k = aliases.get(f, f)
                    if k in old and old[k] is not None and v is not None and old[k] != v:
                        conflicts += 1
    info.update({
        "detected": det, "site": chosen["key"] if chosen else None, "site_id": chosen["site_id"] if chosen else None,
        "site_label": chosen["name"] if chosen else det["label"],
        "basis": "使用者選定" if site else det["basis"], "type_warning": warn,
        "data_start": sd.start.isoformat(sep=" ", timespec="minutes"),
        "data_end": sd.end.isoformat(sep=" ", timespec="minutes"),
        "rows": len(sd.rows), "expected_hours": len(sd.expected_hours()), "missing_hours": len(sd.missing_hours()),
        "overlap_hours": overlap, "conflict_cells": conflicts + len(sd.conflicts),
        "format_error_rows": len(sd.format_errors), "duplicate_hours": len(sd.duplicates),
        "unknown_headers": unknown,
    })
    return sd, info


def save_raw(raw, info):
    now = datetime.now()
    batch_id = f"U{now:%Y%m%d-%H%M%S}-{info['sha256'][:6]}"
    d = os.path.join(UPLOAD_DIR, batch_id)
    k = 1
    while os.path.exists(d):
        k += 1
        d = os.path.join(UPLOAD_DIR, f"{batch_id}-{k}")
    batch_id = os.path.basename(d)
    os.makedirs(d)
    path = os.path.join(d, "original" + os.path.splitext(info["filename"])[1].lower())
    with open(path, "wb") as fh:
        fh.write(raw)                 # 原檔原樣保存(3.8.2)
    return batch_id, path


def short_headers(sd):
    return {short_name(h) for h in full_headers(sd)}
