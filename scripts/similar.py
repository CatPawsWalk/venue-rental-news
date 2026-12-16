"""儀表板「類似場地動態」：跟我們場地類似（大片 LED、100 人以上、台北市為主）的場地，新開幕優先，翻新也列。

只在本機用名單和規則判斷新聞標題，不用 AI。條件與場地資料在 similar.json（人工維護）。
"""
import json
import re
from datetime import timedelta
from pathlib import Path

import venues as V

CONF = json.loads((Path(__file__).with_name("similar.json")).read_text(encoding="utf-8"))
RULE = CONF["條件"]
BLOCK = [w for w in CONF.get("不列出的新聞", {}).get("連結包含這些字就不列", []) if w]
FACTS = {k: v for k, v in CONF.get("場地資料", {}).items() if not k.startswith("_")}

# 「場地本身」開幕／翻新的字；中間夾了這些字就是場地裡的東西（餐廳、專櫃、展覽、活動）開幕，不算
OPEN_WORDS = r"(?:正式|盛大|全新|即將|試)?(?:開幕|啟用|開館|落成|試營運)"
SOON_RE = re.compile(r"即將開幕|開幕倒數|預計.{0,8}開幕|將於.{0,8}開幕|年底開幕|明年開幕|\d{4}年開幕|搶先曝光|動土|興建")
RENO_WORDS = r"(?:整修|翻新|改建|重建|改裝|重新開幕|重新開放|煥新|全面升級|升級改造)"
NOT_THE_VENUE = re.compile(r"餐廳|餐|吃到飽|料理|主廚|美食|甜點|咖啡|酒吧|櫃|(?<![酒飯])店|品牌|展|節|季|祭|市集|賽|音樂會|演唱會|典禮|快閃|門市|專區")
EVENT_OPENING = re.compile(r"參展|展出|開展|特展|博覽|遊戲展|藝術節|國際展|競賽|運動會|進駐|插旗(?!台北|臺北)|分店|新店")   # 整則是展覽、活動的開幕
GAP = r"([^，。！？｜|、；：「」《》]{0,8}?)"


def _names(venue):
    for name, aliases, *_ in V.VENUES:
        if name == venue:
            return [name] + list(aliases)
    return [venue]


def _near(title, names, words):
    """場地名稱後面 8 個字內出現 words，或 words 後面 4 個字內出現場地名稱；中間不能夾著別的東西。"""
    for nm in names:
        if not nm or nm not in title:
            continue
        e = re.escape(nm)
        for m in re.finditer(e + GAP + words, title):
            if not NOT_THE_VENUE.search(m.group(1)):
                return True
        if re.search(r"(?:新開幕|新開|開幕|開箱|翻新|改裝後)[^，。！？｜|]{0,4}" + e, title):
            return True
    return False


def strip_names(title, names):
    for nm in sorted(names, key=len, reverse=True):
        title = title.replace(nm, "▲")
    return title


def kind_of(n, year):
    """回傳 新開幕／即將開幕／翻新，不是就回傳空字串。"""
    t, names = n["title"], _names(n["venues"][0])
    later = any(int(y) > year for y in re.findall(r"(20\d\d)(?!\d)", t))   # 標題寫明年以後的年份＝還沒開
    if _near(t, names, RENO_WORDS):
        return "翻新"
    if EVENT_OPENING.search(t):
        return ""
    if _near(t, names, OPEN_WORDS) or ("興建中" in n.get("events", []) and SOON_RE.search(t)):
        return "即將開幕" if SOON_RE.search(t) or later else "新開幕"
    # 名單外的場地，新開幕提醒已經判斷過（例如「2027全台新開幕酒店盤點！台灣首間「溫德姆花園酒店」」）
    if n["venue_how"][0] == "規則" and n.get("new_venue") == "新開幕・啟用":
        return "即將開幕" if SOON_RE.search(t) or later else "新開幕"
    return ""


def _capacity(n):
    best = 0
    for c in n.get("capacity") or []:
        m = re.match(r"([\d,]+)\s*(人|席|桌|位)", c)
        if m:
            v = int(m.group(1).replace(",", "")) * (10 if m.group(2) == "桌" else 1)
            best = max(best, v)
    return best


def build(items, now, candidates=None):
    """items：已合併相似報導、由新到舊排序的全部新聞（用來判斷是不是老場地）。candidates：可以列出的新聞（不給就用 items）。
    回傳 hub.json 的 similar 區段。"""
    days, cities = RULE["看幾天內的新聞"], RULE["主要縣市"] + RULE["也列出但排在後面的縣市"]
    since = (now - timedelta(days=days)).timestamp() * 1000
    hosted = {}                                       # 每個場地「一般活動」新聞的時間（表示場地早就在營運）
    for n in items:
        if n.get("events") == ["活動舉辦"] and not n.get("dup_of"):
            hosted.setdefault(n["venues"][0], []).append(n["ts"])
    picked = {}
    for n in (items if candidates is None else candidates):
        if n["ts"] < since or n["venue_type"] not in RULE["算類似的場地類型"] or n["city"] not in cities:
            continue
        if any(w in n["link"] for w in BLOCK):                # 使用者指定不列（連結打不開）
            continue
        venue, fact = n["venues"][0], FACTS.get(n["venues"][0], {})
        if fact.get("LED") is False or (fact.get("人數") or RULE["最少人數"]) < RULE["最少人數"]:
            continue
        kind = kind_of(n, now.year)
        # 新開幕：這則新聞 30 天前，場地就已經有 2 則以上一般活動新聞 → 是老場地，「開幕」多半是場地裡的東西或活動
        if kind == "新開幕" and sum(1 for t in hosted.get(venue, []) if t < n["ts"] - 30 * 86400000) >= 2:
            continue
        if not kind:
            continue
        led_word = next((w for w in RULE["標題有這些字就算有大片 LED"] if w in n["title"]), "")
        cap = fact.get("人數") or (_capacity(n) if _capacity(n) >= RULE["最少人數"] else None)
        led = True if (fact.get("LED") or led_word) else None
        old = picked.get(venue)
        rank = {"新開幕": 0, "即將開幕": 1, "翻新": 2}[kind]
        # 同一個場地留一則：新開幕優先；再來挑標題沒有餐廳、活動等字的（比較像在講場地本身）
        noisy = bool(NOT_THE_VENUE.search(strip_names(n["title"], _names(venue))))
        # 新開幕挑最早的（開幕那天），其他挑最新的
        when = lambda r, ts: ts if r == 0 else -ts
        if old and (old["_rank"], old["_noisy"], when(old["_rank"], old["_ts"])) <= (rank, noisy, when(rank, n["ts"])):
            continue
        picked[venue] = {
            "_rank": rank, "_noisy": noisy, "_ts": n["ts"], "_main": n["city"] in RULE["主要縣市"],
            "date": n["time"][:10], "venue": venue, "kind": kind, "city": n["city"], "district": n["district"],
            "venue_type": n["venue_type"], "capacity": cap, "led": led,
            "checked": bool(fact), "note": fact.get("備註", ""),
            "title": n["title"], "source": n["source"], "link": n["link"],
        }
    for a in list(picked):                            # 同一個場地的不同寫法（馥華艾美酒店／板橋馥華艾美酒店）留較長的名稱
        if any(a != b and a in b for b in picked):
            picked.pop(a)
    rows = sorted(picked.values(), key=lambda x: (not x["_main"], x["_rank"], x["led"] is not True, -x["_ts"]))
    count = lambda k, main=True: sum(1 for x in rows if x["kind"] == k and x["_main"] == main)
    parts = ["%s %d 個" % (k, count(k)) for k in ("新開幕", "即將開幕", "翻新") if count(k)]
    summary = ("近 %d 天%s類似場地：%s" % (days, "、".join(RULE["主要縣市"]), "、".join(parts))) if parts \
        else "近 %d 天%s沒有類似場地新開幕或翻新的新聞" % (days, "、".join(RULE["主要縣市"]))
    other = sum(1 for x in rows if not x["_main"])
    if other:
        summary += "；%s另有 %d 個" % ("、".join(RULE["也列出但排在後面的縣市"]), other)
    out = [{k: v for k, v in x.items() if not k.startswith("_")} for x in rows[:RULE["最多列幾個"]]]
    return {"window_days": days, "summary": summary, "min_capacity": RULE["最少人數"], "items": out}
