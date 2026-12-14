"""Compare local models on the real OpenOwl briefing and English Coach tasks, with identical inputs.

python -m openowl.evaluation.evaluate corpus                 # freeze today's 12 source articles (4 per desk) into eval/corpus.json
python -m openowl.evaluation.evaluate run <ollama-model>     # run every task with that model, write eval/<model>.json

News: the real summarize() with its checks (numbers, quotes, names, Thai), so "pass" means the story would ship.
English Coach: word explanations and answer grading with known right answers.
"""
import json
import sqlite3
import sys
import time
from pathlib import Path

from openowl.shared import config as C
from openowl.shared import llm
from openowl.agents.briefing import fetch
from openowl.agents.briefing import rank as core
from openowl.agents.english_coach import agent as tutor

OUT = Path(__file__).resolve().parent.parent / "eval"

WORDS = ["serendipity", "leverage", "mitigate", "nuance", "ubiquitous", "deprecate", "ความรับผิดชอบ", "ต่อรอง"]
GRADES = [  # (word, Thai meaning, question direction, learner answer, expected)
    ("mitigate", "ลดความรุนแรง บรรเทา", "en", "ทำให้เบาลง ลดผลเสีย", "correct"),
    ("mitigate", "ลดความรุนแรง บรรเทา", "en", "เพิ่มขึ้น", "wrong"),
    ("ubiquitous", "มีอยู่ทุกหนทุกแห่ง", "en", "มีเยอะ", "almost"),
    ("negotiate", "ต่อรอง เจรจา", "th", "negotiate", "correct"),
    ("negotiate", "ต่อรอง เจรจา", "th", "negociate", "almost"),
    ("deprecate", "เลิกสนับสนุน (ในซอฟต์แวร์)", "en", "ลบทิ้งทันที", "wrong"),
]


def corpus() -> None:
    items, _ = fetch.collect()
    con = sqlite3.connect(":memory:")  # ignore history: we want today's best candidates
    con.execute("CREATE TABLE sent (url TEXT PRIMARY KEY, title TEXT, desk TEXT, sent_at REAL, headline_th TEXT, summary_th TEXT, source TEXT, published REAL)")
    out = []
    for desk in ("radar", "world", "market"):
        for it in core.pick(items, con, desk, 4, [x["title"] for x in out]):
            src = fetch.full_text(it)
            it.pop("page", None)
            if it["depth"] in ("article", "card", "feed") and len([x for x in out if x["desk"] == desk]) < 4:
                out.append({**it, "source_text": src})
    OUT.mkdir(exist_ok=True)
    (OUT / "corpus.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"froze {len(out)} articles:", {d: sum(x['desk'] == d for x in out) for d in ('world', 'radar', 'market')})


def run(model: str) -> None:
    C.MODEL = model
    llm.C.MODEL = model
    tutor.C.MODEL = model
    C.CHAT_MODEL = model
    arts = json.loads((OUT / "corpus.json").read_text())
    res = {"model": model, "news": [], "explain": [], "grade": []}
    # warm the model so load time is not counted
    llm.chat([{"role": "user", "content": "hi"}])
    for a in arts:
        t = time.time()
        story, note = llm.summarize(a, a["source_text"], C.DESKS[a["desk"]]["lens"])
        res["news"].append({"desk": a["desk"], "title": a["title"], "url": a["url"], "ok": story is not None,
                            "note": note, "seconds": round(time.time() - t, 1), "story": story})
        print(a["desk"], note, round(time.time() - t), "s", flush=True)
    for w in WORDS:
        t = time.time()
        info = tutor.ask(tutor.EXPLAIN, w)
        res["explain"].append({"input": w, "seconds": round(time.time() - t, 1), "out": info})
    for word, meaning, d, ans, want in GRADES:
        q = f"Word: {word}\nCorrect Thai meaning: {meaning}\nQuestion: " + (
            f"What does '{word}' mean?" if d == "en" else f"What is the English for '{meaning}'?")
        g = tutor.ask(tutor.GRADE, q + f"\nLearner's answer: {ans}", 120)
        got = next((r for r in ("correct", "almost", "wrong") if r in g.get("result", "").lower()), "wrong")
        res["grade"].append({"answer": ans, "want": want, "got": got, "feedback": g.get("feedback", "")})
    n = res["news"]
    res["summary"] = {
        "news_pass": f"{sum(x['ok'] for x in n)}/{len(n)}",
        "first_try": f"{sum(x['note'] == 'ok' for x in n)}/{len(n)}",
        "news_seconds_avg": round(sum(x["seconds"] for x in n) / len(n), 1),
        "grade_exact": f"{sum(x['want'] == x['got'] for x in res['grade'])}/{len(GRADES)}",
        "explain_seconds_avg": round(sum(x["seconds"] for x in res["explain"]) / len(WORDS), 1),
    }
    (OUT / f"{model.replace('/', '_').replace(':', '_')}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(json.dumps(res["summary"]), flush=True)


if __name__ == "__main__":
    {"corpus": lambda: corpus(), "run": lambda: run(sys.argv[2])}[sys.argv[1]]()
