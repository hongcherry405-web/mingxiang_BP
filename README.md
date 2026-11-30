# 銘祥 AIoT 決策 Agent

讀取各場域的感測資料，依方法規格 v7.9 判斷燈號、產生決策與處理任務，並以本機儀表板呈現。程式版本 0.2.0，只使用 Python 3.12 標準函式庫（含 sqlite3），不需安裝其他套件。

詳細的模組對照、規格差異與驗收結果見〈[實作說明](銘祥AIoT決策Agent_實作說明.md)〉，方法規格見〈[製作流程與方法 v7.9](銘祥AIoT決策Agent製作流程與方法_v7.9.md)〉。

## 線上儀表板

GitHub Pages 發布 `docs/`，首頁 `docs/index.html` 內嵌歷史回放，保留場域、基準時間、趨勢及匯出操作。設定 HTTPS API 後，首頁會以健康檢查確認連線，使用者可請 Python 後端分析核准的歷史 CSV。介面會分別顯示連線狀態和結果來源，分析失敗時回到內嵌回放。

十塊的回放版儀表板位於 `docs/replay.html`。上傳、回報及場域更正等操作由本機 `serve` 提供。請見 [Render 唯讀展示部署手冊](docs/render-deployment.md)。

若要更新內嵌資料，請在隔離的工作副本以核准公開的 CSV 執行回放，再從該回放產出更新兩個頁面。已設定後端時，重新產生首頁請保留 `--api-base`。

## 資料檔

專案根目錄的 7 份場域 CSV 是公開資料，隨 repo 提供。本機時序儲存 `data_store/`、產出物 `output/` 與設定檔 `config/config.json` 列在 `.gitignore`，不會上傳。各場域對應的檔名如下：

| 場域 | 檔名 |
|---|---|
| 魚塭（C22） | `專家系統.csv` |
| 羊舍 | `羊舍.csv` |
| 東北角 | `東北角.csv` |
| 育成一廠 | `育成一厰.csv`（檔名用「厰」） |
| 育成北側 | `育成北側.csv` |
| 工地微氣候 | `工地微氣候.csv` |
| 三爺宮溪 | `三爺宮溪.csv` |

## 執行

以下指令都在專案根目錄執行。

```bash
python -m agent setup --defaults              # 建立 config/config.json（全部採預設，企業端資料未填）
python -m agent replay --demo-confirm         # 回放示範，產出 output/replay/dashboard.html
python -m agent serve --demo-confirm          # live 模式本機儀表板 http://127.0.0.1:8765/
python -m unittest discover -s tests -v       # 回歸驗收
```

`--demo-confirm` 只在記憶體中把數值型預設值視為「採用預設值」，不寫回設定檔。正式運行前請用 `python -m agent setup` 完成 20 步設定，四個基礎設定參數未全部確認時，`serve` 會拒絕啟動。其他指令（上傳、場域更正、批次替換與撤回、資料庫同步）見〈實作說明〉第 1 節。

## 儀表板

回放版 `dashboard.html` 是單一靜態檔，直接用瀏覽器開啟即可，網址後面加 `#t=2026-06-23T11` 可以跳到指定時刻。live 模式需要本機執行 Python 伺服器，只接受六項寫入端點，其他 POST 一律回 403。

儀表板共十塊：燈號總覽、決策與通知、處理任務、每日自檢、待回報清單、SCADA 指令預覽（只顯示）、上傳資料、趨勢圖、匯出、資料來源。

## 金鑰與環境變數

`CWA_API_KEY`、`MOENV_API_KEY` 與 `AGENT_DB_DSN` 只從環境變數讀取，程式只顯示「已設定」或「未設定」，不要寫進任何檔案或提交到 repo。
