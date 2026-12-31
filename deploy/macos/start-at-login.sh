#!/usr/bin/env bash
# Run by the LaunchAgent com.enmea2000.start (install-launchd.sh) each time the user logs in on a macOS host:
# starts Docker Desktop, waits until the engine answers, then runs the start script of the chosen layout.
# The containers already come back by themselves (restart: unless-stopped); the start script re-applies the
# settings (receiver registration, receive chains) the same way as a manual start. Safe to run again.
#   bash deploy/macos/start-at-login.sh [loopback|production|cloud]
# cloud: the main app runs in the cloud and the receivers here send to it through install-tunnel.sh. The receiver
# containers come back by themselves; the local main app and database are kept stopped (their data stays).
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
    # start, not up: the receivers keep the settings Loop-Back.sh gave them (targets, tokens), with no rebuild.
    (cd ais && docker compose start)
    (cd adsb && docker compose start) ;;
  *) printf '使い方: start-at-login.sh [loopback|production|cloud]\n' >&2; exit 2 ;;
esac
printf '%s 起動しました\n' "$(date '+%F %T')"
