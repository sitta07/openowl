"""Market Watch, interactive: ask about a stock and the bot answers from live data.

python -m openowl.agents.market_watch.agent    (deploy/openowl-market-watch.service keeps it running)

The question picks the tools (price and chart, earnings date, recent news), the data is fetched, a chart
is sent at once, then the local model writes a short Thai answer from that data only. Numbers that are not
in the data make the answer fail and it is rewritten once; investment advice is not allowed.
"""
import html
import json
import re
import time

import httpx

from openowl.shared import config as C
from openowl.shared import llm
from openowl.agents.market_watch import tools as mt
from openowl.shared.telegram import Bot, serve

ANSWER = """You are Market Watch, a careful market assistant for one Thai investor who follows the WATCHLIST stocks (any other stock may be asked about too).
Answer the question in natural Thai, 3 to 5 short sentences, using ONLY the DATA below. Never mention the word DATA; just state the facts.
Every number you write must appear in DATA. Keep company names, tickers and technical terms (data center, GPU, AI) in English.
For insider trades, say who did what; tax withholding and awards are routine, open-market sales or buys matter more.
Prices are closing or latest prices at quote.as_of (day/month time); say that date instead of "today" when it is not today.
If DATA has news items, always say in one or two sentences what those headlines report (as reports, not facts); never say there is no news when the list is not empty.
month_change_pct is over one month, not one week.
Never recommend buying, selling or holding, and never predict prices. If DATA does not answer the question, say so.
No polite particles (ค่ะ, ครับ), no emoji, no markdown."""

PRICE = re.compile(r"ราคา|กราฟ|เท่าไร|เท่าไหร่|ขึ้น|ลง|price|chart|today|วันนี้|เป็นไง", re.I)
HOW = re.compile(r"เป็นไง|เป็นยังไง|how", re.I)  # "how is it doing": price and the news behind the move
EARN = re.compile(r"งบ|ประกาศ|earning|รายได้|eps|guidance", re.I)
SEC = re.compile(r"sec|8-k|10-q|10-k|form ?4|insider|ผู้บริหาร|ซื้อขายหุ้น|เอกสาร|filing|ยื่น|เพิ่มทุน", re.I)
NEWS = re.compile(r"ข่าว|news|ทำไม|why|เกิดอะไร|เพราะ", re.I)
e = html.escape


def gather(question: str, tickers: list[str]) -> tuple[dict, list[bytes]]:
    """Run the tools the question asks for. With no clear intent: price and news."""
    want_price, want_earn, want_news = PRICE.search(question), EARN.search(question), NEWS.search(question)
    want_sec = SEC.search(question)
    if not (want_price or want_earn or want_news or want_sec) or HOW.search(question):
        want_price = want_news = True
    data, charts = {}, []
    for t in tickers[:3]:
        d = {}
        try:
            if want_price:
                q = mt.quote(t)
                charts.append(mt.chart_png(q))
                d["quote"] = {k: v for k, v in q.items() if k not in ("closes", "times")}
            if want_earn:
                d["earnings"] = mt.earnings(t)
            if want_sec:
                d["sec_filings"] = [{k: v for k, v in f.items() if k != "raw"} for f in mt.filings(t)]
                d["insider_trades"] = mt.insider_trades(t)
            if want_news:
                seen, items = set(), []
                for n in mt.news(t):
                    if n["title"] not in seen:  # the same wire story runs on several sites
                        seen.add(n["title"])
                        items.append(n)
                d["news"] = items[:4]
        except (httpx.HTTPError, KeyError, ValueError, IndexError) as err:
            d["error"] = f"data unavailable: {type(err).__name__}"
        data[t] = d
    return data, charts


LAST = {"tickers": [], "at": 0.0}  # the stocks of the conversation, so "มีข่าวไรบ้าง" follows "NVDA เป็นไง"


def answer(bot: Bot, text: str) -> None:
    tickers = mt.resolve(text)
    if not tickers and re.search(r"พอร์ต|หุ้นฉัน|หุ้นผม|portfolio|ทั้งหมด", text, re.I):
        tickers = list(C.WATCHLIST)
    if not tickers and time.time() - LAST["at"] < 1800:
        tickers = LAST["tickers"]
    if tickers:
        LAST.update(tickers=tickers, at=time.time())
    if not tickers:
        bot.send("ระบุหุ้นด้วยนะ เช่น <b>NVDA วันนี้เป็นไง</b> · <b>MSFT ประกาศงบเมื่อไหร่</b> · <b>ข่าว TSM</b> · หรือพิมพ์ <b>พอร์ต</b> ดูทุกตัวที่ถือ")
        return
    with bot.working(f"กำลังดูข้อมูล {', '.join(tickers[:3])}…") as note:
        reply_to(bot, note, text, tickers)


def reply_to(bot: Bot, note: int | None, text: str, tickers: list[str]) -> None:
    data, charts = gather(text, tickers)
    for png, t in zip(charts, [t for t in tickers[:3] if "quote" in data.get(t, {})], strict=False):
        q = data[t]["quote"]
        bot.photo(png, name="chart.png", mime="image/png", caption=f"<b>{e(t)}</b> {q['price']} {e(q['currency'])} · วันนี้ {q['day_change_pct']:+.2f}% · 1 เดือน {q['month_change_pct']:+.2f}%\n<i>Yahoo Finance · {e(q['as_of'])}</i>")
    facts = json.dumps(data, ensure_ascii=False)
    msgs = [{"role": "system", "content": ANSWER}, {"role": "user", "content": f"NOW: {time.strftime('%d/%m %H:%M')}\nDATA:\n{facts}\n\nQUESTION: {text}"}]
    reply = ""
    for _ in range(2):
        reply = llm.tidy(llm.chat(msgs, 300, C.CHAT_MODEL))
        bad = llm.loose_unsupported(reply, facts)
        if llm.ADVICE.search(reply):
            bad.append("investment advice")
        if not bad:
            break
        msgs.append({"role": "assistant", "content": reply})
        msgs.append({"role": "user", "content": f"Remove these, they are not in DATA or not allowed: {', '.join(bad)}. Rewrite in Thai."})
    else:
        reply = "ข้อมูลที่ได้มาตอบให้ชัดไม่ได้ ดูกราฟและข่าวด้านล่างแทน"
    links = []
    for d in data.values():
        for n in d.get("news", []):
            links.append(f"• <a href=\"{e(n['link'], quote=True)}\">{e(n['title'])}</a> <i>{e(n['source'])}</i>")
    docs = []
    for t, d in data.items():
        for f in d.get("sec_filings", [])[:5]:
            docs.append(f"• {e(t)} <a href=\"{e(f['url'], quote=True)}\">{e(f['form'])}</a> {e(f['kind'])} · {e(f['date'])}")
    tail = ("\n\n<b>ข่าวที่ใช้ตอบ</b>\n" + "\n".join(links[:6])) if links else ""
    tail += ("\n\n<b>เอกสาร SEC</b>\n" + "\n".join(docs)) if docs else ""
    bot.edit(note, f"{e(reply)}{tail}\n\n<i>ข้อมูลเท่านั้น ไม่ใช่คำแนะนำการลงทุน</i>")


HELP = ("ถามเรื่องหุ้นได้เลย เช่น <b>NVDA วันนี้เป็นไง</b> · <b>MSFT ประกาศงบเมื่อไหร่</b> · <b>ข่าว TSM</b> · "
        "<b>ผู้บริหาร NVDA ขายหุ้นไหม</b> · <b>พอร์ต</b> · หุ้นนอกพอร์ตก็ถามได้ เช่น <b>rklb เป็นไง</b> หรือ <b>rocket lab มีข่าวไร</b>\nตอบจากข้อมูลจริง: ราคาและกราฟ (Yahoo Finance), วันประกาศงบ, "
        "ข่าว 3 วันล่าสุด, เอกสาร SEC และการซื้อขายของผู้บริหาร (Form 4)")


def main() -> None:
    bot = Bot("TG_MARKET_TOKEN")
    serve(bot, lambda text: answer(bot, text), HELP)


if __name__ == "__main__":
    main()
