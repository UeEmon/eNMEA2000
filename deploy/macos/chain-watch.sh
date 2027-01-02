#!/usr/bin/env bash
# Watch the receive chains of the cloud layout and set a chain up again when it has stopped receiving.
# Run every 2 minutes by the LaunchAgent com.enmea2000.chainwatch (install-launchd.sh cloud).
# On a busy Mac the AIS receiver can fall behind the transmit emulator's I/Q stream; the emulator then drops it
# ("Slow IQ client; reconnect required") and the chain stays silent. When a receiver has received nothing for
# CHAIN_STALE_SECONDS (default 180), its transmit emulator and receiver are restarted (the simulators run in the cloud) and the same
# chain settings as start-at-login.sh are applied again. At most once per CHAIN_RETRY_SECONDS (default 600) per chain.
set -uo pipefail
cd "$(dirname "$0")/../.."
export PATH="/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin:$PATH"
STALE="${CHAIN_STALE_SECONDS:-180}"
RETRY="${CHAIN_RETRY_SECONDS:-600}"
state="$HOME/Library/Logs/enmea2000"
mkdir -p "$state"
log() { printf '%s %s\n' "$(date '+%F %T')" "$*"; }
docker info >/dev/null 2>&1 || exit 0
port="$(sed -n 's/^TCP_HOST_PORT=//p' .env | tail -n 1)"
port="${port:-10111}"

# Seconds since the chain's receiver last received anything (99999: never, or no answer).
age() {
  (cd "$1" && docker compose exec -T receiver-router python3 -c '
import os, json, time, urllib.request
r = urllib.request.Request("http://127.0.0.1:8002/api/status", headers={"X-SDR-Token": os.environ["SDR_TOKEN"]})
t = json.load(urllib.request.urlopen(r, timeout=30)).get("last_received")
print(int(time.time() - t) if t else 99999)' 2>/dev/null) || echo 99999
}
stage() { (cd "$1" && shift && docker compose exec -T "$@" < ../scripts/configure-sdr-chain.py) || log "設定に失敗: $*"; }

heal() {  # chain, services to restart, then the stages
  local chain=$1 services=$2 stamp="$state/chainwatch-$1.last" now
  now=$(date +%s)
  if [ -f "$stamp" ] && [ $((now - $(cat "$stamp"))) -lt "$RETRY" ]; then return; fi
  printf '%s' "$now" > "$stamp"
  log "$chain: $3 秒受信がないため、$services を再起動して設定をかけ直します"
  (cd "$chain" && docker compose restart $services >/dev/null 2>&1) || log "$chain: 再起動に失敗"
  (cd "$chain" && docker compose up -d --no-recreate --no-build --no-deps --wait tx receiver receiver-router receiver-web >/dev/null 2>&1)
  shift 3
  for s in "$@"; do eval "stage $chain $s"; done
}

a=$(age ais)
[ "$a" -lt "$STALE" ] || heal ais 'tx receiver' "$a" \
  'tx python - transmitter-config' \
  "-e MAIN_TCP_PORT=$port receiver-router python - receiver" 'tx python - transmitter-start'
b=$(age adsb)
[ "$b" -lt "$STALE" ] || heal adsb 'tx receiver' "$b" \
  '-e ADSB_TX_SOURCE=host.docker.internal:10132 tx python - adsb-transmitter-source' \
  "-e MAIN_TCP_PORT=$port receiver-router python - adsb-receiver" 'tx python - adsb-transmitter-start'
exit 0
