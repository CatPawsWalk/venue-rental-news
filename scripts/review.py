"""人工判斷與媒體流量篩選。

- media.json：媒體流量名單。名單外的媒體視為流量低：不進儀表板、不發提醒、不列入判斷清單，網頁預設不顯示。
- 每天開一張 GitHub Issue 勾選清單（開幕／翻新消息，同一件事取流量前三大媒體）；勾了「不採用」就不再顯示。
- docs/review.json：rejected＝勾掉的（由 Issue 內容重新算出，取消勾選就恢復）；presented＝已經列過清單的。

用法：python scripts/review.py --issue 清單.md          產生今天要判斷的清單（沒有新的就不產生檔案）
      python scripts/review.py --apply issues.json      讀回勾選結果（gh issue list --json body,author 的輸出）
"""
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONF = json.loads((ROOT / "scripts" / "media.json").read_text(encoding="utf-8"))
MEDIA = [(m["名稱"], [w.lower() for w in m["match"]], ranked)
         for key, ranked in (("有排名依據", True), ("未查到排名", False)) for m in CONF[key]]
STATE = ROOT / "docs" / "review.json"
WATCH = ("新開幕・啟用", "興建中", "整修・改建")
LIST_DAYS = 14          # 清單只列最近幾天的開幕／翻新消息（儀表板上的類似場地不限）
NEAR = 7 * 86400000     # 同一場地相差 7 天內視為同一件事
BOT = {"app/github-actions", "github-actions", "github-actions[bot]"}
TICKED = re.compile(r"^\s*- \[[xX]\] .*<!-- k:(.+?)\|(\d{4}-\d{2}-\d{2}) -->", re.M)


def rank(source):
    """回傳 (順位, 名稱, 是否有排名依據)；不在名單上回傳 None。"""
    s = source.lower()
    for i, (name, words, ranked) in enumerate(MEDIA):
        if any(w in s for w in words):
            return i, name, ranked
    return None


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"rejected": [], "presented": []}


def _ms(date):
    return datetime.strptime(date, "%Y-%m-%d").timestamp() * 1000


def is_rejected(n, state):
    """同一場地、日期相差 7 天內的消息，都跟著被勾掉的那一件一起不顯示。"""
    return any(n["venues"][0] == r["venue"] and abs(n["ts"] - _ms(r["date"])) <= NEAR for r in state["rejected"])


def shown(n, state):
    return rank(n["source"]) is not None and not is_rejected(n, state)


def listed_reports(news, state):
    """每一件事（相似報導群）取名單上媒體最早那一則；最早那則是小媒體時，改用名單上媒體的報導。由新到舊。"""
    first = {}
    for n in sorted(news, key=lambda n: n["ts"]):
        if shown(n, state):
            first.setdefault(n.get("dup_of") or n["id"], n)
    return sorted(first.values(), key=lambda n: n["ts"], reverse=True)


def groups(news):
    """同一件事：標題相近（dup_of），或同一主場地、同類開幕／翻新消息、相差 7 天內。"""
    out, by_id = [], {}
    for n in sorted(news, key=lambda n: n["ts"]):
        kind = next((e for e in n.get("events", []) if e in WATCH), None)
        g = by_id.get(n.get("dup_of"))
        if g is None and kind:
            g = next((g for g in out if g["venue"] == n["venues"][0] and g["kind"] == kind
                      and n["ts"] - g["last"] <= NEAR), None)
        if g is None:
            g = {"venue": n["venues"][0], "kind": kind, "items": [], "last": n["ts"]}
            out.append(g)
        g["items"].append(n)
        g["last"] = max(g["last"], n["ts"])
        by_id[n["id"]] = g
    return out


def top_media(items):
    """名單上的媒體依流量順序取前三家，每家一則（最早那則）。"""
    best = {}
    for n in sorted(items, key=lambda n: n["ts"]):
        r = rank(n["source"])
        if r and r[1] not in best:
            best[r[1]] = (r[0], r[2], n)
    return len(best), sorted(best.items(), key=lambda kv: kv[1][0])[:3]


def _line(venue, label, date, count, top, headline=None):
    links = "、".join("[%s%s](%s)" % (name, "" if ranked else "＊", n["link"]) for name, (_, ranked, n) in top)
    title = (headline or top[0][1][2]["title"]).replace("<!--", "").replace("[", "［").replace("]", "］").replace("@", "＠")
    return "- [ ] 不採用｜%s **%s**（%s，%s）%s｜%s <!-- k:%s|%s -->" % (
        date[5:], venue, label, "%d 家報導" % count if count >= 2 else "單一來源", title, links, venue, date)


def build_issue(news, similar_items, state, now_ms):
    """回傳 (清單文字, 這次列出的 key)。"""
    lines, keys = [], []

    def seen(venue, date):
        return any(k.split("|")[0] == venue and abs(_ms(k.split("|")[1]) - _ms(date)) <= NEAR
                   for k in state["presented"] + keys)

    similar = []
    for x in similar_items:                                  # 儀表板正在顯示的類似場地，優先判斷
        same = [n for n in news if n["venues"][0] == x["venue"] and abs(n["ts"] - _ms(x["date"])) <= NEAR]
        count, top = top_media(same)
        if top and not seen(x["venue"], x["date"]):
            # 儀表板顯示的那一則放第一個連結，其他媒體接在後面
            r = rank(x["source"])
            if r:
                top = [(r[1], (r[0], r[2], x))] + [t for t in top if t[0] != r[1]][:2]
            similar.append(_line(x["venue"], "儀表板・" + x["kind"], x["date"], count, top, x["title"]))
            keys.append("%s|%s" % (x["venue"], x["date"]))
    for g in sorted(groups(news), key=lambda g: g["last"], reverse=True):
        if not g["kind"] or g["last"] < now_ms - LIST_DAYS * 86400000:
            continue
        count, top = top_media(g["items"])
        if not top:
            continue
        date = min(n["time"] for _, (_, _, n) in top)[:10]
        if not seen(g["venue"], date):
            lines.append(_line(g["venue"], g["kind"], date, count, top))
            keys.append("%s|%s" % (g["venue"], date))
    if not keys:
        return "", []
    text = ["請看原文，**不專業、不可信，或不是新的出租場地，就把前面的方框打勾**（手機網頁也可以）。",
            "沒打勾＝採用。勾了約 2 分鐘後儀表板與網頁就不再顯示；取消打勾會恢復。這張清單不用關閉。", ""]
    if similar:
        text += ["### 儀表板上的類似場地"] + similar + [""]
    if lines:
        text += ["### 其他開幕／翻新消息（近 %d 天）" % LIST_DAYS] + lines + [""]
    text.append("媒體依流量順序取前三大；＊＝沒有查到流量排名、依一般認知列入。名單在 `scripts/media.json`。")
    return "\n".join(text) + "\n", keys


def parse_ticks(issues):
    """只認 workflow 自己開的 Issue（公開 repo 任何人都能開 Issue，別人開的不算）。"""
    found = {}
    for i in issues:
        if (i.get("author") or {}).get("login") in BOT:
            for venue, date in TICKED.findall(i.get("body") or ""):
                found[(venue, date)] = {"venue": venue, "date": date}
    return sorted(found.values(), key=lambda r: (r["date"], r["venue"]))


def main(argv):
    state = load_state()
    if len(argv) == 2 and argv[0] == "--apply":
        state["rejected"] = parse_ticks(json.loads(Path(argv[1]).read_text(encoding="utf-8")))
        print("勾選不採用：%d 件" % len(state["rejected"]))
    elif len(argv) == 2 and argv[0] == "--issue":
        news = json.loads((ROOT / "docs" / "news.json").read_text(encoding="utf-8"))["news"]
        hub = json.loads((ROOT / "docs" / "hub.json").read_text(encoding="utf-8"))
        text, keys = build_issue([n for n in news if not is_rejected(n, state)], hub["similar"]["items"],
                                 state, time.time() * 1000)
        if keys:
            Path(argv[1]).write_text(text, encoding="utf-8")
            state["presented"] = (state["presented"] + keys)[-500:]
        print("這次要判斷：%d 件" % len(keys))
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a", encoding="utf-8") as f:
                f.write("items=%d\n" % len(keys))
    else:
        print(__doc__)
        return 1
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
