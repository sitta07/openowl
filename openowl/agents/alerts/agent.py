"""Breaking alerts between briefings, and the weekly trend summary.

python -m openowl.agents.alerts.agent check     every 30 minutes (deploy/openowl-alerts.timer)
python -m openowl.agents.alerts.agent weekly    Sunday evening (deploy/openowl-weekly.timer)

Alerts are only for things that matter, so they do not become notification spam:
- Market Watch: a new SEC filing that can move a holding (8-K, offering, 13D, open-market insider buy or sell),
  or a holding moving 7% or more in a day.
- Model Radar: an official lab post that announces a model or product (OpenAI, Google AI, Hugging Face).
Each alert is sent once. Between 23:00 and 07:00 nothing is sent; it waits for the next check after 07:00.
"""
import html
import json
import re
import sqlite3
import sys
import time

import feedparser
import httpx

from openowl.shared import config as C
from openowl.shared import llm
from openowl.agents.market_watch import tools as mt
from openowl.shared.telegram import Bot

e = html.escape
MOVING_FORMS = {"8-K", "S-3", "424B5", "SC 13D", "6-K"}
LAUNCH = re.compile(r"\b(introduc|launch|releas|announc|now available|unveil)\w*|\bGPT-?\d|\bGemini \d|\bClaude\b|\bLlama \d", re.I)
LABS = [("OpenAI", "https://openai.com/news/rss.xml"), ("Google AI", "https://blog.google/technology/ai/rss/"),
        ("Hugging Face", "https://huggingface.co/blog/feed.xml")]


def db() -> sqlite3.Connection:
    con = sqlite3.connect(C.DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS alerts (key TEXT PRIMARY KEY, at REAL)")
    return con


def once(con, key: str) -> bool:
    """True the first time a key is seen; it is then remembered."""
    if con.execute("SELECT 1 FROM alerts WHERE key = ?", (key,)).fetchone():
        return False
    con.execute("INSERT INTO alerts VALUES (?, ?)", (key, time.time()))
    con.commit()
    return True


def quiet() -> bool:
    h = time.localtime().tm_hour
    return h >= 23 or h < 7


def market(con) -> list[str]:
    out = []
    for t in C.WATCHLIST:
        try:
            for f in mt.filings(t, days=3, n=10):
                if f["form"] in MOVING_FORMS and once(con, f"sec:{f['url']}"):
                    out.append(f"<b>[{e(t)}] เอกสาร SEC ใหม่: {e(f['form'])}</b> {e(f['kind'])} · {e(f['date'])}\n<a href=\"{e(f['url'], quote=True)}\">เปิดเอกสาร</a>")
            for tr in mt.insider_trades(t, days=3):
                if tr["action"] in ("ซื้อในตลาด", "ขายในตลาด") and once(con, f"insider:{tr['url']}:{tr['shares']}:{tr['price']}"):
                    out.append(f"<b>[{e(t)}] ผู้บริหาร{e(tr['action'])}</b> {e(tr['who'])} ({e(tr['role'])}) {tr['shares']:,} หุ้น"
                               + (f" ราคา {tr['price']}" if tr["price"] else "") + f" · {e(tr['date'])}\n<a href=\"{e(tr['url'], quote=True)}\">Form 4</a>")
            q = mt.quote(t)
            if abs(q["day_change_pct"]) >= 7 and once(con, f"move:{t}:{q['as_of'][:5]}"):
                out.append(f"<b>[{e(t)}] เคลื่อนไหวแรง {q['day_change_pct']:+.2f}%</b> ราคา {q['price']} {e(q['currency'])} · {e(q['as_of'])}\nถาม Market Watch ได้ว่า <b>{e(t)} ทำไม{'ขึ้น' if q['day_change_pct'] > 0 else 'ลง'}</b>")
        except (httpx.HTTPError, KeyError, ValueError, IndexError) as err:
            print("market alert error:", t, type(err).__name__, flush=True)
    return out


def labs(con) -> list[str]:
    out = []
    for name, url in LABS:
        try:
            feed = feedparser.parse(httpx.get(url, headers={"User-Agent": C.UA}, timeout=20).content)
        except httpx.HTTPError:
            continue
        for x in feed.entries[:10]:
            ts = time.mktime(x.published_parsed) if x.get("published_parsed") else 0
            if time.time() - ts > 6 * 3600 or not LAUNCH.search(x.get("title", "")):
                continue  # only fresh announcements
            if once(con, f"lab:{x.get('link')}"):
                out.append(f"<b>{e(name)}: {e(x.get('title', ''))}</b>\n<a href=\"{e(x.get('link', ''), quote=True)}\">อ่านประกาศ</a>")
    return out


def check() -> None:
    if quiet():
        return
    con = db()
    first = not con.execute("SELECT 1 FROM alerts LIMIT 1").fetchone()
    if first:
        market(con), labs(con)  # first run: remember what already exists, alert only on what comes after
        return
    for token, items, head in (("TG_MARKET_TOKEN", market(con), "แจ้งเตือน Market Watch"),
                               ("TG_RADAR_TOKEN", labs(con), "แจ้งเตือน Model Radar")):
        if items:
            Bot(token).send(f"<i>{head}</i>\n\n" + "\n\n".join(items[:5]) + ("\n\n<i>ข้อมูลเท่านั้น ไม่ใช่คำแนะนำการลงทุน</i>" if "MARKET" in token else ""))


WEEKLY = """You write a weekly AI trend note in natural Thai for an AI engineer who invests.
Use ONLY the HEADLINES below (this week's briefing stories). Find the 3 to 4 themes that came up most, and for each
write one short paragraph: what kept happening and why it matters. Every number must appear in HEADLINES.
Keep names and technical terms in English. No investment advice, no polite particles, no emoji, no markdown.
Start each theme with its title on its own line."""


def weekly() -> None:
    con = sqlite3.connect(C.DB_PATH)
    rows = con.execute("SELECT desk, headline_th, summary_th FROM sent WHERE sent_at > ? ORDER BY sent_at",
                       (time.time() - 7 * 86400,)).fetchall()
    if len(rows) < 5:
        return
    facts = json.dumps([{"desk": d, "headline": h, "summary": s} for d, h, s in rows], ensure_ascii=False)
    msgs = [{"role": "system", "content": WEEKLY}, {"role": "user", "content": f"HEADLINES:\n{facts[:6000]}"}]
    text = ""
    for _ in range(2):
        text = llm.tidy(llm.chat(msgs, 700))
        bad = [n for n in llm._digits(text) if n not in llm._digits(facts)]
        if not bad and not llm.ADVICE.search(text):
            break
        msgs.append({"role": "user", "content": "Remove numbers not in HEADLINES and any advice. Rewrite in Thai."})
    week = time.strftime("%d/%m", time.localtime(time.time() - 6 * 86400)) + "–" + time.strftime("%d/%m")
    Bot("TG_WORLD_TOKEN").send(f"<b>OpenOwl · แนวโน้มประจำสัปดาห์</b>\n<i>{week} · จาก {len(rows)} ข่าวที่ส่งในสัปดาห์นี้</i>\n\n{e(text)}")


if __name__ == "__main__":
    {"check": check, "weekly": weekly}[sys.argv[1]]()
