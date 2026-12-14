"""AI News tools: news search, briefing history, and reading a link."""
import re
import sqlite3
import time
import urllib.parse

import feedparser
import httpx
import trafilatura
from googlenewsdecoder import gnewsdecoder

from openowl.shared import config as C


def search(q: str, days: int = 7, n: int = 8) -> list[dict]:
    qs = urllib.parse.urlencode({"q": f"{q} when:{days}d", "hl": "en-US", "gl": "US", "ceid": "US:en"})
    feed = feedparser.parse(httpx.get(f"https://news.google.com/rss/search?{qs}", headers={"User-Agent": C.UA}, timeout=20).content)
    out, seen = [], set()
    for x in feed.entries:
        title = re.sub(r"\s+-\s+[^-]{2,60}$", "", x.get("title", ""))
        if title in seen:
            continue
        seen.add(title)
        out.append({"title": title, "source": (x.get("source") or {}).get("title", ""), "date": x.get("published", "")[:16], "link": x.get("link", "")})
        if len(out) >= n:
            break
    return out


def recall(days: int = 7, word: str = "") -> list[dict]:
    con = sqlite3.connect(C.DB_PATH)
    rows = con.execute("SELECT headline_th, summary_th, url, source, sent_at FROM sent WHERE sent_at > ? ORDER BY sent_at DESC",
                       (time.time() - days * 86400,)).fetchall()
    return [{"headline": h, "summary": s, "url": u, "source": src, "date": time.strftime("%d/%m", time.localtime(t))}
            for h, s, u, src, t in rows if not word or word.lower() in (h + s).lower()][:10]


def read(url: str) -> dict:
    if "news.google.com" in url:
        url = (gnewsdecoder(url, interval=1) or {}).get("decoded_url") or url
    r = httpx.get(url, headers={"User-Agent": C.UA}, timeout=25, follow_redirects=True)
    text = trafilatura.extract(r.text) if r.status_code == 200 else None
    meta = trafilatura.extract_metadata(r.text) if r.status_code == 200 else None
    return {"url": url, "title": getattr(meta, "title", "") or "", "site": getattr(meta, "sitename", "") or "",
            "date": getattr(meta, "date", "") or "", "text": (text or "")[: C.SOURCE_CHARS]}
