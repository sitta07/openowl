# AGENTS.md: OpenOwl

A local multi-agent system on the owner's Raspberry Pi 5 (8 GB). All models run on the Pi through Ollama; agents reach the owner through Telegram.

## Layout
- `openowl/agents/<name>/agent.py` the agent, `tools.py` its tools. Add an agent by adding a folder.
- `openowl/shared/` config, the model client and grounding checks (`llm.py`), Telegram (`telegram.py`).
- `openowl/evaluation/` model comparison. `scripts/` dictionary build. `deploy/` systemd units. `assets/` icons.

## Rules
1. Models run locally only. Fetching public data is fine; sending text to a cloud AI is not.
2. Agents answer from fetched data. Numbers, quotes and names must be in the source (`shared/llm.py`).
3. Never commit secrets. Tokens, chat id and the SEC contact live in `~/openowl-data/openowl.env` on the Pi.
4. The owner's holdings live in `WATCHLIST=` in the env file, never in git. Change them only when the owner says so.
5. No investment advice from any agent.

## Run on the Pi
```sh
cd ~/openowl && .venv/bin/python -m openowl.agents.briefing.run dry world   # build and print, send nothing
systemctl list-timers "openowl*"
journalctl -u openowl-market-watch -f
```
Deploy: `rsync -az --exclude .git --exclude .venv ./ <pi>:~/openowl/`, then restart the `openowl-*` units.
