#!/usr/bin/env bash
# Restore persisted paper state + research outputs from the `paper-state` branch (if it exists).
set -euo pipefail
BR="${STATE_BRANCH:-paper-state}"
mkdir -p data/state data/research data/historical
if git ls-remote --exit-code --heads origin "$BR" >/dev/null 2>&1; then
  git fetch -q --depth 1 origin "$BR"
  tmp=$(mktemp -d)
  git archive FETCH_HEAD | tar -x -C "$tmp"
  [ -d "$tmp/data/state" ] && cp -r "$tmp/data/state/." data/state/
  [ -d "$tmp/data/research" ] && cp -r "$tmp/data/research/." data/research/
  for f in coverage_report.json _checkpoints.json; do
    [ -f "$tmp/data/historical/$f" ] && cp "$tmp/data/historical/$f" data/historical/ || true
  done
  touch data/.restored   # persist_state.sh copies back only research files newer than this
  echo "restored state from $BR: $(ls data/state | wc -l) state files"
else
  echo "no $BR branch yet: starting with fresh paper accounts"
fi
