"""Central core: de-duplicate, rank, and remember what was already sent."""
import math
import re
import sqlite3
import time
from difflib import SequenceMatcher

from openowl.shared import config as C

WORD = re.compile(r"[a-z0-9ก-๙]+")
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "as", "is", "are", "at", "by", "from", "its", "new", "after", "over", "how", "why", "what", "says", "said"}
FLUFF = re.compile(r"\?\s*$|\bto buy\b|\bshould you\b|\bbest\b.*\bstocks?\b|\btop \d+\b|\bvs\.?\b|\bprediction\b|\bmillionaire\b"
                   r"|\bi'?m buying\b|\bi am buying\b|\bbetter (buy|than)\b|\bheading into 20\d\d\b|\bfor 20\d\d\b|\bcould soar\b"
                   r"|\bto own\b|\bforever\b|\bon the dip\b|\bwhy .* stock\b|\bstock (is|could|will)\b", re.I)
# Stock-picking columns: opinion, not news.
OPINION_SOURCES = {"the motley fool", "24/7 wall st.", "simply wall st", "insidermonkey", "zacks", "zacks investment research",
                   "investorplace", "seeking alpha", "aol.com", "trefis", "benzinga pro"}


def _norm(title: str) -> str:
    return " ".join(WORD.findall(title.lower()))


def same_story(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return False
    wa, wb = set(a.split()) - STOP, set(b.split()) - STOP
    shared = wa & wb
    overlap = len(shared) / max(1, min(len(wa), len(wb)))
    # Rewrites of one story keep its names and numbers ("openai gpt 6 3 astra"), even when the rest differs.
    named = len([w for w in shared if len(w) >= 4 or any(ch.isdigit() for ch in w)])
    return overlap >= 0.6 or named >= 4 or SequenceMatcher(None, a, b).ratio() >= 0.72


def cluster(items: list[dict]) -> list[dict]:
    """Group reports of the same event. The best source leads; the others count as corroboration."""
    groups: list[list[dict]] = []
    for it in sorted(items, key=lambda x: (x["kind"] == "gnews", -C.CONFIDENCE_WEIGHT[x["conf"]])):
        for g in groups:
            if g[0]["desk"] == it["desk"] and (g[0]["url"] == it["url"] or same_story(g[0]["title"], it["title"])):
                g.append(it)
                break
        else:
            groups.append([it])
    out = []
    for g in groups:
        lead = dict(g[0])
        lead["also"] = sorted({x["source"] for x in g[1:] if x["source"] != lead["source"]})
        out.append(lead)
    return out


def score(it: dict) -> float:
    text = (it["title"] + " " + it["snippet"]).lower()
    kw = sum(w for k, w in C.KEYWORDS[it["desk"]].items() if k in text)
    age_h = (time.time() - it["ts"]) / 3600
    fresh = math.exp(-age_h / 18)                       # newer first, but a big story from last night still wins
    corroboration = 0.8 * min(3, len(it.get("also", [])))
    trend = min(4.0, it.get("trend", 0) / 300) if it["kind"] == "hf" else 0  # a model the community is trying right now
    holding = 1.5 if it.get("ticker") else 0
    # Opinion pieces, listicles and "which stock to buy" are not news.
    fluff = -3 if FLUFF.search(it["title"]) else 0
    fluff -= 4 if it["source"].lower() in OPINION_SOURCES else 0
    return C.CONFIDENCE_WEIGHT[it["conf"]] + kw + 2 * fresh + corroboration + trend + holding + fluff


def db() -> sqlite3.Connection:
    C.DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(C.DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS sent (url TEXT PRIMARY KEY, title TEXT, desk TEXT, sent_at REAL,
                   headline_th TEXT, summary_th TEXT, source TEXT, published REAL)""")
    con.execute("CREATE TABLE IF NOT EXISTS runs (at REAL, desk TEXT, picked INTEGER, sent INTEGER, dropped TEXT, failed TEXT, seconds REAL)")
    return con


def already_sent(con: sqlite3.Connection, it: dict) -> bool:
    if con.execute("SELECT 1 FROM sent WHERE url = ?", (it["url"],)).fetchone():
        return True
    # Any desk: a story sent by Model Radar yesterday is not news for World AI today either.
    recent = con.execute("SELECT title FROM sent WHERE sent_at > ?", (time.time() - 4 * 86400,)).fetchall()
    return any(same_story(t, it["title"]) for (t,) in recent)


def pick(items: list[dict], con: sqlite3.Connection, desk: str, n: int, taken: list[str] = ()) -> list[dict]:
    """taken: headlines another desk already covers today, so one event appears in one briefing only."""
    pool = [it for it in cluster(items) if it["desk"] == desk and not already_sent(con, it)
            and not any(same_story(t, it["title"]) for t in taken)]
    pool.sort(key=score, reverse=True)
    # Market Watch: at most two stories per ticker or topic, so one noisy stock cannot fill the briefing.
    chosen, per = [], {}
    for it in pool:
        key = it.get("ticker") or it.get("topic") or it["source"]
        if per.get(key, 0) >= 2:
            continue
        per[key] = per.get(key, 0) + 1
        chosen.append(it)
        if len(chosen) >= n * 2:  # keep spares: a story can still fail verification
            break
    return chosen
