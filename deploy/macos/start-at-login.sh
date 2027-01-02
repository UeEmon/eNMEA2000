#!/usr/bin/env bash
# Run by the LaunchAgent com.enmea2000.start (install-launchd.sh) each time the user logs in on a macOS host:
# starts Docker Desktop, waits until the engine answers, then runs the start script of the chosen layout.
# The containers already come back by themselves (restart: unless-stopped); the start script re-applies the
# settings (receiver registration, receive chains) the same way as a manual start. Safe to run again.
#   bash deploy/macos/start-at-login.sh [loopback|production|cloud]
# cloud: the main app runs in the cloud and the receivers here send to it through install-tunnel.sh. The local main
# app, database and simulators are kept stopped (their data stays; the simulators run in the cloud); the receive
# chains are set up again.
set -Eeuo pipefail
cd "$(dirname "$0")/../.."
layout="${1:-loopback}"
export PATH="/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin:$PATH"
printf '%s ログイン時の起動（%s）\n' "$(date '+%F %T')" "$layout"

open -g -a Docker 2>/dev/null || printf 'Docker Desktop を開けませんでした（/Applications/Docker.app）。\n' >&2
for _ in $(seq 120); do
  docker info >/dev/null 2>&1 && break
  sleep 5
done
docker info >/dev/null 2>&1 || { printf 'Docker が10分たっても応答しません。\n' >&2; exit 1; }

case "$layout" in
  loopback) SHOW_TOKENS=0 bash Loop-Back.sh ;;
  production) bash deploy/production.sh start ;;
  cloud)
    docker compose -f compose.yaml stop app db
    # The simulators run in the cloud too (oracle-cloud-deploy overrides/enmea-sim.yaml): keep the local ones stopped.
    # The cloud AIS simulator sends to this Mac's AIS transmit emulator (10113) through the tunnel's remote forward,
    # and the ADS-B transmit emulator reads the cloud ADS-B simulator through the tunnel's 127.0.0.1:10132.
    (cd ais && docker compose stop simulator)
    (cd adsb && docker compose stop simulator)
    # up --no-recreate, not up: the receivers keep the containers and settings Loop-Back.sh gave them.
    (cd ais && docker compose up -d --no-recreate --no-build --no-deps --wait tx receiver receiver-router receiver-web)
    (cd adsb && docker compose up -d --no-recreate --no-build --no-deps --wait tx receiver receiver-router receiver-web)
    # The receivers send to the tunnel (install-tunnel.sh) on TCP_HOST_PORT; wait for it before connecting them.
    port="$(sed -n 's/^TCP_HOST_PORT=//p' .env | tail -n 1)"
    port="${port:-10111}"
    for _ in $(seq 60); do nc -z 127.0.0.1 "$port" 2>/dev/null && break; sleep 5; done
    nc -z 127.0.0.1 "$port" 2>/dev/null || printf 'トンネル（127.0.0.1:%s）が5分たってもつながりません。受信部の設定は続けます。\n' "$port" >&2
    # The same chain settings as Loop-Back.sh, without the local main app and simulators.
    stage() { (cd "$1" && shift && docker compose exec -T "$@" < ../scripts/configure-sdr-chain.py) || printf '%s の設定に失敗しました。\n' "$*" >&2; }
    stage ais tx python - transmitter-config
    stage ais -e MAIN_TCP_PORT="$port" receiver-router python - receiver
    stage ais tx python - transmitter-start
    stage adsb -e ADSB_TX_SOURCE=host.docker.internal:10132 tx python - adsb-transmitter-source
    stage adsb -e MAIN_TCP_PORT="$port" receiver-router python - adsb-receiver
    stage adsb tx python - adsb-transmitter-start ;;
  *) printf '使い方: start-at-login.sh [loopback|production|cloud]\n' >&2; exit 2 ;;
esac
printf '%s 起動しました\n' "$(date '+%F %T')"
