# 大台北場地出租新聞

GitHub Actions 每天早上 8 點（台北時間）搜尋 Google 新聞 RSS → 只留標題有場地名稱的新聞 → 更新 `docs/news.json` → 網頁 `docs/index.html` 顯示列表與分析。

- 改搜尋關鍵字：`scripts/fetch_news.py` 最上面的 `QUERIES`（場地）、`LUX_QUERIES`（精品）；競業查詢由 `scripts/competitors.json` 自動產生
- 改競業名單：`scripts/competitors.json`；精品品牌：`scripts/venues.py` 的 `BRANDS`
- 新場地提醒：網頁最上面的橘色框與「🆕 新場地提醒」分頁；每天有新的會開「新場地租賃提醒」Issue（查詢在 `NEWVENUE_QUERIES`）
- 營運儀表板讀的摘要：`docs/hub.json`（格式見 CLAUDE.md）
- 加場地／調整判斷規則：`scripts/venues.py`，改完跑 `python scripts/fetch_news.py --reclassify`
- 立即更新：GitHub 的 Actions 頁籤 → update-news → Run workflow

## 每天的人工判斷
每天更新後，若有新的開幕／翻新消息，repo 的 Issues 會多一張「新聞人工判斷 日期」清單。看原文後，不專業、不可信、或不是新的出租場地的，把方框打勾；約 2 分鐘後網頁和儀表板就不再顯示。沒打勾視為採用。需要有這個 repo 的寫入權限。
