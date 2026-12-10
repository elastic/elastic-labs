#!/usr/bin/env bash
# Blind-spot tests against the probe copy (port 8084). Each test runs scripted visitors for a few
# minutes with one failure turned on, and logs its window so analysis can match it with what RUM recorded.
set -euo pipefail
cd "$(dirname "$0")"
source .env
OUT=${OUT:-evidence/blindspots}
mkdir -p "$OUT"
chaos() { curl -s -X POST localhost:8084/__chaos -H "Authorization: Bearer $CHAOS_TOKEN" -d "$1" >/dev/null; }
reset='{"page_error_rate":0,"rum_script_down":false,"early_error":false}'
run() { # name minutes chaos-json [extra args]
  local name=$1 mins=$2 cfg=$3; shift 3
  chaos "$reset"; chaos "$cfg"
  echo "{\"test\":\"$name\",\"start\":\"$(date -u +%FT%TZ)\"" > "$OUT/$name.window"
  (cd traffic && node visit.mjs --targets probe=http://localhost:8084 --minutes "$mins" --workers 2 --seed "${SEED:-50000}" --log "../$OUT/$name.ndjson" "$@")
  sleep 20   # let the last exports land
  echo ",\"end\":\"$(date -u +%FT%TZ)\"}" >> "$OUT/$name.window"
  chaos "$reset"
}
run control 4 "$reset"
run adblock 4 "$reset" --adblock
run page-502 4 '{"page_error_rate":0.25}'
run script-404 3 '{"rum_script_down":true}'
run early-error 3 '{"early_error":true}'
