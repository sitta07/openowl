"""Market Watch tools: real data the bot can fetch when the owner asks about a stock.

quote(t)     last price, day change, 1-month change, and a 1-month chart (PNG)
earnings(t)  next earnings date and analyst estimates (Yahoo Finance quoteSummary)
news(t)      headlines about the stock from the last three days (Google News)
Data comes from Yahoo Finance's public endpoints and Google News; nothing is paid.
"""
import io
import re
import time
import urllib.parse
from html import unescape

import feedparser
import httpx
from PIL import Image, ImageDraw, ImageFont

from openowl.shared import config as C
from openowl.agents.briefing.rank import FLUFF, OPINION_SOURCES
from openowl.agents.briefing.fetch import QUOTE_PAGE

YAHOO = "https://query1.finance.yahoo.com"
BROWSER = {"User-Agent": "Mozilla/5.0 (X11; Linux aarch64)"}
_crumb: dict = {}


NAMES: dict = {}  # ticker -> company name, for news searches on stocks outside the holdings
NOT_TICKERS = {"AI", "CEO", "USD", "SEC", "IPO", "ETF", "GPU", "THE", "AND", "NEWS", "WHY", "HOW", "WHAT", "OK", "PE", "EPS", "ME"}


def _yahoo_equity(q: str) -> dict | None:
    try:
        hits = httpx.get(f"{YAHOO}/v1/finance/search", params={"q": q, "quotesCount": 3, "newsCount": 0},
                         headers=BROWSER, timeout=10).json().get("quotes", [])
    except (httpx.HTTPError, ValueError):
        return None
    return next((h for h in hits if h.get("quoteType") == "EQUITY"), None)


def resolve(text: str) -> list[str]:
    """Tickers named in a question, any case: the holdings by ticker or name, any symbol Yahoo knows (rklb, RKLB),
    or a company name (Rocket Lab)."""
    found = []
    low = text.lower()
    for t, name in C.WATCHLIST.items():
        if re.search(rf"\b{t.lower()}\b", low) or name.lower() in low:
            found.append(t)
            NAMES[t] = name
    words = re.findall(r"[A-Za-z][A-Za-z.&-]{2,}", text)
    if len(words) >= 2 and not found:
        # a company name of two or more words ("rocket lab") beats reading each word as a ticker (LAB)
        hit = _yahoo_equity(" ".join(words))
        if hit and "." not in hit["symbol"] and all(w.lower() in (hit.get("shortname") or "").lower() for w in words[:2]):
            NAMES[hit["symbol"]] = hit.get("shortname") or hit["symbol"]
            return [hit["symbol"]]
    for word in re.findall(r"\$?\b([A-Za-z]{1,5})\b", text):
        cand = word.upper()
        if cand in found or cand in NOT_TICKERS or (word.islower() and len(word) <= 2):
            continue
        hit = _yahoo_equity(cand)
        if hit and hit.get("symbol") == cand:
            found.append(cand)
            NAMES[cand] = hit.get("shortname") or cand
    if not found and words:
        hit = _yahoo_equity(" ".join(words))
        if hit and "." not in hit["symbol"]:
            found.append(hit["symbol"])
            NAMES[hit["symbol"]] = hit.get("shortname") or hit["symbol"]
    return found


def _chart(t: str, rng: str = "1mo") -> dict:
    r = httpx.get(f"{YAHOO}/v8/finance/chart/{t}", params={"range": rng, "interval": "1d"}, headers=BROWSER, timeout=15)
    r.raise_for_status()
    return r.json()["chart"]["result"][0]


def quote(t: str) -> dict:
    d = _chart(t)
    m = d["meta"]
    closes = [c for c in d["indicators"]["quote"][0]["close"] if c is not None]
    price, prev = m["regularMarketPrice"], m.get("previousClose") or (closes[-2] if len(closes) > 1 else closes[-1])
    return {"ticker": t, "name": m.get("longName") or m.get("shortName") or t, "price": round(price, 2),
            "currency": m.get("currency", "USD"), "day_change_pct": round((price / prev - 1) * 100, 2),
            "month_change_pct": round((price / closes[0] - 1) * 100, 2), "month_low": round(min(closes), 2),
            "month_high": round(max(closes), 2),
            "meaning": "day_change_pct = change vs the previous close; month_change_pct = change over the last 1 month", "as_of": time.strftime("%d/%m %H:%M", time.localtime(m["regularMarketTime"])),
            "closes": closes, "times": d["timestamp"][-len(closes):]}


def chart_png(q: dict) -> bytes:
    """A plain 1-month line chart, drawn with Pillow (no plotting library needed on the Pi)."""
    w, h, pad = 900, 460, 60
    img = Image.new("RGB", (w, h), "white")
    g = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
        big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 30)
    except OSError:
        font = big = ImageFont.load_default()
    c = q["closes"]
    lo, hi = min(c), max(c)
    span = (hi - lo) or 1
    pts = [(pad + i * (w - 2 * pad) / max(1, len(c) - 1), h - pad - (v - lo) / span * (h - 2.6 * pad)) for i, v in enumerate(c)]
    up = c[-1] >= c[0]
    color = (22, 163, 74) if up else (220, 38, 38)
    g.polygon(pts + [(pts[-1][0], h - pad), (pts[0][0], h - pad)], fill=(220, 252, 231) if up else (254, 226, 226))
    g.line(pts, fill=color, width=4)
    g.text((pad, 14), f"{q['ticker']}  {q['price']} {q['currency']}", font=big, fill=(23, 23, 23))
    g.text((pad, 54), f"1 month {q['month_change_pct']:+.2f}%   today {q['day_change_pct']:+.2f}%", font=font, fill=color)
    g.text((w - pad - 120, h - pad + 12), f"low {lo:.2f}", font=font, fill=(115, 115, 115))
    g.text((w - pad - 120, 54), f"high {hi:.2f}", font=font, fill=(115, 115, 115))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def _yahoo_crumb() -> tuple[httpx.Client, str]:
    """quoteSummary needs a session cookie and its crumb; reuse them for an hour."""
    if _crumb.get("at", 0) > time.time() - 3600:
        return _crumb["client"], _crumb["crumb"]
    cl = httpx.Client(headers=BROWSER, timeout=15, follow_redirects=True)
    cl.get("https://fc.yahoo.com")
    crumb = cl.get(f"{YAHOO}/v1/test/getcrumb").text.strip()
    _crumb.update(client=cl, crumb=crumb, at=time.time())
    return cl, crumb


def earnings(t: str) -> dict:
    cl, crumb = _yahoo_crumb()
    r = cl.get(f"{YAHOO}/v10/finance/quoteSummary/{t}", params={"modules": "calendarEvents", "crumb": crumb})
    ev = r.json()["quoteSummary"]["result"][0]["calendarEvents"]["earnings"]
    dates = [x["fmt"] for x in ev.get("earningsDate", [])]
    return {"ticker": t, "next_earnings": " – ".join(dates) or "unknown", "estimated": ev.get("isEarningsDateEstimate"),
            "eps_estimate": (ev.get("earningsAverage") or {}).get("fmt"),
            "revenue_estimate": (ev.get("revenueAverage") or {}).get("fmt")}


def news(t: str, days: int = 3, n: int = 6) -> list[dict]:
    name = C.WATCHLIST.get(t) or re.sub(r"\s+(Corporation|Corp\.?|Inc\.?|Holdings|Co\.?|Ltd\.?|plc|Group)\b.*$", "", NAMES.get(t, t)).strip() or t
    q = urllib.parse.urlencode({"q": f'"{name}" OR {t} stock when:{days}d', "hl": "en-US", "gl": "US", "ceid": "US:en"})
    feed = feedparser.parse(httpx.get(f"https://news.google.com/rss/search?{q}", headers={"User-Agent": C.UA}, timeout=15).content)
    out = []
    for e in feed.entries:
        title = re.sub(r"\s+-\s+[^-]{2,60}$", "", e.get("title", ""))
        source = (e.get("source") or {}).get("title", "")
        if QUOTE_PAGE.search(title) or FLUFF.search(title) or source.lower() in OPINION_SOURCES:
            continue  # quote and options pages, stock-picking columns
        if re.search(rf"\b({re.escape(t)}|{re.escape(name)})\b", title, re.I):
            out.append({"title": title, "source": (e.get("source") or {}).get("title", ""), "link": e.get("link", ""),
                        "published": e.get("published", "")[:16]})
        if len(out) >= n:
            break
    return out


# ---------- SEC EDGAR (filings and insider trades) ----------
SEC_FORMS = {"8-K": "ประกาศเหตุการณ์สำคัญ", "10-Q": "งบไตรมาส", "10-K": "งบประจำปี", "6-K": "รายงานบริษัทต่างชาติ",
             "20-F": "งบประจำปีบริษัทต่างชาติ", "4": "ผู้บริหารซื้อขายหุ้น", "144": "แจ้งจะขายหุ้น (insider)",
             "S-3": "แบบเพิ่มทุน", "424B5": "เสนอขายหลักทรัพย์", "SC 13G": "ผู้ถือหุ้นใหญ่", "SC 13D": "ผู้ถือหุ้นใหญ่ (มีส่วนร่วม)",
             "DEF 14A": "หนังสือเชิญประชุมผู้ถือหุ้น"}
INSIDER_CODE = {"P": "ซื้อในตลาด", "S": "ขายในตลาด", "A": "ได้รับเป็นค่าตอบแทน", "M": "ใช้สิทธิ์ออปชัน",
                "F": "หักภาษีด้วยหุ้น", "G": "ให้เป็นของขวัญ"}
_ciks: dict = {}


def _sec_headers() -> dict:
    from openowl.shared.config import env  # the contact (the owner's email, approved for SEC only) lives in the env file, not in git
    return {"User-Agent": env()["SEC_CONTACT"]}


def cik(t: str) -> int:
    if not _ciks:
        d = httpx.get("https://www.sec.gov/files/company_tickers.json", headers=_sec_headers(), timeout=20).json()
        _ciks.update({v["ticker"]: v["cik_str"] for v in d.values()})
    return _ciks[t]


def filings(t: str, days: int = 30, n: int = 8) -> list[dict]:
    """Recent SEC filings of the company, newest first, with a direct link to each document."""
    c = cik(t)
    r = httpx.get(f"https://data.sec.gov/submissions/CIK{c:010d}.json", headers=_sec_headers(), timeout=20).json()["filings"]["recent"]
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    out = []
    for form, date, acc, doc in zip(r["form"], r["filingDate"], r["accessionNumber"], r["primaryDocument"], strict=True):
        if date < cutoff:
            break
        if form not in SEC_FORMS:
            continue
        url = f"https://www.sec.gov/Archives/edgar/data/{c}/{acc.replace('-', '')}/{doc}"
        out.append({"form": form, "kind": SEC_FORMS[form], "date": date, "url": url, "raw": f"https://www.sec.gov/Archives/edgar/data/{c}/{acc.replace('-', '')}/{doc.split('/')[-1]}"})
        if len(out) >= n:
            break
    return out


def insider_trades(t: str, days: int = 30, n: int = 6) -> list[dict]:
    """Form 4 transactions: who, buy or sell, shares and price, read from the filing's XML."""
    out = []
    for f in [x for x in filings(t, days, 40) if x["form"] == "4"][:n]:
        try:
            xml = httpx.get(f["raw"], headers=_sec_headers(), timeout=20).text
        except httpx.HTTPError:
            continue
        who = re.search(r"<rptOwnerName>(.*?)</rptOwnerName>", xml)
        role = re.search(r"<officerTitle>(.*?)</officerTitle>", xml)
        for tx in re.findall(r"<nonDerivativeTransaction>(.*?)</nonDerivativeTransaction>", xml, re.S):
            code = re.search(r"<transactionCode>(\w)</transactionCode>", tx)
            shares = re.search(r"<transactionShares>\s*<value>([\d.]+)</value>", tx)
            price = re.search(r"<transactionPricePerShare>\s*<value>([\d.]+)</value>", tx)
            if code and shares:
                out.append({"date": f["date"], "who": unescape(who.group(1)) if who else "", "role": unescape(role.group(1)) if role else "",
                            "action": INSIDER_CODE.get(code.group(1), code.group(1)), "shares": round(float(shares.group(1))),
                            "price": round(float(price.group(1)), 2) if price else None, "url": f["url"]})
    return out
