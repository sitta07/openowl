<p align="center">
  <img src="assets/readme/openowl.png" width="96" alt="OpenOwl">
</p>

<h1 align="center">OpenOwl</h1>

<p align="center">
  Self-tuned AI agents running fully on a Raspberry Pi 5, talking to you on Telegram.<br>
  Every morning it reads AI and market news, checks the facts and sends a short briefing; all day it answers questions and helps you learn English, with no cloud AI and no API bills.<br><br>
  <sub>4 agents · Raspberry Pi 5 · 8 GB · Ollama · Typhoon 8B + 4B · 4 Telegram bots · 100% local</sub><br><br>
  <a href="https://github.com/sitta07/openowl/actions/workflows/ci.yml"><img src="https://github.com/sitta07/openowl/actions/workflows/ci.yml/badge.svg" alt="ci"></a>
  <img src="https://img.shields.io/badge/license-MIT-black" alt="MIT">
</p>

<p align="center">
  <img src="assets/screens/ai-news.png" width="200" alt="AI News briefing">
  <img src="assets/screens/market-qa.png" width="200" alt="Market Watch answering with a chart">
  <img src="assets/screens/radar.png" width="200" alt="Model Radar briefing">
  <img src="assets/screens/english.png" width="200" alt="English Coach dictionary card">
</p>

---

## Architecture

<img src="assets/architecture.png" alt="OpenOwl architecture">

Every agent follows one loop: **question → tools → grounded answer**. Tools fetch real data; the model only writes from what was fetched, and a grounding gate rejects any number, quote or name that is not in the source.

## Inference, tuned on the board

An 8 GB Pi with four Cortex-A76 cores runs a 4B and an 8B model side by side. Everything below was measured on the device.

| Problem | Fix | Result |
|---|---|---|
| Prefill too slow for long articles | Q4_0 with ARM repack | prefill 15 → 20-40 tok/s |
| Quantization broke Thai spelling | Q4_0 requantized with a Thai imatrix | misspellings 0.8% → 0% |
| Thai prompt tokens slow every decode step | English system prompt, Thai output | 585 → 352 tokens, +10% tok/s |
| JSON grammar halved speed and crashed the runner | five labelled lines, parsed in code | 2.6 → 4.4 tok/s |
| Two models in RAM: OOM kills | one model loaded at a time, finite keep-alive | 4B ↔ 8B swap in 35-63 s |
| Prompt cache grew to 3 GB | `LLAMA_ARG_CACHE_RAM=1024` | bounded |
| LLM dictionary lookups took 25-120 s | offline Wiktionary index | < 1 ms |

The 8B (Typhoon-S) writes the morning briefing; the faster 4B (Typhoon 2.5) answers chat. The choice came from a side-by-side run on frozen articles: 9/11 vs 8/11 stories passing every check. Full numbers in [docs/engineering-log.md](docs/engineering-log.md).

## Agents

| | Agent | Tools |
|---|---|---|
| <img src="assets/readme/news.png" width="32"> | **AI News** | `search` news · `recall` history · `read` any link |
| <img src="assets/readme/radar.png" width="32"> | **Model Radar** | Hugging Face `search` · `model` facts · `pi_estimate` fit and speed · `trending` |
| <img src="assets/readme/market.png" width="32"> | **Market Watch** | `quote` + chart · `earnings` · `news` · SEC `filings` · Form 4 `insider_trades` |
| <img src="assets/readme/english.png" width="32"> | **English Coach** | offline `lookup` (35k entries) · FSRS review · `grade` |

Adding an agent is one folder: `openowl/agents/<name>/agent.py` and `tools.py`. The model client, grounding gate and Telegram layer are shared.

## Scheduled jobs

Not agents: fixed pipelines run by systemd timers. They post through the agents' Telegram bots.

| Job | When | What it does |
|---|---|---|
| **Briefing** | 04:00 daily | fetch → dedupe → rank → extract → summarise → verify → picture → send, one message per story |
| **Alerts** | every 30 min | SEC filings, insider trades, 7% moves, model launches |
| **Weekly** | Sunday 18:00 | trend summary of the week |
| **Watchdog** | on failure | tells the owner and retries the briefing |

## Set up

Tested on a Raspberry Pi 5 (8 GB, Raspberry Pi OS / Debian 13). Any Linux box with 8 GB RAM works; the bots reply in Thai.

**1. Code**
```sh
git clone https://github.com/sitta07/openowl ~/openowl && cd ~/openowl
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

**2. Models** ([Ollama](https://ollama.com) first)
```sh
# briefing: Typhoon-S 8B, Q4_0 (4.8 GB)
curl -LO https://huggingface.co/mradermacher/typhoon-s-thaillm-8b-instruct-research-preview-i1-GGUF/resolve/main/typhoon-s-thaillm-8b-instruct-research-preview.i1-Q4_0.gguf
ollama create typhoon-s-8b-q4_0 -f deploy/models/typhoon-s-8b.Modelfile
# chat: Typhoon 2.5 4B, Q4_0 requantized with a Thai imatrix (needs llama.cpp built)
scripts/quantize_thai_imatrix.sh
sudo mkdir -p /etc/systemd/system/ollama.service.d && sudo cp deploy/ollama-cache.conf /etc/systemd/system/ollama.service.d/
sudo systemctl daemon-reload && sudo systemctl restart ollama   # one model in RAM, 1 GB prompt cache
```
No llama.cpp? `ollama pull scb10x/typhoon2.5-qwen3-4b` and set `OPENOWL_CHAT_MODEL=scb10x/typhoon2.5-qwen3-4b` to use the stock 4B (slightly more Thai misspellings).

**3. Telegram and secrets.** Make four bots with [@BotFather](https://t.me/BotFather), then:
```sh
mkdir -p ~/openowl-data && cp openowl.env.example ~/openowl-data/openowl.env && chmod 600 ~/openowl-data/openowl.env
# fill in the four tokens, your chat id, an SEC contact and the stocks to follow
```

**4. Dictionary** for English Coach (optional, ~10 min): see [`scripts/build_dict.py`](scripts/build_dict.py).

**5. Run**
```sh
.venv/bin/python -m openowl.agents.briefing.run dry world      # build one desk, print it, send nothing
.venv/bin/python -m openowl.agents.market_watch.agent           # start one agent
sudo cp deploy/openowl-* /etc/systemd/system/ && sudo systemctl daemon-reload \
  && sudo systemctl enable --now openowl-briefing.timer openowl-alerts.timer openowl-weekly.timer \
     openowl-ai-news openowl-model-radar openowl-market-watch openowl-english-coach
```
The units assume user `raspberrypi` and `~/openowl`; edit `User=` and the paths if yours differ.

**Tests:** `python -m pytest tests` checks the grounding gate (numbers, quotes, names, language, advice) with the model replaced, so it runs anywhere in under a second.

```
openowl/
├── agents/          ai_news · model_radar · market_watch · english_coach, plus the briefing and alerts jobs
├── shared/          config · llm (model client + grounding gate) · telegram
└── evaluation/      side-by-side model runs
tests/    grounding gate, no model needed
scripts/  imatrix quantization, Thai calibration text, dictionary build
deploy/   systemd units, Modelfiles, Ollama settings
```

<sub>Data: Google News, Hugging Face, Yahoo Finance, SEC EDGAR, Wikipedia, Wiktionary via kaikki.org (CC BY-SA 4.0). Models: Typhoon-S ThaiLLM 8B, Typhoon 2.5 Qwen3 4B (Apache-2.0). Libraries: feedparser, trafilatura, httpx, googlenewsdecoder, fsrs, Pillow.</sub>

<sub>MIT License · built and tuned by Sitta Boonkaew</sub>
