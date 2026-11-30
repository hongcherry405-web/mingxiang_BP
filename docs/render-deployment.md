# Render 部署手冊

GitHub Pages 連到 Render 的 Python API，提供邀請碼匯入分析與正式時序資料回放。歷史回放使用 PostgreSQL 中已匯入、仍有效且已歸屬場域的來源，由 v7.9 引擎逐小時分析，畫面和匯出可限制在所選期間。原 replay.html 會導向首頁。

本機的 serve 與 replay 指令使用既有本機 SQLite 資料與設定。Render 不抓取即時外部觀測資料，回放沿用既有缺項規則。

## Render 手動設定

| 欄位 | 值 |
| --- | --- |
| Name | `mingxiang-aiot-demo`，名稱須可用 |
| Source | Public Git Repository URL，`https://github.com/hongcherry405-web/mingxiang_BP` |
| Language / Runtime | Python 3.12.14，由根目錄 `.python-version` 指定 |
| Branch | `main`，先合併審查通過的更新 |
| Region | Singapore |
| Root Directory | 留空，使用版本庫根目錄 |
| Build Command | `python -m pip install -r requirements-render.txt && python -m compileall -q agent` |
| Start Command | `python -m agent serve-public` |
| Instance Type | Free |
| Health Check Path | `/health` |
| Environment Variables | `UPLOAD_INVITE_CODE` 啟用匯入。`REPLAY_ARCHIVE_DSN` 與 `REPLAY_ARCHIVE_CODE` 啟用歷史回放。Render 提供 `PORT` |


Render 官方文件列出 Public Git Repository URL 可選 Branch 且採手動部署，也將此選項描述為用於不屬於自己的公開版本庫。本任務按指定方式準備，該帳戶是否可用此選項仍需在建立服務時確認。 [Render Web Services](https://render.com/docs/web-services) · [手動部署](https://render.com/docs/deploys)

## API 合約

| 請求 | 成功回應 | 其他結果 |
| --- | --- | --- |
| GET /health | 回傳狀態與規格版本，時序儲存啟用時回傳 private_archive: true | Render 啟動時首頁會重試 |
| POST /api/archive/list、POST /api/archive/replay | 驗證存取碼後，列出有效來源或重跑所選資料 | 未啟用回 405，存取碼錯誤回 401，來源無效回 404 |
| `POST /api/invite/verify`、`POST /api/invite/analysis` | 設定邀請碼後，驗證邀請碼或執行單次檔案分析 | 未啟用回 `405`，邀請碼錯誤回 `401` |
| 其他 `POST`、`PUT`、`PATCH`、`DELETE` |  | `405`。本機寫入端點在雲端不可用 |

API 對 GitHub Pages 提供 CORS 回應。匯入和回放各自驗證存取碼。

## 審查後部署

1. 合併通過審查的更新，讓 GitHub Pages 發布 docs/。
2. 依本手冊設定 Render，手動部署 main。可沿用現有服務。
3. 檢查 /health，再測試匯入及正式資料回放。重新產生首頁可用 python -m agent preview --out docs/index.html --api-base https://實際服務.onrender.com。

## 免費方案與資料安全

- 約 15 分鐘無傳入流量會休眠，下一次請求喚醒約需一分鐘。平台也可能重啟服務，每個工作區每月共有 750 免費執行個小時。 [Render 免費方案](https://render.com/docs/free)
- 硬體為 512 MB RAM、0.1 CPU，限單一執行個體。低 CPU 配額可能拉長首次計算時間，實際 Render 延遲需部署後量測。另有建置分鐘與傳出頻寬額度。 [Render Compute Plans](https://render.com/docs/compute-plans) · [Render 免費方案](https://render.com/docs/free)
- 重新部署、重啟或休眠會清除執行期本機檔案；免費服務無法附加持久磁碟。分析使用記憶體 SQLite，正式回放資料保存於 PostgreSQL。 [Render 免費方案](https://render.com/docs/free)
- 公開展示沒有每小時資料同步與持續每日自檢排程。回放引擎的每日自檢仍依原規格對歷史資料執行。休眠及重啟無法保證正式排程持續運作。
- 正式資料、設定、操作紀錄、金鑰和連線字串請勿放入公開 GitHub 或 Pages。

## 啟用邀請碼上傳

在 Render 的 **Environment** 新增 `UPLOAD_INVITE_CODE`，再部署包含此功能的分支或提交。用下列命令在自己的電腦產生 32 位元組的隨機碼。將輸出填入 Render，並透過私下管道發給獲邀者。

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

頁面連上新版後端後會顯示「邀請碼上傳分析」。驗證邀請碼後，選擇 CSV、TXT 或 TSV。場域可自動判定或由使用者選定。檔案上限為 2 MiB，資料期間最多 180 天，另有限制欄列總格數。資料由既有 v7.9 規則以歷史回放分析，使用展示預設值，並顯示為「上傳分析（歷史資料）」。

邀請功能預設關閉。啟用後，每次驗證與上傳都必須透過 HTTPS 傳送相同的 Bearer 邀請碼。分析結果直接回給該次請求。啟用正式時序儲存並在上傳時確認保存的資料，才會寫入 PostgreSQL。瀏覽器只在頁面記憶體保存邀請碼，重新整理或按「結束上傳」後須重新驗證。邀請碼是共用憑證，無法逐人撤銷。若需撤銷，請在 Render 更換或移除該環境變數。

Render 部署新版後，仍須透過 GitHub Pages 的既有審查與發布流程更新前端。

### 試填附帶採樣

用邀請碼上傳三爺宮溪等河川資料，分析產生「附帶採樣」工單後，在「處理任務」按「試填採樣」。可填寫採樣時間、BOD5、SS 和氨氮，送出後會顯示已試填的數值，可在同一頁修改。公開歷史回放不提供試填入口，送出回填後，系統會用同一場域採樣當小時的有效 DO 計算單次採樣 RPI。若當小時 DO 缺測或無效，就顯示資料不足。回填不會關閉工單或替換歷史燈號。

本功能沿用既有邀請碼及 Render Free 後端。資料只暫存在該程序記憶體，最多一小時；服務重啟、暫存滿額、關閉頁面或重新匯入會使前端無法繼續使用原回填工作階段。請使用測試資料。需要留存時，可在離開前下載「完整紀錄（JSON）」。此功能不需要新增資料庫。

### 試用工單回填與執行回報

邀請碼匯入後，在「處理任務」可回填各類型工單的欄位，或填寫並確認實際完成時間。紀錄驗證類工單依既有必填欄位規則顯示待補填或完成驗證，感測驗證類只能展示進入觀察期。附帶採樣的採樣結果使用工單旁同一個「試填採樣」入口。

在「決策與通知」展開控制類決策後，可試用照建議執行、部分執行、執行其他動作及未執行回報。可驗證表單與回報狀態，歷史資料無法驗證測試回報的執行成效。請使用測試代稱，工單維護人員與回報人欄位不寫入匯出檔。這些功能不會控制設備，也不需要新增資料庫。

### 啟用正式時序資料回放

若要讓上傳資料在 Render 重啟後仍可選取，先建立或準備一個 PostgreSQL 資料庫。若採用 Render Free PostgreSQL，資料庫建立後 30 天到期，請在到期前備份。資料庫和服務應設在同一區域，使用 Render 提供的 Internal Database URL。

1. 將 Web Service 的 **Build Command** 設為 `python -m pip install -r requirements-render.txt && python -m compileall -q agent`。啟動指令仍為 `python -m agent serve-public`。
2. 到 Web Service 的 **Environment** 同時新增 `REPLAY_ARCHIVE_DSN`（PostgreSQL 連線網址）和 `REPLAY_ARCHIVE_CODE`（與 `UPLOAD_INVITE_CODE` 不同的隨機碼，可用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 產生）。請用私下管道管理這些值。
3. 有正式設定時，將與正式分析相同的 JSON 設定放入 `REPLAY_ARCHIVE_CONFIG`。未提供時採用服務本機設定或未逐項確認的預設，依既有規則暫停依賴未確認參數的功能。部署後可在 `/health` 檢查 `private_archive: true`。
4. 在「匯入資料」驗證原本的邀請碼，選檔並勾選「將此檔案保存至正式時序儲存」，填入正式資料存取碼。只有具備明確場域與通過分析驗收的逐時資料會保存。
5. 匯入並儲存成功後，匯入區會顯示「前往歷史回放」。點擊後會預選剛儲存的來源，也可選擇清單中其他有效來源。按「讀取並回放」後設定起訖日期與分析基準時間。後端會從該來源的第一個小時起計算，首頁將畫面與匯出限制在所選區間。回放不建立試用回填工作階段。

資料庫會保留已驗證且已歸屬場域的逐時資料。線上目前按單筆來源回放；若管理者要讓資料退出回放清單，可在資料庫將對應來源的 `agent_replay_sources.active` 設為 `false`。具存取碼的使用者可讀取此服務的有效來源，清單顯示最新 200 筆。回放不抓取即時外部觀測，這個部署未提供已保存的外部測站資料。未設定 PostgreSQL 時，頁面仍可試用匯入分析。回放入口只在當次匯入並儲存成功後顯示。
