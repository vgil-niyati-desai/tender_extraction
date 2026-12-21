#!/usr/bin/env bash
# Re-score saved runs (no model calls): rescore.sh <round>...
# Paths: BENCH_PYTHON (default python3), BENCH_SOURCES (default benchmark/sources), BENCH_OUT (default benchmark/bench).
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
PY=${BENCH_PYTHON:-python3}
SOURCES=${BENCH_SOURCES:-$HERE/sources}
OUT=${BENCH_OUT:-$HERE/bench}
for r in "$@"; do echo "##### $r"; for d in "$OUT"/$r/*/; do t=$(basename "$d"); [ -f "$HERE/keys/$t.json" ] || continue
  line="$t"; for k in rubric_raw rubric; do [ -f "$d/$k.json" ] || continue
    "$PY" -I "$HERE/score_v2.py" --key "$HERE/keys/$t.json" --rubric "$d/$k.json" --sources "$SOURCES/$t" --json "$d/score_$k.json" > "$d/score_$k.txt" 2>&1
    line="$line  $k=$("$PY" -c "import json,sys;s=json.load(open(sys.argv[1]));print(s['accuracy'],s['by_section'] if sys.argv[2]=='rubric' else '')" "$d/score_$k.json" "$k")"; done; echo "$line"; done; done
