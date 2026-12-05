# Shared settings for the up/down scripts. Generated names, passwords and
# collector credentials go to ../.lab.env (never committed, never zipped).
LAB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE="$LAB_DIR/.lab.env"
touch "$STATE"; chmod 600 "$STATE"
# shellcheck disable=SC1090
source "$STATE"
save() { # save KEY VALUE -> .lab.env (replaces an existing key; safe when scripts run in parallel)
  until mkdir "$STATE.lock" 2>/dev/null; do sleep 0.2; done
  grep -v "^$1=" "$STATE" > "$STATE.tmp.$$" || true
  printf "%s='%s'\n" "$1" "$2" >> "$STATE.tmp.$$"; mv "$STATE.tmp.$$" "$STATE"; chmod 600 "$STATE"
  rmdir "$STATE.lock"
  export "$1=$2"
}
[ -n "${LAB_SUFFIX:-}" ] || save LAB_SUFFIX "$(LC_ALL=C tr -dc 'a-z0-9' </dev/urandom | head -c 6)"
[ -n "${PG_PASSWORD:-}" ] || save PG_PASSWORD "Mcl-$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 20)"
MY_IP="$(curl -s https://checkip.amazonaws.com)"
LAB_TAG=multicloud-o11y
