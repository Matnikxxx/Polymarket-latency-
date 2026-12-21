#!/usr/bin/env bash
# Commit small persistent state (paper accounts, signals, research results, dashboard
# snapshot) to the `paper-state` branch. Large data (recordings, historical parquet) goes to
# Actions cache/artifacts instead. control.json is never written here (owned by STOP).
set -euo pipefail
BR="${STATE_BRANCH:-paper-state}"
MSG="${1:-update}"
git config user.name "btcpm-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for f in data/state/*.jsonl; do [ -f "$f" ] && tail -n 20000 "$f" > "$f.tmp" && mv "$f.tmp" "$f"; done
tmp=$(mktemp -d)
repo=$(pwd)
trap 'cd "$repo" && git worktree remove --force "$tmp" 2>/dev/null || true' EXIT   # a failed run must not block the next one
git worktree prune
if git ls-remote --exit-code --heads origin "$BR" >/dev/null 2>&1; then
  git fetch -q origin "$BR"
  git worktree add -q -B "$BR" "$tmp" FETCH_HEAD
else
  git worktree add -q --detach "$tmp"
  (cd "$tmp" && git checkout -q --orphan "$BR" && git rm -rqf . && rm -rf ./*)
fi
mkdir -p "$tmp/data/state" "$tmp/data/research" "$tmp/data/historical" "$tmp/site-data"
rsync -a --exclude control.json --exclude '*.tmp' data/state/ "$tmp/data/state/" || [ $? -eq 24 ]   # 24: file vanished mid-copy (live writer)
# only research files written by this job: restored copies are stale if a parallel job updated them since
if [ -f data/.restored ]; then
  (cd data/research 2>/dev/null && find . -type f -newer ../.restored) | rsync -a --files-from=- data/research/ "$tmp/data/research/" 2>/dev/null || true
else
  rsync -a data/research/ "$tmp/data/research/" 2>/dev/null || true
fi
for f in coverage_report.json _checkpoints.json; do [ -f "data/historical/$f" ] && cp "data/historical/$f" "$tmp/data/historical/"; done
[ -d site/data ] && rsync -a --delete site/data/ "$tmp/site-data/"
cat > "$tmp/README.md" <<'MD'
# paper-state
Machine-written branch: persisted PAPER-trading state, research results and the published
dashboard snapshot (site-data/). Written by GitHub Actions; do not edit by hand except
data/state/control.json (stop flag).
MD
cd "$tmp"
git add -A
if git diff --cached --quiet; then echo "state unchanged"; else
  git commit -qm "state: $MSG $(date -u +%FT%TZ)"
  for i in 1 2 3 4; do
    if git push -q origin "HEAD:$BR"; then echo "state pushed"; break; fi
    sleep $((i * 3)); git pull -q --rebase -X theirs origin "$BR" || true
  done
fi
cd - >/dev/null
