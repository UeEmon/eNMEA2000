#!/usr/bin/env bash
# The receivers on this Mac send to an eNMEA2000 main app in the cloud (e.g. enmea.ueemon.com) through SSH:
#   127.0.0.1:${LOCAL_TCP_PORT} here -> 127.0.0.1:10111 on the server (NMEA, $PADSB)
#   127.0.0.1:10115 here             -> 127.0.0.1:10115 on the server (ADS-B AVR)
#   127.0.0.1:10132 here             -> 127.0.0.1:30002 on the server (the cloud ADS-B simulator's AVR, read by the
#                                       ADS-B transmit emulator here)
#   127.0.0.1:10113 on the server    -> 127.0.0.1:10113 here (remote forward: the cloud AIS simulator sends its NMEA
#                                       to the AIS transmit emulator here)
# Nothing is opened on the internet: the server publishes 10111/10115 on its loopback only, and the main app
# accepts registered receivers only (RECEIVER_AUTH=required). The receivers keep their usual targets
# (host.docker.internal:<TCP_HOST_PORT> and :10115), so the tunnel listens on the ports the local main app used.
# Docker Desktop forwards host.docker.internal to this Mac's loopback, so the tunnel stays on 127.0.0.1.
#   bash deploy/macos/install-tunnel.sh <user@server>   key (once), then the LaunchAgent com.enmea2000.tunnel
#   bash deploy/macos/install-tunnel.sh uninstall        remove the LaunchAgent (the key stays)
# On first run it prints the line for the server's ~/.ssh/authorized_keys: the key may only forward to those
# ports and listen on that one (no shell, no other forwarding).
set -Eeuo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
[ "$(uname -s)" = Darwin ] || { printf 'macOS 用です。\n' >&2; exit 1; }
label=com.enmea2000.tunnel
agents="$HOME/Library/LaunchAgents"
logs="$HOME/Library/Logs/enmea2000"
uid="$(id -u)"
key="$HOME/.ssh/enmea_tunnel_ed25519"
target="${1:-}"

if [ "$target" = uninstall ]; then
  launchctl bootout "gui/$uid/$label" 2>/dev/null || true
  rm -f "$agents/$label.plist"
  printf 'トンネルの自動接続を外しました（鍵 %s は残しています）。\n' "$key"
  exit 0
fi
case "$target" in *@*) ;; *) printf '使い方: install-tunnel.sh <user@server> | uninstall\n' >&2; exit 2 ;; esac

env_value() { sed -n "s/^$1=//p" "$ROOT/.env" 2>/dev/null | tail -n 1; }
LOCAL_TCP_PORT="${LOCAL_TCP_PORT:-$(env_value TCP_HOST_PORT)}"
LOCAL_TCP_PORT="${LOCAL_TCP_PORT:-10111}"

mkdir -p "$HOME/.ssh" "$agents" "$logs"
chmod 700 "$HOME/.ssh"
if [ ! -f "$key" ]; then
  ssh-keygen -q -t ed25519 -N '' -C "enmea-tunnel@$(hostname -s)" -f "$key"
fi
printf 'サーバーの ~/.ssh/authorized_keys に、次の1行を足してください（転送先を3つ、逆向きの待ち受けを1つに限ります）:\n'
printf 'restrict,port-forwarding,permitopen="127.0.0.1:10111",permitopen="127.0.0.1:10115",permitopen="127.0.0.1:30002",permitlisten="127.0.0.1:10113",command="/usr/sbin/nologin" %s\n\n' "$(cat "$key.pub")"

xml_escape() { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
cat > "$agents/$label.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/ssh</string>
    <string>-N</string>
    <string>-i</string><string>$(printf '%s' "$key" | xml_escape)</string>
    <string>-o</string><string>BatchMode=yes</string>
    <string>-o</string><string>ExitOnForwardFailure=yes</string>
    <string>-o</string><string>ServerAliveInterval=30</string>
    <string>-o</string><string>ServerAliveCountMax=3</string>
    <string>-o</string><string>StrictHostKeyChecking=accept-new</string>
    <string>-L</string><string>127.0.0.1:$LOCAL_TCP_PORT:127.0.0.1:10111</string>
    <string>-L</string><string>127.0.0.1:10115:127.0.0.1:10115</string>
    <string>-L</string><string>127.0.0.1:10132:127.0.0.1:30002</string>
    <string>-R</string><string>127.0.0.1:10113:127.0.0.1:10113</string>
    <string>$(printf '%s' "$target" | xml_escape)</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$(printf '%s' "$logs" | xml_escape)/tunnel.log</string>
  <key>StandardErrorPath</key><string>$(printf '%s' "$logs" | xml_escape)/tunnel.log</string>
</dict>
</plist>
PLIST
plutil -lint -s "$agents/$label.plist"
launchctl bootout "gui/$uid/$label" 2>/dev/null || true
launchctl bootstrap "gui/$uid" "$agents/$label.plist"
printf 'トンネル（127.0.0.1:%s→%s:10111、:10115→:10115、:10132→:30002、サーバーの:10113→ここの:10113）を登録し、接続を始めました。\n' "$LOCAL_TCP_PORT" "${target#*@}"
printf '  記録: %s/tunnel.log\n' "$logs"
