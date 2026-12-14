"""Sources, desks and limits. Edit this file to change what OpenOwl reads and which models it runs."""
import os
from pathlib import Path

DATA = Path(os.environ.get("OPENOWL_DATA", Path.home() / "openowl-data"))
DB_PATH = DATA / "openowl.sqlite"
ENV_PATH = DATA / "openowl.env"

OLLAMA = os.environ.get("OPENOWL_OLLAMA", "http://127.0.0.1:11434")
# Two models (eval/ on 2026-12-13, 11 frozen articles + 14 coach tasks):
# news briefings use Typhoon-S 8B (9/11 pass, more faithful, better Thai, ~4.8 min a story);
# the chat bots use Typhoon 2.5 4B (twice as fast, graded quiz answers 5/6 against 4/6).
MODEL = os.environ.get("OPENOWL_MODEL", "typhoon-s-8b-q4_0")
CHAT_MODEL = os.environ.get("OPENOWL_CHAT_MODEL", "openowl-typhoon2.5-4b-q4_0-imat")
# Ollama holds one model at a time (OLLAMA_MAX_LOADED_MODELS=1). A model kept "forever" (-1) is never evicted,
# so a request for the other model waited behind it until it timed out. A finite keep-alive lets them swap:
# the chat model stays warm all day (a cold load costs 35-60 s); the news model leaves soon after the briefing.
KEEP_ALIVE = "24h"
NEWS_KEEP_ALIVE = "5m"
LLM_OPTIONS = {"num_ctx": 2048, "num_thread": 3, "top_k": 20, "temperature": 0.3}

UA = "Mozilla/5.0 (X11; Linux aarch64) OpenOwl/0.1 (personal news digest)"
LOOKBACK_HOURS = 30          # a story older than this is not news any more
SOURCE_CHARS = 6000          # article text given to the model: enough for a three-paragraph story
BRIEF_CTX = 4096             # context for briefing stories (chat stays at 2048)
STORIES_PER_DESK = {"world": 4, "radar": 4, "market": 4}

# Confidence of a source, shown on every story.
OFFICIAL, MEDIA, COMMUNITY, UNVERIFIED = "official", "media", "community", "unverified"
CONFIDENCE_TH = {OFFICIAL: "แหล่งทางการ", MEDIA: "สื่อที่เชื่อถือได้", COMMUNITY: "ชุมชน/บล็อก", UNVERIFIED: "แหล่งที่ยังไม่ได้ตรวจสอบ"}
CONFIDENCE_WEIGHT = {OFFICIAL: 3.0, MEDIA: 2.0, COMMUNITY: 1.2, UNVERIFIED: 0.2}
# Google News can surface any site. Only these publishers count as reputable media; the rest are unverified.
REPUTABLE = {"reuters", "bloomberg", "associated press", "ap news", "the verge", "techcrunch", "ars technica", "wired",
             "the information", "financial times", "the wall street journal", "wsj", "cnbc", "the new york times",
             "the washington post", "bbc", "the guardian", "axios", "semafor", "fortune", "business insider",
             "scientific american", "nature", "mit technology review", "venturebeat", "the register", "zdnet",
             "engadget", "barron's", "marketwatch", "yahoo finance", "investor's business daily", "forbes",
             "the irish times", "nikkei asia", "blognone", "techsauce", "benzinga", "seeking alpha", "the motley fool"}

# kind: rss (publisher feed, full article fetched), gnews (Google News search: headline + snippet only),
# hf (Hugging Face trending models API).
SOURCES = [
    # 01 World AI
    {"desk": "world", "name": "The Verge", "kind": "rss", "conf": MEDIA, "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"},
    {"desk": "world", "name": "TechCrunch", "kind": "rss", "conf": MEDIA, "url": "https://techcrunch.com/category/artificial-intelligence/feed/"},
    {"desk": "world", "name": "Ars Technica", "kind": "rss", "conf": MEDIA, "url": "https://arstechnica.com/ai/feed/"},
    {"desk": "world", "name": "Blognone", "kind": "rss", "conf": MEDIA, "url": "https://www.blognone.com/atom.xml", "must": True},
    {"desk": "world", "name": "Google News", "kind": "gnews", "conf": MEDIA,
     "q": 'OpenAI OR Anthropic OR NVIDIA OR "Google DeepMind" OR "Jensen Huang" OR "Sam Altman" OR "Dario Amodei"'},
    # 02 Model Radar
    {"desk": "radar", "name": "Hugging Face Trending", "kind": "hf", "conf": OFFICIAL, "url": "https://huggingface.co/api/models?sort=trendingScore&limit=30&full=false"},
    {"desk": "radar", "name": "OpenAI", "kind": "rss", "conf": OFFICIAL, "url": "https://openai.com/news/rss.xml"},
    {"desk": "radar", "name": "Google AI Blog", "kind": "rss", "conf": OFFICIAL, "url": "https://blog.google/technology/ai/rss/"},
    {"desk": "radar", "name": "Hugging Face Blog", "kind": "rss", "conf": OFFICIAL, "url": "https://huggingface.co/blog/feed.xml"},
    {"desk": "radar", "name": "Simon Willison", "kind": "rss", "conf": COMMUNITY, "url": "https://simonwillison.net/atom/everything/", "must": True},
    {"desk": "radar", "name": "MarkTechPost", "kind": "rss", "conf": COMMUNITY, "url": "https://www.marktechpost.com/feed/", "must": True},
    # 03 Market Watch: filled from WATCHLIST + MACRO below
]

def _watchlist() -> dict:
    """The stocks Market Watch follows: WATCHLIST=TICKER:Name,... in the env file (kept out of git), else an example."""
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text().splitlines():
            if line.startswith("WATCHLIST="):
                pairs = (p.split(":", 1) for p in line.split("=", 1)[1].split(",") if ":" in p)
                return {t.strip().upper(): n.strip() for t, n in pairs}
    return {"NVDA": "NVIDIA", "TSM": "TSMC", "MSFT": "Microsoft"}


WATCHLIST = _watchlist()
SEND_AT = os.environ.get("OPENOWL_SEND_AT", "")  # empty: send each desk as soon as it is ready (the owner's choice)
MACRO_QUERY = '"Federal Reserve" OR "interest rates" OR Nasdaq OR "bond yields" OR inflation'
INFRA_QUERY = '"data center" OR "AI infrastructure" OR GPU OR semiconductor OR "power grid" AI'
for t, name in WATCHLIST.items():
    SOURCES.append({"desk": "market", "name": "Google News", "kind": "gnews", "conf": MEDIA, "q": f'"{name}" OR {t} stock', "ticker": t})
SOURCES += [
    {"desk": "market", "name": "Google News", "kind": "gnews", "conf": MEDIA, "q": INFRA_QUERY, "topic": "infra"},
    {"desk": "market", "name": "Google News", "kind": "gnews", "conf": MEDIA, "q": MACRO_QUERY, "topic": "macro"},
]

# Words that make a story matter more, per desk (case-insensitive substring match on title + summary).
KEYWORDS = {
    "world": {"openai": 2, "anthropic": 2, "nvidia": 2, "google": 1.5, "deepmind": 1.5, "meta": 1, "microsoft": 1,
              "altman": 1.5, "amodei": 1.5, "jensen": 1.5, "acquire": 1.5, "funding": 1, "raises": 1, "lawsuit": 1,
              "regulat": 1, "layoff": 1, "launch": 1, "gpt": 1, "claude": 1, "gemini": 1, "ai": 0.3, "เอไอ": 0.5},
    "radar": {"release": 1.5, "launch": 1.5, "model": 1, "open-source": 1.5, "open source": 1.5, "weights": 1.5,
              "benchmark": 1.5, "reasoning": 1, "coding": 1, "agent": 1, "multimodal": 1, "context": 0.5,
              "license": 0.5, "api": 0.5, "pricing": 1, "gpt": 1.5, "claude": 1.5, "gemini": 1.5, "llama": 1,
              "qwen": 1.2, "deepseek": 1.2, "mistral": 1},
    "market": {"earnings": 2, "guidance": 2, "revenue": 1.5, "sec": 1.5, "filing": 1.5, "offering": 2,
               "insider": 1.5, "contract": 1.5, "partnership": 1.2, "ceo": 1.2, "downgrade": 1.5, "upgrade": 1.5,
               "fed": 1.5, "rate": 1, "inflation": 1, "yield": 1, "data center": 1.5, "gpu": 1},
}
# Blognone, Simon Willison and MarkTechPost cover more than AI models: keep only stories that name one of these.
MUST_MATCH = (" ai ", " ai-", "เอไอ", "openai", "llm", "gpt", "gemini", "claude", "nvidia", "anthropic", "โมเดล", "model",
              "qwen", "llama", "deepseek", "mistral", "agent", "inference", "benchmark", "transformer")

DESKS = {
    "world": {"title": "AI News", "bot": "TG_WORLD_TOKEN", "lens": "the AI industry: companies, people, deals, money, law"},
    "radar": {"title": "Model Radar", "bot": "TG_RADAR_TOKEN", "lens": "new AI models and tools, judged as an AI engineer who might use them"},
    "market": {"title": "Market Watch", "bot": "TG_MARKET_TOKEN", "lens": "markets and the watched stocks; facts that could change an investment thesis"},
}

def env() -> dict:
    out = {}
    for line in ENV_PATH.read_text().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out
