"""10.5 人讀通知樣板:固定五段,由程式用樣板填值完成,不經語言模型(原則 14)。"""
from __future__ import annotations

from .sites import is_normal_light

WHEN_TEXT = {"immediate": "immediate,立即通知", "daily_digest": "daily_digest,併入每日彙整",
             "scheduled_window": "scheduled_window,指定時段", "before_crossing": "before_crossing,預計跨越前提醒"}
MODE_TEXT = {"auto": "自動執行", "confirm": "需人工確認", "notify_only": "僅通知,不控制設備"}


def _fmt_time(ts):
    return str(ts)[5:16].replace("-", "/")


def _ext_support(cand, cov):
    """10.5 第 2 段(v7.8):可信度旁固定附「外部佐證:一致/不一致/不可用」及參考測站;外部佐證不改變可信度。"""
    ext = cov.get("external")
    txt = ext if isinstance(ext, str) else ("、".join(str(x) for x in ext) if ext else "")
    if not txt or "不可用" in txt or "未提供" in txt or "無已保存" in txt or "未啟用" in txt:
        return "不可用"
    return ("一致" if "C" in (cand.get("evidence_class") or []) else "不一致") + f"({txt})"


def render(d):
    st = d.get("state", {})
    light = st.get("light", {})
    cov = st.get("coverage", {})
    prefix = "回放示範。" if d.get("mode") == "replay" else ""
    # 1 現況
    items = light.get("items_text") or []
    s1 = (f"{prefix}{d.get('site_name', d.get('site'))} {_fmt_time(d.get('time'))} {light.get('overall', '無法判斷')}。"
          + (f"{st.get('level_text')}。" if st.get("level_text") else ""))
    # 2 可能原因
    diag = d.get("diagnosis") or []
    if not diag and is_normal_light(light.get("overall")):
        s2 = "可能原因:燈號正常,本則無異常項目需診斷。"
    elif diag:
        s2 = "可能原因:" + "、".join(f"{x['cause']}(可信度{x['confidence']},外部佐證:{_ext_support(x, cov)})"
                                    for x in diag[:2]) + "。"
    else:
        s2 = "可能原因:原因不明,建議現場確認。"
    # 3 建議動作
    a = d.get("action") or {}
    if a.get("library_id"):
        s3 = (f"建議動作 {a['library_id']} {a.get('action', '')}({WHEN_TEXT.get(a.get('when'), a.get('when'))},"
              f"{MODE_TEXT.get(d.get('execution_mode'), '')}" + (",需人工確認" if d.get("needs_human_confirm") and d.get("execution_mode") != "confirm" else "") + ")。")
    else:
        s3 = "本次僅提醒。"
    cost = d.get("estimated_cost") or {}
    if cost.get("total") is not None:
        parts = [f"{b['item']} {b['quantity']} {b['unit']} × {b['unit_price']} 元,{b['price_basis']},{b['effective_date']} 版"
                 for b in cost.get("breakdown", []) if b.get("subtotal") is not None]
        s3 += f"預估成本約 {cost['total']} 元:" + ";".join(parts) + "。"
        if cost.get("completeness") == "部分":
            s3 += "缺單價:" + "、".join(cost.get("missing", [])) + "。"
    # 4 資料品質
    ext = cov.get("external")
    ext_txt = ext if isinstance(ext, str) else ("、".join(str(x) for x in ext) if ext else "無")
    bl = (cov.get("baseline") or {}).get("status", "未啟用")
    s4 = (f"資料品質:使用 {len(cov.get('used', []))} 欄位,"
          + (f"缺 {len(cov.get('missing', []))} 項," if cov.get("missing") else "無缺項,")
          + (f"被旗標 {len(cov.get('flagged', []))} 項," if cov.get("flagged") else "無旗標,")
          + f"{len(d.get('unset_params', []))} 項參數未確認;外部資料:{ext_txt};基準:{bl}。")
    # 5 依據
    s5 = "依據:" + "、".join(d.get("source_levels", [])) + "。"
    return "\n".join([s1, s2, s3, s4, s5])


RELEASE = {"危急低氧": "解除條件:當小時至少一支 DO 探頭有效,且所有有效探頭都不低於危急門檻;缺測或被硬旗標不算解除",
           "燈號跨級": "解除條件:之後任一有效判定小時燈號低於觸發級別",
           "量測上限飽和": "解除條件:分級窗口內不再有達量測上限的讀值"}


def render_alert(a, site_name=""):
    """10.5 直接告警獨立樣板(v7.8):場域、事件時間、觸發規則、可用讀值與資料品質、目前狀態及解除條件。"""
    prefix = "回放示範。" if a.get("mode") == "replay" else ""
    cov = a.get("coverage") or {}
    q = []
    if cov.get("missing"):
        q.append("缺測 " + "、".join(cov["missing"]))
    if cov.get("flagged"):
        q.append("被硬旗標 " + "、".join(cov["flagged"]))
    return (f"{prefix}{site_name or a['site']} {_fmt_time(a['first_time'])} {a['type']}告警。觸發:{a['reason']}。"
            f"資料品質:{';'.join(q) if q else '無缺測與旗標'}。目前狀態:{a['status']}。"
            f"{RELEASE.get(a['type'], '')}。依據:{'、'.join(a.get('source_levels') or [])}。")


def render_selfcheck(sc):
    """每日自檢人讀版:依 14.3 九項依序轉文字。"""
    prefix = "回放示範。" if sc.get("mode") == "replay" else ""
    lines = [f"{prefix}每日自檢 {sc.get('time')}:{'失敗,觸發 F2' if sc.get('failed') else '正常'}"]
    names = {1: "資料完整度", 2: "旗標摘要", 3: "感測器健康", 4: "基準偏離摘要", 5: "外部與標準狀態",
             6: "參數狀態", 7: "營運風險彙整", 8: "執行狀態", 9: "執行回報狀況"}
    for i in range(1, 10):
        it = sc["items"].get(str(i)) or sc["items"].get(i)
        lines.append(f"{i}. {names[i]}:{(it or {}).get('summary', '無法產出')}")
    return "\n".join(lines)
