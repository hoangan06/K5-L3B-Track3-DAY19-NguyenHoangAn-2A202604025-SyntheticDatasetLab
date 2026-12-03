#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == -h || ${1:-} == --help ]]; then
    printf '%s\n' 'Usage: bash run-openrouter.sh [all|pilot|main|heldout] [model] [run-id]'
    exit 0
fi

split=${1:-all}
model=${2:-google/gemma-4-26b-a4b-it:free}
run_id=${3:-openrouter-v2}
if [[ $# -gt 3 || ! $split =~ ^(all|pilot|main|heldout)$ || ! $run_id =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]]; then
    printf '%s\n' 'Usage: bash run-openrouter.sh [all|pilot|main|heldout] [model] [run-id]' >&2
    exit 2
fi

if [[ -z ${OPENROUTER_API_KEY:-} ]]; then
    read -r -s -p 'OpenRouter API key: ' OPENROUTER_API_KEY
    printf '\n'
fi
export OPENROUTER_API_KEY

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
billing_args=()
if [[ $model != openrouter/free && $model != *:free ]]; then
    billing_args+=(--allow-paid)
    printf 'OpenRouter paid model: %s\n' "$model"
fi
generate_exit=0
python3 -B -m lab19 generate --provider openrouter --model "$model" --split "$split" --run-id "$run_id" "${billing_args[@]}" ||
    generate_exit=$?
python3 -B -m lab19 report --tasks data/tasks.jsonl --input data/rollouts.jsonl \
    --redteam data/redteam.jsonl --run-id "$run_id" --export --export-dir "data/runs/$run_id"
exit "$generate_exit"
