"""English Coach tools: the offline Wiktionary dictionary (lookup and card)."""
import html
import re
import sqlite3

from openowl.shared import config as C

e = html.escape


DICT = C.DATA / "dict.sqlite"   # Wiktionary via kaikki.org (CC BY-SA 4.0): English->Thai and Thai->English, built by tools/build_dict.py


# ---------- actions ----------
def lookup(text: str) -> dict | None:
    """The word in the offline dictionary: a database lookup, no model, well under a second."""
    if not DICT.exists():
        return None
    d = sqlite3.connect(DICT)
    if re.search(r"[ก-๙]", text):
        rows = d.execute("SELECT word, pos, roman, gloss, example FROM th WHERE word = ? LIMIT 3", (text,)).fetchall()
        if not rows:
            return None
        return {"word": text, "pos": ", ".join(dict.fromkeys(r[1] for r in rows)), "ipa": rows[0][2],
                "meaning": "; ".join(dict.fromkeys(r[3] for r in rows))[:300], "example": next((r[4] for r in rows if r[4]), ""),
                "example_th": "", "tip": ""}
    word = text.strip()
    candidates = [word]
    low = word.lower()  # try the base form too: studies -> study, played -> play, running -> run
    for suf, rep_ in (("ies", "y"), ("es", ""), ("s", ""), ("ied", "y"), ("ed", ""), ("ed", "e"), ("ing", ""), ("ing", "e")):
        if low.endswith(suf) and len(low) > len(suf) + 2:
            stem = low[: -len(suf)]
            candidates.append(stem + rep_)
            if suf in ("ing", "ed") and len(stem) > 2 and stem[-1] == stem[-2]:
                candidates.append(stem[:-1])  # running -> run, stopped -> stop
    for c in candidates:
        rows = d.execute("SELECT word, pos, ipa, gloss, example, thai FROM en WHERE word = ? COLLATE NOCASE LIMIT 4", (c,)).fetchall()
        if rows:
            thai = "; ".join(dict.fromkeys(t for r in rows for t in r[5].split(" · ")))
            return {"word": rows[0][0], "pos": ", ".join(dict.fromkeys(r[1] for r in rows)), "ipa": rows[0][2],
                    "meaning": thai[:300], "tip": rows[0][3][:200], "example": next((r[4] for r in rows if r[4]), ""),
                    "example_th": ""}
    # Not an English headword: look for Thai words whose English gloss is this word ("to negotiate" -> ต่อรอง).
    for c in candidates:
        rows = d.execute("SELECT word, pos, gloss FROM th WHERE gloss LIKE ? LIMIT 200", (f"%{c}%",)).fetchall()
        pat = re.compile(rf"(^|[;|,(] *|\bto )({re.escape(c)})($|[;|,)])", re.I)
        hits = sorted((r for r in rows if pat.search(r[2])), key=lambda r: (len(r[2]), len(r[0])))[:4]
        if hits:
            return {"word": c, "pos": ", ".join(dict.fromkeys(h[1] for h in hits)), "ipa": "",
                    "meaning": "; ".join(dict.fromkeys(h[0] for h in hits)), "tip": "จากพจนานุกรมไทย-อังกฤษ: " + " / ".join(f"{h[0]} = {h[2][:60]}" for h in hits[:2]),
                    "example": "", "example_th": ""}
    return None


def dict_card(w: dict) -> str:
    ipa = f" {e(w['ipa'])}" if w.get("ipa") else ""
    out = f"<b>{e(w['word'])}</b>{ipa}  <i>{e(w['pos'])}</i>\n{e(w['meaning'])}"
    if w.get("tip"):
        out += f"\n\n<i>{e(w['tip'])}</i>"
    if w.get("example"):
        out += f"\n\nตัวอย่าง: {e(w['example'])}"
    return out + "\n\n<i>จาก Wiktionary (CC BY-SA)</i>"
