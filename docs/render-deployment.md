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
| `POST`、`PUT`、`PATCH`、`DELETE` |  | `405`。本機寫入端點在公開服務不可用 |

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
