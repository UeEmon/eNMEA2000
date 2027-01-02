#!/usr/bin/env bash
# Start eNMEA2000 at login on a macOS host (Docker Desktop), and keep the Mac awake. Run as the user who logs in
# (no sudo). Two LaunchAgents are written to ~/Library/LaunchAgents and loaded:
#   com.enmea2000.start      at login: Docker Desktop, then the layout's start script (start-at-login.sh)
#   com.enmea2000.keepawake  caffeinate -i -s: no idle sleep, no system sleep while on AC power
# Logs: ~/Library/Logs/enmea2000/. See deploy/macos/README.md for the settings that need an administrator.
#   bash deploy/macos/install-launchd.sh [loopback|production|cloud]   install (again) for that layout (default loopback)
#   bash deploy/macos/install-launchd.sh uninstall                remove both agents (containers and data stay)
set -Eeuo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
[ "$(uname -s)" = Darwin ] || { printf 'macOS 用です。Linux は deploy/install-systemd.sh を使ってください。\n' >&2; exit 1; }
[ "$(id -u)" != 0 ] || { printf 'sudo を付けずに、ログインするユーザーで実行してください。\n' >&2; exit 1; }
action="${1:-loopback}"
agents="$HOME/Library/LaunchAgents"
logs="$HOME/Library/Logs/enmea2000"
uid="$(id -u)"

unload() { launchctl bootout "gui/$uid/$1" 2>/dev/null || true; }

if [ "$action" = uninstall ]; then
  for label in com.enmea2000.start com.enmea2000.keepawake com.enmea2000.chainwatch; do
    unload "$label"
    rm -f "$agents/$label.plist"
  done
  printf '自動起動とスリープ防止を外しました（コンテナと保存データはそのままです）。\n'
  exit 0
fi
case "$action" in loopback|production|cloud) ;; *) printf '使い方: install-launchd.sh [loopback|production|cloud|uninstall]\n' >&2; exit 2 ;; esac

mkdir -p "$agents" "$logs"
xml_escape() { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
root_xml="$(printf '%s' "$ROOT" | xml_escape)"
logs_xml="$(printf '%s' "$logs" | xml_escape)"

cat > "$agents/com.enmea2000.start.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.enmea2000.start</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$root_xml/deploy/macos/start-at-login.sh</string>
    <string>$action</string>
  </array>
  <key>WorkingDirectory</key><string>$root_xml</string>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$logs_xml/start.log</string>
  <key>StandardErrorPath</key><string>$logs_xml/start.log</string>
</dict>
</plist>
PLIST

cat > "$agents/com.enmea2000.keepawake.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.enmea2000.keepawake</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/caffeinate</string><string>-i</string><string>-s</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict>
</plist>
PLIST

labels='com.enmea2000.keepawake com.enmea2000.start'
if [ "$action" = cloud ]; then
  # cloud: every 2 minutes, set a receive chain up again if it has stopped receiving (chain-watch.sh).
  cat > "$agents/com.enmea2000.chainwatch.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.enmea2000.chainwatch</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$root_xml/deploy/macos/chain-watch.sh</string></array>
  <key>WorkingDirectory</key><string>$root_xml</string>
  <key>StartInterval</key><integer>120</integer>
  <key>StandardOutPath</key><string>$logs_xml/chainwatch.log</string>
  <key>StandardErrorPath</key><string>$logs_xml/chainwatch.log</string>
</dict>
</plist>
PLIST
  labels="$labels com.enmea2000.chainwatch"
else
  unload com.enmea2000.chainwatch
  rm -f "$agents/com.enmea2000.chainwatch.plist"
fi
for label in $labels; do
  plutil -lint -s "$agents/$label.plist"
  unload "$label"
  launchctl bootstrap "gui/$uid" "$agents/$label.plist"
done
printf 'ログイン時の起動（%s）とスリープ防止を登録し、今1回起動しました。\n' "$action"
printf '  記録: %s/start.log\n' "$logs"
printf '再起動のあとに自動で立ち上がるには、自動ログインの設定が必要です（deploy/macos/README.md）。\n'
