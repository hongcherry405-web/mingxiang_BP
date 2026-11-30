"""本機與線上儀表板共用的 v7.9 報告與逐小時匯出。"""

REPORT_EXPORT_JS = r"""
function makeReportExports(D, {siteName,LN,esc,reportChart,batchId,toCSV}) {
const EM=D.export_meta||{sites:{},item_names:{},forecast:{}};
function itemKeys(id){const out=[];(D.trends[id]||[]).forEach(c=>c.series.forEach(s=>{if(!s.raw)out.push(s)}));return out}
function exHourly(r){const keys=[];r.ids.forEach(id=>itemKeys(id).forEach(s=>{const k=(D.trends[id].find(c=>c.series.includes(s)).title)+'|'+s.name;if(!keys.includes(k))keys.push(k)}));
const head=['時間','場域代碼','場域','燈號','決定燈號的單項'];keys.forEach(k=>{const[t,n]=k.split('|');const nm=n===t?n:`${t} ${n}`;head.push(nm+'(分級讀值)',nm+'(被旗標排除的實測值)',nm+'(達量測上限)')});head.push('Fallback');const rows=[head];
r.ids.forEach(id=>{const cs=D.trends[id]||[];for(let i=r.i0;i<=r.i1;i++){const c=D.lights[id][i];if(c===5)continue;const w=(D.worst[id]||[])[i];
const row=[D.hours[i],id,siteName[id],LN[c],w?(EM.item_names[w]||w):''];keys.forEach(k=>{const[t,n]=k.split('|');const ch=cs.find(x=>x.title===t);const s=ch&&ch.series.find(x=>!x.raw&&x.name===n);row.push(s?.values[i],s?.flagged?.[i],s?.upper?.[i])});
row.push(D.fallbacks[id][i]||'');rows.push(row)}});return toCSV(rows)}
function exReport(r){const now=D.hours[r.i1],from=D.hours[r.i0],e=esc;let body='';const day=D.hours[Math.max(r.i0,r.i1-23)];
const typeOf=id=>(EM.sites[id]||{}).type;
// 現在
body+='<h2>1 現在發生什麼事</h2><table><thead><tr><th>場域</th><th>燈號</th><th>決定燈號的單項</th><th>各主指標數值</th></tr></thead><tbody>';
r.ids.forEach(id=>{const c=D.lights[id][r.i1],w=(D.worst[id]||[])[r.i1];const vals=itemKeys(id).map(s=>{const v=s.values[r.i1],q=s.flagged?s.flagged[r.i1]:null;const ch=D.trends[id].find(x=>x.series.includes(s));const nm=s.name===ch.title?s.name:`${ch.title} ${s.name}`;return `${e(nm)}:${v==null?(q!=null?`被旗標排除(實測 ${q})`:'缺值'):v}${ch.unit&&v!=null?' '+e(ch.unit):''}`}).join('<br>');
body+=`<tr><td>${e(siteName[id])}</td><td><span class="dot l${c}"></span>${e(LN[c])}${D.fallbacks[id][r.i1]?` <span class="badge">${e(D.fallbacks[id][r.i1])}</span>`:''}</td><td>${w?e(EM.item_names[w]||w):'—'}</td><td>${vals||'—'}</td></tr>`});
body+='</tbody></table><p class="note">燈號只對應規格既有等級(5.6);空品為依環境部即時 AQI 算法換算的參考等級,不是該地的官方 AQI。被感測器規則排除或缺值的單項不參與燈號。</p>';
// 接下來
body+='<h2>2 接下來可能發生什麼事</h2><ul>';const types=[...new Set(r.ids.map(typeOf))];
types.forEach(t=>{body+=`<li><b>${e(r.ids.filter(id=>typeOf(id)===t).map(id=>siteName[id]).join('、'))}</b>:${e(EM.forecast[t]||'無預測規則')}</li>`});
const fc=D.decisions.filter(d=>d.time>=day&&d.time<=now&&r.ids.includes(d.site)&&d.lid==='FP-03');
body+='</ul>'+(fc.length?`<p>近 24 小時夜間溶氧預測提醒 ${fc.length} 則,最近一則:</p><pre>${e(fc[fc.length-1].text)}</pre>`:'');
// 行動
const acts=D.decisions.filter(d=>d.time>=day&&d.time<=now&&r.ids.includes(d.site));const rk={'高':0,'中':1,'低':2};acts.sort((a,b)=>(rk[a.risk]??3)-(rk[b.risk]??3)||(a.time<b.time?1:-1));
body+=`<h2>3 現在應採取什麼行動</h2><p>近 24 小時(${e(day)} 至 ${e(now)})的建議,依風險排序。Agent 只提出建議,執行由現場人員決定(原則 2)。</p>`;
body+=acts.length?acts.slice(0,30).map(d=>`<div class="card"><div class="meta">${e(d.time)} · ${e(siteName[d.site])} · ${e(d.lid)} · 風險${e(d.risk)} · ${e(d.mode)}</div><pre>${e(d.text)}</pre></div>`).join('')+(acts.length>30?`<p class="note">另有 ${acts.length-30} 則,完整清單見決策 CSV。</p>`:''):'<p>近 24 小時沒有建議動作(正常時靜默,原則 5)。</p>';
const tk=D.tasks.filter(t=>t.opened>=day&&t.opened<=now&&r.ids.includes(t.site));
if(tk.length)body+='<h3>近 24 小時開啟的處理任務</h3><table><thead><tr><th>任務</th><th>場域</th><th>類型</th><th>優先級</th><th>現象</th></tr></thead><tbody>'+tk.map(t=>`<tr><td>${e(t.id)}<br><span class="note">${e(t.opened)}</span></td><td>${e(siteName[t.site])}</td><td>${e(t.type)}</td><td>${e(t.priority)}</td><td>${e(t.phen)}</td></tr>`).join('')+'</tbody></table>';
// 趨勢圖
body+=`<h2>4 趨勢圖(${e(from)} 至 ${e(now)})</h2>`;
r.ids.forEach(id=>(D.trends[id]||[]).forEach(c=>{const svg=reportChart(c,r.i0,r.i1,`${siteName[id]} · ${c.title}${c.unit?'('+c.unit+')':''}`);if(svg)body+=`<div class="chart">${svg}<div class="legend">${c.series.map(s=>`${s.raw?'灰色虛線':'實線'}:${e(s.name)}`).join(';')};虛線為既有分級門檻;叉號為被旗標排除的實測值</div></div>`}));
// 資料品質
body+='<h2>5 資料品質</h2><table><thead><tr><th>場域</th><th>來源檔案</th><th>資料期間</th><th>應有/實有小時(報告期間)</th><th>被旗標排除的小時</th><th>重複/衝突/格式錯誤</th></tr></thead><tbody>';
r.ids.forEach(id=>{const m=EM.sites[id]||{},L=D.lights[id];let exp=0,act=0;for(let i=r.i0;i<=r.i1;i++){if(L[i]===5)continue;exp++;if(L[i]!==6)act++}
let fl=0;for(let i=r.i0;i<=r.i1;i++)if(itemKeys(id).some(s=>s.flagged&&s.flagged[i]!=null))fl++;
body+=`<tr><td>${e(siteName[id])}</td><td>${e(m.file||'')}</td><td>${e(m.data_start||'')} 至 ${e(m.data_end||'')}</td><td>${exp} / ${act}</td><td>${fl}</td><td>${e(m.duplicate_hours??'')} / ${e(m.conflict_cells??'')} / ${e(m.format_error_rows??'')}</td></tr>`});
body+='</tbody></table><p class="note">缺小時不補值(3.3);同一小時多列時,數值相同採一筆、不同視為缺值(3.3);被硬旗標(R1 至 R5)的值不進入判斷(第 4 節)。</p>';
const rs=[];r.ids.forEach(id=>((D.retro||{})[id]||[]).forEach(x=>{if(x.trig<=now&&x.to>=from&&x.from<=now)rs.push({id,...x})}));
body+=rs.length?'<h3>R3 事後判定疑似停擺的時段</h3><table><thead><tr><th>場域</th><th>欄位</th><th>時段</th><th>小時</th><th>R3 觸發時間</th></tr></thead><tbody>'+rs.map(x=>`<tr><td>${e(siteName[x.id])}</td><td>${e(x.field)}</td><td>${e(x.from)} 至 ${e(x.to)}</td><td>${x.hours}</td><td>${e(x.trig)}</td></tr>`).join('')+'</tbody></table><p class="note">R3 觸發後,前 flat_hours 小時事後標記為疑似停擺,不納入歷史基準樣本;當時的燈號、告警與決策不改寫(第 4 節 R3)。</p>':'<p class="note">報告期間沒有 R3 事後判定疑似停擺的時段。</p>';
r.ids.filter(id=>typeOf(id)==='river').forEach(id=>{const RV=(D.river||{})[id]||[],rows=[];for(let i=r.i0;i<=r.i1;i++)rows.push([i,RV[i]]);
const valid=rows.filter(([,x])=>x&&x.pts!=null),n=valid.length,cur=RV[r.i1];
body+=`<h2>河川 ${e(siteName[id])}:DO 預警與 RPI(5.5.2、5.5.3)</h2><p>目前時刻 ${e(now)}。DO 預警:${cur?(cur.q==='有效'?`原始值 ${cur.raw} mg/L,取位值 ${cur.r.toFixed(1)},${cur.pts} 點,${e(cur.light)}`:`原始值 ${cur.raw??'缺測'}(${e(cur.q)}),無法判斷`):'無資料'}。RPI:${cur&&cur.rpi?`${e(cur.rpi)}(${e(cur.rpi_level)})`:`資料不足${cur&&cur.rpi_missing.length?`,缺 ${e(cur.rpi_missing.join('、'))}`:''}`}。兩者以相同評估時點為準,分開呈現。</p>`;
body+='<table><thead><tr><th>DO 點數帶</th><th>有效時數</th><th>比例</th></tr></thead><tbody>'+[1,3,6,10].map(b=>{const c=valid.filter(([,x])=>x.pts===b).length;return `<tr><td>${b} 點</td><td>${c}</td><td>${n?(c/n*100).toFixed(1)+'%':'—'}</td></tr>`}).join('')+`</tbody></table><p class="note">DO 有效小時 ${n};統計期間 ${e(from)} 至 ${e(now)}。</p>`;
const ev=[];let cv=null;rows.forEach(([i,x])=>{if(x&&x.pts===10){if(!cv){cv={a:i,b:i,h:0};ev.push(cv)}cv.b=i;cv.h++}else cv=null});
ev.forEach(x=>x.note=(x.a===r.i0||x.b===r.i1)?'完整起訖時間不明':'');
body+='<h3>低溶氧事件(取位後 DO 低於 2.0;遇缺值或被硬旗標排除的小時即中斷)</h3>'+(ev.length?`<p>共 ${ev.length} 件,合計 ${ev.reduce((a,x)=>a+x.h,0)} 小時,最長 ${Math.max(...ev.map(x=>x.h))} 小時。</p><table><thead><tr><th>開始</th><th>結束</th><th>小時</th><th>註記</th></tr></thead><tbody>${ev.map(x=>`<tr><td>${e(D.hours[x.a])}</td><td>${e(D.hours[x.b])}</td><td>${x.h}</td><td>${e(x.note)}</td></tr>`).join('')}</tbody></table>`:'<p>報告期間沒有低溶氧事件。</p>');
const days={};rows.forEach(([i,x])=>{if(!x||x.ph==null)return;const d=D.hours[i].slice(0,10);const o=days[d]||(days[d]={min:x.ph,mi:i,max:x.ph,ma:i,h:0});o.h++;if(x.ph<o.min){o.min=x.ph;o.mi=i}if(x.ph>o.max){o.max=x.ph;o.ma=i}});
const dk=Object.keys(days).sort();
body+='<h3>每日 pH 範圍(有效小時)</h3>'+(dk.length?'<table><thead><tr><th>日期</th><th>最低</th><th>時間</th><th>最高</th><th>時間</th><th>有效小時</th></tr></thead><tbody>'+dk.map(d=>{const o=days[d];return `<tr><td>${d}</td><td>${o.min}</td><td>${e(D.hours[o.mi].slice(11))}</td><td>${o.max}</td><td>${e(D.hours[o.ma].slice(11))}</td><td>${o.h}</td></tr>`}).join('')+'</tbody></table><p class="note">每日 pH 範圍只作摘要,不參與分級(5.5.2)。</p>':'<p>報告期間沒有有效的 pH 讀值。</p>')});
// 單次採樣獨立呈現，不覆蓋原時序。
const sampling=D.tasks.filter(t=>r.ids.includes(t.site)&&t.opened<=now&&
  t.sampling_backfill?.fields?.sampled_at?.replace('T',' ')>=from&&
  t.sampling_backfill.fields.sampled_at.replace('T',' ')<=now);
if(sampling.length)body+='<h3>單次採樣 RPI</h3><ul>'+sampling.map(t=>{
  const b=t.sampling_backfill;
  return `<li>${e(b.fields.sampled_at.replace('T',' '))} · ${e(b.rpi?.text||'資料不足')} ${b.rpi?.result==='資料不足'?e(b.do_quality||''):''}</li>`;
}).join('')+'</ul>';
// 方法與限制
const pend=EM.params_pending,ad=EM.params_adopted_default;
body+=`<h2>6 分析方法與設定</h2><ul><li>方法規格:銘祥 AIoT 決策 Agent 製作流程與方法 ${e(EM.spec_version)}。所有判斷、等級與決策由程式依規格計算,語言模型不參與(原則 14)。</li>
<li>執行模式:${e(D.report_mode||"")}${D.report_mode?" · ":""}${D.mode==='replay'?'回放(只用當下以前的資料,不使用即時外部資料,不改動任何設備,第 16 節)':'live'};資料來源 ${e((D.sources||[]).filter(x=>x.site&&r.ids.includes(x.site)).map(x=>`${x.name}(${x.entry})`).join('、')||'未附資料來源登錄表')};有效上傳批次 ${e((D.batches||[]).filter(b=>b.status==='active'&&(D.sources||[]).some(x=>x.source_id===b.source_id&&r.ids.includes(x.site))).map(b=>b.batch_id).join('、')||'無')}。</li>
<li>數值型預設值:使用者確認 ${e(EM.params_set)} 項、採用預設 ${e(ad)} 項、尚未確認 ${e(pend)} 項${EM.demo_confirm?';本次以示範方式採用全部預設值,未經使用者逐項確認(11.4)':''}${pend?';未確認的參數相關判斷輸出「數值尚未確認」':''}。</li>
<li>批號 ${e(batchId())};報告期間 ${e(from)} 至 ${e(now)};「現在」為報告期間的最後一個小時。</li></ul>
<h2>7 資料限制</h2><ul><li>${D.mode==='replay'?'回放只展示流程,不證明準確度;回放中外部資料不可用,成效驗證一律為無法驗證(第 17 節第 9 項)。':'外部資料需金鑰與場域座標,未設定時相關證據標「不可用」(3.4)。'}</li>
<li>趨勢預測的點預測在所有場域都輸給「維持現值」,所以不輸出預測數值;回測數字是這份資料上的表現,不是對未來的保證(第 17 節第 15、16 項)。</li>
<li>感測器異常占比描述過去被旗標的比例,不是故障機率(7.5)。</li>
<li>企業端資料(設備狀態對照表、成本、SCADA 介面等)未填時,決策一律為僅通知、幅度留空、成本不顯示(第 17 節第 28 項)。</li></ul>
<h2>8 主要來源</h2><ul><li>環境部空氣品質指標(即時 AQI 算法與 114 年分段):https://airtw.moenv.gov.tw/CHT/Information/Standard/AirQualityIndicatorNew.aspx</li><li>其餘門檻與來源等級見規格第 0 節與第 18 節;每則通知末段列出該則用到的來源等級。</li></ul>`;
if(D.selfchecks){
  const checks=D.selfchecks.filter(s=>s.time>=from&&s.time<=now);
  body+='<h2>每日自檢</h2>'+(checks.length?checks.map(s=>`<details><summary>${e(s.time)}${s.failed?' · 自檢失敗（F2）':''}</summary><pre>${e(s.text)}</pre></details>`).join(''):'<p>報告期間內沒有每日自檢報告。</p>');
}
if(D.paused)body+='<h3>因參數待確認而暫停的功能</h3>'+(D.paused.length?'<ul>'+D.paused.map(p=>`<li>${e(p.param)} · ${e(p.functions.join('、'))}</li>`).join('')+'</ul>':'<p>沒有因參數待確認而暫停的功能。</p>');
const title=`${r.site?siteName[r.site]:'全部場域'} 決策分析報告`;
return `<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${e(title)}</title><style>
body{margin:0;background:#fff;color:#1b2430;font:14px/1.6 "Noto Sans TC","Microsoft JhengHei",sans-serif}main{max-width:900px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 8px;padding-bottom:4px;border-bottom:2px solid #e2e6eb}h3{font-size:15px;margin:16px 0 6px}
.sub{color:#5b6675;margin:0 0 8px}table{width:100%;border-collapse:collapse;font-size:13px;margin:6px 0}th,td{border:1px solid #e2e6eb;padding:5px 7px;text-align:left;vertical-align:top}th{background:#f6f7f9}
pre{white-space:pre-wrap;word-break:break-word;margin:4px 0;font-family:inherit;font-size:13px;line-height:1.55}.card{border:1px solid #e2e6eb;border-radius:8px;padding:8px 10px;margin:6px 0;break-inside:avoid}
.meta,.note,.legend{color:#5b6675;font-size:12px}.chart{margin:10px 0;break-inside:avoid}.chart svg{width:100%;height:auto}.badge{background:#e2e6eb;border-radius:8px;padding:0 6px;font-size:12px}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:5px;background:#8b94a1}.l0,.l7{background:#2e9e5b}.l1,.l8{background:#d8a400}.l2,.l9{background:#e0702a}.l3,.l10{background:#c9342f}.l11{background:#8e44ad}.l12{background:#7e1f2f}
.bar{display:flex;gap:8px;margin:12px 0}.bar button{font:inherit;padding:6px 12px;border:1px solid #c5ccd4;border-radius:6px;background:#f6f7f9;cursor:pointer}
@media print{.bar{display:none}main{padding:0}h2{break-after:avoid}}</style></head><body><main>
<div class="bar"><button onclick="print()">列印或另存 PDF</button></div>
<h1>${e(title)}</h1><p class="sub">資料截至 ${e(now)}(報告期間 ${e(from)} 起)· 批號 ${e(batchId())} · 規格 ${e(EM.spec_version)} · 產生時間 ${e(new Date().toLocaleString('zh-TW',{hour12:false,timeZone:'Asia/Taipei'}))}</p>
${D.mode==='replay'?'<p class="note">回放示範:所有輸出依第 16 節回放規則產生。</p>':''}${body}</main></body></html>`}
return {exHourly,exReport};
}
"""
