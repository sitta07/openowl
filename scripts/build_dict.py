"""Build the offline dictionary (dict.sqlite) from kaikki.org Wiktionary extracts (CC BY-SA 4.0).

curl -sL https://kaikki.org/dictionary/English/kaikki.org-dictionary-English.jsonl | python scripts/build_dict.py en dict.sqlite
curl -sL https://kaikki.org/dictionary/Thai/kaikki.org-dictionary-Thai.jsonl | python scripts/build_dict.py th dict.sqlite
Then copy dict.sqlite to ~/openowl-data/ on the Pi.
"""
import json
import sqlite3
import sys


def build_en(path):
    """English entries that have a Thai translation."""
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS en (word TEXT, pos TEXT, ipa TEXT, gloss TEXT, example TEXT, thai TEXT)")
    n = kept = 0
    for line in sys.stdin:
        n += 1
        try:
            e = json.loads(line)
        except ValueError:
            continue
        th = []
        # Thai translations sit on the entry and, more often, under each sense
        for t in (e.get("translations") or []) + [t for s in e.get("senses", []) or [] for t in (s.get("translations") or [])]:
            if t.get("lang") == "Thai" and t.get("word"):
                w = t["word"].strip()
                sense = (t.get("sense") or "").strip()
                th.append(f"{w}" + (f" ({sense[:40]})" if sense else ""))
        if not th:
            continue
        ipa = next((s.get("ipa") for s in e.get("sounds", []) or [] if s.get("ipa")), "")
        glosses, example = [], ""
        for s in e.get("senses", []) or []:
            for g in s.get("glosses", []) or []:
                if len(glosses) < 3:
                    glosses.append(g)
            if not example:
                ex = next((x.get("text") for x in s.get("examples", []) or [] if x.get("text") and len(x.get("text")) < 160), "")
                example = ex or ""
        db.execute("INSERT INTO en VALUES (?,?,?,?,?,?)", (e.get("word", ""), e.get("pos", ""), ipa, " | ".join(glosses), example, " · ".join(dict.fromkeys(th))[:400]))
        kept += 1
        if n % 200000 == 0:
            db.commit(); print(n, kept, flush=True)
    db.execute("CREATE INDEX IF NOT EXISTS en_word ON en(word COLLATE NOCASE)")
    db.commit()
    print("done", n, kept)


def build_th(path):
    """Thai words with their English glosses."""
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS th (word TEXT, pos TEXT, roman TEXT, gloss TEXT, example TEXT)")
    n = 0
    for line in sys.stdin:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        glosses, example = [], ""
        for s in e.get("senses", []) or []:
            for g in s.get("glosses", []) or []:
                if len(glosses) < 3:
                    glosses.append(g)
            if not example:
                for x in s.get("examples", []) or []:
                    if x.get("text") and (x.get("english") or x.get("translation")):
                        example = f"{x['text']} — {x.get('english') or x.get('translation')}"
                        break
        if not glosses:
            continue
        roman = next((f.get("form") for f in e.get("forms", []) or [] if "romanization" in (f.get("tags") or [])), "")
        db.execute("INSERT INTO th VALUES (?,?,?,?,?)", (e.get("word", ""), e.get("pos", ""), roman, " | ".join(glosses), example))
        n += 1
    db.execute("CREATE INDEX IF NOT EXISTS th_word ON th(word)")
    db.commit()
    print("th done", n)


if __name__ == "__main__":
    {"en": build_en, "th": build_th}[sys.argv[1]](sys.argv[2])
