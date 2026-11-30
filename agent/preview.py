"""前端畫面示範:匯入檔案、基準時間、分析結果(依「前端操作流程與結果呈現」需求)。

內嵌回放資料供離線使用。設定公開 API 時可另外向 Python 後端查詢核准的歷史 CSV 分析。

用法:先執行 replay,再執行 python -m agent preview [--out docs/index.html]
"""
from __future__ import annotations

from html import escape
import json
import os
import re

from .engine import OUT_DIR
from .report_export import REPORT_EXPORT_JS

REPLAY_HTML = os.path.join(OUT_DIR, "replay", "dashboard.html")
DEFAULT_OUT = os.path.join(OUT_DIR, "preview", "index.html")


def load_replay_payload(path=REPLAY_HTML):
    with open(path, encoding="utf-8") as fh:
        html = fh.read()
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        raise ValueError(f"{path} 內沒有儀表板資料")
    return json.loads(m.group(1).replace("<\\/", "</"))


def _hour(ts):
    return (ts or "")[:16]


def build_preview_payload(D):
    """把回放資料依檔案(場域)切開。每份檔案只帶自己的資料,不混入其他檔案或批次。"""
    hours = D["hours"]
    meta = (D.get("export_meta") or {}).get("sites", {})
    batches = {b["source_id"]: b for b in D.get("batches", []) if b.get("status") == "active"}
    sources = {s["site"]: s for s in D.get("sources", []) if s.get("site")}
    files = []
    for site in D["sites"]:
        sid = site["id"]
        m = meta.get(sid)
        src = sources.get(sid)
        if not m or not src:
            continue
        i0 = hours.index(m["data_start"]) if m["data_start"] in hours else 0
        i1 = hours.index(m["data_end"]) if m["data_end"] in hours else len(hours) - 1
        b = batches.get(src["source_id"], {})
        fb = {int(k) - i0: v for k, v in (D.get("fallbacks", {}).get(sid) or {}).items() if i0 <= int(k) <= i1}
        trends = []
        for c in (D.get("trends", {}).get(sid) or []):
            c2 = dict(c)
            c2["series"] = []
            for s in c["series"]:
                s2 = dict(s)
                for k in ("values", "flagged", "upper"):
                    if s.get(k) is not None:
                        s2[k] = s[k][i0:i1 + 1]
                c2["series"].append(s2)
            trends.append(c2)
        river = (D.get("river") or {}).get(sid)
        files.append({
            "file": src["name"], "site": sid, "site_name": site["name"], "type": site["type"],
            "hours": hours[i0:i1 + 1], "lights": D["lights"][sid][i0:i1 + 1], "fallbacks": fb,
            "trends": trends, "river": river[i0:i1 + 1] if river else None,
            "worst": (D.get("worst", {}).get(sid) or [None] * len(hours))[i0:i1 + 1],
            "retro": (D.get("retro") or {}).get(sid, []),
            "decisions": [{**d, "reported": bool((d.get("report") or {}).get("reported"))}
                          for d in D.get("decisions", []) if d["site"] == sid],
            "notes": [n for n in D.get("notes", []) if n.get("site") == sid],
            "alerts": [a for a in D.get("alerts", []) if a.get("site") == sid],
            "tasks": [t for t in D.get("tasks", []) if t["site"] == sid],
            "source": {"name": src["name"], "period": src.get("period"), "hours": src.get("hours"),
                       "basis": src.get("basis"), "entry": src.get("entry"),
                       "batch_id": b.get("batch_id"), "summary": b.get("summary")},
            # 回放不使用即時外部資料(第 16 節),本次分析實際使用的外部資料為空
            "external": [],
        })
    return {"generated_at": D.get("generated_at"), "mode": D.get("mode"),
            "spec_version": (D.get("export_meta") or {}).get("spec_version"),
            "export_meta": D.get("export_meta"), "selfchecks": D.get("selfchecks"),
            "paused": D.get("paused"), "files": files}


def write_preview(payload, path=DEFAULT_OUT, api_base=""):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, default=str).replace("</", "<\\/")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(TEMPLATE.replace("__REPORT_EXPORT__", REPORT_EXPORT_JS).replace("__API_BASE__", escape(api_base, quote=True)).replace("__DATA__", data))
    return path


TEMPLATE = r"""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="agent-api-base" content="__API_BASE__">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AIoT 分析結果</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1b2430;--muted:#5b6675;--line:#e2e6eb;--accent:#2f6fde;--grid:#e2e6eb;
--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--raw:#8b94a1;--flag:#c9342f;--bad:#c9342f}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#12161c;--card:#1b2129;--ink:#e6eaef;--muted:#9aa4b1;--line:#2c3440;--accent:#6c9cf0;--grid:#2c3440;--bad:#e5534b}}
:root[data-theme="dark"]{--bg:#12161c;--card:#1b2129;--ink:#e6eaef;--muted:#9aa4b1;--line:#2c3440;--accent:#6c9cf0;--grid:#2c3440;--bad:#e5534b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.6 "Noto Sans TC","Microsoft JhengHei",system-ui,sans-serif}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center}
header h1{font-size:17px;margin:0}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:var(--line);color:var(--ink)}
.badge.demo{background:#6b4fd8;color:#fff}
main{max-width:1080px;margin:0 auto;padding:14px 16px 40px;display:flex;flex-direction:column;gap:14px}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;min-width:0}
section h2{font-size:15px;margin:0 0 10px;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
section h2 small{color:var(--muted);font-weight:normal;font-size:12px}
.muted{color:var(--muted)}.small{font-size:12px}
button,select,input{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:5px 9px}
button{cursor:pointer}button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.row[hidden]{display:none}
.mode-heading{margin:8px 0 0}
.mode-heading button{display:flex;width:100%;align-items:center;justify-content:space-between;padding:9px 12px;text-align:left}
.mode-heading button::after{content:'';width:7px;height:7px;border-right:2px solid;border-bottom:2px solid;transform:rotate(45deg);margin:0 3px 4px 10px}
.mode-heading button[aria-expanded="true"]{color:var(--accent);border-color:var(--accent)}
.mode-heading button[aria-expanded="true"]::after{transform:rotate(225deg);margin-bottom:0}
.mode-panel{padding:12px}
.mode-status:has(#reconnect:not([hidden])),.mode-status:has(#apiMessage:not(:empty)){margin-top:8px}
#analysisResults:not([hidden]){display:flex;flex-direction:column;gap:14px}
#baseControls{padding:0;border:0;margin:8px 0;min-width:0}
#baseControls:disabled{opacity:.62}
#samplingDialog,#trialDialog{width:min(92vw,420px);max-height:90vh;overflow:auto;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}
#samplingDialog::backdrop,#trialDialog::backdrop{background:rgba(0,0,0,.55)}
#samplingForm label,#samplingForm input,#trialForm label,#trialForm input:not([type="checkbox"]),#trialForm select{display:block;width:100%;margin:4px 0}
.row{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center}
.filemeta{margin-top:10px;font-size:13px}
#alertBox{border-width:3px}
.alert-item{border-left:3px solid var(--line);padding:4px 10px;margin:6px 0}
.dot{display:inline-block;width:11px;height:11px;border-radius:50%;margin-right:6px;vertical-align:-1px}
.big{font-size:20px;font-weight:700}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px;margin-top:10px}
.kpi{border:1px solid var(--line);border-radius:8px;padding:8px 10px}
.kpi .v{font-size:18px;font-weight:600}
.spark{display:flex;gap:1px;height:12px;margin-top:6px}.spark i{flex:1;border-radius:1px}
.chart{margin-top:10px}.chart h3{font-size:13px;margin:0 0 4px}
.chart svg{width:100%;height:auto;display:block}
.list .item{border-bottom:1px solid var(--line);padding:8px 0}.list .item:last-child{border-bottom:0}
.meta{color:var(--muted);font-size:12px}
details summary{cursor:pointer;color:var(--accent)}
pre{white-space:pre-wrap;word-break:break-word;margin:4px 0;font:inherit;font-size:13px}
.tbl{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}
th,td{border-bottom:1px solid var(--line);padding:6px;text-align:left;vertical-align:top}th{color:var(--muted);font-weight:600}
td.nw{white-space:nowrap}
.p1{color:var(--bad);font-weight:700}
.chk{display:flex;gap:6px;align-items:center}
@media (max-width:600px){header h1{font-size:15px}.big{font-size:18px}}
</style>
</head>
<body>
<header>
  <h1>AIoT 決策 Agent · 分析結果</h1>
  <span class="badge" id="connection" role="status">未連結後端</span>
  <span class="badge demo" id="resultMode">尚未選擇功能</span>
  <span class="muted small" id="genInfo"></span>
  <span style="flex:1"></span>
  <button id="theme" type="button">深/淺</button>
</header>
<main>
  <section>
    <h2>選擇功能</h2>
    <h3 class="mode-heading"><button id="historyMode" type="button" aria-expanded="false" aria-controls="historyPanel">歷史回放</button></h3>
    <div class="mode-panel" id="historyPanel" role="region" aria-labelledby="historyMode" hidden>
      <div class="row">
        <label for="fileSel">回放資料</label>
        <select id="fileSel"></select>
        <button id="showReplay" type="button" hidden>返回歷史回放</button>
      </div>
      <div class="row" style="margin-top:10px">
        <label for="apiSite">後端核准場域</label>
        <select id="apiSite" disabled></select>
        <button id="runAnalysis" type="button" disabled>取得後端分析</button>
      </div>
      <div id="archivePanel" hidden>
        <form id="archiveLogin" class="row">
          <label for="archiveCode">正式資料存取碼</label>
          <input id="archiveCode" type="password" autocomplete="off" required>
          <button type="submit">查詢已匯入資料</button>
        </form>
        <div id="archivePicker" class="row" hidden>
          <label for="archiveSource">已匯入的有效資料</label>
          <select id="archiveSource"></select>
          <button type="button" id="runArchive">讀取並回放</button>
        </div>
        <span id="archiveMessage" role="status"></span>
      </div>
      <form class="row" id="replayRange" style="margin-top:10px">
        <label for="replayFrom">回放起日</label><input id="replayFrom" type="date" required>
        <label for="replayUntil">回放迄日</label><input id="replayUntil" type="date" required>
        <button type="submit">套用期間</button>
        <span id="replayRangeStatus" role="status"></span>
      </form>
    </div>
    <h3 class="mode-heading"><button id="uploadMode" type="button" aria-expanded="false" aria-controls="invitePanel">匯入資料</button></h3>
    <div class="mode-panel" id="invitePanel" role="region" aria-labelledby="uploadMode" hidden>
      <p id="inviteAvailability" role="status">正在確認匯入服務。</p>
      <form id="verifyInvite" class="row" hidden>
        <label for="inviteCode">邀請碼</label>
        <input id="inviteCode" type="password" minlength="32" maxlength="128" autocomplete="off" required>
        <button type="submit">驗證邀請碼</button>
      </form>
      <form id="uploadAnalysis" hidden>
        <p>接受 CSV、TXT、TSV（2 MiB 以內，資料期間最多 180 天）。可選擇將已驗證的資料保存供日後回放。</p>
        <div class="row">
          <label for="inviteFile">資料檔案</label>
          <input id="inviteFile" type="file" accept=".csv,.txt,.tsv" required>
          <label for="inviteSite">場域</label>
          <select id="inviteSite"></select>
          <button type="submit" class="primary">上傳並分析</button>
          <button type="button" id="endInvite">結束上傳</button>
        </div>
        <div id="archiveSaveOption" hidden>
          <label><input type="checkbox" id="archiveSave"> 將此檔案保存至正式時序儲存</label>
          <label for="archiveSaveCode">正式資料存取碼</label>
          <input id="archiveSaveCode" type="password" autocomplete="off" disabled>
        </div>
      </form>
      <p id="inviteMessage" role="status" aria-live="polite"></p>
    </div>
    <div class="row mode-status">
      <button id="reconnect" type="button" hidden>重新連線</button>
      <span id="apiMessage" class="muted small" role="status"></span>
    </div>
  </section>

  <section>
    <h2>分析基準時間</h2>
    <div class="filemeta" id="fileMeta"></div>
    <fieldset id="baseControls" class="row" aria-label="分析基準時間" disabled>
      <label for="baseDate">日期</label>
      <input type="date" id="baseDate">
      <label for="baseHour">小時</label>
      <select id="baseHour"></select>
      <button type="button" id="toLatest">回到檔案最後時間</button>
    </fieldset>
    <div class="muted small" id="rangeInfo">選擇回放資料或完成匯入後，即可選擇日期與小時。</div>
  </section>

  <div id="analysisResults" hidden>
  <section id="alertBox"><h2>預警<small id="alertSub"></small></h2><div id="alerts"></div></section>
  <section><h2>目前狀況<small>基準時間當下</small></h2><div id="status"></div></section>
  <section><h2>趨勢<small>截至基準時間</small></h2>
    <div class="row"><label for="trWin" class="small">期間</label><select id="trWin"><option value="168">近 7 日</option><option value="720">近 30 日</option><option value="all">全部</option></select></div>
    <div id="trends"></div></section>
  <section><h2>決策與通知<small>後端產生的決策、通知及其狀態</small></h2><div id="decisions" class="list"></div></section>
  <section><h2>待回報清單</h2><div id="pendingReports" class="list"></div></section>
  <section>
    <h2>每日自檢</h2>
    <div id="selfchecks" class="list"></div>
    <h3>因參數待確認而暫停的功能</h3>
    <div id="pausedFunctions"></div>
  </section>
  <section><h2>處理任務<small>後端產生的任務、優先資訊及處理狀態</small></h2><div class="tbl"><table><thead><tr><th>任務</th><th>開啟時間</th><th>類型</th><th>優先</th><th>現象</th><th>派給與狀態</th></tr></thead><tbody id="tasks"></tbody></table></div><div id="tasksEmpty"></div></section>
  <section><h2>資料來源<small>本次資料檔案與外部資料可用狀態</small></h2><div id="sources"></div></section>
  <section><h2>匯出<small>範圍:本次檔案,截至基準時間</small></h2>
    <div class="row">
      <label for="exportRange">匯出期間</label>
      <select id="exportRange"><option value="168">近 7 日</option><option value="720">近 30 日</option><option value="all" selected>全部</option></select>
      <button id="downloadReport" type="button">下載完整 HTML 分析報告</button>
      <button id="printReport" type="button">列印或另存 PDF</button>
    </div>
    <div class="row" id="exOpts">
      <label class="chk"><input type="checkbox" value="hourly" checked>逐小時燈號(CSV)</label>
      <label class="chk"><input type="checkbox" value="alerts" checked>告警紀錄(CSV)</label>
      <label class="chk"><input type="checkbox" value="decisions" checked>決策與通知(CSV)</label>
      <label class="chk"><input type="checkbox" value="tasks" checked>處理任務(CSV)</label>
      <label class="chk"><input type="checkbox" value="json">完整紀錄(JSON)</label>
    </div>
    <div class="row" style="margin-top:10px"><button class="primary" type="button" id="exBtn">下載所選內容</button><span class="muted small">CSV 為 UTF-8(含 BOM),可直接用 Excel 開啟。</span></div>
  </section>
  </div>
</main>
<dialog id="samplingDialog" aria-labelledby="samplingTitle">
  <form id="samplingForm">
    <h2 id="samplingTitle">試填附帶採樣</h2>
    <p id="samplingTask"></p>
    <p class="muted">請使用測試資料。回填最多暫存一小時，重新匯入、離開頁面或後端重啟後需重新試填。</p>
    <label for="sampledAt">採樣日期與時間（台灣時間）</label>
    <input id="sampledAt" name="sampled_at" type="datetime-local" required>
    <label for="sampleBod">BOD5（mg/L）</label>
    <input id="sampleBod" name="BOD5" type="number" min="0" step="any" required>
    <label for="sampleSs">SS（mg/L）</label>
    <input id="sampleSs" name="SS" type="number" min="0" step="any" required>
    <label for="sampleNh">氨氮（mg/L）</label>
    <input id="sampleNh" name="NH3N" type="number" min="0" step="any" required>
    <p id="samplingMessage" role="status"></p>
    <div class="row">
      <button type="submit" class="primary">送出回填</button>
      <button type="button" id="cancelSampling">關閉</button>
    </div>
  </form>
</dialog>
<dialog id="trialDialog" aria-labelledby="trialTitle">
  <form id="trialForm">
    <h2 id="trialTitle"></h2>
    <p class="muted">僅使用測試資料。表單記錄只在本次邀請碼匯入的工作階段暫存。</p>
    <div id="trialFields"></div>
    <p id="trialMessage" role="status"></p>
    <div class="row"><button type="submit" class="primary">送出</button><button type="button" id="closeTrial">關閉</button></div>
  </form>
</dialog>
<script id="data" type="application/json">__DATA__</script>
<script>
const REPLAY=JSON.parse(document.getElementById('data').textContent);
let P=REPLAY;
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
// 燈號名稱與代碼由後端回傳;此處只把名稱對到顯示顏色,不在兩套燈號之間互相推定
const LN=['正常','注意','警告','危險','無法判斷','不在期間','無資料','綠燈','黃燈','橘燈','紅燈','紫燈','褐紅燈'];
const LCOL=['#2e9e5b','#d8a400','#e0702a','#c9342f','#8b94a1','#cfd5dc','#cfd5dc','#2e9e5b','#d8a400','#e0702a','#c9342f','#8e44ad','#7e1f2f'];
const NAME2CODE=Object.fromEntries(LN.map((n,i)=>[n,i]));
let F=null,H=0;

// ---- 匯入與基準時間 ----

$('fileSel').onchange=()=>pick(+$('fileSel').value);
$('baseHour').innerHTML=Array.from({length:24},(_,h)=>`<option value="${String(h).padStart(2,'0')}">${String(h).padStart(2,'0')}:00</option>`).join('');
function setBase(i){H=Math.max(0,Math.min(F.hours.length-1,i));const t=F.hours[H];$('baseDate').value=t.slice(0,10);$('baseHour').value=t.slice(11,13);render()}
function fromInputs(){if(!F)return;const d=$('baseDate').value,h=$('baseHour').value;if(!d)return;let key=`${d} ${h}:00`;
  if(key<F.hours[0])key=F.hours[0];if(key>F.hours[F.hours.length-1])key=F.hours[F.hours.length-1];
  let i=F.hours.indexOf(key);if(i<0){i=F.hours.findIndex(x=>x>key);if(i<0)i=F.hours.length-1}setBase(i)}
$('baseDate').onchange=fromInputs;$('baseHour').onchange=fromInputs;$('toLatest').onclick=()=>F&&setBase(F.hours.length-1);
function pick(i){
  F=P.files[i];
  $('replayRangeStatus').textContent='';
  if(activeMode==='history') {
    const first=F.hours[0].slice(0,10),last=F.hours.at(-1).slice(0,10);
    for(const id of ['replayFrom','replayUntil']) {
      $(id).min=first;
      $(id).max=last;
    }
    $('replayFrom').value=first;
    $('replayUntil').value=last;
  }
  setFileView();
}

$('replayRange').onsubmit=event=>{
  event.preventDefault();
  const source=P.files[Number($('fileSel').value)];
  if(activeMode!=='history' || !source) return;
  const from=$('replayFrom').value,until=$('replayUntil').value;
  const first=source.hours.findIndex(hour=>hour.slice(0,10)>=from);
  const end=source.hours.findLastIndex(hour=>hour.slice(0,10)<=until);
  if(first<0 || end<first) {
    $('replayRangeStatus').textContent='回放起日須早於或等於迄日，且所選期間需有資料。';
    return;
  }
  const slice=series=>series?.slice(first,end+1);
  const inRange=time=>time.slice(0,10)>=from && time.slice(0,10)<=until;
  F={...source,hours:slice(source.hours),lights:slice(source.lights),worst:slice(source.worst),
    river:slice(source.river),
    fallbacks:Object.fromEntries(Object.entries(source.fallbacks).filter(([i])=>i>=first && i<=end)
      .map(([i,value])=>[i-first,value])),
    trends:source.trends.map(chart=>({...chart,series:chart.series.map(series=>({...series,
      values:slice(series.values),flagged:slice(series.flagged),upper:slice(series.upper)}))})),
    decisions:source.decisions.filter(d=>inRange(d.time)),notes:source.notes.filter(n=>inRange(n.time)),
    alerts:source.alerts.filter(a=>inRange(a.first_time)),tasks:source.tasks.filter(t=>inRange(t.opened))};
  $('replayRangeStatus').textContent='已套用回放期間。';
  setFileView();
};

function setFileView(){
  $('baseControls').disabled=false;
  $('analysisResults').hidden=false;
  const a=F.hours[0],b=F.hours[F.hours.length-1];
  $('baseDate').min=a.slice(0,10);$('baseDate').max=b.slice(0,10);
  $('rangeInfo').textContent=`可選範圍 ${a} 至 ${b}`;
  const s=F.source.summary||{};
  $('fileMeta').innerHTML=`<b>${esc(F.file)}</b> · 場域 ${esc(F.site_name)}(${esc(F.source.basis||'')}) · 資料期間 ${esc(a)} 至 ${esc(b)} · ${esc(s.rows??F.source.hours)} 小時${s.missing_hours!=null?`,缺 ${esc(s.missing_hours)} 小時`:''}`;
  setBase(F.hours.length-1)}

// ---- 共用 ----
const now=()=>F.hours[H];
function alStatusAt(a,t){if(a.status==='已作廢')return '已作廢';if(a.resolved_at&&a.resolved_at.slice(0,16)<=t)return '已解除';return '觸發中'}
function dayCoverage(h){const L=F.lights,day=F.hours[h].slice(0,10);let exp=0,act=0;
  for(let k=h;k>=0&&F.hours[k].slice(0,10)===day;k--){if(L[k]===5)continue;exp++;if(L[k]!==6)act++}
  return exp?{pct:(act/exp*100).toFixed(1),act,exp}:null}
function valAt(s,h){return s.values?s.values[h]:null}

function render(){if(!F)return;const t=now(),code=F.lights[H],col=LCOL[code];
  // 預警:外框顏色依後端回傳的燈號
  $('alertBox').style.borderColor=col;
  const act=F.alerts.filter(a=>a.type!=='狀態通知'&&a.first_time.slice(0,16)<=t&&alStatusAt(a,t)==='觸發中');
  const fb=F.fallbacks[H],cov=dayCoverage(H);
  $('alertSub').textContent=`${t} · 燈號 ${LN[code]}`;
  let ah=act.length?act.map(a=>`<div class="alert-item" style="border-color:${col}"><b class="p1">${esc(a.type)}</b> · 觸發時間 ${esc(a.first_time.slice(0,16))}<br>${esc(a.reason)}${(a.source_levels||[]).length?`<div class="meta">來源等級:${esc(a.source_levels.join('、'))}</div>`:''}</div>`).join('')
    :'<p class="muted" style="margin:0">基準時間沒有觸發中的告警。</p>';
  const ds=[];if(fb)ds.push(`備援模式 ${esc(fb)} 啟動中`);
  if(code===6)ds.push('此小時無資料');if(code===4)ds.push('此小時無法判斷');
  ds.push(cov?`當日資料覆蓋率 ${cov.pct}%(實有 ${cov.act} 小時 ÷ 應有 ${cov.exp} 小時)`:'當日無應有小時');
  $('alerts').innerHTML=ah+`<div class="meta" style="margin-top:8px">資料狀態:${ds.join(';')}</div>`;

  // 目前狀況
  let sp='';for(let k=Math.max(0,H-47);k<=H;k++)sp+=`<i style="background:${LCOL[F.lights[k]]}" title="${esc(F.hours[k])} ${LN[F.lights[k]]}"></i>`;
  const kp=[];F.trends.forEach(c=>c.series.forEach(s=>{if(s.raw)return;const v=valAt(s,H);const fl=s.flagged&&s.flagged[H]!=null;
    kp.push(`<div class="kpi"><div class="meta">${esc(c.series.length>1?s.name:c.title)}</div><div class="v">${v==null?(fl?`${s.flagged[H]}<span class="small muted">(被感測器規則排除)</span>`:'<span class="muted">缺值</span>'):esc(v)} <span class="small muted">${esc(c.unit||'')}</span></div></div>`)}));
  const r=F.river&&F.river[H];
  if(r){kp.push(`<div class="kpi"><div class="meta">DO 預警</div><div class="v">${r.q==='有效'?`<span class="dot" style="background:${LCOL[NAME2CODE[r.light]??4]}"></span>${esc(r.light)}`:'無法判斷'}</div><div class="meta">${r.q==='有效'?`原始 ${esc(r.raw)} mg/L,取位 ${esc(r.r.toFixed(1))},${esc(r.pts)} 點`:`原始 ${esc(r.raw??'缺測')}(${esc(r.q)})`}</div></div>`);
    kp.push(`<div class="kpi"><div class="meta">RPI</div><div class="v">${r.rpi?esc(r.rpi):'資料不足'}</div><div class="meta">${r.rpi?esc(r.rpi_level):(r.rpi_missing||[]).length?'缺 '+esc(r.rpi_missing.join('、')):''}</div></div>`)}
  $('status').innerHTML=`<div><span class="dot" style="background:${col}"></span><span class="big">${esc(F.site_name)} · ${LN[code]}</span>${fb?` <span class="badge">${esc(fb)}</span>`:''}</div>
    <div class="spark" aria-label="近 48 小時燈號">${sp}</div><div class="meta">近 48 小時燈號,最右為基準時間</div>
    <div class="grid">${kp.join('')||'<p class="muted">此場域沒有可顯示的指標。</p>'}</div>`;

  drawTrends();

  // 決策與通知
  const feed=[...F.decisions.filter(d=>d.time<=t).map(d=>({t:d.time,h:decItem(d)})),
    ...F.notes.filter(n=>n.time<=t).map(n=>({t:n.time,h:`<div class="item"><div class="meta">${esc(n.time)} · 通知 · ${esc(n.type)}</div><pre>${esc(n.text)}</pre></div>`}))].sort((a,b)=>a.t<b.t?1:-1);
  showList('decisions',feed.map(x=>x.h),'基準時間以前沒有決策或通知(正常時靜默)。');

  const canReport=activeMode==='upload' && P.mode===inviteMode && !!P.sampling_session;
  const pending=canReport?F.decisions.filter(d=>d.time<=t && d.kind==='control' &&
    !d.voided && d.status!=='voided' && !d.reported && !d.report?.reported && !d.trial_report).slice().reverse():[];
  showList('pendingReports',pending.map(d=>`<div class="item"><div class="meta">${esc(d.time)} · ${esc(d.id)} · ${esc(d.lid)}</div>
    <p>${esc(d.advice||'')}</p>${reportAction(d)}</div>`),activeMode==='history'?'歷史回放的待回報清單依 v7.9 第 16 節留空。':'沒有待回報的控制類決策。');
  const checks=(P.selfchecks||[]).filter(check=>check.time>=F.hours[0] && check.time<=t).slice().reverse();
  showList('selfchecks',checks.map(check=>`<details class="item"><summary>${esc(check.time)}${check.failed?' · 自檢失敗（F2）':''}</summary><pre>${esc(check.text)}</pre></details>`),
    P.selfchecks==null?'此分析版本未提供每日自檢資料。':'基準時間以前沒有每日自檢報告。');
  const paused=P.paused;
  $('pausedFunctions').innerHTML=paused?.length?`<ul>${paused.map(p=>`<li><b>${esc(p.param)}</b> · ${esc(p.functions.join('、')||'未列出相依功能')}</li>`).join('')}</ul>`:
    `<p class="muted">${paused==null?'此分析版本未提供參數狀態。':'沒有因參數待確認而暫停的功能。'}</p>`;

  // 處理任務
  const tk=F.tasks.filter(x=>x.opened<=t).slice().reverse();
  $('tasks').innerHTML=tk.map(x=>`<tr><td class="nw">${esc(x.id)}</td><td class="nw">${esc(x.opened)}</td><td>${esc(x.type)}</td><td class="nw ${x.priority==='P1'?'p1':''}">${esc(x.priority)}</td><td>${esc(x.phen)}</td><td>${esc(x.role)}<br><span class="meta">${esc(x.status_label||x.status)}</span>${samplingAction(x)}${taskActions(x)}</td></tr>`).join('');
  $('tasksEmpty').innerHTML=tk.length?'':'<p class="muted">基準時間以前沒有處理任務。</p>';

  // 資料來源
  const s=F.source;
  $('sources').innerHTML=`<table><thead><tr><th>來源</th><th>說明</th></tr></thead><tbody>
    <tr><td class="nw">本次資料檔案</td><td><b>${esc(s.name)}</b><br><span class="meta">${s.batch_id?`批號 ${esc(s.batch_id)} · `:''}${esc(s.entry||'')} · 場域判斷:${esc(s.basis||'')} · 資料期間 ${esc(s.period||'')}</span></td></tr>
    <tr><td class="nw">外部資料</td><td>${F.external.length?F.external.map(x=>esc(x.name)).join('、'):`<span class="muted">${esc(F.external_reason||'回放期間無已保存的外部資料')}</span>`}</td></tr></tbody></table>`}

function decItem(d){const v=d.verification||{};
  return `<details class="item"><summary>${esc(d.time)} · ${esc(d.lid)} · 風險 ${esc(d.risk)} · ${esc(d.status)}${d.voided?' · 已作廢':''}</summary>
  <div class="meta">決策編號 ${esc(d.id)} · 何時做 ${esc(d.when)} · 執行模式 ${esc(d.mode)} · 當時燈號 ${esc(d.light)}${d.confirm?' · 需人工確認':''}${v.result?` · 驗證 ${esc(v.result)}`:''}</div><pre>${esc(d.text)}</pre>${reportAction(d)}</details>`}
const SHOWN={};
function showList(id,items,empty){const n=SHOWN[id]||30;
  $(id).innerHTML=items.length?items.slice(0,n).join('')+(items.length>n?`<div class="item"><button type="button" data-more="${id}">顯示更多(共 ${items.length} 則)</button></div>`:''):`<p class="muted">${empty}</p>`}
document.addEventListener('click',e=>{const m=e.target.dataset&&e.target.dataset.more;if(m){SHOWN[m]=(SHOWN[m]||30)+50;render()}});

// ---- 趨勢圖(後端回傳的逐小時數值,只畫到基準時間)----
function niceTicks(lo,hi,n=5){const sp=(hi-lo)/n,p=Math.pow(10,Math.floor(Math.log10(sp))),m=sp/p,st=(m<1.5?1:m<3?2:m<7?5:10)*p;const out=[];for(let v=Math.ceil(lo/st)*st;v<=hi+1e-9;v+=st)out.push(+v.toFixed(6));return out}
function chart(c,i0,i1,standalone=false){
  const vars='--card:#fff;--grid:#d9dfe7;--muted:#515c69;--ink:#202933;--raw:#77818e;--flag:#bc3434;--s1:#2477bc;--s2:#b45c1f;--s3:#22805e';const W=760,TH=220,ML=48,MR=12,MT=12,MB=26,TC=['--s1','--s2','--s3'];
  let lo=Infinity,hi=-Infinity;c.series.forEach(s=>{for(let i=i0;i<=i1;i++)for(const v of [s.values[i],s.flagged?.[i],s.upper?.[i]])if(v!=null){lo=Math.min(lo,v);hi=Math.max(hi,v)}});
  if(lo===Infinity)return standalone?'':'<p class="muted small">此期間沒有數值。</p>';if(lo===hi){lo-=1;hi+=1}
  const pad=(hi-lo)*.08;let y0=lo-pad,y1=hi+pad;if(lo>=0&&y0<0)y0=0;
  const X=i=>ML+(i1===i0?0:(i-i0)/(i1-i0))*(W-ML-MR),Y=v=>MT+(1-(v-y0)/(y1-y0))*(TH-MT-MB),f=n=>n.toFixed(1);let g='';
  niceTicks(y0,y1).forEach(v=>{g+=`<line x1="${ML}" x2="${W-MR}" y1="${f(Y(v))}" y2="${f(Y(v))}" stroke="var(--grid)"/><text x="${ML-6}" y="${f(Y(v)+4)}" font-size="11" text-anchor="end" fill="var(--muted)">${v}</text>`});
  (c.refs||[]).filter(r=>r.v>y0&&r.v<y1).forEach(r=>{g+=`<line x1="${ML}" x2="${W-MR}" y1="${f(Y(r.v))}" y2="${f(Y(r.v))}" stroke="var(--muted)" stroke-dasharray="5 4"/><text x="${W-MR-2}" y="${f(Y(r.v)-3)}" font-size="10" text-anchor="end" fill="var(--muted)">${esc(r.label)}</text>`});
  const n=i1-i0+1,k=Math.max(1,Math.ceil(n/900));
  c.series.forEach((s,si)=>{const color=s.raw?'var(--raw)':`var(${TC[si%3]})`;let d='',pen=false,fl='';
    for(let b=i0;b<=i1;b+=k){let sum=null,cnt=0,fv=null,fi=b;for(let i=b;i<=Math.min(i1,b+k-1);i++){const v=s.values[i];if(v!=null){sum=(sum||0)+v;cnt++}const q=s.flagged?s.flagged[i]:null;if(q!=null&&fv===null){fv=q;fi=i}}
      if(cnt===0)pen=false;else{d+=`${pen?'L':'M'}${f(X(b))} ${f(Y(sum/cnt))}`;pen=true}
      if(fv!==null){const x=X(fi),y=Y(fv);fl+=`<path d="M${f(x-3)} ${f(y-3)}L${f(x+3)} ${f(y+3)}M${f(x-3)} ${f(y+3)}L${f(x+3)} ${f(y-3)}" stroke="var(--flag)" stroke-width="1.5"/>`}}
    if(s.upper) for(let i=i0;i<=i1;i++) {
      if(s.upper[i]==null) continue;
      const x=X(i),y=Y(s.upper[i]);
      fl+=`<path d="M${f(x)} ${f(y-5)}L${f(x+4)} ${f(y+3)}L${f(x-4)} ${f(y+3)}Z" fill="none" stroke="var(--flag)"/>`;
    }
    if(d && !d.includes('L')) for(const point of d.split('M').filter(Boolean)) {
      const [x,y]=point.split(' ');
      fl+=`<circle cx="${x}" cy="${y}" r="2" fill="${color}"/>`;
    }
    g+=`<path d="${d}" fill="none" stroke="${color}" stroke-width="${s.raw?1.2:2}" stroke-linejoin="round"${s.raw?' stroke-dasharray="3 2"':''}/>`+fl});
  g+=`<line x1="${ML}" x2="${W-MR}" y1="${TH-MB}" y2="${TH-MB}" stroke="var(--muted)"/>`;
  for(let j=0;j<=4;j++){const i=Math.round(i0+(i1-i0)*j/4),hs=F.hours[i]||'';g+=`<text x="${f(X(i))}" y="${TH-8}" font-size="11" text-anchor="${j===0?'start':j===4?'end':'middle'}" fill="var(--muted)">${n<=48?hs.slice(5,16).replace('-','/'):hs.slice(5,10).replace('-','/')}</text>`}
  const legend=c.series.length>1?`<div class="meta">${c.series.map((s,si)=>`<span style="color:${s.raw?'var(--raw)':`var(${TC[si%3]})`}">━</span> ${esc(s.name)}`).join(' ')}</div>`:'';
  if(standalone) {
    const title=`${c.title}${c.unit?`（${c.unit}）`:''}`;
    const labels=c.series.map((series,i)=>{
      const y=TH+14+i*15,color=series.raw?'var(--raw)':`var(${TC[i%3]})`;
      return `<line x1="${ML}" x2="${ML+16}" y1="${y-4}" y2="${y-4}" stroke="${color}"${series.raw?' stroke-dasharray="3 2"':''}/><text x="${ML+22}" y="${y}" font-size="11" fill="var(--ink)">${esc(series.name)}</text>`;
    }).join('');
    const height=TH+35+15*c.series.length;
    const heading=`<text x="${ML}" y="-8" font-size="13" fill="var(--ink)">${esc(title)} · ${esc(F.hours[i0])} 至 ${esc(F.hours[i1])}</text>`;
    return `<svg xmlns="http://www.w3.org/2000/svg" style="${vars}" viewBox="0 -22 ${W} ${height}" role="img" aria-label="${esc(title)} 趨勢圖" font-family="sans-serif"><rect y="-22" width="${W}" height="${height}" fill="white"/>${heading}${g}${labels}</svg>`;
  }
  return legend+`<svg viewBox="0 0 ${W} ${TH}" role="img" aria-label="${esc(c.title)} 趨勢圖" font-family="Noto Sans TC, Microsoft JhengHei, sans-serif">${g}</svg>`;
}
function firstHour(range) { return range==='all'?0:Math.max(0,H-Number(range)+1); }
function drawTrends(){
  const i0=firstHour($('trWin').value);
  $('trends').innerHTML=F.trends.length?F.trends.map((c,i)=>{
    const graph=chart(c,i0,H);
    const download=graph.includes('<svg')?`<button type="button" data-save-trend="${i}">下載 SVG</button>`:'';
    return `<div class="chart"><h3>${esc(c.title)}${c.unit?`(${esc(c.unit)})`:''}</h3>${graph}${download}</div>`;
  }).join('')+'<p class="meta">虛線為分級門檻，紅色叉號為被感測器規則排除的實測值，紅色三角為達量測上限，斷線為缺值。</p>':
    '<p class="muted">此場域沒有趨勢資料。</p>';
}
$('trWin').onchange=()=>F&&drawTrends();

// ---- 匯出(本次檔案,截至基準時間)----
const csv=rows=>'﻿'+rows.map(r=>r.map(v=>{const s=String(v??'');return /[",\n\r]/.test(s)?`"${s.replace(/"/g,'""')}"`:s}).join(',')).join('\r\n');
function dl(name,text,type){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}
__REPORT_EXPORT__
function exportBase(i0) {
  const ymd=timestamp=>timestamp.slice(0,10).replace(/-/g,'');
  return `${F.site}_${ymd(F.hours[i0])}-${ymd(now())}`;
}
function exportContext(i0) { return {i0,i1:H,ids:[F.site],site:F.site}; }
function previewExports() {
  const site=F.site, label=F.site_name;
  const meta=P.export_meta||{};
  const D={mode:'replay',report_mode:P.mode===inviteMode?'匯入分析（歷史資料）':P.mode===archiveMode?'正式時序資料回放':'歷史回放',
    hours:F.hours, lights:{[site]:F.lights}, fallbacks:{[site]:F.fallbacks},
    worst:{[site]:F.worst||[]}, trends:{[site]:F.trends}, retro:{[site]:F.retro||[]},
    river:{[site]:F.river}, decisions:F.decisions,tasks:F.tasks,
    sources:[{...F.source,site,source_id:site}],
    batches:F.source.batch_id?[{status:'active',source_id:site,batch_id:F.source.batch_id}]:[],
    selfchecks:P.selfchecks,paused:P.paused,export_meta:{...meta,spec_version:P.spec_version,
      item_names:meta.item_names||{},forecast:meta.forecast||{},
      sites:{[site]:{type:F.type,file:F.file,data_start:F.hours[0],data_end:F.hours.at(-1),...meta.sites?.[site]}}}};
  return makeReportExports(D,{siteName:{[site]:label},LN,esc,toCSV:csv,
    batchId:()=>P.mode===inviteMode?'upload':'replay',
    reportChart:(c,i0,i1,title)=>{
      const svg=chart(c,i0,i1,true);
      return svg?`<h3>${esc(title)}</h3>${svg}`:'';
    }});
}
function reportHTML() { return previewExports().exReport(exportContext(firstHour($('exportRange').value))); }
$('downloadReport').onclick=()=>{
  const i0=firstHour($('exportRange').value);
  dl(exportBase(i0)+'_report.html',reportHTML(),'text/html;charset=utf-8');
};
$('printReport').onclick=()=>{
  const url=URL.createObjectURL(new Blob([reportHTML()],{type:'text/html;charset=utf-8'}));
  window.open(url,'_blank','noopener');
  setTimeout(()=>URL.revokeObjectURL(url),60000);
};
$('trends').onclick=event=>{
  const button=event.target.closest('[data-save-trend]');
  if(!button || !F) return;
  const c=F.trends[Number(button.dataset.saveTrend)],i0=firstHour($('trWin').value);
  dl(`${exportBase(i0)}_${c.key}-trend.svg`,chart(c,i0,H,true),'image/svg+xml;charset=utf-8');
};
$('exBtn').onclick=()=>{if(!F){alert('請先選擇檔案');return}const t=now(),i0=firstHour($('exportRange').value),from=F.hours[i0],base=exportBase(i0);
  const sel=[...document.querySelectorAll('#exOpts input:checked')].map(x=>x.value);if(!sel.length){alert('請至少選一項');return}
  if(sel.includes('hourly'))dl(`${base}_hourly.csv`,previewExports().exHourly(exportContext(i0)),'text/csv;charset=utf-8');
  if(sel.includes('alerts'))dl(`${base}_alerts.csv`,csv([['事件編號','類型','原因','首次觸發','狀態(基準時間)'],...F.alerts.filter(a=>a.first_time.slice(0,16)>=from&&a.first_time.slice(0,16)<=t).map(a=>[a.event_id,a.type,a.reason,a.first_time,alStatusAt(a,t)])]),'text/csv;charset=utf-8');
  if(sel.includes('decisions'))dl(`${base}_decisions.csv`,csv([['決策編號','時間','動作庫編號','何時做','執行模式','風險','當時燈號','狀態','通知全文'],...F.decisions.filter(d=>d.time>=from&&d.time<=t).map(d=>[d.id,d.time,d.lid,d.when,d.mode,d.risk,d.light,d.status,d.text])]),'text/csv;charset=utf-8');
  if(sel.includes('tasks'))dl(`${base}_tasks.csv`,csv([['任務編號','開啟時間','類型','優先級','現象','派給','狀態'],...F.tasks.filter(x=>x.opened>=from&&x.opened<=t).map(x=>[x.id,x.opened,x.type,x.priority,x.phen,x.role,x.status_label||x.status])]),'text/csv;charset=utf-8');
  if(sel.includes('json'))dl(`${base}_records.json`,JSON.stringify({file:F.file,site:F.site,base_time:t,spec_version:P.spec_version,mode:P.mode,
    alerts:F.alerts.filter(a=>a.first_time.slice(0,16)>=from&&a.first_time.slice(0,16)<=t),decisions:F.decisions.filter(d=>d.time>=from&&d.time<=t),notes:F.notes.filter(n=>n.time>=from&&n.time<=t),tasks:F.tasks.filter(x=>x.opened>=from&&x.opened<=t)},null,1),'application/json')};

// ---- 主題 ----
try{const th=localStorage.getItem('preview_theme');if(th)document.documentElement.dataset.theme=th}catch(e){}
$('theme').onclick=()=>{const cur=document.documentElement.dataset.theme||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');const n=cur==='dark'?'light':'dark';document.documentElement.dataset.theme=n;try{localStorage.setItem('preview_theme',n)}catch(e){}};

function display(payload) {
  P=payload;
  const replay=P===REPLAY;
  $('resultMode').textContent=replay?'歷史回放（內嵌資料）':P.mode===inviteMode?'上傳分析（歷史資料）':P.mode===archiveMode?'正式時序資料回放':'後端分析（歷史資料）';
  $('showReplay').hidden=replay;
  const generated=P.generated_at||'';
  const stamp=replay?generated.replace('T',' ').slice(0,16):new Date(generated).toLocaleString('zh-TW',{timeZone:'Asia/Taipei'});
  $('genInfo').textContent=`分析產出 ${stamp} · 規格 ${P.spec_version||''}`;
  $('fileSel').innerHTML=P.files.map((f,i)=>`<option value="${i}">${esc(f.file)}(${esc(f.site_name)})</option>`).join('');
  if(P.files.length) pick(0);
}

const rawBase=document.querySelector('meta[name="agent-api-base"]').content.trim();
let apiBase='';
try {
  const url=new URL(rawBase);
  if(url.protocol==='https:' && !url.username && !url.password &&
     url.pathname==='/' && !url.search && !url.hash) apiBase=url.origin;
} catch {}
const apiMode='public_demo_replay';
const inviteMode='invited_upload_replay';
const archiveMode='archived_replay';
let archiveCredential='';
let activeMode=null;
let modeRevision=0;
let inviteCredential='';
let inviteMaxBytes=0;

async function inviteRequest(path, code, body) {
  const headers={Authorization:'Bearer '+code};
  if(body) headers['Content-Type']='application/json';
  const res=await fetch(apiBase+path, {method:'POST', headers, body, mode:'cors',
    credentials:'omit', cache:'no-store', redirect:'error', signal:AbortSignal.timeout(body?120000:15000)});
  if(!res.headers.get('content-type')?.includes('application/json')) throw new Error('服務無法回應，請稍後重試。');
  const result=await res.json();
  if(!res.ok) {
    const error=new Error(result.error||'服務無法回應，請稍後重試。');
    error.status=res.status;
    throw error;
  }
  return result;
}
function samplingRpiText(record) {
  if(!record?.rpi) return '';
  if(record.rpi.result==='資料不足')
    return `RPI 資料不足（${record.do_hour} 的 DO：${record.do_quality}）`;
  return `RPI ${record.rpi.display} · ${record.rpi.level}（單次採樣值，非長期平均）`;
}
function samplingAction(task) {
  if(!P.sampling_session || task.type!=='附帶採樣') return '';
  const record=task.sampling_backfill;
  const values=record?.fields;
  const detail=values?`<br><span class="meta">已試填 · ${esc(values.sampled_at.replace('T',' '))} · BOD5 ${esc(values.BOD5)} · SS ${esc(values.SS)} · 氨氮 ${esc(values.NH3N)} mg/L</span>`:'';
  const index=samplingRpiText(record);
  const indexDetail=index?`<br><span class="meta">${esc(index)}</span>`:'';
  if(!['open','awaiting_backfill','completed'].includes(task.status)) return detail+indexDetail;
  return `${detail}${indexDetail}<br><button type="button" data-sampling="${esc(task.id)}">${values?'修改試填':'試填採樣'}</button>`;
}

let samplingTask=null;
$('tasks').onclick=event=>{
  const id=event.target.closest('[data-sampling]')?.dataset.sampling;
  if(!id || !F || !P.sampling_session || !inviteCredential) return;
  samplingTask=F.tasks.find(task=>task.id===id);
  const form=$('samplingForm');
  form.reset();
  for(const [field,value] of Object.entries(samplingTask.sampling_backfill?.fields||{})) {
    form.elements.namedItem(field).value=value;
  }
  $('samplingTask').textContent=`工單 ${id}`;
  $('samplingMessage').textContent='';
  $('samplingDialog').showModal();
};
$('cancelSampling').onclick=()=>$('samplingDialog').close();
$('samplingForm').onsubmit=async event=>{
  event.preventDefault();
  const form=event.currentTarget;
  const task=samplingTask, payload=P, session=P.sampling_session;
  if(!task || !session || !inviteCredential) return;
  const fields=Object.fromEntries(new FormData(form));
  for(const field of ['BOD5','SS','NH3N']) fields[field]=Number(fields[field]);
  const button=form.querySelector('button[type="submit"]');
  button.disabled=true;
  $('samplingMessage').textContent='正在送出採樣回填。';
  try {
    const result=await inviteRequest('/api/invite/sampling',inviteCredential,
      JSON.stringify({session,task_id:task.id,fields}));
    if(P!==payload) return;
    task.sampling_backfill={fields:result.fields,rpi:result.rpi,do_hour:result.do_hour,do_quality:result.do_quality,saved_at:result.saved_at};
    if(result.status) updateTaskStatus(task,result);
    render();
    if(samplingTask===task) $('samplingMessage').textContent=['採樣回填已暫存。',samplingRpiText(result)].filter(Boolean).join(' ');
  } catch(error) {
    if(P===payload && samplingTask===task) $('samplingMessage').textContent=error.message;
  } finally {
    button.disabled=false;
  }
};


const privateTaskFields=new WeakMap();
const reportChoices={是:'照建議執行',部分:'部分執行',否:'執行其他動作',未執行:'未執行'};
const maintenanceLabels={device_id:'設備或感測器編號',clean_before:'清潔前讀值',clean_after:'清潔後讀值',
  calibration_before:'校正前讀值',calibration_after:'校正後讀值',reference_reading:'參考儀器讀值',
  parts_replaced:'是否更換零件',skipped_reason:'未執行或未取得讀值的原因'};

function taskActions(task) {
  if(!P.sampling_session || ['closed','voided'].includes(task.status)) return '';
  const complete=task.status!=='completed'?` <button type="button" data-trial="complete" data-id="${esc(task.id)}">標記試用完成</button>`:'';
  const saved=privateTaskFields.has(task)?'<span class="meta">已回填</span> ':'';
  return `<br>${saved}<button type="button" data-trial="backfill" data-id="${esc(task.id)}">工單回填</button>${complete}`;
}
function reportAction(decision) {
  if(activeMode!=='upload' || P.mode!==inviteMode || !P.sampling_session || decision.kind!=='control' || decision.voided || decision.status==='voided') return '';
  const report=decision.trial_report;
  if(report) return `<p class="meta">已試用回報 · ${esc(reportChoices[report.as_advised])} · ${esc(decision.verification?.reason)}</p>`;
  return `<button type="button" data-trial="report" data-id="${esc(decision.id)}">試用執行回報</button>`;
}
function inputField(name,label,type='text',value='',required=false) {
  return `<label for="trial-${esc(name)}">${esc(label)}</label><input id="trial-${esc(name)}" name="${esc(name)}" type="${type}" value="${esc(value)}" maxlength="300"${required?' required':''}>`;
}
function confirmation(label) {
  return `<label><input type="checkbox" name="confirmed" required> ${label}</label>`;
}
function updateTaskStatus(task,result) {
  task.status=result.status;
  task.status_label=result.status_label;
  task.verification=result.verification;
  for(const field of task.required) {
    if(Object.hasOwn(result.fields,field.k)) field.filled=true;
  }
}

let trialTarget=null;
document.addEventListener('click',event=>{
  const button=event.target.closest('[data-trial]');
  if(!button || !P.sampling_session || !inviteCredential) return;
  const {trial:op,id}=button.dataset;
  const isReport=op==='report';
  const target=(isReport?F.decisions:F.tasks).find(x=>x.id===id);
  trialTarget={op,target,payload:P};
  $('trialTitle').textContent=`${{report:'試用執行回報',backfill:'工單回填',complete:'標記試用完成'}[op]} · ${id}`;
  $('trialMessage').textContent='';
  if(isReport) {
    $('trialFields').innerHTML='<label for="trial-outcome">執行結果</label><select id="trial-outcome" name="as_advised">'+
      Object.entries(reportChoices).map(([key,label])=>`<option value="${key}">${label}</option>`).join('')+'</select>'+
      inputField('executor','回報人（測試代稱）','text','',true)+
      '<div id="trialExecution">'+inputField('executed_at','實際執行時間（台灣時間）','datetime-local','',true)+
      inputField('action_taken','實際執行內容','text',target.advice||'',true)+
      inputField('level_taken','實際使用控制級別（適用時填寫）')+confirmation('確認為實際執行時間')+'</div>';
    $('trial-outcome').onchange=event=>{
      const disabled=event.target.value==='未執行';
      $('trialExecution').hidden=disabled;
      $('trialExecution').querySelectorAll('input').forEach(input=>{input.disabled=disabled;});
    };
  } else {
    const saved=privateTaskFields.get(target)||{};
    const samplingFields=['sampled_at','BOD5','SS','NH3N'];
    const fields=target.required.filter(field=>!samplingFields.includes(field.k));
    const {device_id,parts_replaced,skipped_reason}=maintenanceLabels;
    const maintenance=target.type==='清潔與校正'?maintenanceLabels:{device_id,parts_replaced,skipped_reason};
    if(target.type==='標準更新確認' && !fields.some(field=>field.k==='reconfig_record'))
      fields.push({k:'reconfig_record',label:'重新設定的紀錄（已修正時填寫）'});
    $('trialFields').innerHTML=op==='complete'?
      inputField('completed_at','實際完成時間（台灣時間）','datetime-local','',true)+confirmation('確認為實際完成時間'):'';
    $('trialFields').innerHTML+=[...fields,...Object.entries(maintenance).map(([k,label])=>({k,label}))].map(({k,label})=>{
      const type=k==='confirm_date'?'date':['maintained_at','measured_at','confirmed_at'].includes(k)?'datetime-local':'text';
      return inputField(k,label,type,saved[k]||'');
    }).join('');
    if(target.type==='附帶採樣') $('trialFields').insertAdjacentHTML('beforeend','<p class="muted">採樣時間與檢測數值請由同一工單的「試填採樣」送出。</p>');
  }
  $('trialDialog').showModal();
});
$('closeTrial').onclick=()=>$('trialDialog').close();
$('trialForm').onsubmit=async event=>{
  event.preventDefault();
  const {op,target,payload}=trialTarget;
  const isReport=op==='report';
  const fields=Object.fromEntries(new FormData(event.currentTarget));
  const {confirmed,completed_at}=fields;
  delete fields.confirmed;
  delete fields.completed_at;
  const body={session:payload.sampling_session,fields,confirmed:confirmed==='on'};
  if(isReport) body.decision_id=target.id;
  else Object.assign(body,{task_id:target.id,op,completed_at});
  const button=event.currentTarget.querySelector('button[type="submit"]');
  button.disabled=true;
  $('trialMessage').textContent='正在送出。';
  try {
    const result=await inviteRequest('/api/invite/'+(isReport?'report':'task'),inviteCredential,JSON.stringify(body));
    if(P!==payload) return;
    if(isReport) Object.assign(target,{trial_report:result.report,status:result.status,verification:result.verification});
    else {
      privateTaskFields.set(target,result.fields);
      updateTaskStatus(target,result);
    }
    render();
    if(trialTarget?.target===target) $('trialMessage').textContent='已暫存。'+(result.verification?.reason||'');
  } catch(error) {
    if(P===payload && trialTarget?.target===target) $('trialMessage').textContent=error.message;
  } finally {
    button.disabled=false;
  }
};

function resetTrialForm() {
  $('trialDialog').close();
  $('trialFields').textContent='';
  trialTarget=null;
}
function lockUpload() {
  resetTrialForm();
  $('samplingDialog').close();
  $('samplingForm').reset();
  samplingTask=null;
  inviteCredential='';
  $('inviteCode').value='';
  $('archiveSaveCode').value='';
  $('archiveSave').checked=false;
  $('archiveSaveCode').disabled=true;
  $('inviteFile').value='';
  $('uploadAnalysis').hidden=true;
  $('verifyInvite').hidden=!inviteMaxBytes;
  if(activeMode==='upload') {
    if(P.mode===inviteMode) display(REPLAY);
    clearResult();
  }
}
function clearResult() {
  F=null;
  $('resultMode').textContent='等待匯入資料';
  $('genInfo').textContent='';
  $('fileMeta').textContent='';
  $('baseControls').disabled=true;
  $('baseDate').value='';
  $('baseDate').removeAttribute('min');
  $('baseDate').removeAttribute('max');
  $('baseHour').value='';
  $('analysisResults').hidden=true;
  $('rangeInfo').textContent='匯入成功後可選擇日期與小時。';
}
function setMode(mode) {
  if(activeMode===mode) return;
  activeMode=mode;
  modeRevision++;
  const history=mode==='history';
  $('historyPanel').hidden=!history;
  $('invitePanel').hidden=history;
  $('historyMode').setAttribute('aria-expanded',String(history));
  $('uploadMode').setAttribute('aria-expanded',String(!history));
  $('inviteMessage').textContent='';
  clearArchiveSelection();
  if(history || P.mode===archiveMode) display(REPLAY);
  lockUpload();
}
$('historyMode').onclick=()=>setMode('history');
$('uploadMode').onclick=()=>setMode('upload');

function clearArchiveSelection() {
  archiveCredential='';
  $('archiveCode').value='';
  $('archiveSource').textContent='';
  $('archivePicker').hidden=true;
  $('archiveMessage').textContent='';
}
$('archiveLogin').onsubmit=async event=>{
  event.preventDefault();
  const revision=modeRevision;
  const code=$('archiveCode').value.trim();
  clearArchiveSelection();
  const button=event.currentTarget.querySelector('button');
  button.disabled=true;
  $('archiveMessage').textContent='正在讀取資料清單。';
  try {
    const result=await inviteRequest('/api/archive/list',code);
    if(revision!==modeRevision) return;
    archiveCredential=code;
    $('archiveSource').innerHTML=result.sources.map(item=>`<option value="${esc(item.id)}">${esc(item.filename)} · ${esc(item.site)} · ${esc(item.start)} 至 ${esc(item.end)}</option>`).join('');
    $('archivePicker').hidden=!result.sources.length;
    $('archiveMessage').textContent=result.sources.length?'':'尚未保存任何有效資料。';
  } catch(error) {
    if(revision===modeRevision) $('archiveMessage').textContent=error.message;
  } finally {
    button.disabled=false;
  }
};
$('runArchive').onclick=async()=>{
  const revision=modeRevision, id=$('archiveSource').value;
  if(activeMode!=='history' || !archiveCredential || !id) return;
  $('runArchive').disabled=true;
  $('archiveMessage').textContent='正在重跑歷史分析。';
  try {
    const result=await inviteRequest('/api/archive/replay',archiveCredential,JSON.stringify({id}));
    if(revision!==modeRevision) return;
    if(result.mode!==archiveMode || result.spec_version!==REPLAY.spec_version || !result.files?.[0]?.hours?.length)
      throw new Error('正式時序資料回放格式不正確。');
    display(result);
    $('archiveMessage').textContent='已載入，可設定回放起訖日期。';
  } catch(error) {
    if(revision===modeRevision) $('archiveMessage').textContent=error.message;
  } finally {
    $('runArchive').disabled=false;
  }
};
$('archiveSave').onchange=()=>{
  const enabled=$('archiveSave').checked;
  $('archiveSaveCode').disabled=!enabled;
  $('archiveSaveCode').required=enabled;
  if(!enabled) $('archiveSaveCode').value='';
};

function inviteAvailability(message) {
  $('inviteAvailability').textContent=message;
  $('inviteAvailability').hidden=!message;
}
function configureInvite(info) {
  const sites=info?.sites;
  const enabled=Number.isSafeInteger(info?.max_bytes) && info.max_bytes>0 &&
    Array.isArray(sites) && sites.every(s=>typeof s.id==='string' && typeof s.name==='string');
  inviteMaxBytes=enabled?info.max_bytes:0;
  inviteAvailability(enabled?'':'後端尚未啟用邀請碼匯入。');
  if(!enabled) {
    lockUpload();
    return;
  }
  $('verifyInvite').hidden=!!inviteCredential;
  $('inviteSite').innerHTML='<option value="">自動判定</option>'+
    sites.map(site=>`<option value="${esc(site.id)}">${esc(site.name)}</option>`).join('');
}
function fileBase64(file) {
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(',',2)[1]);
    reader.onerror=()=>reject(new Error('無法讀取所選檔案。'));
    reader.readAsDataURL(file);
  });
}
$('verifyInvite').onsubmit=async event=>{
  event.preventDefault();
  const form=event.currentTarget;
  if(activeMode!=='upload' || !inviteMaxBytes) return;
  const revision=modeRevision;
  const code=$('inviteCode').value.trim();
  $('inviteCode').value='';
  if(!/^[A-Za-z0-9_-]{32,128}$/.test(code)) {
    $('inviteMessage').textContent='邀請碼格式不正確。';
    return;
  }
  const button=form.querySelector('button[type="submit"]');
  button.disabled=true;
  $('inviteMessage').textContent='正在驗證邀請碼。';
  try {
    const result=await inviteRequest('/api/invite/verify',code);
    if(revision!==modeRevision) return;
    if(result.authorized!==true) throw new Error('邀請碼驗證失敗。');
    inviteCredential=code;
    form.hidden=true;
    $('uploadAnalysis').hidden=false;
    $('inviteMessage').textContent='邀請碼已驗證，請選擇檔案。';
  } catch(error) {
    if(revision!==modeRevision) return;
    if(error.status===401) lockUpload();
    $('inviteMessage').textContent=error.message;
  } finally {
    button.disabled=false;
  }
};
$('uploadAnalysis').onsubmit=async event=>{
  event.preventDefault();
  const form=event.currentTarget;
  const file=$('inviteFile').files[0];
  if(activeMode!=='upload' || !inviteCredential || !file) return;
  const revision=modeRevision;
  if(!file.size || file.size>inviteMaxBytes || !/\.(csv|txt|tsv)$/i.test(file.name)) {
    $('inviteMessage').textContent='請選擇 2 MiB 以內的非空 CSV、TXT 或 TSV。';
    return;
  }
  const code=inviteCredential;
  const button=form.querySelector('button[type="submit"]');
  button.disabled=true;
  $('inviteMessage').textContent='正在上傳並分析。';
  try {
    const data=await fileBase64(file);
    if(revision!==modeRevision || inviteCredential!==code) return;
    const request={filename:file.name,site:$('inviteSite').value||null,data};
    if($('archiveSave').checked && !$('archiveSaveOption').hidden) {
      request.archive_code=$('archiveSaveCode').value.trim();
      $('archiveSaveCode').value='';
    }
    const body=JSON.stringify(request);
    const result=await inviteRequest('/api/invite/analysis',code,body);
    if(revision!==modeRevision || inviteCredential!==code) return;
    if(result.mode!==inviteMode || result.spec_version!==REPLAY.spec_version ||
       result.files?.length!==1 || !result.files[0]?.hours?.length) throw new Error('分析回應格式不正確。');
    resetTrialForm();
    $('samplingDialog').close();
    $('samplingForm').reset();
    samplingTask=null;
    display(result);
    $('inviteFile').value='';
    $('inviteMessage').textContent=result.archive_id?'已保存到正式時序儲存。可切到歷史回放查詢。':
      result.sampling_session?'分析完成。可試用工單回填及控制類決策回報。':'分析完成。可在下方查看結果。';
  } catch(error) {
    if(revision!==modeRevision) return;
    if(error.status===401) lockUpload();
    $('inviteMessage').textContent=error.message;
  } finally {
    button.disabled=false;
  }
};
$('endInvite').onclick=()=>{
  modeRevision++;
  lockUpload();
  $('inviteMessage').textContent='已結束上傳。';
};
let catalog=[];
async function getJSON(path, timeout) {
  const res=await fetch(apiBase+path, {mode:'cors', credentials:'omit', cache:'no-store',
                                     signal:AbortSignal.timeout(timeout)});
  if(!res.ok || !res.headers.get('content-type')?.includes('application/json')) {
    throw new Error('API unavailable');
  }
  return res.json();
}
function connection(state, message='') {
  $('connection').textContent=state;
  $('apiMessage').textContent=message;
}
function enableAnalysis(enabled) {
  $('apiSite').disabled=!enabled;
  $('runAnalysis').disabled=!enabled;
}
async function connect() {
  enableAnalysis(false);
  $('reconnect').hidden=true;
  inviteAvailability('正在確認匯入服務。');
  connection('後端啟動中','正在確認 API，首次啟動可能需要約一分鐘。');
  const deadline=Date.now()+95000;
  while(Date.now()<deadline) {
    try {
      const data=await getJSON('/health',Math.min(15000,deadline-Date.now()));
      if(data.status!=='ok' || data.mode!==apiMode || data.spec_version!==REPLAY.spec_version ||
         !Array.isArray(data.sites) || !data.sites.every(s=>typeof s.id==='string' && typeof s.name==='string')) {
        throw new Error('Unexpected health response');
      }
      configureInvite(data.invite_upload);
      $('archivePanel').hidden=data.private_archive!==true;
      $('archiveSaveOption').hidden=data.private_archive!==true;
      catalog=data.sites;
      $('apiSite').innerHTML=catalog.map(s=>`<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('');
      enableAnalysis(catalog.length>0);
      connection('已連結後端',catalog.length?'':'尚無核准公開的分析場域。');
      return;
    } catch {
      const remaining=deadline-Date.now();
      if(remaining>0) await new Promise(resolve=>setTimeout(resolve,Math.min(4000,remaining)));
    }
  }
  inviteAvailability('無法連到匯入服務，請重新連線。');
  connection('未連結後端','API 無法回應，目前可使用歷史回放。');
  $('reconnect').hidden=false;
}

$('runAnalysis').onclick=async()=>{
  if(activeMode!=='history') return;
  const revision=modeRevision;
  const site=$('apiSite').value;
  if(!catalog.some(s=>s.id===site)) return;
  enableAnalysis(false);
  $('apiMessage').textContent='正在取得後端對歷史資料的分析。';
  try {
    const data=await getJSON('/api/analysis/'+encodeURIComponent(site),120000);
    const f=data.files?.[0];
    if(data.mode!==apiMode || data.spec_version!==REPLAY.spec_version ||
       data.files?.length!==1 || f?.site!==site || !f.hours?.length) throw new Error('Unexpected analysis');
    if(revision===modeRevision) display(data);
    connection('已連結後端');
    enableAnalysis(true);
  } catch {
    if(revision===modeRevision) display(REPLAY);
    try {
      const health=await getJSON('/health',5000);
      if(health.status!=='ok' || health.mode!==apiMode || health.spec_version!==REPLAY.spec_version)
        throw new Error('Unexpected health response');
      connection('已連結後端','分析暫時無法取得，已返回歷史回放。');
      enableAnalysis(true);
    } catch {
      connection('未連結後端','分析服務無法回應，已返回歷史回放。');
      $('reconnect').hidden=false;
    }
  }
};
$('showReplay').onclick=()=>display(REPLAY);
$('reconnect').onclick=connect;
if(apiBase) connect();
else {
  inviteAvailability('尚無可用的匯入服務網址。');
  connection('未連結後端',rawBase?'API 網址須為 HTTPS 服務來源。':'尚未設定 API 網址。');
}
</script>
</body>
</html>
"""
