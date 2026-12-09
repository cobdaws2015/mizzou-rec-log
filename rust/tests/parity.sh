#!/bin/bash
# Run collect.py and rec-collect on the same inputs and require identical files.
#
# For each fixture, both collectors run twice against their own copy of a
# starting data/ dir: once from the repo's real data/ (so only genuinely new
# counts are written, appended to existing month files), once from an empty
# dir (every room is new, files and headers are created). The second pass of
# each also re-runs the fixture to check that nothing is written twice.
# collected_at is the wall clock, so that one column is masked before diffing.
#
# Usage: tests/parity.sh        (PY=... picks the python, default python3.11)

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
CRATE="$(dirname "$HERE")"
REPO="$(dirname "$CRATE")"
PY="${PY:-$HOME/.local/bin/python3.11}"
BIN="$CRATE/target/release/rec-collect"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

[ -x "$BIN" ] || { echo "build first: cargo build --release" >&2; exit 1; }
# The reference must be Python 3.11+. On 3.9/3.10, fromisoformat rejects the
# Rec's 1- and 2-digit fractions (".3", ".12"), so collect.py itself silently
# skips those rows and every run would "fail" on Python, not on Rust.
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || { echo "parity.sh needs Python 3.11+ as the reference, got $("$PY" --version 2>&1) at $PY" >&2; exit 2; }
"$PY" "$HERE/make_edge_fixture.py" >/dev/null

run_py() {  # data_dir fixture
  "$PY" - "$1" "$2" "$REPO" <<'EOF' >/dev/null
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import collect
collect.DATA = Path(sys.argv[1])
collect.STATE = collect.DATA / "last_seen.json"
collect.fetch = lambda: json.loads(Path(sys.argv[2]).read_text())
collect.main()
EOF
}
run_rs() { "$BIN" --data "$1" --input "$2" >/dev/null 2>&1; }

mask() {  # blank the last CSV column (collected_at) in every csv under $1
  for f in "$1"/*.csv; do
    sed -E 's/,[^,]*(\r?)$/,MASKED\1/' "$f" > "$f.masked" && mv "$f.masked" "$f"
  done
}

fail=0
for fixture in "$HERE"/fixtures/*.json; do
  name="$(basename "$fixture" .json)"
  for start in real empty; do
    for who in py rs; do
      d="$WORK/$name-$start-$who"
      mkdir -p "$d"
      [ "$start" = real ] && cp "$REPO"/data/*.csv "$REPO"/data/last_seen.json "$d"/
      "run_$who" "$d" "$fixture"
      "run_$who" "$d" "$fixture"   # second run must write nothing new
      mask "$d"
    done
    if diff -r "$WORK/$name-$start-py" "$WORK/$name-$start-rs" >/dev/null; then
      rows=$(cat "$WORK/$name-$start-rs"/*.csv | wc -l | tr -d ' ')
      echo "PASS  $name / $start data  ($rows csv lines identical)"
    else
      echo "FAIL  $name / $start data"
      diff -r "$WORK/$name-$start-py" "$WORK/$name-$start-rs" | head -20
      fail=1
    fi
  done
done
exit $fail
