# 銘祥 AIoT 決策 Agent

讀取各場域的感測資料，依方法規格 v7.9 判斷燈號、產生決策與處理任務，並以本機儀表板呈現。程式版本 0.2.0，只使用 Python 3.12 標準函式庫（含 sqlite3），不需安裝其他套件。

詳細的模組對照、規格差異與驗收結果見〈[實作說明](銘祥AIoT決策Agent_實作說明.md)〉，方法規格見〈[製作流程與方法 v7.9](銘祥AIoT決策Agent製作流程與方法_v7.9.md)〉。

## 線上儀表板

回放版儀表板放在 `docs/index.html`，由 GitHub Pages 發布，點連結即可瀏覽。線上版只能看，回報、上傳等寫入功能需要在本機執行 `serve`。更新線上版時，重新執行回放，再把 `output/replay/dashboard.html` 複製成 `docs/index.html` 後提交。

前端畫面示範放在 `docs/preview.html`（網址為同一網站下的 `preview.html`），依「匯入檔案、選擇基準時間、檢視分析結果」的流程呈現。這一頁不連接後端，可選的檔案是回放已分析過的 7 份 CSV，燈號、告警、決策與任務都取自回放結果。更新時先執行回放，再執行 `python -m agent preview --out docs/preview.html` 後提交。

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
