"""Collect candidate stories from every source. Nothing here calls an AI service."""
import calendar
import html
import re
import time
import urllib.parse

import feedparser
import httpx
import trafilatura
from googlenewsdecoder import gnewsdecoder

from openowl.shared import config as C

TAG = re.compile(r"<[^>]+>")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG.sub(" ", text or ""))).strip()


def _when(entry) -> float | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return calendar.timegm(t)
    return None


def _feed(src: dict, url: str) -> list[dict]:
    r = httpx.get(url, headers={"User-Agent": C.UA}, timeout=20, follow_redirects=True)
    r.raise_for_status()
    out = []
    for e in feedparser.parse(r.content).entries:
        ts = _when(e)
        title = clean(e.get("title", ""))
        if not ts or not title:
            continue  # no date means we cannot prove it is new
        snippet = clean(e.get("summary", "") or "")
        content = " ".join(clean(c.get("value", "")) for c in e.get("content", []) or [])
        publisher = src["name"]
        if src["kind"] == "gnews":
            # Google News titles end with " - Publisher"; keep the publisher as the source name.
            m = re.match(r"(.*) - ([^-]{2,60})$", title)
            if m:
                title, publisher = m.group(1).strip(), m.group(2).strip()
            conf = C.MEDIA if publisher.lower() in C.REPUTABLE else C.UNVERIFIED
            snippet = ""  # its summary only repeats the headline and links
        out.append({"desk": src["desk"], "kind": src["kind"], "conf": conf if src["kind"] == "gnews" else src["conf"], "source": publisher,
                    "url": e.get("link", ""), "title": title, "snippet": snippet[:600],
                    "text": content if len(content) > len(snippet) else snippet, "ts": ts,
                    "ticker": src.get("ticker"), "topic": src.get("topic"), "must": src.get("must", False)})
    return out


def _hf(src: dict) -> list[dict]:
    """Hugging Face trending: keep models created recently, with their model card as the source text."""
    r = httpx.get(src["url"], headers={"User-Agent": C.UA}, timeout=20)
    r.raise_for_status()
    out = []
    for m in r.json():
        created = m.get("createdAt")
        if not created:
            continue
        ts = calendar.timegm(time.strptime(created[:19], "%Y-%m-%dT%H:%M:%S"))
        if time.time() - ts > 14 * 86400:
            continue  # trending but old: not new
        lic = next((t.split(":", 1)[1] for t in m.get("tags", []) if t.startswith("license:")), "unknown")
        facts = (f"Model {m['id']} on Hugging Face. Task: {m.get('pipeline_tag') or 'unknown'}. License: {lic}. "
                 f"Likes: {m.get('likes', 0)}. Downloads: {m.get('downloads', 0)}. Created: {created[:10]}.")
        out.append({"desk": "radar", "kind": "hf", "conf": C.OFFICIAL, "source": "Hugging Face",
                    "url": f"https://huggingface.co/{m['id']}", "title": f"New model: {m['id']}", "snippet": facts,
                    "text": facts, "ts": ts, "ticker": None, "topic": None, "must": False,
                    "trend": m.get("trendingScore", 0), "card": f"https://huggingface.co/{m['id']}/raw/main/README.md"})
    return out


QUOTE_PAGE = re.compile(r"\b[A-Z]{1,5}\d{6}[CP]\d{8}\b|interactive stock chart|stock price|quote & history|options chain", re.I)


def about_ticker(it: dict) -> bool:
    """A holdings story must name the company or ticker in its headline and not be a quote or options page."""
    name = C.WATCHLIST[it["ticker"]]
    title = it["title"]
    return not QUOTE_PAGE.search(title) and bool(re.search(rf"\b({re.escape(it['ticker'])}|{re.escape(name)})\b", title, re.I))


def collect() -> tuple[list[dict], list[str]]:
    """Every story from the lookback window, plus a list of sources that failed (reported, never hidden)."""
    items, failed = [], []
    cutoff = time.time() - C.LOOKBACK_HOURS * 3600
    for src in C.SOURCES:
        try:
            if src["kind"] == "hf":
                got = _hf(src)
            else:
                url = src.get("url") or ("https://news.google.com/rss/search?" + urllib.parse.urlencode(
                    {"q": src["q"] + " when:1d", "hl": "en-US", "gl": "US", "ceid": "US:en"}))
                got = _feed(src, url)
        except (httpx.HTTPError, ValueError) as e:
            failed.append(f"{src['name']} ({src['desk']}): {type(e).__name__}")
            continue
        for it in got:
            if it["ts"] < cutoff and it["kind"] != "hf":  # a trending model is news while it trends (14-day rule in _hf)
                continue
            if it.get("ticker") and not about_ticker(it):
                continue
            if it["must"] and not any(k in f" {it['title']} ".lower() for k in C.MUST_MATCH):  # the headline itself must be about AI
                continue
            items.append(it)
    return items, failed


def full_text(item: dict) -> str:
    """The text the summary must come from. Publisher pages are fetched and cleaned; when that fails the
    feed text is used and the story is marked as headline-level, so the summary cannot pretend otherwise."""
    try:
        if item["kind"] == "hf":
            r = httpx.get(item["card"], headers={"User-Agent": C.UA}, timeout=20)
            card = re.sub(r"^---.*?---", "", r.text, flags=re.S) if r.status_code == 200 else ""
            item["depth"] = "card" if card else "facts"
            return (item["text"] + "\n\n" + clean(card))[: C.SOURCE_CHARS]
        if item["kind"] == "gnews":
            # Google News links are redirects; decode to the publisher's page (googlenewsdecoder, MIT).
            real = (gnewsdecoder(item["url"], interval=1) or {}).get("decoded_url")
            if real:
                item["url"] = real
                item["kind"] = "rss"
        if item["kind"] == "rss":
            r = httpx.get(item["url"], headers={"User-Agent": C.UA}, timeout=20, follow_redirects=True)
            body = trafilatura.extract(r.text, include_comments=False, include_tables=False) if r.status_code == 200 else None
            # The extracted text must be about the headline; on busy pages trafilatura can pick another story.
            key = [w.lower() for w in re.findall(r"[A-Za-z0-9]{4,}", item["title"])][:8]
            on_topic = not key or sum(k in (body or "").lower() for k in key) >= max(1, len(key) // 2)
            item["page"] = r.text[:600_000] if r.status_code == 200 else ""  # kept for finding a captioned picture
            if body and len(body) > 400 and on_topic:
                item["depth"] = "article"
                return re.sub(r"\s+", " ", body)[: C.SOURCE_CHARS]
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    item["depth"] = "headline" if len(item["text"]) < 200 else "feed"
    return (item["title"] + ". " + item["text"])[: C.SOURCE_CHARS]
