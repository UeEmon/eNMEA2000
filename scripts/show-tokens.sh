#!/usr/bin/env bash
# Print the admin tokens from the generated .env files (bash scripts/show-tokens.sh).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
env_value() { [ -f "$ROOT/$1" ] && sed -n "s/^$2=//p" "$ROOT/$1" | tail -n 1 || printf '（%s が未作成）' "$1"; }
env_port() { local v="${!2:-}"; [ -n "$v" ] || v="$(sed -n "s/^$2=//p" "$ROOT/$1" 2>/dev/null | tail -n 1)"; printf '%s' "${v:-$3}"; }
printf '\n管理トークン（他人に見せないでください。各画面のログインに使います）:\n'
printf '  本体           http://localhost:18081  APP_TOKEN     %s\n' "$(env_value .env APP_TOKEN)"
printf '  NMEA送信模擬部 http://localhost:%s  AIS_TX_TOKEN        %s\n' "$(env_port ais/.env AIS_TX_WEB_PORT 18083)" "$(env_value ais/.env AIS_TX_TOKEN)"
printf '  NMEA受信部     http://localhost:%s  AIS_RECEIVER_TOKEN  %s\n' "$(env_port ais/.env AIS_RECEIVER_WEB_PORT 18082)" "$(env_value ais/.env AIS_RECEIVER_TOKEN)"
printf '  ADS-B送信模擬部 http://localhost:%s  ADSB_TX_TOKEN       %s\n' "$(env_port adsb/.env ADSB_TX_WEB_PORT 18085)" "$(env_value adsb/.env ADSB_TX_TOKEN)"
printf '  ADS-B受信部     http://localhost:%s  ADSB_RECEIVER_TOKEN %s\n' "$(env_port adsb/.env ADSB_RECEIVER_WEB_PORT 18084)" "$(env_value adsb/.env ADSB_RECEIVER_TOKEN)"
printf '  NMEAシミュレータ（http://localhost:%s）とADS-Bシミュレータ（http://localhost:%s）はトークン不要です。\n' "$(env_port .env AIS_SIM_WEB_PORT "$(env_port .env EMULATOR_WEB_PORT 8090)")" "$(env_port .env ADSB_SIM_WEB_PORT "$(env_port .env ADSB_WEB_PORT 8091)")"
