"""AI News, interactive: ask about AI news, or paste a link to have it summarised.

python -m openowl.agents.ai_news.agent    (deploy/openowl-ai-news.service keeps it running)

Tools: search the last week of news (Google News), recall stories the briefing already sent, and read and
summarise an article from a link. Answers come from the fetched text only, with links.
"""
import html
import json
import re
import sqlite3
import time
import urllib.parse

import feedparser
import httpx
import trafilatura
from googlenewsdecoder import gnewsdecoder

from openowl.shared import config as C
from openowl.shared import llm
from openowl.agents.ai_news import tools
from openowl.agents.ai_news.tools import search, recall, read
from openowl.shared.telegram import Bot, serve

e = html.escape
URL = re.compile(r"https?://\S+")
ANSWER = """You are AI News, a news assistant for a Thai AI engineer.
Answer in natural Thai, 3 to 6 short sentences, using ONLY the DATA (headlines, summaries or article text).
Treat headlines as reports, not confirmed facts. Every number must appear in DATA. Keep names and technical terms in English.
Never recommend buying or selling stocks. If DATA does not answer the question, say so. No polite particles, no emoji, no markdown."""
RECALL = re.compile(r"เมื่อเช้า|ข่าวที่ส่ง|สรุปที่ส่ง|briefing|วันนี้ส่ง", re.I)
STOP = {"ข่าว", "news", "มี", "อะไร", "บ้าง", "ไหม", "สัปดาห์นี้", "วันนี้", "ล่าสุด", "เกี่ยวกับ", "เรื่อง", "ช่วงนี้"}


def answer(bot: Bot, text: str) -> None:
    with bot.working("กำลังค้นข่าว…") as note:
        reply_to(bot, note, text)


def reply_to(bot: Bot, note: int | None, text: str) -> None:
    data, links = {}, []
    if (m := URL.search(text)):
        art = read(m.group(0))
        if not art["text"]:
            bot.edit(note, "เปิดลิงก์นี้อ่านไม่ได้ (อาจต้องล็อกอินหรือถูกบล็อก)")
            return
        data["article"] = art
        links = [(art["title"] or art["url"], art["url"])]
    elif RECALL.search(text):
        data["sent"] = recall(2)
        links = [(x["headline"], x["url"]) for x in data["sent"]]
    else:
        words = [w for w in re.findall(r"[A-Za-z][\w.+-]*|[ก-๙]{3,}", text) if w.lower() not in STOP]
        q = " ".join(words) or "AI"
        data["sent_before"] = recall(7, words[0]) if words else []
        data["news_last_7_days"] = search(q)
        links = [(x["title"], x["link"]) for x in data["news_last_7_days"][:6]]
    facts = json.dumps(data, ensure_ascii=False)
    msgs = [{"role": "system", "content": ANSWER}, {"role": "user", "content": f"DATA:\n{facts}\n\nQUESTION: {text}"}]
    reply = ""
    for _ in range(2):
        reply = llm.tidy(llm.chat(msgs, 320, C.CHAT_MODEL))
        bad = llm.loose_unsupported(reply, facts)
        if llm.ADVICE.search(reply):
            bad.append("investment advice")
        if not bad:
            break
        msgs.append({"role": "user", "content": f"Remove these, they are not in DATA or not allowed: {', '.join(bad)}. Rewrite in Thai."})
    else:
        reply = "สรุปจากข้อมูลให้ชัดไม่ได้ ดูลิงก์ด้านล่างแทน"
    tail = "\n".join(f"• <a href=\"{e(u, quote=True)}\">{e(t)}</a>" for t, u in links[:6])
    bot.edit(note, e(reply) + (f"\n\n{tail}" if tail else ""))


HELP = ("ถามเรื่องข่าว AI ได้เลย เช่น <b>ข่าว OpenAI สัปดาห์นี้</b> · <b>Anthropic มีอะไรใหม่</b> · <b>เมื่อเช้าส่งข่าวอะไรไป</b>\n"
        "หรือวางลิงก์ข่าว เดี๋ยวสรุปให้")


def main() -> None:
    bot = Bot("TG_WORLD_TOKEN")
    serve(bot, lambda text: answer(bot, text), HELP)


if __name__ == "__main__":
    main()
