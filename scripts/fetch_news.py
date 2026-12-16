#!/usr/bin/env python3
"""每天搜尋大台北場地出租相關新聞（Google 新聞 RSS），只保留「標題有出現場地名稱」的新聞，
累積寫入 docs/news.json，並把沒收錄的寫到 docs/excluded.json 供檢查。只用 Python 內建套件，
場地辨識全部在本機用名單與規則比對（見 venues.py），不呼叫任何 AI 或外部分析服務。

用法：
  python scripts/fetch_news.py            # 每日更新：只搜近 30 天
  python scripts/fetch_news.py --backfill # 第一次建立資料：不限時間（每個關鍵字最多約 100 則）
  python scripts/fetch_news.py --reclassify # 不上網，只用新的名單／規則重新分析已收錄的新聞
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import venues as V  # noqa: E402
import review  # noqa: E402
import similar  # noqa: E402

QUERIES = [
    "台北 場地租借", "台北 場地出租", "新北 場地租借", "新北 場地出租",
    "台北 場租", "新北 場租", "台北 活動場地", "新北 活動場地",
    "台北 會議中心", "新北 會議中心", "台北 展覽館", "新北 展覽館",
    "台北 展演空間", "新北 展演空間", "台北 宴會廳", "台北 婚宴會館", "新北 婚宴會館",
    "台北 文創園區 場地", "台北 標租 場館", "新北 標租 場館", "台北 委外經營 場館",
    "台北 熄燈 展演", "台北 尾牙 場地", "新北 尾牙 場地",
]
# 競業：名單在 competitors.json
# 正式名稱加上短別名（例如 TICC、松菸、北藝中心），每 6 個用 OR 串成一組，名稱加引號只找完整寫法
_COMP_TERMS = []
for _c in V.COMPETITOR_LIST:
    for _t in [_c["name"]] + [a for a in _c.get("aliases", []) if " " not in a and len(a) <= 6]:
        if _t not in _COMP_TERMS:
            _COMP_TERMS.append(_t)
COMP_QUERIES = ["(" + " OR ".join('"' + t + '"' for t in _COMP_TERMS[i:i + 6]) + ")" for i in range(0, len(_COMP_TERMS), 6)]
_EV = "(快閃 OR 展覽 OR 派對 OR 發表會 OR 活動 OR 晚宴)"
LUX_QUERIES = [
    "(LV OR 路易威登 OR 愛馬仕 OR 香奈兒 OR Dior OR Gucci OR Prada) 台北 " + _EV,
    "(Fendi OR Loewe OR CELINE OR Bottega OR Burberry OR Balenciaga OR Valentino OR Delvaux OR Longchamp) 台北 " + _EV,
    "(卡地亞 OR 寶格麗 OR 蒂芙尼 OR 梵克雅寶 OR 尚美巴黎 OR 寶詩龍 OR Graff) 台北 " + _EV,
    "(勞力士 OR 百達翡麗 OR 江詩丹頓 OR 積家 OR 萬國錶 OR 歐米茄 OR 萬寶龍 OR 沛納海) 台北 " + _EV,
    "精品 台北 快閃", "精品 台北 展覽", "精品 台北 VIP 活動", "精品 新北 快閃",
]
# 新場地：找「新開幕、啟用、開放租借」的場地新聞
NEWVENUE_QUERIES = [
    "台北 新場地 租借", "新北 新場地 租借", "台北 場地 開放租借", "新北 場地 開放租借",
    "台北 新開幕 會議中心", "台北 新開幕 展演空間", "台北 新開幕 宴會廳", "新北 新開幕 宴會廳",
    "台北 新 活動場地 開幕", "新北 新 活動場地 開幕", "台北 會議室 出租 新開幕", "台北 場館 啟用 租借", "新北 場館 啟用 租借",
]
ALL_QUERIES = [("newvenue", q) for q in NEWVENUE_QUERIES] + [("venue", q) for q in QUERIES] + [("competitor", q) for q in COMP_QUERIES] + [("luxury", q) for q in LUX_QUERIES]
MAX_AGE_DAYS = 365        # 超過這個天數的新聞不收
KEEP_EXCLUDED = 300       # excluded.json 只留最近幾則
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "news.json"
EXCLUDED = ROOT / "docs" / "excluded.json"
HUB_OUT = ROOT / "docs" / "hub.json"   # 給營運儀表板讀的精簡摘要（欄位固定，見 CLAUDE.md）
TZ = timezone(timedelta(hours=8))

# ---------- 分析用字詞（全部只看標題） ----------
USES = [
    ("會議", ["會議", "論壇", "研討會", "峰會", "年會", "大會", "說明會"]),
    ("展覽・市集", ["展覽", "特展", "博覽會", "展售", "開展", "展出", "市集", "展會", "藝博", "咖啡展", "國際展", "設計展"]),
    ("婚宴", ["婚宴", "婚禮", "喜宴", "聯合婚禮"]),
    ("尾牙春酒", ["尾牙", "春酒"]),
    ("演出・演唱會", ["演唱會", "開唱", "音樂會", "演出", "公演", "巡演", "Live", "LIVE", "見面會", "音樂節"]),
    ("記者會・發表會", ["記者會", "發表會", "發布會"]),
    ("運動賽事", ["比賽", "賽事", "聯賽", "球賽", "錦標賽", "運動會"]),
    ("政治活動", ["造勢", "選前之夜", "政見", "後援會", "競選"]),
    ("講座課程", ["講座", "課程", "工作坊", "培訓"]),
    ("拍攝", ["拍攝", "取景", "攝影"]),
    ("典禮", ["典禮", "頒獎", "畢業"]),
]
EVENTS = [  # (訊息類型, 字詞)。依序判斷，可同時命中多個。
    ("新開幕・啟用", ["開幕", "啟用", "新開", "落成", "揭幕", "試營運", "開館", "插旗", "登場新"]),
    ("熄燈・停業", ["熄燈", "歇業", "停業", "結束營業", "吹熄燈號", "謝幕", "閉館", "收攤", "最後一個月"]),
    ("整修・改建", ["整修", "改建", "重建", "翻新", "休館", "都更", "拆除", "轉型"]),
    ("興建中", ["動土", "開工", "興建", "新建", "預計.{0,6}開幕"]),
    ("招租・標租・委外", ["標租", "招租", "招商", "委外", "OT案", "BOT", "得標", "徵求經營", "公開標", "開標", "承租", "續約"]),
    ("租金・價格", ["租金", "場租", "桌價", "每桌", "包場", "漲價", "調漲", "低價承租", "收費標準", "場地費"]),
    ("租借・申請", ["租借", "借用", "出租", "租用", "場地申請", "借場地", "借不到", "不給借", "出借"]),
]
DEFAULT_EVENT = "活動舉辦"

NUM = r"\d[\d,]*(?:\.\d+)?"
PRICE_RE = re.compile(r"(" + NUM + r")\s*(億|萬|千)?\s*元")
CAP_RE = re.compile(r"(" + NUM + r")\s*(人|席|桌|位)(?![員士物生民氣次])")
AREA_RE = re.compile(r"(" + NUM + r")\s*坪")
DATE_RE = re.compile(r"(?:(20\d\d)年)?(\d{1,2})月(\d{1,2})?日?|(\d{1,2})/(\d{1,2})|(20\d\d)年")


def fetch_rss(query, backfill):
    q = query if backfill else query + " when:30d"
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(q)
           + "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (venue-news-tracker)"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 2:
                raise
            time.sleep(10 * (attempt + 1))  # 被限流時等一下再試


def parse_rss(text):
    items = []
    for it in ET.fromstring(text).iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        source = (it.findtext("source") or "").strip()
        pub = it.findtext("pubDate")
        if not (title and pub):
            continue
        try:
            dt = parsedate_to_datetime(pub).astimezone(TZ)
        except (TypeError, ValueError):
            continue
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)].strip()
        elif not source and " - " in title:
            title, source = title.rsplit(" - ", 1)
        items.append({"title": title, "source": source, "link": link, "dt": dt})
    return items


# ---------- 場地辨識 ----------
def _has(text, word):
    # 忽略空白與大小寫（「台北 101」也算「台北101」）
    squash = lambda t: re.sub(r"\s+", "", t).lower()
    return squash(word) in squash(text)


def match_known(title):
    found = []
    for name, aliases, city, district, vtype in V.VENUES:
        for n in [name] + aliases:
            if _has(title, n):
                found.append({"name": name, "city": city, "district": district, "type": vtype, "how": "名單"})
                break
    # 「台北小巨蛋」同時命中「大巨蛋」之類的情況不會發生，但同一場地別名重複只留一次
    uniq = {}
    for f in found:
        uniq.setdefault(f["name"], f)
    return list(uniq.values())


def mask_known(title):
    """把名單裡的場地名稱遮掉，避免規則又把「台北萬豪酒店宴會廳」切成另一個場地。"""
    names = sorted({n for name, aliases, *_ in V.VENUES for n in [name] + aliases}, key=len, reverse=True)
    for n in names:
        title = re.sub(re.escape(n), "▲", title, flags=re.I)
    return title


def match_rules(title, known_names):
    title = mask_known(title)
    out = []
    for suffix, vtype, need_ctx in V.SUFFIX_RULES:
        if need_ctx and not any(w in title for w in V.CONTEXT_WORDS):
            continue
        for m in re.finditer(r"([一-鿿A-Za-z0-9]{1,8})" + re.escape(suffix), title):
            # 同一位置有更長的字尾（「婚宴會館」vs「宴會館」）就交給較長的規則
            if any(len(s2) > len(suffix) and s2.endswith(suffix) and title[:m.end()].endswith(s2)
                   for s2, _, _ in V.SUFFIX_RULES):
                continue
            prefix = m.group(1)
            # 從最後一個「停止字」之後切開
            cut = max((prefix.rfind(c) for c in V.NAME_STOPS), default=-1)
            prefix = prefix[cut + 1:]
            cuts = list(re.finditer(V.NAME_CUT_RE, prefix))
            if cuts:
                prefix = prefix[cuts[-1].end():]
            if is_generic(prefix):
                continue
            prefix = re.sub(r"^(台北市?|臺北市?|新北市?|北市)(?=..)", "", prefix)
            name = prefix + suffix
            if any(c in name for c in V.OTHER_CITIES):
                continue
            if any(name in k or k in name for k in known_names) or any(name in o["name"] for o in out):
                continue
            # 較短的規則（例如「會議中心」）被較長的（「國際會議中心」）包含時略過
            out = [o for o in out if o["name"] not in name]
            out.append({"name": name, "city": "", "district": "", "type": vtype, "how": "規則"})
    return out


PLACE_WORDS = set(V.TAIPEI_DISTRICTS) | set(V.NEWTAIPEI_DISTRICTS) | set(V.BARE_PLACE_NAMES)     | {d + "區" for d in V.TAIPEI_DISTRICTS + V.NEWTAIPEI_DISTRICTS}


def is_generic(prefix):
    """前綴只是泛稱或地名（「台北」「大直」「三重」）時不算場地名稱。"""
    rest = re.sub(r"^(台北市?|臺北市?|新北市?|北市)", "", prefix)
    rest = re.sub(r"^[A-Za-z\-]+", "", rest)
    if re.fullmatch(r"[A-Za-z\-]{1,3}", prefix):
        return True
    return len(prefix) < 2 or prefix in V.GENERIC_NAMES or rest == "" or rest in PLACE_WORDS or rest in V.GENERIC_NAMES


def detect_place(title):
    for d in V.TAIPEI_DISTRICTS:
        if d + "區" in title:
            return "台北市", d + "區"
    for d in V.NEWTAIPEI_DISTRICTS:
        if d + "區" in title:
            return "新北市", d + "區"
    for bare, dist in V.BARE_PLACE_NAMES.items():
        if bare in title:
            return ("台北市" if dist[:-1] in V.TAIPEI_DISTRICTS else "新北市"), dist
    if "新北" in title:
        return "新北市", ""
    if "台北" in title or "臺北" in title or "北市" in title:
        return "台北市", ""
    return "", ""


# 「新開幕」若標題同時是展覽、快閃店、書店之類，通常是活動或店家開幕，不是場地本身開幕
NOT_VENUE_OPENING = ["藝博", "博覽", "展", "快閃", "書店", "門市", "旗艦店", "回顧", "揭幕", "年落成", "誰進駐",
                     "Store", "SOGO", "百貨", "商場", "客房", "進駐", "直營店", "專賣店", "Garden City", "館開幕", "館精彩開幕", "館盛大開幕"]


def strip_venue_words(title):
    t = mask_known(title)
    for suffix, _, _ in V.SUFFIX_RULES:
        t = t.replace(suffix, "▲")
    return t


def find_all(title, rules):
    hits = []
    for label, words in rules:
        if label == "新開幕・啟用" and any(w in strip_venue_words(title) for w in NOT_VENUE_OPENING):
            continue
        for w in words:
            if (re.search(w, title) if "." in w else w in title):
                hits.append(label)
                break
    return hits


def to_num(s):
    return float(s.replace(",", ""))


def extract_facts(title):
    price = []
    for n, unit in PRICE_RE.findall(title):
        price.append(n + (unit or "") + "元")
    cap = []
    for n, unit in CAP_RE.findall(title):
        if to_num(n) >= 10 and not re.fullmatch(r"20\d\d", n):
            cap.append(n + unit)
    for n in AREA_RE.findall(title):
        cap.append(n + "坪")
    dates = []
    for m in DATE_RE.finditer(title):
        dates.append(m.group(0))
    return price, cap, dates


LUX_TYPES = [
    ("快閃店", ["快閃", "Pop-Up", "Pop-up", "POP-UP", "期間限定店"]),
    ("展覽", ["展覽", "特展", "開展", "大展", "展出", "藝術展"]),
    ("發表會・新品", ["發表會", "新品", "首發", "上市", "系列登場"]),
    ("派對・VIP・晚宴", ["派對", "VIP", "晚宴", "酒會", "Gala", "貴賓"]),
    ("聖誕裝置・打卡", ["聖誕樹", "聖誕", "打卡", "裝置"]),
    ("時裝秀", ["時裝秀", "大秀", "走秀", "時裝週"]),
    ("開幕・新店", ["開幕", "旗艦店", "新店", "進駐", "插旗"]),
]


def match_brands(title):
    out = []
    for name, aliases in V.BRANDS:
        for n in [name] + aliases:
            if re.fullmatch(r"[ -~]+", n):
                hit = re.search(r"(?<![A-Za-z])" + re.escape(n) + r"(?![A-Za-z])", title)
            else:
                hit = n in title
            if hit:
                out.append(name)
                break
    return out


QUOTE_RE = re.compile(r"[《「『【〈]([^》」』】〉]{2,30})[》」』】〉]")
ORG_RE = re.compile(r"([一-鿿A-Za-z0-9&．·]{2,14}?)(?:主辦|舉辦|攜手|聯手|策劃|策展|冠名)")
CLAUSE_SPLIT = re.compile(r"[！!？?｜|，：:；;　]|－|—|\s-\s|\s{2,}")


def extract_event(title, venues, brands):
    """活動名稱：優先取書名號／引號內文字（不是場地或品牌名稱的），否則取標題第一段。"""
    skip = set(venues) | set(brands)
    for m in QUOTE_RE.finditer(title):
        t = m.group(1).strip()
        if t and not any(t in x or x in t for x in skip):
            return t, "引號"
    first = next((c for c in CLAUSE_SPLIT.split(title) if len(c) >= 4 and not any(c == x for x in skip)), title)
    return first[:28], "標題前段"


def extract_organizer(title, brands):
    if brands:
        return "、".join(brands[:2])
    m = ORG_RE.search(title)
    if not m:
        return ""
    org = m.group(1)
    cut = max((org.rfind(c) for c in V.NAME_STOPS), default=-1)
    org = org[cut + 1:]
    return org if len(org) >= 2 else ""


# 社會新聞：有場地名稱但跟場地經營無關
# 使用者 2026-12-05 要求預先排除：社區、長照類的公有場地新聞（不是我們這類的出租場地）
SKIP_WORDS = ["老人共餐", "老人共山", "共餐", "社區照顧", "關懷據點", "市民活動中心"]
NOISE_WORDS = ["偷", "竊", "詐騙", "搶劫", "車禍", "墜樓", "身亡", "陳屍", "毒品", "販毒", "性侵", "猥褻", "持刀", "鬥毆", "砍人"]


# 「新場地租賃」提醒：不算百貨、美術館、戶外空間（不是出租場地本身）
NOT_RENTAL_TYPES = {"百貨／商場", "美術館／博物館", "戶外／公共空間"}
OPEN_RENT_WORDS = ["開放租借", "開放場租", "開放外借", "新場地", "場地出租", "場地租借", "可租借", "對外出租", "租借場地", "開放申請借用", "開放使用"]
FIRST_SEEN_WORDS = ["租", "借", "開幕", "啟用", "開放", "場地", "落成", "新"]


# 新場地提醒專用：場地「裡面」的餐廳、店家、專櫃開幕，或活動的開幕式、開幕音樂會，都不是新場地
# （2026-12-05 第一次在 GitHub 上跑，12 則提醒有 11 則是這類）
ALERT_NOT_OPENING = re.compile(r"餐廳|餐|吃到飽|料理|主廚|美食|甜點|咖啡|酒吧|櫃|(?<![酒飯])店|品牌|開幕式|開幕典禮|開幕音樂會|開幕演出|開幕戰|開幕賽|首演|節|季|祭|週|嘉年華|市集")


def new_venue_reason(title, venues, events):
    """從標題判斷是不是「新的出租場地」。回傳原因，不是就回傳空字串。"""
    rentable = [v for v in venues if v["type"] not in NOT_RENTAL_TYPES]
    if not rentable:
        return ""
    if "新開幕・啟用" in events:
        return "" if ALERT_NOT_OPENING.search(strip_venue_words(title)) else "新開幕・啟用"
    if "興建中" in events:
        return "興建中（即將有新場地）"
    if any(w in title for w in OPEN_RENT_WORDS):
        return "標題提到場地開放出租"
    return ""


def analyze(title):
    """回傳分析結果；標題沒有大台北場地名稱時回傳 None（不收錄）。"""
    known = match_known(title)
    rules = match_rules(title, [k["name"] for k in known])
    city, district = detect_place(title)
    # 規則比對到的場地，標題必須有大台北地名，才算大台北
    rules = [r for r in rules if city]
    venues = known + rules
    if not venues:
        return None, ("沒有場地名稱" if not match_rules(title, []) else "場地不在大台北或無法確認地區")
    for r in rules:
        # 場地名稱本身有地名（「鶯歌同慶活動中心」）就以名稱為準
        r["city"], r["district"] = detect_place(r["name"]) if detect_place(r["name"])[1] else (city, district)
    # 只有飯店的新聞，標題要跟宴會／會議／場地有關才收（排除年菜、住房、餐廳優惠）
    if len(norm(title)) < 10 or any(norm(title) == norm(n) for name, aliases, *_ in V.VENUES for n in [name] + aliases):
        return None, "標題太短或只有場地名稱"
    if any(w in title for w in SKIP_WORDS):
        return None, "社區、長照類新聞（預先排除）"
    if any(w in title for w in NOISE_WORDS):
        return None, "社會新聞（竊盜、事故等）"
    brands = match_brands(title)
    if all(v["type"] == "飯店宴會廳" for v in venues) and not brands and not any(w in title for w in V.HOTEL_RENTAL_WORDS):
        return None, "飯店新聞但與場地租用無關"
    main = venues[0]
    uses = find_all(title, USES)
    events = find_all(title, EVENTS) or [DEFAULT_EVENT]
    price, cap, dates = extract_facts(title)
    note = []
    if events[0] != DEFAULT_EVENT:
        note.append(events[0])
    if dates and any(e in events for e in ("新開幕・啟用", "熄燈・停業", "興建中", "整修・改建", "招租・標租・委外")):
        note.append("日期：" + "、".join(dates[:2]))
    if any(v["how"] == "規則" for v in venues):
        note.append("場地名由規則判斷，請確認")
    names = [v["name"] for v in venues]
    comp = [(n, V.COMPETITORS[n]) for n in names if n in V.COMPETITORS]
    event_name, event_from = extract_event(title, names, brands)
    nv = new_venue_reason(title, venues, events)
    sections = ["venue"] + (["competitor"] if comp else []) + (["luxury"] if brands else []) + (["newvenue"] if nv else [])
    return {
        "sections": sections,
        "competitor": comp[0][0] if comp else "",
        "competitor_tier": comp[0][1] if comp else "",
        "brands": brands,
        "lux_types": find_all(title, LUX_TYPES) if brands else [],
        "event_name": event_name,
        "event_from": event_from,
        "organizer": extract_organizer(title, brands),
        "venues": names,
        "venue_how": [v["how"] for v in venues],
        "city": main["city"] or city,
        "district": main["district"] or district,
        "venue_type": main["type"],
        "uses": uses,
        "events": events,
        "price": price,
        "capacity": cap,
        "dates": dates,
        "note": "；".join(note),
        "new_venue": nv,
    }, ""


def norm(t):
    return re.sub(r"[\W_]+", "", t)


def bigrams(t):
    t = norm(t)
    return {t[i:i + 2] for i in range(len(t) - 1)}


def mark_duplicates(news):
    """同一場地、相差 3 天內、標題相似度高 → 視為同一事件的不同報導（dup_of 指向最早那則）。"""
    news_sorted = sorted(news, key=lambda n: n["ts"])
    for n in news_sorted:
        n["dup_of"] = None
    for i, a in enumerate(news_sorted):
        if a["dup_of"]:
            continue
        ba = bigrams(a["title"])
        for b in news_sorted[i + 1:]:
            if b["ts"] - a["ts"] > 3 * 86400000:
                break
            if b["dup_of"] or not set(a["venues"]) & set(b["venues"]):
                continue
            bb = bigrams(b["title"])
            sim = len(ba & bb) / max(1, min(len(ba), len(bb)))
            if sim >= 0.5:
                b["dup_of"] = a["id"]


MOVE_EVENTS = ["新開幕・啟用", "熄燈・停業", "整修・改建", "興建中", "招租・標租・委外", "租金・價格", "租借・申請"]
HUB_WINDOW_DAYS = 30
HUB_LIST = 10


def build_hub(data, now):
    """營運儀表板用的精簡摘要。欄位固定（schema venue-news-hub/1），只有公開新聞的標題與連結，沒有個資。"""
    state = review.load_state()
    items = [n for n in data["news"] if not n.get("dup_of")]   # 合併相似報導
    items.sort(key=lambda n: n["ts"], reverse=True)
    since = (now - timedelta(days=HUB_WINDOW_DAYS)).timestamp() * 1000
    recent = [n for n in items if n["ts"] >= since]
    place = lambda n: n["district"] or n["city"]
    base = lambda n: {"date": n["time"][:10], "title": n["title"], "source": n["source"], "link": n["link"]}
    def distinct(rows, same_brand=False):
        """同一場地 3 天內標題相近的報導只留一則（儀表板版面小，避免同一件事佔好幾行）。"""
        out = []
        for n in rows:
            bn = bigrams(n["title"])
            if any(o["venues"][0] == n["venues"][0] and (
                    (same_brand and o["brands"] == n["brands"] and abs(o["ts"] - n["ts"]) <= 7 * 86400000)
                    or (abs(o["ts"] - n["ts"]) <= 3 * 86400000
                        and len(bn & bigrams(o["title"])) / max(1, min(len(bn), len(bigrams(o["title"])))) >= 0.3)) for o in out):
                continue
            out.append(n)
        return out
    comp = distinct([n for n in items if "competitor" in n.get("sections", [])][:120])
    # 同一家競業最多 2 則，避免松菸、TICC 這類新聞多的場地把其他競業擠掉
    per, capped = {}, []
    for n in comp:
        per[n["competitor"]] = per.get(n["competitor"], 0) + 1
        if per[n["competitor"]] <= 2:
            capped.append(n)
    comp = capped
    lux = distinct([n for n in items if "luxury" in n.get("sections", [])][:60], same_brand=True)
    moves = [n for n in items if set(n["events"]) & set(MOVE_EVENTS) and review.shown(n, state)]
    # 新場地提醒：近 30 天，同一個場地只列最新一則；7 天內的標 fresh（儀表板會特別提醒）
    seen_nv, newv = set(), []
    for n in recent:
        if n.get("new_venue") and n["venues"][0] not in seen_nv and review.shown(n, state):
            seen_nv.add(n["venues"][0])
            newv.append(n)
    fresh_since = (now - timedelta(days=7)).timestamp() * 1000
    venue_count = {}
    for n in recent:
        venue_count[n["venues"][0]] = venue_count.get(n["venues"][0], 0) + 1
    return {
        "schema": "venue-news-hub/1",
        "generated_at": now.isoformat(timespec="seconds"),
        "updated": data.get("updated", ""),
        "window_days": HUB_WINDOW_DAYS,
        "counts": {
            "news": len(recent),
            "venues": len(venue_count),
            "competitor": sum(1 for n in recent if "competitor" in n.get("sections", [])),
            "luxury": sum(1 for n in recent if "luxury" in n.get("sections", [])),
            "moves": sum(1 for n in recent if set(n["events"]) & set(MOVE_EVENTS)),
            "new_venues": len(newv),
            "new_venues_7d": sum(1 for n in newv if n["ts"] >= fresh_since),
        },
        "competitor": [dict(base(n), venue=n["competitor"], tier=n["competitor_tier"], district=place(n),
                            event=n["event_name"], organizer=n["organizer"], event_type="、".join(n["uses"]) or "活動")
                       for n in comp[:HUB_LIST]],
        "luxury": [dict(base(n), brand="、".join(n["brands"]), event=n["event_name"], venue=n["venues"][0],
                        district=place(n), event_type="、".join(n["lux_types"]) or "活動")
                   for n in lux[:HUB_LIST]],
        "moves": [dict(base(n), venue=n["venues"][0], kind="、".join(e for e in n["events"] if e in MOVE_EVENTS))
                  for n in moves[:6]],
        "new_venues": [dict(base(n), venue=n["venues"][0], district=place(n), venue_type=n["venue_type"],
                            reason=n["new_venue"], fresh=n["ts"] >= fresh_since) for n in newv[:8]],
        "top_venues": [{"venue": k, "count": v} for k, v in sorted(venue_count.items(), key=lambda kv: -kv[1])[:6]],
        "similar": similar.build(items, now, review.listed_reports(data["news"], state)),   # 只列名單上媒體、沒被勾掉的新聞； 跟我們類似的場地：新開幕、即將開幕、翻新（條件在 similar.json）
    }


def mark_first_seen(news):
    """規則判斷出的場地（不在名單裡），第一次出現、且標題有出租／開幕等字眼 → 也算新場地。"""
    first = {}
    for n in sorted(news, key=lambda n: n["ts"]):
        for v, how in zip(n["venues"], n["venue_how"]):
            if how == "規則" and v not in first:
                first[v] = n["id"]
    for n in news:
        if n.get("new_venue"):
            continue
        # 主要場地（第一個）本身就是第一次出現的名單外場地才算；吃喝介紹類的新聞不算
        if n["venue_how"][0] == "規則" and first.get(n["venues"][0]) == n["id"] \
                and any(w in n["title"] for w in FIRST_SEEN_WORDS) and n["venue_type"] not in NOT_RENTAL_TYPES \
                and not re.search(r"吃到飽|吃什麼|餐飲|美食|料理|餐廳", n["title"]):
            n["new_venue"] = "第一次出現的場地（名單外，請確認）"
            n["sections"] = n.get("sections", ["venue"]) + ["newvenue"]


def report_alerts(alerts):
    """本次新增的新場地新聞：寫成 Markdown（GitHub Actions 用來開提醒 Issue），並輸出數量。"""
    seen, uniq = set(), []
    for n in sorted(alerts, key=lambda n: n["ts"], reverse=True):   # 同一個場地只列最新一則
        if n["venues"][0] not in seen:
            seen.add(n["venues"][0]); uniq.append(n)
    alerts = uniq
    path = os.environ.get("NEW_VENUE_REPORT")
    if path and alerts:
        lines = ["這次每日更新發現 %d 則可能是**新的場地租賃**的新聞（只看標題判斷，請人工確認）：" % len(alerts), ""]
        for n in alerts:
            lines.append("- %s **%s**（%s，%s）%s：[%s](%s)" % (n["time"][:10], n["venues"][0], n["district"] or n["city"] or "地區未知",
                                                          n["venue_type"], n["new_venue"], n["title"], n["link"]))
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("new_venues=%d\n" % len(alerts))


def main(argv):
    backfill = "--backfill" in argv
    reclassify_only = "--reclassify" in argv
    data = {"updated": "", "news": []}
    if OUT.exists():
        data = json.loads(OUT.read_text(encoding="utf-8"))
    excluded = {"news": []}
    if EXCLUDED.exists():
        excluded = json.loads(EXCLUDED.read_text(encoding="utf-8"))

    fetched, failures = [], 0
    if not reclassify_only:
        seen = set()
        for group, q in ALL_QUERIES:
            try:
                for item in parse_rss(fetch_rss(q, backfill)):
                    key = item["link"] or item["title"]
                    if key not in seen:
                        seen.add(key)
                        item["query"] = q
                        item["group"] = group
                        fetched.append(item)
            except Exception as e:
                failures += 1
                print(f"::warning::抓取失敗（{q}）：{e}", file=sys.stderr)
            time.sleep(1.5)
        if failures == len(ALL_QUERIES):
            print("::error::所有關鍵字都抓取失敗，未更新資料。", file=sys.stderr)
            return 1
        if not fetched:
            print("::error::抓取成功但沒有解析出任何新聞，RSS 格式可能已改變，未更新資料。", file=sys.stderr)
            return 1

    # 已收錄的新聞用最新的名單／規則重新分析（名單改了，舊資料也會跟著更新）
    kept = []
    for n in data["news"]:
        res, _ = analyze(n["title"])
        if res:
            n.update(res)
            kept.append(n)
    removed = [n for n in data["news"] if n not in kept]
    removed_by_rules = len(removed)
    data["news"] = kept

    # 先前被排除的新聞也用新的名單／規則再判斷一次，符合的搬回來
    known_links = {n["link"] for n in kept}
    next_id = max([n["id"] for n in kept] + [0]) + 1
    still_excluded, promoted = [], 0
    for e in excluded["news"]:
        res, reason = analyze(e["title"])
        if res and e["link"] not in known_links:
            item = {k: e.get(k, "") for k in ("ts", "time", "title", "source", "link", "query", "group")}
            kept.append(dict(item, id=next_id, **res))
            known_links.add(e["link"])
            next_id += 1
            promoted += 1
        elif not res:
            e["reason"] = reason
            still_excluded.append(e)
    for n in removed:
        still_excluded.append({k: n.get(k, "") for k in ("ts", "time", "title", "source", "link", "query", "group")}
                              | {"reason": "規則調整後不符"})
    excluded["news"] = still_excluded

    known = {n["link"] for n in kept} | {norm(n["title"]) for n in kept}
    cutoff = datetime.now(TZ) - timedelta(days=MAX_AGE_DAYS)
    first_new_id = next_id
    added, new_excluded, too_old = 0, [], 0
    for item in sorted(fetched, key=lambda x: x["dt"]):
        if item["link"] in known or norm(item["title"]) in known:
            continue
        if item["dt"] < cutoff:
            too_old += 1
            continue
        res, reason = analyze(item["title"])
        base = {
            "ts": int(item["dt"].timestamp() * 1000),
            "time": item["dt"].strftime("%Y-%m-%d %H:%M"),
            "title": item["title"],
            "source": item["source"],
            "link": item["link"],
            "query": item["query"],
            "group": item["group"],
        }
        if not res:
            new_excluded.append(dict(base, reason=reason))
            continue
        data["news"].append(dict(base, id=next_id, **res))
        known |= {item["link"], norm(item["title"])}
        next_id += 1
        added += 1

    mark_duplicates(data["news"])
    mark_first_seen(data["news"])
    data["news"].sort(key=lambda n: n["ts"], reverse=True)
    state = review.load_state()
    for n in data["news"]:                                    # 網頁用：小媒體預設隱藏、人工勾掉的不顯示
        n["low_media"] = review.rank(n["source"]) is None
        n["rejected"] = bool(n.get("new_venue") or set(n["events"]) & set(review.WATCH)) \
            and review.is_rejected(n, state)
    run_alerts = [n for n in data["news"] if n["id"] >= first_new_id and n.get("new_venue") and not n.get("dup_of")
                  and review.shown(n, state)]
    report_alerts(run_alerts)
    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    if not reclassify_only:
        data["updated"] = now
    data["last_reclassify" if reclassify_only else "last_run"] = {
        "time": now, "mode": "reclassify" if reclassify_only else ("backfill" if backfill else "daily"),
        "queries": len(ALL_QUERIES), "failed_queries": failures, "fetched": len(fetched),
        "added": added, "excluded": len(new_excluded), "too_old": too_old,
        "removed_by_rules": removed_by_rules, "promoted_from_excluded": promoted,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    ex_known = {e["link"] for e in excluded["news"]}
    excluded["news"] = sorted([e for e in new_excluded if e["link"] not in ex_known] + excluded["news"],
                              key=lambda e: e["ts"], reverse=True)[:KEEP_EXCLUDED]
    excluded["updated"] = now
    EXCLUDED.write_text(json.dumps(excluded, ensure_ascii=False, indent=1), encoding="utf-8")
    HUB_OUT.write_text(json.dumps(build_hub(data, datetime.now(TZ)), ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"抓到 {len(fetched)} 則（{failures} 個關鍵字失敗），新增 {added} 則，排除 {len(new_excluded)} 則，"
          f"過舊 {too_old} 則，因規則調整移除 {removed_by_rules} 則、從排除名單搬回 {promoted} 則；目前共 {len(data['news'])} 則。"
          f"本次新場地提醒 {len(run_alerts)} 則。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
