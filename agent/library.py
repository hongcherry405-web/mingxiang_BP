"""第 9 節動作庫。動作庫以外的動作一律不得提出(原則 8;10.7 規則 1)。

kind:control(設備動作)或 reminder(管理提醒,不控制設備)。
device:動作作用的設備類別;設備狀態對照表未填前不指定級別。
"""

LIB = {
    # ---- 9.3 羊舍 ----
    "SH-01": dict(site="sheep", goal=("primary", "降低熱緊迫"), kind="control", device="風扇",
                  action="開風扇或增加風扇", levels=["國外", "台灣研究"],
                  basis="推廣資料建議安裝風扇或機械通風維持氣流;畜產試驗所建議羊舍風速 2 公尺/秒"),
    "SH-02": dict(site="sheep", goal=("primary", "降低熱緊迫"), kind="control", device="帆布與通風口",
                  action="開帆布與通風口", levels=["國外"], basis="用風扇或打開門與通風口增加空氣流動"),
    "SH-03": dict(site="sheep", goal=("primary", "降低熱緊迫"), kind="control", device="南遮陽",
                  action="遮陽(南遮陽張)", levels=["國外"], basis="遮陽是熱緊迫防治基本做法"),
    "SH-04": dict(site="sheep", goal=("primary", "降低熱緊迫"), kind="control", device="噴霧或灑水設備",
                  action="噴霧或灑水降溫,同時監控濕度", levels=["國外", "台灣研究"],
                  basis="可在最熱時段使用但須避免過度潮濕;乳羊場噴霧後 32°C 降到 31°C"),
    "SH-05": dict(site="sheep", goal=("primary", "降低熱緊迫"), kind="reminder", device="管理",
                  action="提供清涼乾淨飲水;餵食改涼爽時段;最熱時段避免操作與移動動物;延後剪毛",
                  levels=["國外"], basis="推廣資料建議"),
    "SH-06": dict(site="sheep", goal=("primary", "降低熱緊迫"), kind="rule", device="排序規則",
                  action="兩區同時達中度以上時優先處理仔羊區", levels=["資料"],
                  basis="仔羊區平均 THI 較高,非文獻結論"),
    "SH-07": dict(site="sheep", goal=("secondary", "維持空氣品質"), kind="control", device="風扇",
                  action="加強通風", levels=["國外"], basis="通風可控制氨與濕氣"),
    "SH-08": dict(site="sheep", goal=("secondary", "維持空氣品質"), kind="reminder", device="管理",
                  action="清糞並保持墊料乾燥、改善排水", levels=["國外"], basis="良好排水延長墊料使用並降低氨與病原"),
    "SH-09": dict(site="sheep", goal=("secondary", "維持空氣品質"), kind="reminder", device="管理",
                  action="降低飼養密度", levels=["國外"], basis="降低密度可降低通風需求"),
    "SH-10": dict(site="sheep", goal=("optional", "維持乾燥"), kind="reminder", device="管理",
                  action="通風、檢查排水", levels=["國外"], basis="過多水分促進感染擴散", optional=True),
    # ---- 9.4 魚塭 ----
    "FP-01": dict(site="fishpond", goal=("primary", "避免低溶氧"), kind="control", device="曝氣設備",
                  action="啟動緊急曝氣", levels=["國外"],
                  basis="低溶氧致死時最重要的是打開曝氣機;DO 低於 4 mg/L 建議緊急曝氣;魚種已填時依 5.4.2"),
    "FP-02": dict(site="fishpond", goal=("primary", "避免低溶氧"), kind="reminder", device="投餵",
                  action="停止或減少投餵", levels=["國外"], basis="魚隻缺氧時停止投餵;高溫時減少投餵降低需氧"),
    "FP-03": dict(site="fishpond", goal=("primary", "避免低溶氧"), kind="reminder", device="管理",
                  action="夜間加密監測,並預測天亮前是否低於門檻", levels=["國外", "資料"],
                  basis="商業養殖場夜間每 2 小時監測;預測天亮前低於門檻即曝氣;回測見 7.2"),
    "FP-04": dict(site="fishpond", goal=("primary", "避免低溶氧(預警)"), kind="reminder", device="管理",
                  action="連續陰天或暴雨後提高夜間監測並備妥曝氣", levels=["國外", "設計", "官方"],
                  basis="兩三天陰天可能造成隔天缺氧;暴雨門檻沿用氣象署大雨定義"),
    "FP-05": dict(site="fishpond", goal=("optional", "避免低溶氧"), kind="reminder", device="管理",
                  action="水位偏低時提醒補水並降低投餵", levels=["國外"], basis="水位下降使魚群擁擠並增加缺氧風險",
                  optional=True),
    "FP-06": dict(site="fishpond", goal=("primary", "曝氣風險提示"), kind="reminder", device="曝氣設備",
                  action="分層池塘不得突然啟動深層擴散器,需先確認曝氣方式", levels=["國外"],
                  basis="缺氧底層水被攪上來可能惡化緊急狀況"),
    "FP-07": dict(site="fishpond", goal=("secondary", "監測資料準確且完整"), kind="task", device="DO 探頭",
                  action="派處理任務清潔探頭、校正、更換探頭;以校正過的手持儀現場比對", levels=["國外"],
                  basis="USGS 與 NETLAKE 監測指南",
                  indicator="R2、R3、R5、R7 旗標;缺資料由 F1 處理(14.1、13.1 資料中斷任務),不屬本條(v7.6)"),
    "FP-08": dict(site="fishpond", goal=("primary", "魚種水溫風險提醒"), kind="reminder", device="管理",
                  action="水溫跌破該魚種攝食停頓線或進入死亡風險區時提醒", levels=["台灣研究", "業界"],
                  basis="5.4.2 各魚種來源;只提醒,不控制設備", optional=True),
    # ---- 9.5 工地 ----
    "CS-01": dict(site="construction", goal=("primary", "降低工人熱危害"), kind="reminder", device="管理",
                  action="風扇或細水霧降溫、遮陽休息處、充足飲水", levels=["官方"], basis="勞動部建議雇主採取"),
    "CS-02": dict(site="construction", goal=("primary", "降低工人熱危害"), kind="reminder", device="管理",
                  action="重體力作業移到清晨或傍晚,避開上午 11 點至下午 3 點", levels=["官方"],
                  basis="勞動部職安快訊建議,非強制", window="11:00-15:00"),
    "CS-03": dict(site="construction", goal=("primary", "降低工人熱危害"), kind="reminder", device="管理",
                  action="出現疑似熱疾病徵兆時離開高溫環境、降溫、補充飲料;高風險勞工健康管理",
                  levels=["官方"], basis="勞動部;Agent 無法偵測人員狀態,只能提醒"),
    "CS-04": dict(site="construction", goal=("primary", "降低工人熱危害"), kind="reminder", device="管理",
                  action="第 3 級兩人一組互相留意;第 4 級現場降溫、休息區、減少重體力活動",
                  levels=["官方"], basis="高雄市政府對自己員工的規範,非通用法規,僅供參考"),
    "CS-05": dict(site="construction", goal=("secondary", "噪音超標提醒"), kind="reminder", device="管理",
                  action="選用低噪音機具、定期維護、高噪音設備加防音罩", levels=["官方"], basis="噪音防制指引"),
    "CS-06": dict(site="construction", goal=("secondary", "噪音超標提醒"), kind="reminder", device="管理",
                  action="調整施工組合與作業內容並記錄噪音量;加裝隔音設施", levels=["官方"],
                  basis="公共工程空氣污染及噪音防制管理要點"),
    "CS-07": dict(site="construction", goal=("optional", "揚塵與 PM"), kind="reminder", device="管理",
                  action="裸露區覆蓋防塵布或鋪設;地表壓實並每日至少灑水兩次", levels=["官方"],
                  basis="營建工程空氣污染防制設施管理辦法第 9 條", optional=True),
    "CS-08": dict(site="construction", goal=("optional", "揚塵與 PM"), kind="reminder", device="管理",
                  action="加強工地灑水", levels=["官方"], basis="環保局空品惡化應變措施", optional=True),
    # ---- 9.6 空品站 ----
    "AQ-01": dict(site="airquality", goal=("primary", "PM2.5、PM10 超標提醒"), kind="reminder", device="管理",
                  action="出現眼痛咳嗽喉嚨痛時減少戶外活動,避免劇烈運動,敏感族群外出戴口罩",
                  levels=["官方"], basis="環境部活動建議"),
    "AQ-02": dict(site="airquality", goal=("primary", "PM2.5、PM10 超標提醒"), kind="reminder", device="管理",
                  action="減少體力消耗與戶外活動,敏感族群留室內,必要外出戴口罩", levels=["官方"],
                  basis="環境部活動建議"),
    "AQ-03": dict(site="airquality", goal=("primary", "PM2.5、PM10 超標提醒"), kind="reminder", device="管理",
                  action="室內開啟空氣清淨機", levels=["官方"], basis="國民健康署"),
    "AQ-04": dict(site="airquality", goal=("secondary", "維持資料可用率"), kind="task", device="通訊與電源",
                  action="PM2.5、PM10 兩項都因樣本不足而無法分級時,列出兩窗有效筆數並開檢查處理任務",
                  levels=["官方", "設計"],
                  basis="即時 AQI 需前 12 小時 6 筆、前 4 小時 2 筆有效【官方】;兩項皆不足才開任務【設計】",
                  indicator="PM2.5、PM10 各自於前 12 小時及前 4 小時的有效筆數(v7.5)"),
    # ---- 9.7 河川 ----
    "RV-01": dict(site="river", goal=("primary", "DO 與 pH 偏離提醒"), kind="reminder", device="管理",
                  action="發出提醒;以校正過的手持儀現場比對", levels=["官方", "國外", "資料"],
                  basis="分數帶與 2017 版附表一;現場比對做法"),
    "RV-02": dict(site="river", goal=("secondary", "監測資料準確且完整"), kind="task", device="水質探頭",
                  action="清潔感測器、校正、巡檢、必要時送回原廠", levels=["國外"], basis="USGS 與 NETLAKE 指南"),
    "RV-03": dict(site="river", goal=("secondary", "監測資料準確且完整"), kind="task", device="水溫探頭",
                  action="開現場確認任務:確認探頭是否浸沒、是否受日照直射或外殼受熱、是否露出水面;拍照記錄",
                  levels=["設計", "資料"], basis="冬季河水數小時內自然升溫 14 至 15°C 不合理"),
    "RV-04": dict(site="river", goal=("secondary", "監測資料準確且完整"), kind="task", device="採樣",
                  action="同一趟現場取水樣送驗 BOD5、SS、氨氮;記錄手持儀 DO 與 pH 讀值", levels=["設計"],
                  basis="USGS 報告:現場儀器值應以採樣與實驗室分析佐證"),
    "RV-05": dict(site="river", goal=("secondary", "監測資料準確且完整"), kind="task", device="採樣",
                  action="獨立 DO 或 pH 偏離則採樣任務(預設關閉)", levels=["設計"],
                  basis="不設冷卻期時 121 天中有 106 天會觸發", optional=True),
}

SITE_TYPE_PREFIX = {"sheep": "SH", "fishpond": "FP", "construction": "CS", "airquality": "AQ", "river": "RV"}

# 9.2 各場域目標
GOALS = {
    "sheep": {"primary": "降低熱緊迫", "secondary": "維持空氣品質"},
    "fishpond": {"primary": "避免低溶氧", "secondary": "監測資料準確且完整"},
    "construction": {"primary": "降低工人熱危害", "secondary": "噪音超標提醒(只輸出疑似)"},
    "airquality": {"primary": "PM2.5、PM10 超標提醒", "secondary": "維持資料可用率"},
    "river": {"primary": "DO 與 pH 偏離提醒", "secondary": "監測資料準確且完整"},
}


def exists(library_id):
    return library_id in LIB


def get(library_id):
    if library_id not in LIB:
        raise KeyError(f"{library_id} 不在第 9 節動作庫,依原則 8 不得提出")
    return LIB[library_id]
