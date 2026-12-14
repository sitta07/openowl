"""English Coach: a Telegram bot that explains words you send and quizzes you on them during the day.

python -m openowl.agents.english_coach.agent    (deploy/openowl-english-coach.service keeps it running)

- Send an English or Thai word or phrase: the bot explains it (Thai meaning, part of speech, examples) and saves it.
- A few times a day it asks you about saved words that are due; reply with your answer and it grades you.
- Scheduling uses FSRS (py-fsrs, MIT), the spaced-repetition algorithm used by Anki.
Commands: /list  /stats  /quiz  /skip  /delete <word>  /help
"""
import difflib
import html
import random
import threading
import re
import sqlite3
import time
from datetime import datetime, timezone

import httpx
from fsrs import Card, Rating, Scheduler

from openowl.shared import config as C
from openowl.agents.english_coach.tools import lookup, dict_card
from openowl.shared.telegram import Bot as ChatBot

QUIZ_SLOTS = ("09:00", "12:30", "16:00", "20:00")   # local times to start a short review
PER_SLOT = 3                                          # words per review
ANSWER_TTL = 15 * 60          # after this, a message is a new word unless it replies to the question itself
REPLY_TTL = 6 * 3600          # a reply to the question message counts as the answer for this long
DB = C.DATA / "english.sqlite"
SCHED = Scheduler()

EXPLAIN = """You are an English teacher for a Thai adult learner (an AI engineer). The learner sends one English or Thai word or phrase.
Explain it in natural Thai, briefly and accurately. If you are not sure of a meaning, say so; never invent a word.
Answer in exactly these lines:
WORD: the English word or phrase (if the learner sent Thai, the most natural English equivalent)
MEANING: Thai meaning, short
POS: part of speech in English (noun, verb, adjective, phrase...)
EXAMPLE: one natural English example sentence
EXAMPLE_TH: the Thai translation of that sentence
TIP: one short tip in Thai, at most 15 words: usage, a common mistake, or a related word
Keep every line short; the reply is read on a phone.
Write MEANING, EXAMPLE_TH and TIP in Thai."""

GRADE = """You grade a Thai learner's answer in a vocabulary quiz. Be fair: accept synonyms, small typos and natural paraphrases.
Answer in exactly these lines:
RESULT: correct, almost or wrong
FEEDBACK: one short, friendly Thai sentence explaining what was right or missing"""


# ---------- storage ----------
def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB)
    con.execute("""CREATE TABLE IF NOT EXISTS words (word TEXT PRIMARY KEY, meaning TEXT, pos TEXT, example TEXT,
                   example_th TEXT, tip TEXT, card TEXT, added REAL, reviews INTEGER DEFAULT 0, correct INTEGER DEFAULT 0)""")
    con.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT)")
    return con


def get_state(con, key, default=""):
    row = con.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_state(con, key, value):
    con.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, str(value)))
    con.commit()


# ---------- model ----------
def ask(system: str, user: str, n: int = 200) -> dict:
    r = httpx.post(f"{C.OLLAMA}/api/chat", timeout=600, json={
        "model": C.CHAT_MODEL, "stream": False, "think": False, "keep_alive": C.KEEP_ALIVE,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "options": {**C.LLM_OPTIONS, "temperature": 0.2, "num_predict": n}})
    r.raise_for_status()
    out = {}
    for line in r.json()["message"]["content"].splitlines():
        m = re.match(r"\s*\**\s*([A-Z_]+)\s*\**\s*[:：]\s*(.*)", line)
        if m:
            out[m.group(1).lower()] = re.sub(r"\s*(?:นะ)?(?:ค่ะ|คะ|ครับ)(?=[\s.!?,]|$)", "", m.group(2)).strip().strip("*")
    return out


# ---------- telegram ----------
class Bot(ChatBot):
    def __init__(self):
        super().__init__("TG_ENGLISH_TOKEN")


e = html.escape


def card_text(w: dict) -> str:
    return (f"<b>{e(w['word'])}</b>  <i>{e(w['pos'])}</i>\n{e(w['meaning'])}\n\n"
            f"<i>{e(w['example'])}</i>\n{e(w['example_th'])}\n\n<b>Tip</b> {e(w['tip'])}")


def learn(bot: Bot, con, text: str) -> None:
    """Save at once, explain afterwards: the word is stored and confirmed in a second, and the explanation
    (which needs the local model, 30-60 s or more) replaces the confirmation when it is ready."""
    text = text.strip()[:80]
    row = con.execute("SELECT word FROM words WHERE lower(word) = lower(?)", (text,)).fetchone()
    if row:
        bot.send(f"มีคำว่า <b>{e(row[0])}</b> ในคลังแล้ว")
        return
    found = lookup(text)
    if found:
        # In the offline dictionary: save and answer at once, no model needed.
        if con.execute("SELECT 1 FROM words WHERE lower(word) = lower(?)", (found["word"],)).fetchone():
            bot.send(f"มีคำว่า <b>{e(found['word'])}</b> ในคลังแล้ว")
            return
        con.execute("INSERT INTO words (word, meaning, pos, example, example_th, tip, card, added) VALUES (?,?,?,?,?,?,?,?)",
                    (found["word"], found["meaning"], found["pos"], found["example"], "", found["tip"], Card().to_json(), time.time()))
        con.commit()
        total = con.execute("SELECT count(*) FROM words").fetchone()[0]
        bot.send(dict_card(found) + f"\nบันทึกแล้ว ({total} คำ)")
        return
    con.execute("INSERT INTO words (word, meaning, pos, example, example_th, tip, card, added) VALUES (?,?,?,?,?,?,?,?)",
                (text, "", "", "", "", "", Card().to_json(), time.time()))
    con.commit()
    total = con.execute("SELECT count(*) FROM words").fetchone()[0]
    mid = bot.send(f"บันทึก <b>{e(text)}</b> แล้ว ({total} คำ)\n<i>กำลังหาความหมาย…</i>")
    threading.Thread(target=explain_later, args=(bot, text, mid, total), daemon=True).start()


def explain_later(bot: Bot, text: str, mid: int | None, total: int) -> None:
    con = db()  # its own connection: this runs on another thread
    try:
        info = ask(EXPLAIN, text)
    except httpx.HTTPError:
        info = {}
    if not info.get("meaning"):
        bot.edit(mid, f"บันทึก <b>{e(text)}</b> แล้ว ({total} คำ)\n<i>ยังหาความหมายไม่ได้ จะลองใหม่ตอนทวน</i>")
        return
    w = {k: info.get(k, "") for k in ("word", "meaning", "pos", "example", "example_th", "tip")}
    w["word"] = w["word"] or text
    if w["word"].lower() != text.lower() and con.execute("SELECT 1 FROM words WHERE lower(word) = lower(?)", (w["word"],)).fetchone():
        w["word"] = text  # a Thai input whose English word is already saved: keep the user's text as the key
    con.execute("UPDATE words SET word = ?, meaning = ?, pos = ?, example = ?, example_th = ?, tip = ? WHERE lower(word) = lower(?)",
                (w["word"], w["meaning"], w["pos"], w["example"], w["example_th"], w["tip"], text))
    con.commit()
    bot.edit(mid, card_text(w) + f"\n\nบันทึกแล้ว ({total} คำ)")


def due_words(con) -> list[str]:
    now = datetime.now(timezone.utc)
    rows = con.execute("SELECT word, card FROM words WHERE meaning != ''").fetchall()  # explained words only
    due = [(Card.from_json(c).due, w) for w, c in rows if Card.from_json(c).due <= now]
    return [w for _, w in sorted(due)]


def ask_next(bot: Bot, con) -> bool:
    """Ask about the most overdue word. Returns False when nothing is due."""
    due = due_words(con)
    if not due:
        return False
    word = due[0]
    meaning = con.execute("SELECT meaning FROM words WHERE word = ?", (word,)).fetchone()[0]
    direction = random.choice(("en", "th"))
    if direction == "en":
        mid = bot.send(f"<b>ทวนศัพท์</b>\n<b>{e(word)}</b> แปลว่าอะไร\n<i>ตอบภายใน 15 นาที หรือกดตอบกลับข้อความนี้</i>")
    else:
        mid = bot.send(f"<b>ทวนศัพท์</b>\n“{e(meaning)}” ภาษาอังกฤษคือคำว่าอะไร\n<i>ตอบภายใน 15 นาที หรือกดตอบกลับข้อความนี้</i>")
    set_state(con, "pending", f"{word}\t{direction}\t{time.time()}\t{mid or 0}")
    return True


def grade(bot: Bot, con, answer: str) -> None:
    word, direction, asked = get_state(con, "pending").split("\t")[:3]
    set_state(con, "pending", "")
    w = dict(zip(("word", "meaning", "pos", "example", "example_th", "tip", "card"),
                 con.execute("SELECT word, meaning, pos, example, example_th, tip, card FROM words WHERE word = ?", (word,)).fetchone(),
                 strict=True))
    norm = lambda s: re.sub(r"[^a-z0-9ก-๙]", "", s.lower())
    note = None
    meanings = [norm(m.split("(")[0]) for m in re.split(r"[;·|,]", w["meaning"]) if norm(m.split("(")[0])]
    if direction == "th" and norm(answer) == norm(word):
        result, feedback = "correct", "ถูกต้องเป๊ะ"
    elif direction == "en" and any(m and (m in norm(answer) or norm(answer) in m) and len(norm(answer)) >= 2 for m in meanings):
        result, feedback = "correct", "ตรงกับความหมายในพจนานุกรม"  # matched without the model
    else:
        q = f"Word: {word}\nCorrect Thai meaning: {w['meaning']}\nQuestion: " + (
            f"What does '{word}' mean?" if direction == "en" else f"What is the English for '{w['meaning']}'?")
        with bot.working("กำลังตรวจคำตอบ…") as note:
            g = ask(GRADE, q + f"\nLearner's answer: {answer}", 120)
        result = g.get("result", "wrong").lower()
        result = next((r for r in ("correct", "almost", "wrong") if r in result), "wrong")
        feedback = g.get("feedback", "")
    rating = {"correct": Rating.Good, "almost": Rating.Hard, "wrong": Rating.Again}[result]
    card, _ = SCHED.review_card(Card.from_json(w["card"]), rating)
    con.execute("UPDATE words SET card = ?, reviews = reviews + 1, correct = correct + ? WHERE word = ?",
                (card.to_json(), int(result != "wrong"), word))
    con.commit()
    mark = {"correct": "<b>ถูก</b>", "almost": "<b>เกือบถูก</b>", "wrong": "<b>ยังไม่ถูก</b>"}[result]
    nxt = card.due.astimezone().strftime("%d/%m %H:%M")
    bot.edit(note, f"{mark} {e(feedback)}\n\n{card_text(w)}\n\n<i>ทวนอีกครั้ง {nxt}</i>")
    left = int(get_state(con, "slot_left", "0"))
    if left > 0:
        set_state(con, "slot_left", left - 1)
        ask_next(bot, con)


def command(bot: Bot, con, text: str) -> None:
    cmd, _, arg = text.partition(" ")
    if cmd in ("/start", "/help"):
        bot.send("พิมพ์คำศัพท์หรือวลีภาษาอังกฤษ (หรือภาษาไทย) มาได้เลย เดี๋ยวอธิบายให้และบันทึกไว้\n"
                 f"จะถามทวนวันละ {len(QUIZ_SLOTS)} รอบ ({', '.join(QUIZ_SLOTS)}) ตอบในแชตได้เลย\n\n"
                 "/quiz ทวนตอนนี้ · /skip ข้ามข้อนี้ · /list ดูคำทั้งหมด · /stats สถิติ · /delete คำ ลบคำ")
    elif cmd == "/list":
        rows = con.execute("SELECT word, meaning FROM words ORDER BY added DESC LIMIT 60").fetchall()
        bot.send("\n".join(f"• <b>{e(w)}</b> {e(m)}" for w, m in rows) or "ยังไม่มีคำในคลัง")
    elif cmd == "/stats":
        n, r, c = con.execute("SELECT count(*), coalesce(sum(reviews),0), coalesce(sum(correct),0) FROM words").fetchone()
        bot.send(f"คำในคลัง {n} คำ · ทวนแล้ว {r} ครั้ง · ตอบถูก {round(100 * c / r) if r else 0}% · ถึงรอบทวนตอนนี้ {len(due_words(con))} คำ")
    elif cmd == "/quiz":
        set_state(con, "slot_left", PER_SLOT - 1)
        if not ask_next(bot, con):
            bot.send("ตอนนี้ยังไม่มีคำที่ถึงรอบทวน เก่งมาก")
    elif cmd == "/delete" and arg.strip():
        n = con.execute("DELETE FROM words WHERE lower(word) = lower(?)", (arg.strip(),)).rowcount
        con.commit()
        bot.send("ลบแล้ว" if n else "ไม่เจอคำนี้")
    else:
        bot.send("ไม่รู้จักคำสั่งนี้ พิมพ์ /help")


def slot_due(con) -> bool:
    """True once per quiz slot, when the slot time has passed today and it has not run yet."""
    now = time.localtime()
    today = time.strftime("%Y-%m-%d", now)
    for slot in QUIZ_SLOTS:
        h, m = map(int, slot.split(":"))
        if (now.tm_hour, now.tm_min) >= (h, m) and (now.tm_hour - h) * 60 + now.tm_min - m < 90:
            key = f"{today} {slot}"
            if get_state(con, "last_slot") != key:
                set_state(con, "last_slot", key)
                return True
    return False


def is_answer(pending: str, msg: dict) -> bool:
    """A quiz answer is a reply to the question, or a message within 15 minutes of it that looks like an attempt.
    An English word that is nothing like the quiz word is a new word to save instead."""
    parts = pending.split("\t")
    asked, mid = float(parts[2]), int(parts[3]) if len(parts) > 3 else 0
    replied = (msg.get("reply_to_message") or {}).get("message_id")
    if replied and replied == mid:
        return time.time() - asked < REPLY_TTL
    if time.time() - asked >= ANSWER_TTL:
        return False
    return not looks_like_new_word(msg.get("text", "").strip(), parts[0])


def looks_like_new_word(text: str, quiz_word: str) -> bool:
    if not re.fullmatch(r"[A-Za-z][A-Za-z' -]{1,40}", text) or len(text.split()) > 3:
        return False
    # Close to the quiz word is an attempt (resilent for resilient); anything else is a word to save. The owner
    # mostly saves words, so a wrong guess saved as a word costs less than a new word graded as wrong.
    return difflib.SequenceMatcher(None, text.lower(), quiz_word.lower()).ratio() < 0.6


def main() -> None:
    bot, con = Bot(), db()
    # Load the model now, so the first word after a restart is not a cold start.
    threading.Thread(target=lambda: ask("Reply OK.", "hi", 1), daemon=True).start()
    offset = int(get_state(con, "offset", "0"))
    while True:
        try:
            for u in bot.updates(offset):
                offset = u["update_id"] + 1
                set_state(con, "offset", offset)
                msg = u.get("message") or {}
                if str(msg.get("chat", {}).get("id")) != bot.chat or not msg.get("text"):
                    continue  # only the owner
                text = msg["text"].strip()
                pending = get_state(con, "pending")
                if text.lower() in ("/skip", "ข้าม", "skip") and pending:
                    set_state(con, "pending", "")
                    bot.send("ข้ามไปก่อน เดี๋ยวถามใหม่รอบหน้า")
                elif text.startswith("/"):
                    command(bot, con, text)
                elif pending and is_answer(pending, msg):
                    grade(bot, con, text)
                else:
                    learn(bot, con, text)
            pending = get_state(con, "pending")
            if pending and time.time() - float(pending.split("\t")[2]) >= REPLY_TTL:
                set_state(con, "pending", "")
            if not get_state(con, "pending") and slot_due(con):
                set_state(con, "slot_left", PER_SLOT - 1)
                ask_next(bot, con)
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as err:
            print("error:", type(err).__name__, err, flush=True)
            time.sleep(10)


if __name__ == "__main__":
    main()
