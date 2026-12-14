#!/usr/bin/env bash
# Build the chat model: Typhoon 2.5 Qwen3 4B as Q4_0 with a Thai importance matrix.
# Plain Q4_0 misspelled 0.8% of Thai words on the Pi; with a Thai imatrix it was 0/459.
# Needs llama.cpp built (llama-imatrix, llama-quantize on PATH), Ollama stopped (~5 GB RAM), and curl.
set -euo pipefail
cd "$(dirname "$0")/.."
WORK=${WORK:-$HOME/openowl-models}; mkdir -p "$WORK"
Q8="$WORK/typhoon2.5-qwen3-4b.Q8_0.gguf"
[ -f "$Q8" ] || curl -L -o "$Q8" \
  "https://huggingface.co/mradermacher/typhoon2.5-qwen3-4b-GGUF/resolve/main/typhoon2.5-qwen3-4b.Q8_0.gguf"
python3 scripts/thai_calibration.py "$WORK/calib_th.txt"          # ~48 x 512 tokens of Thai Wikipedia
llama-imatrix -m "$Q8" -f "$WORK/calib_th.txt" -o "$WORK/th.imatrix" -c 512 -b 512
llama-quantize --allow-requantize --imatrix "$WORK/th.imatrix" "$Q8" "$WORK/typhoon2.5-4b-q4_0-imat.gguf" Q4_0
cp deploy/models/typhoon2.5-4b-imat.Modelfile "$WORK/Modelfile"
(cd "$WORK" && ollama create openowl-typhoon2.5-4b-q4_0-imat -f Modelfile)
