"""Render a desk briefing and send it with that desk's Telegram bot."""
import html
import io
import re
import time

import httpx
from PIL import Image

from openowl.shared import config as C
from openowl.shared.config import env
from openowl.agents.briefing.images import BOT_UA

THAI_DAYS = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์", "อาทิตย์"]
THAI_MON = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
STATUS_TH = {"confirmed": "ยืนยันแล้ว", "reported": "มีรายงานข่าว", "rumor": "ข่าวลือ ยังไม่ยืนยัน", "opinion": "ความเห็น"}
DEPTH_TH = {"article": "", "card": "", "facts": "จากข้อมูลโมเดลเท่านั้น", "feed": "จากบทคัดย่อ", "headline": "จากพาดหัวเท่านั้น"}




def thai_date(ts: float, with_time: bool = False) -> str:
    t = time.localtime(ts)
    s = f"{t.tm_mday} {THAI_MON[t.tm_mon - 1]}"
    return s + (f" {t.tm_hour:02d}:{t.tm_min:02d}" if with_time else "")


def reading_minutes(text: str) -> int:
    # Thai readers manage roughly 600-700 characters a minute of plain prose.
    return max(1, round(len(text) / 650))


def render(desk: str, stories: list[tuple[dict, dict]], failed: list[str]) -> list[tuple[str, str | None]]:
    e = html.escape
    now = time.localtime()
    body = []
    for i, (it, s) in enumerate(stories, 1):
        meta = [e(it["source"]), thai_date(it["ts"], True), C.CONFIDENCE_TH[it["conf"]], STATUS_TH.get(s["status"], s["status"])]
        if DEPTH_TH.get(it.get("depth", "")):
            meta.append(DEPTH_TH[it["depth"]])
        if it.get("also"):
            meta.append("ตรงกับ " + e(", ".join(it["also"][:3])))
        tag = f"[{e(it['ticker'])}] " if it.get("ticker") else ""
        body.append((
            f"<b>{i}. {tag}{e(s['headline'])}</b>\n{e(s['what'])}\n"
            + "".join(f"\n{e(s[k])}\n" for k in ("why", "takeaway") if s.get(k)) + "\n"
            f"<i>{' · '.join(meta)}</i>" + (f"\n<i>รูป: {e(s['credit'])}</i>" if s.get("image") else "")
            + f"\n<a href=\"{e(it['url'], quote=True)}\">อ่านต้นฉบับ</a>", s.get("image")))
    words = "".join(t for t, _ in body)
    head = (f"<b>OpenOwl · {C.DESKS[desk]['title']}</b>\n"
            f"<i>วัน{THAI_DAYS[now.tm_wday]} {thai_date(time.time())} {now.tm_year + 543} · {len(stories)} เรื่อง · "
            f"อ่านราว {reading_minutes(words)} นาที</i>")
    if not stories:
        head += "\n\nวันนี้ไม่มีข่าวใหม่ที่ผ่านการตรวจสอบ"
    foot = []
    if desk == "market":
        foot.append("<i>ข้อมูลข่าวเท่านั้น ไม่ใช่คำแนะนำการลงทุน</i>")
    if failed:
        foot.append("<i>อ่านไม่ได้วันนี้: " + e("; ".join(failed)) + "</i>")
    # One message per story, so Telegram shows each article's cover picture above its summary.
    msgs = [(head, None)] + body
    if foot:
        last, url = msgs[-1]
        msgs[-1] = (last + "\n\n" + "\n".join(foot), url)
    return msgs


def as_text(msgs: list[tuple[str, str | None]]) -> str:
    return "\n\n".join(t for t, _ in msgs)


def jpeg(url: str) -> bytes | None:
    """Download a picture and re-encode it as JPEG: Telegram shows WebP and odd formats as a file, not a photo."""
    try:
        ua = BOT_UA if "wikimedia.org" in url else C.UA
        r = httpx.get(url, headers={"User-Agent": ua}, timeout=20, follow_redirects=True)
        if r.status_code != 200:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
        img.thumbnail((1280, 1280))
        if min(img.size) < 200:
            return None  # too small to be worth showing
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
        return out.getvalue()
    except (httpx.HTTPError, OSError, ValueError):
        return None


def visible_len(text: str) -> int:
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)))


def send(desk: str, msgs: list[tuple[str, str | None]]) -> None:
    keys = env()
    token, chat = keys[C.DESKS[desk]["bot"]], keys["TG_CHAT_ID"]
    api = f"https://api.telegram.org/bot{token}"
    for text, image in msgs:
        photo = jpeg(image) if image else None
        if photo:
            # A photo caption holds 1024 characters; a longer story goes as the photo with its headline, then the text.
            fits = visible_len(text) <= 1024
            caption = text if fits else text.split("\n", 1)[0]
            r = httpx.post(f"{api}/sendPhoto", timeout=60, data={"chat_id": chat, "caption": caption, "parse_mode": "HTML"},
                           files={"photo": ("story.jpg", photo, "image/jpeg")})
            if r.status_code == 200 and fits:
                time.sleep(0.5)
                continue
        r = httpx.post(f"{api}/sendMessage", timeout=30, json={
            "chat_id": chat, "text": text[:4096], "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}})
        if r.status_code != 200:
            raise RuntimeError(f"Telegram {desk}: {r.status_code} {r.text[:200]}")
        time.sleep(0.5)  # stay well under Telegram's per-chat rate limit
