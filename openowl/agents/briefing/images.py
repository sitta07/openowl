"""Pick a picture of what the story is about: the person, company or model, ideally from that day's news.

The Pi has no vision model, so a picture counts as "of the subject" only when its caption, alt text or
og:image:alt names the subject. Order: the story's own article, other articles of the last day about the
same subject, the model's Hugging Face card, then Wikipedia's lead image (marked as a file photo).
"""
import re
import urllib.parse
from html import unescape

import httpx
from googlenewsdecoder import gnewsdecoder

from openowl.shared import config as C

# Wikimedia requires a bot agent with a contact URL (https://w.wiki/4wJS); a browser-like agent gets 403.
BOT_UA = "OpenOwl/0.1 (https://github.com/sitta07/openowl; personal assistant)"

FIG = re.compile(r"<figure\b.*?</figure>", re.S | re.I)
IMG = re.compile(r"<img\b[^>]*>", re.I)
ATTR = re.compile(r'([a-zA-Z:-]+)\s*=\s*"([^"]*)"|([a-zA-Z:-]+)\s*=\s*\'([^\']*)\'')
META = re.compile(r"<meta\b[^>]*>", re.I)
CAPTION = re.compile(r"<figcaption\b[^>]*>(.*?)</figcaption>", re.S | re.I)
TAG = re.compile(r"<[^>]+>")


def _attrs(tag: str) -> dict:
    return {(m.group(1) or m.group(3)).lower(): unescape(m.group(2) or m.group(4) or "") for m in ATTR.finditer(tag)}


def _src(a: dict, base: str) -> str | None:
    for key in ("data-src", "data-lazy-src", "src", "data-original"):
        if a.get(key) and not a[key].startswith("data:"):
            return urllib.parse.urljoin(base, a[key])
    if a.get("srcset"):
        # the widest candidate in a srcset
        best = max((p.strip().split(" ") for p in a["srcset"].split(",") if p.strip()),
                   key=lambda p: int(re.sub(r"\D", "", p[1]) or 0) if len(p) > 1 else 0)
        return urllib.parse.urljoin(base, best[0])
    return None


def mentions(text: str, subject: str, loose: bool = False) -> bool:
    """The text names the subject. Full name always; a person's surname only in a real caption (loose)."""
    text, subject = text.lower(), subject.lower().strip()
    if not subject:
        return False
    parts = [p for p in re.split(r"[\s-]+", subject) if len(p) >= 3]
    whole = re.search(rf"(?<![a-z0-9]){re.escape(subject)}(?![a-z0-9])", text) is not None  # ARM, not farm
    return whole or (loose and len(parts) >= 2 and re.search(rf"\b{re.escape(parts[-1])}\b", text) is not None)


def captioned(page: str, base: str, subject: str) -> str | None:
    """An image in the article whose caption or alt text names the subject."""
    # Only the article itself: headers, sidebars and "more stories" carry pictures of other things.
    m = re.search(r"<article\b.*?</article>", page, re.S | re.I)
    body = m.group(0) if m else page
    for fig in FIG.findall(body):
        cap = TAG.sub(" ", " ".join(CAPTION.findall(fig)))
        for tag in IMG.findall(fig):
            a = _attrs(tag)
            if mentions(cap, subject, loose=True) or mentions(a.get("alt", "") + " " + a.get("title", ""), subject):
                if (src := _src(a, base)):
                    return src
    for tag in IMG.findall(body):
        a = _attrs(tag)
        if mentions(a.get("alt", ""), subject) and (src := _src(a, base)):
            return src
    meta = {}
    for tag in META.findall(page):
        a = _attrs(tag)
        key = a.get("property") or a.get("name")
        if key:
            meta[key.lower()] = a.get("content", "")
    if meta.get("og:image") and mentions(meta.get("og:image:alt", "") + " " + meta.get("twitter:image:alt", ""), subject):
        return urllib.parse.urljoin(base, meta["og:image"])
    return None


GENERIC_IMG = re.compile(r"logo|default|placeholder|fallback|/assets/og-|sprite|avatar|icon", re.I)


def usable(url: str, allow_logo: bool = False) -> bool:
    """A real photo, not an icon, a site logo or a tracking pixel: an image type and at least ~15 KB."""
    if not allow_logo and GENERIC_IMG.search(url):
        return False
    try:
        ua = BOT_UA if "wikimedia.org" in url else C.UA  # Wikimedia rejects browser-like agents
        r = httpx.head(url, headers={"User-Agent": ua}, timeout=10, follow_redirects=True)
        if r.status_code >= 400 or "image" not in r.headers.get("content-type", ""):
            r = httpx.get(url, headers={"User-Agent": ua, "Range": "bytes=0-20000"}, timeout=15, follow_redirects=True)
            return r.status_code < 400 and "image" in r.headers.get("content-type", "") and len(r.content) > 15000
        size = int(r.headers.get("content-length") or 0)
        return size == 0 or size > (3000 if allow_logo else 15000)
    except httpx.HTTPError:
        return False


def _page(url: str) -> str:
    try:
        r = httpx.get(url, headers={"User-Agent": C.UA}, timeout=20, follow_redirects=True)
        return r.text if r.status_code == 200 else ""
    except httpx.HTTPError:
        return ""


def from_news(subject: str, skip: str) -> tuple[str, str] | None:
    """Another article from the last day about the subject, with a captioned picture of it."""
    import feedparser
    q = urllib.parse.urlencode({"q": f'"{subject}" when:1d', "hl": "en-US", "gl": "US", "ceid": "US:en"})
    try:
        feed = feedparser.parse(httpx.get(f"https://news.google.com/rss/search?{q}", headers={"User-Agent": C.UA}, timeout=20).content)
    except httpx.HTTPError:
        return None
    for e in feed.entries[:4]:
        real = (gnewsdecoder(e.link, interval=1) or {}).get("decoded_url")
        if not real or real == skip:
            continue
        img = captioned(_page(real), real, subject)
        if img and usable(img):
            publisher = e.get("source", {}).get("title") or urllib.parse.urlparse(real).netloc
            return img, publisher
    return None


def from_model_card(item: dict) -> tuple[str, str] | None:
    """The first picture in a Hugging Face model card (banners, logos, benchmark charts)."""
    mid = item["url"].split("huggingface.co/", 1)[-1]
    card = _page(f"https://huggingface.co/{mid}/raw/main/README.md")
    for m in re.finditer(r"!\[[^\]]*\]\(([^)\s]+)|<img[^>]+src=\"([^\"]+)\"", card):
        url = urllib.parse.urljoin(f"https://huggingface.co/{mid}/resolve/main/", m.group(1) or m.group(2))
        if not url.lower().endswith(".svg") and "shields.io" not in url and "badge" not in url and usable(url):
            return url, "Hugging Face"
    return None


def from_hf_org(item: dict) -> tuple[str, str] | None:
    """The publishing organisation's avatar on Hugging Face (Qwen, Meta, Google...)."""
    org = item["url"].split("huggingface.co/", 1)[-1].split("/")[0]
    for kind in ("organizations", "users"):
        try:
            url = httpx.get(f"https://huggingface.co/api/{kind}/{org}/avatar", timeout=15).json().get("avatarUrl", "")
        except (httpx.HTTPError, ValueError):
            continue
        if url and not url.endswith(".svg") and "/avatars/" not in url:  # skip generated placeholder avatars
            return url, f"Hugging Face ({org})"
    return None


def cover(page: str, base: str, source: str) -> tuple[str, str] | None:
    """The article's own cover picture (og:image), when nothing names the subject."""
    for tag in META.findall(page or ""):
        a = _attrs(tag)
        if (a.get("property") or a.get("name") or "").lower() in ("og:image", "twitter:image") and a.get("content"):
            url = urllib.parse.urljoin(base, a["content"])
            if usable(url):
                return url, f"{source} (รูปปกบทความ)"
    return None


def from_wikipedia(subject: str) -> tuple[str, str] | None:
    try:
        r = httpx.get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(subject.replace(" ", "_")),
                      headers={"User-Agent": BOT_UA, "Accept": "application/json"}, timeout=15, follow_redirects=True)
        d = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        return None
    if d.get("type") != "standard":
        return None  # disambiguation pages and misses
    img = (d.get("originalimage") or {}).get("source", "")
    if not img or ".svg" in img.lower():
        img = (d.get("thumbnail") or {}).get("source", "")  # Wikipedia renders SVG logos to PNG here
        if img:
            img = re.sub(r"/(\d+)px-", "/960px-", img)  # a larger standard rendering (Wikimedia serves fixed widths)
    # A company's logo is fine as a last resort; Wikipedia never serves tracking pixels.
    return (img, "Wikipedia (ภาพจากคลัง)") if img and usable(img, allow_logo=True) else None


def find(item: dict, subject: str, page: str = "") -> tuple[str, str] | None:
    """(image URL, credit) for the story. Best first: a picture that names the subject, then a file photo of it,
    then the article's own cover, so every story carries a picture that belongs to it."""
    subject = (subject or "").strip()
    if item["kind"] == "hf":
        return from_model_card(item) or from_hf_org(item) or (from_wikipedia(subject) if subject else None)
    if subject:
        if page and (img := captioned(page, item["url"], subject)) and usable(img):
            return img, item["source"]
        found = from_news(subject, item["url"]) or from_wikipedia(subject)
        if found:
            return found
    if item.get("ticker") and (found := from_wikipedia(C.WATCHLIST.get(item["ticker"], item["ticker"]))):
        return found
    return cover(page, item["url"], item["source"])
