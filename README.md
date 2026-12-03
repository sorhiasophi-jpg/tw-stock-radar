# 台股波段早報雷達（零 Token 自動化部署指南）

這套工具能每天早上 8:00 自動抓取臺灣證券交易所（TWSE OpenAPI）最新行情、三大法人買賣超、融資融券與月營收，累積 20 日歷史快照算出真實均線與法人連買天數，並比對財經新聞 RSS 產出早報與已持股損益追蹤。

## 檔案說明
- `fetch_and_score.py`：後端自動抓表、20 日快照累積、技術面進出場價估算與雙軌評分腳本（完全不消耗 AI Token）。
- `index.html`：前端互動式早報儀表板，包含「雙軌選股」、「已持股損益報告」、「建議進出場價位」與「一鍵複製個股報告」。
- `.github/workflows/daily_8am.yml`：GitHub Actions 定時排程（台灣時間週一至週五 08:00 自動執行）。

## 5 分鐘免費部署步驟（使用 GitHub + GitHub Pages）
1. 在 GitHub 建立一個新的 Repository（可設為 Public 或 Private）。
2. 將本資料夾內的所有檔案（包含隱藏資料夾 `.github`）上傳到該 Repository。
3. 在 GitHub Repository 的 **Settings → Pages** 中，將 Source 設為 `Deploy from a branch`，分支選擇 `main`（`/root`）。
4. 到 **Actions** 分頁，確認 `Daily 8AM TWSE Stock Radar` 已啟用，也可點擊 **Run workflow** 立刻測試執行一次。
5. （選填）如果想每天早上 8 點收到手機推播，可到 **Settings → Secrets and variables → Actions** 新增 `TELEGRAM_BOT_TOKEN` 與 `TELEGRAM_CHAT_ID`（或 `EMAIL_USER`、`EMAIL_PASS`、`EMAIL_TO`）。
