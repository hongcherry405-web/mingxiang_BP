# Render 唯讀展示部署手冊

## 系統架構

| 使用方式 | 原有流程 | 調整後流程 |
| --- | --- | --- |
| GitHub Pages 首頁 | 瀏覽器從 HTML 讀取已產出的回放資料 | 瀏覽器以 HTTPS 查詢 Render 上的公開唯讀 API。使用者可選取已核准場域，由 Python v7.9 引擎執行歷史資料分析。內嵌回放可離線使用 |
| 本機伺服器 | `python -m agent serve` → 本機設定、SQLite、時序資料與既有儀表板 | 使用原本的啟動參數、端點與 SQLite 資料，HTTP 請求依序處理，以符合 SQLite 的執行緒限制 |
| 歷史回放 | `python -m agent replay` → 本機時序儲存 → 匯出與回放頁 | 原本的命令與 `docs/replay.html` 照常可用 |

公開服務在啟動時讀取場域核准清單，核對各 CSV 檔案存在。每個場域第一次收到分析請求時，沿用原有的解析、場域歸屬與 SQLite 合併邏輯，在獨立的記憶體 SQLite 重新匯入版本庫的固定歷史 CSV。數值採用既有 `--demo-confirm` 對應的預設值確認方式，執行 v7.9 回放，並暫存結果至該程序結束。同一程序一次只重算一個場域，遇到其他正在進行的分析會回 `503`，使用者可稍後重試。

公開服務不讀取本機正式設定、時序儲存、上傳目錄、執行回報、外部資料快取或資料庫 DSN。即使重新啟動，資料來源仍是核准清單內的固定 CSV，結果仍標示為歷史資料。回放依 v7.9 第 3.4 與第 16 節使用當時已保存的觀測紀錄。展示環境沒有該紀錄，因此回傳「回放期間無已保存的外部資料」，現場 CSV 照常分析。政府 API 金鑰無須配置。

## Render 手動設定

| 欄位 | 值 |
| --- | --- |
| Name | `mingxiang-aiot-demo`，名稱須可用 |
| Source | Public Git Repository URL，`https://github.com/hongcherry405-web/mingxiang_BP` |
| Language / Runtime | Python 3.12.14，由根目錄 `.python-version` 指定 |
| Branch | `render-public-demo`，必須先將核准分支發布至公開 GitHub |
| Region | Singapore |
| Root Directory | 留空，使用版本庫根目錄 |
| Build Command | `python -m compileall -q agent && python -c "import sqlite3; import agent.public_demo"` |
| Start Command | `python -m agent serve-public` |
| Instance Type | Free |
| Health Check Path | `/health` |
| Environment Variables | `PUBLIC_DEMO_SITES` 填寫已核准公開分析結果的逗號分隔場域代碼。空白時不開放任何場域。Render 自動提供 `PORT`，預設 `10000`。其餘無必填變數 |

執行期只需 Python 標準函式庫，含 `sqlite3`。可用場域代碼為 `fishpond,sheep,ne_corner,yucheng1,yucheng_n,construction,river`。版本庫已標註這七份 CSV 為公開資料。請確認要公開哪些場域的**分析結果**後再把它們加入清單。

Render 官方文件列出 Public Git Repository URL 可選 Branch 且採手動部署，也將此選項描述為用於不屬於自己的公開版本庫。本任務按指定方式準備，該帳戶是否可用此選項仍需在建立服務時確認。 [Render Web Services](https://render.com/docs/web-services) · [手動部署](https://render.com/docs/deploys)

## API 合約

| 請求 | 成功回應 | 其他結果 |
| --- | --- | --- |
| `GET /health` | `200` JSON，含 `status: "ok"`、`mode: "public_demo_replay"`、`spec_version: "v7.9"` 與核准場域的 `sites`。沒有核准場域時仍可用健康檢查 | Render 啟動中可能先回傳平台畫面，首頁會重試 |
| `GET /api/analysis/{site}` | `200` JSON，含分析產出時間、模式、版本與單一場域的 `files` 結果。無請求主體，場域須在核准清單內 | 未核准或未知場域回 `404`，計算忙碌回 `503`，分析失敗回 `500` |
| `POST /api/invite/verify`、`POST /api/invite/analysis` | 設定邀請碼後，驗證邀請碼或執行單次檔案分析 | 未啟用回 `405`，邀請碼錯誤回 `401` |
| 其他 `POST`、`PUT`、`PATCH`、`DELETE` |  | `405`。本機寫入端點在雲端不可用 |

公開 API 唯讀回應只向 `https://hongcherry405-web.github.io` 加上 CORS 允許標頭。**任何可以存取公開網址的客戶端仍能直接查詢核准結果**，CORS 只限制瀏覽器的跨來源讀取，不提供身分驗證或授權。公開服務未掛載本機儀表板、設定檔、資料庫來源端點或設備介面。

## 審查後部署

1. 將審查通過的 `render-public-demo` 分支發布至 GitHub。維持 GitHub Pages 目前的發布來源，直到核准前端變更。
2. 在 Render 選 **New → Web Service → Public Git Repository**，填寫表格中的 URL 與分支。選 **Free**，填入已核准的場域清單，輸入健康檢查路徑，再由操作人員手動部署。
3. 以 Render 配發的 HTTPS 網址查詢 `/health`，確認 JSON、版本與場域。從兩種 Origin 驗證 CORS，並請求一個已核准場域，確認 API 回傳歷史分析。試送空的 `POST /api/upload/confirm` 應回 `405`。
4. 將實際 HTTPS 服務來源填到 `docs/index.html` 的 `<meta name="agent-api-base" content="">`。填入類似 `https://mingxiang-aiot-demo.onrender.com` 的來源，省略路徑。只改該值即可沿用既有的內嵌資料。若要重新產生首頁，確認本機回放全部是核准的公開資料後，再執行 `python -m agent preview --out docs/index.html --api-base https://實際服務.onrender.com`。
5. 審查首頁的 URL 設定變更後，依既有 Pages 發布流程更新。用既有 Pages 網址確認健康檢查、後端分析、回放切換及斷線處理。後端更新用 Render Manual Deploy。

## 免費方案與資料安全

- 約 15 分鐘無傳入流量會休眠，下一次請求喚醒約需一分鐘。平台也可能重啟服務，每個工作區每月共有 750 免費執行個小時。 [Render 免費方案](https://render.com/docs/free)
- 硬體為 512 MB RAM、0.1 CPU，限單一執行個體。低 CPU 配額可能拉長首次計算時間，實際 Render 延遲需部署後量測。另有建置分鐘與傳出頻寬額度。 [Render Compute Plans](https://render.com/docs/compute-plans) · [Render 免費方案](https://render.com/docs/free)
- 重新部署、重啟或休眠會清除執行期本機檔案；免費服務無法附加持久磁碟。版本庫中的 CSV 可隨部署重新取得。上傳檔、SQLite 或時序紀錄不能依賴這個檔案系統長期保存。本展示僅使用記憶體 SQLite 及程序內分析快取。 [Render 免費方案](https://render.com/docs/free)
- 公開展示沒有每小時資料同步與持續每日自檢排程。回放引擎的每日自檢仍依原規格對歷史資料執行。休眠及重啟無法保證正式排程持續運作。
- 公開 GitHub、Pages 和 API 的資料可被下載或轉載。既有 GitHub 檔案和內嵌回放有自己的公開範圍，清空 `PUBLIC_DEMO_SITES` 只關閉 API 的場域。企業正式資料、設定、操作紀錄、金鑰和連線字串勿放入公開資產。此階段不加入身分驗證、寫入權限、政府 API 資料同步或 SCADA／PLC 連線。

## 啟用邀請碼上傳

在 Render 的 **Environment** 新增 `UPLOAD_INVITE_CODE`，再部署包含此功能的分支或提交。用下列命令在自己的電腦產生 32 位元組的隨機碼。將輸出填入 Render，並透過私下管道發給獲邀者。

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

頁面連上新版後端後會顯示「邀請碼上傳分析」。驗證邀請碼後，選擇 CSV、TXT 或 TSV。場域可自動判定或由使用者選定。檔案上限為 2 MiB，資料期間最多 180 天，另有限制欄列總格數。資料由既有 v7.9 規則以歷史回放分析，使用展示預設值，並顯示為「上傳分析（歷史資料）」。

邀請功能預設關閉。啟用後，每次驗證與上傳都必須透過 HTTPS 傳送相同的 Bearer 邀請碼。上傳檔僅在該次請求中處理，結果直接回給該次請求，不寫入磁碟或公開快取，也未提供可分享的結果網址。瀏覽器只在頁面記憶體保存邀請碼，重新整理或按「結束上傳」後須重新驗證。邀請碼是共用憑證，無法逐人撤銷。若需撤銷，請在 Render 更換或移除該環境變數。

Render 部署新版後，仍須透過 GitHub Pages 的既有審查與發布流程更新前端。公開範例場域仍由 `PUBLIC_DEMO_SITES` 獨立管理。

### 試填附帶採樣

用邀請碼上傳三爺宮溪等河川資料，分析產生「附帶採樣」工單後，在「處理任務」按「試填採樣」。可填寫採樣時間、BOD5、SS 和氨氮，送出後會顯示已試填的數值，可在同一頁修改。公開歷史回放不提供試填入口，送出回填後，系統會用同一場域採樣當小時的有效 DO 計算單次採樣 RPI。若當小時 DO 缺測或無效，就顯示資料不足。回填不會關閉工單或替換歷史燈號。

本功能沿用既有邀請碼及 Render Free 後端。資料只暫存在該程序記憶體，最多一小時；服務重啟、暫存滿額、關閉頁面或重新匯入會使前端無法繼續使用原回填工作階段。請使用測試資料。需要留存時，可在離開前下載「完整紀錄（JSON）」。此功能不需要新增資料庫。

### 試用工單回填與執行回報

邀請碼匯入後，在「處理任務」可回填各類型工單的欄位，或填寫並確認實際完成時間。紀錄驗證類工單依既有必填欄位規則顯示待補填或完成驗證，感測驗證類只能展示進入觀察期。附帶採樣的採樣結果使用工單旁同一個「試填採樣」入口。

在「決策與通知」展開控制類決策後，可試用照建議執行、部分執行、執行其他動作及未執行回報。可驗證表單與回報狀態，歷史資料無法驗證測試回報的執行成效。請使用測試代稱，工單維護人員與回報人欄位不寫入匯出檔。這些功能不會控制設備，也不需要新增資料庫。

### 正式時序資料回放（選配 PostgreSQL）

若要讓上傳資料在 Render 重啟後仍可選取，先建立或準備一個 PostgreSQL 資料庫。若採用 Render Free PostgreSQL，資料庫建立後 30 天到期，請在到期前備份。資料庫和服務應設在同一區域，使用 Render 提供的 Internal Database URL。

1. 將 Web Service 的 **Build Command** 設為 `python -m pip install -r requirements-render.txt && python -m compileall -q agent`。啟動指令仍為 `python -m agent serve-public`。
2. 到 Web Service 的 **Environment** 同時新增 `REPLAY_ARCHIVE_DSN`（PostgreSQL 連線網址）和 `REPLAY_ARCHIVE_CODE`（與 `UPLOAD_INVITE_CODE` 不同的隨機碼，可用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 產生）。請用私下管道管理這些值。
3. 有正式設定時，將與正式分析相同的 JSON 設定放入 `REPLAY_ARCHIVE_CONFIG`。未提供時採用服務本機設定或未逐項確認的預設，依既有規則暫停依賴未確認參數的功能。部署後可在 `/health` 檢查 `private_archive: true`。
4. 在「匯入資料」驗證原本的邀請碼，選檔並勾選「將此檔案保存至正式時序儲存」，填入正式資料存取碼。只有具備明確場域與通過分析驗收的逐時資料會保存。
5. 到「歷史回放」，輸入正式資料存取碼，選取一筆有效來源，再設定起訖日期。後端會從該來源的第一個小時起計算，首頁將畫面與匯出限制在所選區間。回放不建立試用回填工作階段。

資料庫會保留已驗證且已歸屬場域的逐時資料。線上目前按單筆來源回放；若管理者要讓資料退出回放清單，可在資料庫將對應來源的 `agent_replay_sources.active` 設為 `false`。具存取碼的使用者可讀取此服務的有效來源，清單顯示最新 200 筆。回放不抓取即時外部觀測，這個部署未提供已保存的外部測站資料。未設定 PostgreSQL 時，原有內嵌回放與試用匯入仍可使用。
