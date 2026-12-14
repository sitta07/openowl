"""Model Radar, interactive: ask about AI models and get answers from Hugging Face data.

python -m openowl.agents.model_radar.agent    (deploy/openowl-model-radar.service keeps it running)

Tools: search models, read one model's facts (size, licence, downloads, files), estimate whether it runs on this
Pi, list what is trending now, and recall the models the morning briefing already covered.
The Pi estimate uses this board's own measurements (see docs/engineering-log.md): a 4B Q4 model (2.3 GB)
generates ~4.4-5 tok/s, i.e. about 11 GB/s of memory bandwidth; 8 GB RAM leaves ~6.5 GB for a model.
"""
import html
import json
import re
import sqlite3
import time

import httpx

from openowl.shared import config as C
from openowl.shared import llm
from openowl.agents.model_radar import tools
from openowl.agents.model_radar.tools import HF, search, model, pi_estimate, trending, recall
from openowl.shared.telegram import Bot, serve

e = html.escape
ANSWER = """You are Model Radar, an assistant for a Thai AI engineer who runs models on a Raspberry Pi 5 (8 GB).
Answer in natural Thai, 3 to 6 short sentences, using ONLY the DATA. Every number must appear in DATA.
Keep model names, licences and technical terms in English. Say clearly whether it fits on the Pi and how fast, from pi_estimate.
If DATA does not answer the question, say so. No polite particles, no emoji, no markdown."""
TRENDING = re.compile(r"มาแรง|trending|ใหม่|new|ล่าสุด|latest|เทรนด์", re.I)
RECALL = re.compile(r"เมื่อเช้า|ข่าวที่ส่ง|สัปดาห์นี้|this week|briefing|สรุปที่ส่ง", re.I)


def answer(bot: Bot, text: str) -> None:
    with bot.working("กำลังค้นข้อมูลโมเดล…") as note:
        reply_to(bot, note, text)


def reply_to(bot: Bot, note: int | None, text: str) -> None:
    data, links = {}, []
    ids = re.findall(r"\b([\w.-]+/[\w.-]+)\b", text)
    if RECALL.search(text):
        data["sent_this_week"] = recall()
        links = [(x["headline"], x["url"]) for x in data["sent_this_week"]]
    elif TRENDING.search(text) and not ids:
        data["trending_new_models"] = trending()
        links = [(x["id"], f"https://huggingface.co/{x['id']}") for x in data["trending_new_models"]]
    else:
        if not ids:
            words = " ".join(re.findall(r"[A-Za-z][\w.-]*", text))
            hits = search(words) if words else []
            data["search"] = hits
            ids = [h["id"] for h in hits[:1]]
        for mid in ids[:2]:
            try:
                m = model(mid)
            except (httpx.HTTPError, KeyError, ValueError):
                continue
            m["pi_estimate"] = pi_estimate(m)
            data.setdefault("models", []).append(m)
            links.append((m["id"], m["url"]))
    if not any(data.values()):
        bot.edit(note, "ไม่เจอโมเดลที่ถาม ลองพิมพ์ชื่อแบบ <b>Qwen/Qwen4-35B-A3B</b> หรือถามว่า <b>ช่วงนี้โมเดลไหนมาแรง</b>")
        return
    facts = json.dumps(data, ensure_ascii=False)
    msgs = [{"role": "system", "content": ANSWER}, {"role": "user", "content": f"DATA:\n{facts}\n\nQUESTION: {text}"}]
    reply = ""
    for _ in range(2):
        reply = llm.tidy(llm.chat(msgs, 320, C.CHAT_MODEL))
        bad = llm.loose_unsupported(reply, facts)
        if not bad:
            break
        msgs.append({"role": "user", "content": f"These numbers are not in DATA, remove them: {', '.join(bad)}. Rewrite in Thai."})
    else:
        reply = "สรุปจากข้อมูลให้ชัดไม่ได้ ดูลิงก์ด้านล่างแทน"
    tail = "\n".join(f"• <a href=\"{e(u, quote=True)}\">{e(t)}</a>" for t, u in links[:8])
    bot.edit(note, f"{e(reply)}" + (f"\n\n{tail}" if tail else "") + "\n\n<i>ข้อมูลจาก Hugging Face · ความเร็วบน Pi เป็นการประมาณจากที่วัดจริงบนเครื่องนี้</i>")


HELP = ("ถามเรื่องโมเดล AI ได้เลย เช่น <b>Qwen/Qwen4-35B-A3B รันบน Pi ได้ไหม</b> · <b>ช่วงนี้โมเดลไหนมาแรง</b> · "
        "<b>Llama 3.2 1B license อะไร</b> · <b>สัปดาห์นี้ส่งข่าวโมเดลอะไรไปบ้าง</b>\nข้อมูลจาก Hugging Face และประวัติข่าวที่ส่งไปแล้ว")


def main() -> None:
    bot = Bot("TG_RADAR_TOKEN")
    serve(bot, lambda text: answer(bot, text), HELP)


if __name__ == "__main__":
    main()
