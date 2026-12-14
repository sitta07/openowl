"""Write Thai calibration text for llama-imatrix: random Thai Wikipedia articles, about 60k characters.

python scripts/thai_calibration.py calib_th.txt
"""
import sys

import httpx

API = "https://th.wikipedia.org/w/api.php"
UA = "OpenOwl/0.1 (https://github.com/sitta07/openowl; calibration text)"


def main(out: str, target: int = 60_000) -> None:
    text, seen = [], set()
    with httpx.Client(headers={"User-Agent": UA}, timeout=30) as http:
        while sum(map(len, text)) < target:
            r = http.get(API, params={"action": "query", "format": "json", "generator": "random", "grnnamespace": 0,
                                      "grnlimit": 10, "prop": "extracts", "explaintext": 1, "exintro": 1})
            for page in r.json().get("query", {}).get("pages", {}).values():
                body = page.get("extract", "").strip()
                if page["pageid"] not in seen and len(body) > 300:
                    seen.add(page["pageid"])
                    text.append(body)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n\n".join(text))
    print(f"{out}: {len(text)} articles, {sum(map(len, text))} characters")


if __name__ == "__main__":
    main(sys.argv[1])
