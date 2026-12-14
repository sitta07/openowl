"""Grounded summaries with the local model, and checks that every number and quote comes from the source."""
import difflib
import re
import time

import httpx

from openowl.shared import config as C

SYSTEM = """You are OpenOwl's briefing editor, a news editor writing a short daily briefing in natural Thai for one reader: an AI engineer in Thailand who also invests.
STRICT RULES:
1. Use ONLY the SOURCE text below. Never add facts, numbers, names, quotes or events from your own knowledge.
2. Keep the original meaning. Do not turn opinions, plans or rumors into facts.
3. If the source is only a headline, say only what the headline says.
4. Every number you write must appear in the source exactly as digits. Do not add numbers that are not in the source.
5. Write every field in Thai, even when the source is English. Names and technical terms stay in English.
6. If the source is too thin for a paragraph, write less rather than pad; say plainly that the source gives no more detail.
7. A short direct quote from the source is welcome, in Thai translation inside quotation marks, with who said it.
STYLE: a Thai news feature like a good business newspaper: full sentences, concrete facts, who said what, dates and numbers from the source. Write every company, product and person name in English letters exactly as in the source (Nvidia, Jensen Huang, OpenAI), never in Thai spelling. No polite particles (ค่ะ, ครับ). No hype words, no clickbait, no emoji. Explain simply.
The story is 2-3 plain paragraphs, about 700-900 Thai characters in total. No section labels, no generic advice, and never say the same fact twice.
Answer in exactly these six lines and nothing else (each paragraph on ONE line):
HEADLINE: Thai headline, plain and factual, at most 90 characters
WHAT: paragraph 1, 2-3 Thai sentences: what happened, who, when, the key numbers
WHY: paragraph 2, 2-3 Thai sentences: NEW details not in paragraph 1: background, who said what, consequences
TAKEAWAY: paragraph 3, 1-2 Thai sentences with what happens next ONLY if the source says so; otherwise write -
STATUS: confirmed, reported, rumor or opinion
SUBJECT: the one person, company or AI model the story is mainly about, in English as in the source (for a picture)
EXAMPLE of the voice (do not copy the content):
HEADLINE: OpenAI เปิดตัวโมเดลใหม่เน้นงาน Coding ราคาเท่าเดิม
WHAT: OpenAI เปิดตัวโมเดลใหม่สำหรับงานเขียนโค้ดเมื่อวันที่ 12 ธันวาคม โดยแก้โค้ดได้หลายไฟล์ในโปรเจกต์เดียว และเปิดให้ใช้ผ่าน API ในราคาเท่ารุ่นก่อน บริษัทระบุว่าคะแนน Terminal-Bench ขึ้นเป็น 67.3%
WHY: การแข่งขันด้านโมเดลเขียนโค้ดร้อนแรงขึ้นตลอดปีนี้ หลังคู่แข่งหลายรายเปิดตัวเครื่องมือ Agent สำหรับ Developer ผู้บริหารของ OpenAI กล่าวว่า "เป้าหมายคือให้ Developer ทำงานทั้งโปรเจกต์ได้ใน Workflow เดียว"
TAKEAWAY: บริษัทระบุว่าจะเปิดให้ผู้ใช้ ChatGPT รุ่นฟรีลองใช้ภายในเดือนมกราคม
STATUS: confirmed
SUBJECT: OpenAI"""

FIELDS = ("headline", "what", "why", "takeaway", "status", "subject")
STATUSES = ("confirmed", "reported", "rumor", "opinion")


def parse(text: str) -> dict:
    """Read the five labelled lines. Plain text instead of a JSON grammar: grammar-constrained decoding ran
    at 2.6 tok/s on the Pi against ~4.4 without it, and once crashed the Ollama runner."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*\**\s*(HEADLINE|WHAT|WHY|TAKEAWAY|STATUS|SUBJECT)\s*\**\s*[:：]\s*(.*)", line, re.I)
        if m:
            out[m.group(1).lower()] = m.group(2).strip().strip("*").strip()
    st = out.get("status", "").lower()
    out["status"] = next((x for x in STATUSES if x in st), "reported")
    return out


NUM = re.compile(r"\d[\d,.]*\d|\d")
QUOTE = re.compile(r"[\"“”]([^\"“”]{8,})[\"“”]")
PARTICLE = re.compile(r"\s*(?:นะ)?(?:ค่ะ|คะ|ครับ|คับ)(?=[\s.!?…,]|$)")


def _digits(s: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in NUM.findall(s)}


def loose_unsupported(text: str, facts: str) -> list[str]:
    """Numbers in a chat answer that are not in the data, allowing honest rounding (23.3 for 23.26, 127.5 for 127.53)."""
    have = []
    for f in _digits(facts):
        try:
            have.append(float(f))
        except ValueError:
            pass
    bad = []
    for n in _digits(text):
        try:
            x = float(n)
        except ValueError:
            continue
        places = len(n.split(".")[1]) if "." in n else 0
        if not any(round(h, places) == x or round(abs(h), places) == x for h in have):
            bad.append(n)
    return bad


def unsupported(story: dict, source: str) -> list[str]:
    """Numbers and quotes in the summary that are not in the source text."""
    src_nums = _digits(source)
    text = " ".join(story[k] for k in ("headline", "what", "why", "takeaway"))
    bad = [n for n in _digits(text) if n not in src_nums]
    low = source.lower()
    bad += [q for q in QUOTE.findall(text) if q.lower() not in low]
    return bad


NAME = re.compile(r"\b[A-Z][A-Za-z0-9.&'-]{2,}\b")
GENERIC = {"The", "This", "That", "How", "Why", "What", "New", "After", "With", "From", "Over", "Into", "For", "And",
           "Says", "Say", "Report", "Reports", "Stock", "Stocks", "Shares", "Its", "Not", "Here", "Inc", "Corp",
           "Web", "Raw", "Text", "Guide", "Step", "From", "Models", "Model", "Data", "Your", "You"}


def names(title: str, source: str) -> list[str]:
    """Proper names in the headline: capitalised there and also capitalised mid-sentence in the source
    (title case makes every headline word look like a name)."""
    body = set(re.findall(r"(?<=[a-z,;] )[A-Z][A-Za-z0-9.&'-]{2,}", source))
    return list(dict.fromkeys(w for w in NAME.findall(title) if w not in GENERIC and (w in body or w.isupper())))


def missing_names(story: dict, title: str, source: str) -> list[str]:
    """Names from the source headline must appear in Latin script in the summary. This catches both a
    summary of the wrong article (extraction picked another story on the page) and names turned into
    Thai spelling (เจนเซน instead of Jensen)."""
    want = names(title, source)
    if not want:
        return []
    text = story["headline"] + " " + story["what"]
    found = [w for w in want if w.lower() in text.lower()]
    return [] if len(found) >= max(1, len(want) // 2) else want


def thai_share(story: dict, keys=("headline", "what", "why", "takeaway")) -> float:
    text = "".join(story[k] for k in keys)
    letters = [ch for ch in text if ch.isalpha()]
    return sum("ก" <= ch <= "๛" for ch in letters) / max(1, len(letters))


def clip(s: str, limit: int) -> str:
    """Keep whole sentences (Thai separates them with spaces) up to the limit."""
    if len(s) <= limit:
        return s
    cut = s.rfind(" ", 0, limit)
    out = s[: cut if cut > limit // 2 else limit].rstrip()
    if out.count("(") > out.count(")"):
        out = out[: out.rfind("(")].rstrip()  # never leave a bracket open
    return out + ("" if cut > limit // 2 else "…")


def drop_repeats(story: dict) -> dict:
    """Cut any stretch of 30+ characters that repeats earlier text (the 8B tends to restate paragraph 1 later)."""
    earlier = story.get("what", "")
    for k in ("why", "takeaway"):
        text = story.get(k, "")
        for m in sorted(difflib.SequenceMatcher(None, earlier, text, autojunk=False).get_matching_blocks(), key=lambda m: -m.b):
            if m.size >= 30:
                text = text[:m.b] + text[m.b + m.size:]
        story[k] = re.sub(r"\s{2,}", " ", text).strip(" -–,")
        earlier += " " + story[k]
    return story


def tidy(s: str) -> str:
    return re.sub(r"\s{2,}", " ", PARTICLE.sub("", s)).strip()


def chat(msgs: list[dict], n: int = 420, model: str | None = None, ctx: int | None = None) -> str:
    """One Ollama call. A crashed runner answers 500 and restarts by itself, so try again twice."""
    for wait in (10, 45, 0):  # a 500 is usually a model swap or a restarted runner; give it time
        try:
            r = httpx.post(f"{C.OLLAMA}/api/chat", timeout=600, json={
                # The news model leaves RAM ten minutes after the briefing; the chat model stays loaded.
                "model": model or C.MODEL, "messages": msgs, "stream": False, "think": False,
                "keep_alive": C.KEEP_ALIVE if (model or C.MODEL) == C.CHAT_MODEL else C.NEWS_KEEP_ALIVE,
                "options": {**C.LLM_OPTIONS, **({"num_ctx": ctx} if ctx else {}), "num_predict": n}})
            r.raise_for_status()
            return r.json()["message"]["content"]
        except httpx.HTTPError:
            if not wait:
                raise
            time.sleep(wait)
    return ""


ADVICE = re.compile(r"ควร(ซื้อ|ขาย|ถือ|ลงทุน|พิจารณา.{0,30}(ลงทุน|หุ้น|ทางเลือก))|น่าลงทุน|น่าซื้อ|ทางเลือก(ที่ดีกว่า)?ในการลงทุน|เข้าซื้อ|ถือหุ้นต่อ")

NAMEFIX = """List every company, product or person name that the Thai text below writes in Thai script instead of English letters.
One per line as: Thai spelling => English name exactly as in the names list. If there are none, write NONE.
Do not rewrite the text."""


def restore_names(story: dict, source: str) -> dict:
    """Small models still spell names in Thai (บรอดแคสต์ for Broadcom). Ask only for the mapping, which is short,
    and replace it in code, so the text itself is not rewritten."""
    known = sorted(set(NAME.findall(source)) - GENERIC)[:40]
    if not known:
        return story
    text = "\n".join(story[k] for k in ("headline", "what", "why", "takeaway"))
    out = chat([{"role": "system", "content": NAMEFIX},
                {"role": "user", "content": f"NAMES: {', '.join(known)}\nTEXT:\n{text}"}], 80)
    for line in out.splitlines():
        m = re.match(r"\s*(.+?)\s*=>\s*(.+?)\s*$", line)
        if m and re.search(r"[ก-๙]", m.group(1)) and m.group(2) in known:
            for k in ("headline", "what", "why", "takeaway"):
                story[k] = story[k].replace(m.group(1), m.group(2))
    return story


def summarize(item: dict, source: str, desk_lens: str) -> tuple[dict | None, str]:
    """Return (story, note). story is None when the model's text fails verification twice."""
    depth = {"article": "full article", "card": "model card", "facts": "model facts only",
             "feed": "feed summary", "headline": "headline only"}[item.get("depth", "feed")]
    # Every desk: no investment advice, ever (a World AI takeaway once said "investors should consider Broadcom").
    extra = "\nNever recommend buying, selling or holding any stock, and never say one company is the better investment."
    if item.get("ticker"):
        extra = (f"\nThe reader holds the stock {item['ticker']}. In the last paragraph, say which facts in the source could matter for that stock. "
                 "Never recommend buying, selling or holding, and never say one stock is a better investment.")
    user = (f"DESK: {desk_lens}{extra}\nSOURCE NAME: {item['source']}\nSOURCE DEPTH: {depth}\n"
            f"SOURCE TITLE: {item['title']}\nSOURCE:\n{source}\n\nเขียนทุกช่องเป็นภาษาไทย")
    note = ""
    for attempt in range(2):
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
        if attempt:
            msgs.append({"role": "user", "content": f"Fix and rewrite: {', '.join(note.split('|'))}. Use only the source. เขียนทุกช่องเป็นภาษาไทย"})
        story = parse(chat(msgs, 1100, ctx=C.BRIEF_CTX))
        story = {k: tidy(v) if isinstance(v, str) else v for k, v in story.items()}
        for k, lim in (("headline", 100), ("what", 420), ("why", 420), ("takeaway", 220)):
            story[k] = clip(story.get(k, ""), lim)
        story = drop_repeats(story)
        if not all(story.get(k) for k in ("headline", "what")):
            note = "empty fields"
            continue
        bad = unsupported(story, item["title"] + " " + source)
        if ADVICE.search(story["why"] + " " + story["takeaway"]):
            bad.append("remove the investment advice; state only what the facts change")
        gone = missing_names(story, item["title"], source)
        if gone:
            bad.append("keep these names in English and make sure the summary is about this headline: " + ", ".join(gone[:5]))
        if thai_share(story) < 0.5:
            bad.append("text must be in Thai")
        elif thai_share(story, ("headline",)) < 0.3:
            bad.append("the headline must be in Thai")
        if not bad:
            return restore_names(story, item["title"] + " " + source), "ok" if not attempt else "fixed on retry"
        note = "|".join(bad)
    return None, f"dropped: {note}"
