"""Model Radar tools: Hugging Face search and model facts, a Pi fit estimate, trending models, briefing history."""
import re
import sqlite3
import time

import httpx

from openowl.shared import config as C


HF = "https://huggingface.co/api"


def search(q: str, n: int = 5) -> list[dict]:
    r = httpx.get(f"{HF}/models", params={"search": q, "sort": "downloads", "limit": n, "full": "false"}, timeout=20)
    return [{"id": m["id"], "downloads": m.get("downloads", 0), "likes": m.get("likes", 0), "task": m.get("pipeline_tag"),
             "created": (m.get("createdAt") or "")[:10]} for m in r.json()]


def model(mid: str) -> dict:
    d = httpx.get(f"{HF}/models/{mid}", params={"blobs": "true"}, timeout=20).json()
    files = d.get("siblings", [])
    gguf = sorted(((f["rfilename"], round(f.get("size", 0) / 1e9, 2)) for f in files if f["rfilename"].endswith(".gguf")), key=lambda x: x[1])
    params = (d.get("safetensors") or {}).get("total")
    lic = next((t.split(":", 1)[1] for t in d.get("tags", []) if t.startswith("license:")), (d.get("cardData") or {}).get("license", "unknown"))
    active = re.search(r"-A(\d+(?:\.\d+)?)B\b", mid, re.I)  # MoE names like Qwen4-35B-A3B carry the active size
    return {"id": d["id"], "task": d.get("pipeline_tag"), "license": lic, "downloads": d.get("downloads"), "likes": d.get("likes"),
            "created": (d.get("createdAt") or "")[:10], "params_billion": round(params / 1e9, 2) if params else None,
            "active_params_billion": float(active.group(1)) if active else None,
            "gguf_files": gguf[:6], "url": f"https://huggingface.co/{d['id']}"}


def pi_estimate(m: dict) -> dict:
    """Will it run on the Pi 5 (8 GB) at 4-bit, and roughly how fast? From the board's measured ~11 GB/s."""
    p = m.get("params_billion")
    if not p and m.get("gguf_files"):
        size = next((s for f, s in m["gguf_files"] if re.search(r"q4", f, re.I)), m["gguf_files"][0][1])
    elif p:
        size = round(p * 0.58, 1)  # Q4_0/Q4_K_M weights are ~4.5-4.8 bits a parameter
    else:
        return {"verdict": "unknown size"}
    active = m.get("active_params_billion")
    per_token_gb = round((active * 0.58) if active else size, 1)  # a MoE reads only its active experts per token
    fits = size <= 6.5
    return {"q4_size_gb": size, "fits_in_8gb": fits, "est_tokens_per_second": round(11 / per_token_gb, 1) if fits else 0,
            "basis": "measured on this Pi: 4B Q4 (2.3 GB) runs ~4.4-5 tok/s"}


def trending(n: int = 8) -> list[dict]:
    r = httpx.get(f"{HF}/models", params={"sort": "trendingScore", "limit": 30, "full": "false"}, timeout=20).json()
    recent = [m for m in r if (m.get("createdAt") or "") >= time.strftime("%Y-%m-%d", time.gmtime(time.time() - 21 * 86400))]
    return [{"id": m["id"], "task": m.get("pipeline_tag"), "likes": m.get("likes"), "created": m["createdAt"][:10]} for m in recent[:n]]


def recall(days: int = 7) -> list[dict]:
    con = sqlite3.connect(C.DB_PATH)
    rows = con.execute("SELECT headline_th, url, sent_at FROM sent WHERE desk = 'radar' AND sent_at > ? ORDER BY sent_at DESC",
                       (time.time() - days * 86400,)).fetchall()
    return [{"headline": h, "url": u, "date": time.strftime("%d/%m", time.localtime(t))} for h, u, t in rows]
