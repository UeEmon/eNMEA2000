#!/usr/bin/env bash
# Install and enable the systemd unit that starts the production layout at boot (run with sudo).
set -Eeuo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[ "$(id -u)" = 0 ] || { printf 'sudo bash deploy/install-systemd.sh で実行してください。\n' >&2; exit 1; }
command -v systemctl >/dev/null || { printf 'systemd がありません。\n' >&2; exit 1; }
sed "s#@ROOT@#$ROOT#g" "$ROOT/deploy/systemd/enmea2000.service" > /etc/systemd/system/enmea2000.service
systemctl daemon-reload
systemctl enable docker.service
systemctl enable enmea2000.service
printf 'enmea2000.service を登録しました。起動時に %s/deploy/production.sh が実行されます。\n' "$ROOT"
printf '今すぐ起動する場合: sudo systemctl start enmea2000\n'
