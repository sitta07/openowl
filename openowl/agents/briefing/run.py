"""python -m openowl.agents.briefing.run [run|dry] [desk ...]

run: build every desk (or the named ones) and send each with its own Telegram bot.
dry: build and print, send nothing, remember nothing.
"""
import json
import sys
import time

from openowl.shared import config as C
from openowl.shared import llm
from openowl.agents.briefing import deliver, fetch, images
from openowl.agents.briefing import rank as core


def with_picture(it: dict, story: dict) -> dict:
    """A picture of the story's subject (person, company or model); none rather than a wrong one."""
    found = images.find(it, story.get("subject", ""), it.pop("page", ""))
    story["image"], story["credit"] = found if found else (None, None)
    return story


def build(desk: str, items: list[dict], con, failed: list[str], taken: list[str]) -> tuple[str, list, dict]:
    t0 = time.time()
    n = C.STORIES_PER_DESK[desk]
    stories, log, thin = [], [], []
    for it in core.pick(items, con, desk, n, taken):
        if len(stories) >= n:
            break
        src = fetch.full_text(it)
        if it["depth"] == "headline":
            thin.append((it, src))  # only a headline: use it only if there is nothing better
            continue
        story, note = llm.summarize(it, src, C.DESKS[desk]["lens"])
        log.append({"title": it["title"][:80], "source": it["source"], "depth": it.get("depth"), "note": note})
        if story:
            stories.append((it, with_picture(it, story)))
    for it, src in thin[: max(0, n - len(stories))]:
        story, note = llm.summarize(it, src, C.DESKS[desk]["lens"])
        log.append({"title": it["title"][:80], "source": it["source"], "depth": it.get("depth"), "note": note})
        if story:
            if story["status"] == "confirmed":
                story["status"] = "reported"  # a headline alone cannot confirm anything
            stories.append((it, with_picture(it, story)))
    # Quality gate: every story carries a URL and a publish date, and nothing is a duplicate.
    assert all(it["url"].startswith("http") and it["ts"] for it, _ in stories)
    assert len({it["url"] for it, _ in stories}) == len(stories)
    desk_failed = [f for f in failed if f"({desk})" in f]
    msg = deliver.render(desk, stories, desk_failed)
    return msg, stories, {"desk": desk, "seconds": round(time.time() - t0), "log": log}


def send_at() -> float:
    if not C.SEND_AT:
        return 0.0  # no fixed time: every desk goes out the moment it is built
    h, m = map(int, C.SEND_AT.split(":"))
    now = time.localtime()
    return time.mktime((now.tm_year, now.tm_mon, now.tm_mday, h, m, 0, 0, 0, -1))


def record(con, desk: str, stories: list, report: dict, failed: list[str]) -> None:
    now = time.time()
    for it, s in stories:
        con.execute("INSERT OR REPLACE INTO sent VALUES (?,?,?,?,?,?,?,?)",
                    (it["url"], it["title"], desk, now, s["headline"], s["what"], it["source"], it["ts"]))
    dropped = [x["note"] for x in report["log"] if x["note"].startswith("dropped")]
    con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", (now, desk, len(report["log"]), len(stories),
                json.dumps(dropped, ensure_ascii=False), json.dumps(failed), report["seconds"]))
    con.commit()


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else "dry"
    desks = argv[1:] or list(C.DESKS)
    items, failed = fetch.collect()
    print(f"collected {len(items)} items; failed sources: {failed or 'none'}", flush=True)
    con = core.db()
    pending, taken = [], []
    # Model Radar picks first: a model launch belongs there, not in World AI as well.
    for desk in sorted(desks, key=["radar", "world", "market"].index):
        msg, stories, report = build(desk, items, con, failed, taken)
        taken += [it["title"] for it, _ in stories]
        print(json.dumps(report, ensure_ascii=False, indent=1), flush=True)
        if mode != "run":
            print(deliver.as_text(msg), flush=True)
            continue
        pending.append((desk, msg, stories, report))
        if time.time() >= send_at():  # already past the send time: deliver each desk as soon as it is ready
            for d, m, st, rep in pending:
                deliver.send(d, m)
                record(con, d, st, rep, failed)
                print(f"sent {d}: {len(st)} stories", flush=True)
            pending = []
    if mode != "run":
        return 0
    if C.SEND_AT:
        wait_until(C.SEND_AT)
    for desk, msg, stories, report in sorted(pending, key=lambda b: list(C.DESKS).index(b[0])):
        deliver.send(desk, msg)
        record(con, desk, stories, report, failed)
        print(f"sent {desk}: {len(stories)} stories", flush=True)
    warm_chat_model()
    return 0


def warm_chat_model() -> None:
    """Load the chat model back right after the briefing, so the first question of the day is not a cold start."""
    try:
        llm.chat([{"role": "user", "content": "hi"}], 1, C.CHAT_MODEL)
    except Exception as err:  # warming is a courtesy; never fail the run for it
        print("warm-up failed:", type(err).__name__, flush=True)


def wait_until(hhmm: str) -> None:
    """Hold finished briefings until the delivery time, so they arrive together at the same minute every day."""
    h, m = map(int, hhmm.split(":"))
    now = time.localtime()
    target = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, h, m, 0, 0, 0, -1))
    if 0 < target - time.time() < 3 * 3600:
        time.sleep(target - time.time())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
