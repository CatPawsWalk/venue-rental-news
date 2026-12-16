# 大台北場地出租新聞（venue-rental-news）

2026-12-05 建立，架構仿照 `handoff/hotel-news`。GitHub：`CatPawsWalk/venue-rental-news`（**公開** repo，使用者 2026-12-05 決定），網頁用 GitHub Pages：https://catpawswalk.github.io/venue-rental-news/ 。**每日排程 2026-12-05 經使用者同意開啟**（先手動跑了兩次測試，都成功）。 公開網址、頁面資訊與 repo 檔案都不要出現公司名稱或內部專案代號。

## 這是什麼
每天自動搜尋台北市、新北市跟場地出租有關的新聞，整理成列表加分析，給同事看場地市場動態（誰在辦什麼、哪裡新開／熄燈、招租、租金）。

四個面向（網頁上方四個分頁）：
1. **全部場地新聞**：大台北場地出租、使用、開幕／熄燈、招租等。
2. **競業動態**（2026-12-05 加）：競業場地最近承辦了哪些活動。競業名單在 **`scripts/competitors.json`**，共 56 個場地：使用者 2026-12-05 提供 17 項拆成 20 個（`source`「使用者」、`tier`「主要」，會繼續增加），加上先前建議的 36 個（`source`「建議」、`tier`「其他」，細節沿用 `venues.py`）；每項有正式名稱、別名、縣市、行政區、類型、待確認事項；另列「不用來比對的字」，例如「花漾」「集思」「洲際」單獨出現不算）。`venues.py` 讀這個檔：同名場地合併別名、其餘新增，競業排在名單最前面。
3. **精品業活動**（2026-12-05 加）：精品品牌在哪些場地辦快閃、展覽、發表會、VIP 活動。品牌名單在 `venues.py` 的 `BRANDS`。
4. **🆕 新場地提醒**（2026-12-05 加）：可能是新的出租場地。另有 13 組專門的查詢（`NEWVENUE_QUERIES`：新場地、開幕、啟用、開放租借、招租、興建中…）。判斷（`new_venue` 欄位）：標題寫新開幕・啟用、興建中、開放出租／租借，或規則辨識到、名單外第一次出現且標題有出租／開幕字樣的場地。百貨、美術館、戶外類型不提醒；店家開幕、快閃店、展覽開幕等用 `NOT_VENUE_OPENING` 排除。網頁最上面有橘色提醒框（近 7 天有才醒目，否則只列近 30 天摘要），每天更新時若有新的，workflow 會開「新場地租賃提醒 日期」Issue。

另外產生 `docs/hub.json` 給營運儀表板的「場地市場動態」區塊讀；儀表板 2026-12-05 已上線「類似場地動態」區塊（只讀 `similar` 這段；Railway 變數 `VENUE_NEWS_URL`、`VENUE_NEWS_PAGE` 指到本站 Pages）。**hub.json 欄位改名或刪除會讓儀表板區塊壞掉，只能加欄位。**

第一階段規則：**只收錄標題有出現具體場地名稱的新聞**，沒有場地名稱的一律排除（排除的記在 `docs/excluded.json`，網頁底部可以展開檢查）。

## 架構
- `scripts/fetch_news.py`：只用 Python 內建套件。查 Google 新聞 RSS（zh-TW）：新場地 `NEWVENUE_QUERIES` 13 組、場地 `QUERIES` 24 組、競業 `COMP_QUERIES`（56 個競業的名稱與別名，組數隨名單變）（competitors.json 的名稱與 6 字以內的別名，加引號、每 6 個用 OR 串）、精品 `LUX_QUERIES` 8 組。逐則分析標題，符合的累積寫入 `docs/news.json`。每組間隔 1.5 秒。
  - 平常（每日）：每組關鍵字只查近 30 天（`when:30d`）。
  - `--backfill`：不限時間，第一次建資料用（每組最多約 100 則，超過 `MAX_AGE_DAYS`=365 天的不收）。
  - `--reclassify`：不上網，只用目前的名單／規則把已收錄和已排除的新聞重新判斷一次（調整 `venues.py` 後用）。
  - 被 Google 限流（HTTP 429）會等 10～20 秒重試兩次。
- `scripts/similar.py`＋**`scripts/similar.json`**（2026-12-05 加，使用者要求儀表板只放「跟我們場地類似」的簡要分析）：條件是大片 LED、100 人以上、台北市為主（新北排後面），新開幕優先，即將開幕、翻新也列，看近 180 天。類似的場地類型、縣市、人數、LED 字詞都在 similar.json；**各場地的人數與有沒有大片 LED 新聞標題幾乎不會寫，要人工填在 similar.json 的「場地資料」**（填 LED false 或人數不到 100 的場地就不列）。判斷「新開幕」：開幕字樣要緊接在場地名稱後（中間不能夾餐廳、店、展、節等字），整則是展覽／活動開幕或「進駐」不算；場地在 30 天前已有 2 則以上一般活動新聞就當老場地、不算新開幕。同一場地只列一則（新開幕挑最早那則）。**連結檢查（2026-12-16）**：用瀏覽器實際打開儀表板區塊的 3 則連結，都轉到原文且有內容（自由財經、Harper's Bazaar、Vogue Taiwan），沒有 403 或空白。連結是 Google 新聞轉址，只有真的瀏覽器才跑得過去，GitHub 的伺服器在國外也會被新聞站擋，所以不做每日自動檢查。連結打不開時，把連結（或其中一段）加進 `similar.json` 的「不列出的新聞」，該則就不列（同一場地會改列另一則，要再測那則的連結）。
- `scripts/venues.py`：場地名單與辨識規則。**全部在本機比對，不使用 AI 或任何外部分析服務。**
  1. 名單比對 `VENUES`：約 55 個大台北場地（會議中心、展覽館、文創園區、展演空間、劇場、體育館、飯店宴會廳、婚宴會館…），含別名、縣市、行政區、類型。
  2. 規則比對 `SUFFIX_RULES`：「名稱＋場地字尾」（○○展演空間、○○宴會廳、○○酒店…），且標題要提到台北／新北或行政區。結果標成「規則」，網頁顯示「待確認」。
  3. 只有飯店的新聞，標題要有宴會／婚宴／尾牙／會議／場地等字（`HOTEL_RENTAL_WORDS`）或精品品牌才收，排除年菜、住房、餐廳優惠。
  4. 排除社會新聞（`NOISE_WORDS`：偷、竊、車禍…）與標題只有場地名稱的項目。
  5. 預先排除社區、長照類新聞（`SKIP_WORDS`，使用者 2026-12-05 指定：老人共餐、共餐、社區照顧、關懷據點、市民活動中心；「老人共山」是使用者原文，照收）。
  5. 精品品牌比對：英文分大小寫、前後不能接英文字母（避免 LIVE→LV、Celine Dion→CELINE）。
  6. 活動名稱：先取《》「」【】內的文字，沒有就取標題第一段（網頁標「取自標題」）。主辦／客戶：精品新聞用品牌；其他用「○○主辦／舉辦／攜手」字樣，抓不到就空白。
- `docs/news.json` 欄位：`id`、`ts`、`time`、`title`、`source`、`link`、`query`（哪組關鍵字搜到）、`venues`、`venue_how`（名單／規則）、`city`、`district`、`venue_type`、`uses`（用途）、`events`（訊息類型）、`price`、`capacity`、`dates`、`note`、`dup_of`（相似報導指向最早那則）、`group`（venue／competitor／luxury，哪一類查詢搜到）、`sections`（屬於哪些分頁）、`competitor`、`competitor_tier`（主要／其他）、`brands`、`lux_types`、`event_name`、`event_from`、`organizer`、`new_venue`（新場地提醒的原因，沒有就空白）。另有 `updated`、`last_run`（最後一次實際抓取的統計）、`last_reclassify`。
- `docs/excluded.json`：最近 300 則被排除的新聞與原因。
- `docs/hub.json`（schema `venue-news-hub/1`，**欄位不要隨便改，hub 依這個格式讀**）：`schema`、`generated_at`、`updated`、`window_days`(30)、`counts{news, venues, competitor, luxury, moves, new_venues, new_venues_7d}`（近 30 天、合併相似報導後）、`competitor[]`（最新 10 則，同一家最多 2 則：`date, venue, tier, district, event, organizer, event_type, title, source, link`）、`luxury[]`（最新 10 則：`date, brand, event, venue, district, event_type, title, source, link`）、`moves[]`（6 則：`date, venue, kind, title, source, link`）、`new_venues[]`（近 30 天每個場地一則，最多 8：`date, venue, district, venue_type, reason, fresh`（近 7 天為 true）`, title, source, link`）、`top_venues[]`（`venue, count`）、`similar{window_days, min_capacity, summary, items[]}`（2026-12-05 加，儀表板簡要版只用這段：跟我們類似的場地新開幕／即將開幕／翻新，`items` 最多 5 個：`date, venue, kind（新開幕／即將開幕／翻新）, city, district, venue_type, capacity（人數，不知道是 null）, led（true 或 null）, checked, note, title, source, link`）。清單裡同一件事只留一則（同場地 3 天內標題相近；精品另以同品牌同場地 7 天內合併）。只有公開新聞，沒有個資。
- `docs/index.html`：純前端，讀 news.json、excluded.json。最上面是新場地提醒框；上方分頁切換「全部／競業動態／精品業活動／新場地提醒」（網址加 `#comp`、`#lux`、`#new` 直接開）；競業分頁欄位：日期、競業場地（主要／其他）、活動名稱、主辦／客戶、活動類型、地區、新聞；精品分頁：日期、品牌、活動、場地、地區、活動類型、新聞。其餘：摘要數字卡、依場地／類型／行政區／用途的長條排行（點一下篩選）、場地動態清單、本期新出現的場地、可排序的新聞表格、合併相似報導、被排除新聞清單、欄位說明。有 `noindex`。
- `.github/workflows/update-news.yml`：cron `0 0 * * *`（台北 08:00）＋手動觸發；有變動就由 `news-bot` 提交 `docs/news.json`、`docs/excluded.json`、`docs/hub.json`；失敗時開／補充「場地新聞自動更新失敗」Issue；這次新抓到新場地提醒時，開「新場地租賃提醒 YYYY-MM-DD（N 則）」Issue（內容由腳本寫到 `NEW_VENUE_REPORT` 指定的檔案，數量從 step output `new_venues` 讀）。2026-12-05 測試：新場地 Issue 有開成功（#1，12 則有 11 則誤報，修正規則後已關閉）；第二次執行沒有新提醒，正確略過。失敗 Issue 步驟還沒實際觸發過。需要 `contents: write`、`issues: write`。

## 啟動
本機測試：`python scripts/fetch_news.py`，再 `python -m http.server -d docs` 開 `http://localhost:8000/`。

## 環境變數／密鑰
無（只用公開 RSS 與 GitHub 內建 `GITHUB_TOKEN`）。

## 已知限制
- 所有分析都只看**新聞標題**（Google 新聞 RSS 只有標題，連結是 Google 轉址），內文提到的場地、價格、人數抓不到。
- 規則判斷會有誤判或漏判，例如「板橋體育館改建升級小巨蛋」會被當成台北小巨蛋的新聞；「新開幕」可能是場地內店家開幕。名單內的場地比較可靠。
- 價格欄可能是票價或年菜價，不一定是場租。
- 演唱會、展覽在某場地舉辦的新聞佔多數（訊息類型「活動舉辦」），代表該場地有被租用，但不是出租本身的新聞。
- Google 新聞 RSS 沒有正式 SLA，格式改變時腳本會壞（會讓 workflow 失敗並開 Issue）。
- 新場地提醒排除場地「裡面」的餐廳、店家、專櫃開幕和活動開幕式（`ALERT_NOT_OPENING`），每次 Issue 同一場地只列一則。仍只看標題，會有誤報（例如「2027 全台新開幕酒店盤點」會讓已知飯店被提醒）與重複（同一個活動中心兩種寫法：鶯歌同慶活動中心／鶯歌同慶市民活動中心）；也抓不到只在內文提到的新場地。「名單外第一次出現」是跟目前資料比，第一次建資料時會一次出現很多。
- 競業新聞以松菸（183 則）、TICC、北藝中心、洲際的活動新聞為多；富邦、IEAT、集思南港／北科大、矽谷、崇友、大安福華、華南銀行、台北漢來在近一年的新聞標題都沒出現（0 則）。
- 名單內的場地不檢查地區，所以跨國品牌（德事商務中心）的香港新聞也會被收進來。
- 精品新聞有些只是名人到精品店、捐外套等，不一定是場地活動；多個場地同時出現時，「場地」取名單順序第一個（例如「大巨蛋旁的洲際酒店開幕」可能記成大巨蛋）。
- 第一次本機執行（2026-12-05）有一組關鍵字被 Google 回 429，之後加了重試，但重試在 GitHub Actions 上還沒實際跑過。

## 待辦清單
1. 使用者確認 competitors.json 每項的「check」欄（集思據點、大安福華會館是否等於福華國際文教會館、花漾、台北漢來、崇友、富邦、IEAT 的正式名稱與地點），以及 Regus 要不要加。
   - 填 `scripts/similar.json` 的「場地資料」（各類似場地的人數、有沒有大片 LED），儀表板才會顯示人數／LED，並能篩掉不符合的場地。
2. 使用者看過結果後，補場地名單（例如自家與同業場地）、調整要不要保留「活動舉辦」類新聞。
3. 第二階段（尚未做）：放寬到沒有場地名稱但跟出租有關的新聞、或抓內文。
4. `handoff/FILE_TREE.md`、`SHA256SUMS.txt` 尚未更新納入本資料夾。

## 人工判斷與媒體流量篩選（2026-12-16 使用者要求並選用 GitHub 勾選）
- 要求：每天人工判斷新聞是否專業、可信；同一場地時間接近有 2 家以上媒體報導時只取流量前三大；流量過低的不列出也不判斷。
- `scripts/media.json`：媒體名單（依流量順序）。**只有 Yahoo、三立、聯合／經濟、ETtoday 有 Similarweb 2026-11 排名依據**（免費只看得到前 5 名），其餘是依一般認知列入、順序未查證。名單外＝流量低：不進儀表板、不發新場地提醒、不列入判斷清單；網頁預設隱藏（可勾「包含流量低的媒體」）。news.json 仍全部保留（欄位 `low_media`、`rejected`）。
- `scripts/review.py`：每日 workflow 用 `--issue` 開「新聞人工判斷 日期」Issue（標籤 `review`）：儀表板類似場地＋近 14 天開幕／興建／翻新消息，每件列過一次就不再列（`docs/review.json` 的 `presented`）。勾選＝不採用；`apply-review.yml` 在 Issue 被編輯時跑 `--apply` 和 `--reclassify`。只認 github-actions 開的 Issue（公開 repo 別人開的不算）。同一場地、日期相差 7 天內的消息一起不顯示。取消勾選會恢復。
- 沒打勾＝採用（不會等人判斷完才上儀表板）。判斷者要有 repo 寫入權限。
- 「幾家報導」只算名單上的媒體；Yahoo 多為轉載，可能和原媒體重複計算。
- 兩個 workflow 共用 `concurrency: news-data`。
