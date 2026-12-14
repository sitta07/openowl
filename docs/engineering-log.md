# Engineering log

How OpenOwl was tuned on the Raspberry Pi, with the measurements behind each decision.

## Quality log (2026-12-13, tuning on the Pi)
| Round | Problem found | Fix |
|---|---|---|
| 1 | Google News items were headline-only, so summaries were empty | decode to the publisher URL (googlenewsdecoder) and extract the article |
| 2 | 3 of 4 summaries in English; one event twice; unknown sites labelled reputable; 6-minute read | Thai check with one retry and a Thai example; name-based de-dupe; reputable-publisher list, others "unverified"; length caps |
| 3 | Off-topic posts in Model Radar; one launch in two desks; no Hugging Face models | headline must be about AI; Model Radar picks first and other desks skip its events; more weight on trending models |
| 4 | Stock-picking columns and buy/sell advice in Market Watch | opinion sources and "stock to buy" headlines demoted; the model may not recommend trades |
| 5 | Ollama runner crashed with a JSON grammar, which also cut speed to 2.6 tok/s | five labelled lines instead of JSON (~4.4 tok/s); retry on 500 |
| 6 | One summary of the wrong article; names in Thai spelling | extracted text must match the headline; headline names must appear in English in the summary |
| 7 | A story sent by one desk came back in another | history check covers every desk |
| 8 | 8B and 4B loaded together ran the Pi out of memory; a "forever" keep-alive then blocked model swaps | one model in RAM at a time, finite keep-alive |
| 9 | First real morning (2026-12-14): the 8B run hit a 1-hour systemd limit and sent nothing | no time limit, start 04:00, send each desk when ready, failure message and automatic retry |

## Model choice (2026-12-13)
`python -m openowl.evaluation.evaluate` ran both candidates on the same 11 frozen articles (4 World AI, 3 Model Radar, 4 Market Watch) and 14 English Coach tasks, on the Pi.
| | Typhoon 2.5 Qwen3 4B (Q4_0 + Thai imatrix) | Typhoon-S ThaiLLM 8B (i1 Q4_0, Apache-2.0) |
|---|---|---|
| stories that pass every check | 8/11 | 9/11 |
| pass on the first try | 7/11 | 8/11 |
| seconds per story | 161 | 290 |
| quiz answers graded as expected | 5/6 | 4/6 (too lenient) |

Read side by side against the sources, the 8B summaries were more complete and faithful and its Thai read better; the 4B produced one broken field and words run together without spaces. So the morning briefing uses the 8B and the chat agents keep the faster 4B.
Published context: Typhoon-S 8B reports a 71.20 Thai average against 66.66 for Qwen3-8B (arXiv 2601.18129).

## Inference on the Pi (measured)
| Change | Before | After |
|---|---|---|
| Q4_K_M → Q4_0 (ARM repack) | prefill 15 tok/s | 20-40 tok/s |
| Plain Q4_0 → Q4_0 with a Thai imatrix | 0.8% misspelled Thai words | 0% |
| Thai system prompt → English system prompt | 585 prompt tokens, 4.0 tok/s | 352 tokens, 4.4 tok/s |
| JSON-schema grammar → five labelled lines | 2.6 tok/s, one runner crash | ~4.4 tok/s |
| Ollama on all cores → cores 0-2, helpers on core 3 | baseline | -19% pauses (voice era) |
| Two models free to load → one at a time, finite keep-alive | OOM kills, a deadlocked swap | swap 4B→8B 63 s, 8B→4B 35 s |
| Prompt cache default (8 GB) → 1 GB cap | llama-server grew 3 GB | bounded |
| LLM word explanation → offline Wiktionary index | 25-120 s | < 1 ms |
