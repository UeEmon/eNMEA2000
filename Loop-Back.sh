#!/usr/bin/env bash
# Start everything at once: the main app and the two receive chains, laid out the same way:
#   ais/  (Compose project enmea-ais):  simulator -> tx -> receiver   NMEAシミュレータ・NMEA送信模擬部・NMEA受信部
#   adsb/ (Compose project enmea-adsb): simulator -> tx -> receiver   ADS-Bシミュレータ・ADS-B送信模擬部・ADS-B受信部
# ADSB_ENABLE=0 skips ADS-B.
# Prints the admin tokens at the end (SHOW_TOKENS=0 hides them).
set -Eeuo pipefail
# Real RTL-SDR (optional; one dongle per band, so AIS and ADS-B together need two):
#   AIS_RTL_TCP=host.docker.internal:1234   rtl_tcp -a 0.0.0.0 -p 1234 -f 162000000 -s 1536000 -d 0
#   ADSB_RTL_TCP=host.docker.internal:1237  rtl_tcp -a 0.0.0.0 -p 1237 -f 1090000000 -s 2000000 -d 1
# Host ports 1235/1236 belong to the NMEA and ADS-B transmit emulators (ais/ tx, adsb/ tx).
# Extra outputs besides the main app (kept on re-run, also editable in the SDR receiver UI):
#   AIS_OUTPUTS=udp://192.168.1.30:10110,tcp://192.168.1.31:10111   (AIS NMEA to iPads etc.)
#   ADSB_OUTPUTS=udp://192.168.1.30:10110   ($PADSB to iPads etc., also editable in the ADS-B受信部 UI)
AIS_OUTPUTS="${AIS_OUTPUTS:-}"
AIS_RTL_TCP="${AIS_RTL_TCP:-}"
ADSB_RTL_TCP="${ADSB_RTL_TCP:-}"
host_port='^[A-Za-z0-9._-]+:[0-9]{1,5}$'
for value in "$AIS_RTL_TCP" "$ADSB_RTL_TCP"; do
  if [ -n "$value" ] && ! [[ "$value" =~ $host_port ]]; then
    printf 'AIS_RTL_TCP/ADSB_RTL_TCP は host:port の形式で指定してください: %s\n' "$value" >&2
    exit 1
  fi
done
cd "$(dirname "$0")"
ROOT="$PWD"
phase='Dockerの確認'
trap 'printf "起動に失敗しました: %s。既に起動したコンテナと保存データは保持しています。\n" "$phase" >&2' ERR

command -v docker >/dev/null || { printf 'Dockerをインストールして起動してください。\n' >&2; exit 1; }
docker info >/dev/null
docker compose version >/dev/null

phase='設定ファイルの作成'
if [ ! -f .env ] || ! grep -q '^AIS_RECEIVER_ENMEA_TOKEN=' ais/.env 2>/dev/null \
    || ! grep -q '^ADSB_RECEIVER_TOKEN=' adsb/.env 2>/dev/null || ! grep -q '^ADSB_TX_TOKEN=' adsb/.env \
    || ! grep -q '^ADSB_RECEIVER_ENMEA_TOKEN=' adsb/.env; then
  # Match the host user so mode-0600 secrets remain readable on Linux.
  docker run --rm --user "$(id -u):$(id -g)" \
    --mount "type=bind,source=$ROOT,target=/work" -w /work \
    python:3.12-slim python -c \
    'import runpy; [runpy.run_path(p, run_name="__main__") for p in ("scripts/setup.py", "ais/setup.py", "adsb/setup.py")]'
fi

# Ports: the shell environment wins over the project's .env, as in docker compose.
env_port() { local v="${!2:-}"; [ -n "$v" ] || v="$(sed -n "s/^$2=//p" "$ROOT/$1" 2>/dev/null | tail -n 1)"; printf '%s' "${v:-$3}"; }
# Host ports that may clash with other apps, set once in the root .env and handed to every stack.
TCP_HOST_PORT="$(env_port .env TCP_HOST_PORT 10111)"
# The simulator pages: AIS_SIM_WEB_PORT / ADSB_SIM_WEB_PORT (earlier names EMULATOR_WEB_PORT / ADSB_WEB_PORT still work).
AIS_SIM_WEB_PORT="$(env_port .env AIS_SIM_WEB_PORT "$(env_port .env EMULATOR_WEB_PORT 8090)")"
ADSB_SIM_WEB_PORT="$(env_port .env ADSB_SIM_WEB_PORT "$(env_port .env ADSB_WEB_PORT 8091)")"
ADSB_EXTERNAL_PORT="$(env_port .env ADSB_EXTERNAL_PORT 30010)"
ENMEA_TARGET="${ENMEA_TARGET:-host.docker.internal:$TCP_HOST_PORT}"
export TCP_HOST_PORT AIS_SIM_WEB_PORT ADSB_SIM_WEB_PORT ADSB_EXTERNAL_PORT ENMEA_TARGET

compose_in() (
  cd "$ROOT/$1"
  shift
  docker compose -f compose.yaml "$@"
)

# Validate every project's own .env before starting any of the stacks.
for project in . ais adsb; do
  phase="$project のCompose設定確認"
  compose_in "$project" config --quiet
done

# Stacks of the layout before ais/ and enmea-adsb hold the same ports: stop them (their data volumes are kept
# and reused by the new projects).
for old in nmea-emulator nmea-sdr-tx nmea-sdr eadsb2000; do
  if [ -n "$(docker ps -aq --filter "label=com.docker.compose.project=$old")" ]; then
    phase="旧構成 $old の停止"
    printf '旧構成のコンテナを停止します: %s（保存データは新しい構成で引き継ぎます）\n' "$old"
    docker compose -p "$old" down --remove-orphans
  fi
done

phase='本体の起動'
printf '\n起動中: 本体\n'
compose_in . up -d --build --wait

# The receivers introduce themselves to the main app by ID and token (app/receivers.py): register them,
# as simulated while they read the transmit emulators.
register_receiver() {  # env file, id key, token key, default id, kind, name
  local id token
  id="$(env_port "$1" "$2" "$4")"
  token="$(sed -n "s/^$3=//p" "$ROOT/$1" | tail -n 1)"
  [ -n "$token" ] || return 0
  printf '%s\n' "$token" | compose_in . exec -T app python -m app.receivers set "$id" --name "$6" \
    $([ "$5" = simulated ] && printf -- '--simulated') --token-stdin
}
phase='受信部の登録'
register_receiver ais/.env AIS_RECEIVER_ID AIS_RECEIVER_ENMEA_TOKEN ais-local \
  "$([ -n "$AIS_RTL_TCP" ] && echo real || echo simulated)" 'NMEA受信部（この端末）'
if [ "${ADSB_ENABLE:-1}" != 0 ]; then
  register_receiver adsb/.env ADSB_RECEIVER_ID ADSB_RECEIVER_ENMEA_TOKEN adsb-local \
    "$([ -n "$ADSB_RTL_TCP" ] && echo real || echo simulated)" 'ADS-B受信部（この端末）'
fi
phase='AISの起動'
printf '\n起動中: ais\n'
compose_in ais up -d --build --wait

phase='AIS連接設定'
compose_in . exec -T app python - main < scripts/configure-sdr-chain.py
compose_in ais exec -T tx python - transmitter-config < scripts/configure-sdr-chain.py
compose_in ais exec -T simulator python - emulator < scripts/configure-sdr-chain.py
compose_in ais exec -T -e AIS_RTL_TCP="$AIS_RTL_TCP" -e AIS_OUTPUTS="$AIS_OUTPUTS" -e MAIN_TCP_PORT="$TCP_HOST_PORT" receiver-router python - receiver < scripts/configure-sdr-chain.py
if [ -z "$AIS_RTL_TCP" ]; then
  compose_in ais exec -T tx python - transmitter-start < scripts/configure-sdr-chain.py
fi

# ADS-B (adsb/): simulator -> tx -> receiver -> $PADSB to TCP 10111, configured like AIS through each
# service's own API (ADSB_RTL_TCP: the receiver reads the real dongle and the transmit emulator is stopped).
adsb_started=''
if [ "${ADSB_ENABLE:-1}" != 0 ]; then
  phase='ADS-Bの起動'
  printf '\n起動中: adsb\n'
  compose_in adsb up -d --build --wait --remove-orphans
  phase='ADS-B連接設定'
  compose_in adsb exec -T -e ADSB_RTL_TCP="$ADSB_RTL_TCP" -e ADSB_OUTPUTS="${ADSB_OUTPUTS:-}" -e MAIN_TCP_PORT="$TCP_HOST_PORT" receiver-router python - adsb-receiver < scripts/configure-sdr-chain.py
  if [ -n "$ADSB_RTL_TCP" ]; then
    compose_in adsb exec -T tx python - adsb-transmitter-stop < scripts/configure-sdr-chain.py
  else
    compose_in adsb exec -T tx python - adsb-transmitter-start < scripts/configure-sdr-chain.py
  fi
  adsb_started=1
fi

ais_rx_port="$(env_port ais/.env AIS_RECEIVER_WEB_PORT 18082)"
ais_tx_port="$(env_port ais/.env AIS_TX_WEB_PORT 18083)"
adsb_rx_port="$(env_port adsb/.env ADSB_RECEIVER_WEB_PORT 18084)"
adsb_tx_port="$(env_port adsb/.env ADSB_TX_WEB_PORT 18085)"
printf '\n全環境の起動が完了しました。接続先:\n'
printf '  本体             http://localhost:18081  (.env の APP_TOKEN)\n'
printf '  NMEAシミュレータ http://localhost:%s\n' "$AIS_SIM_WEB_PORT"
printf '  NMEA送信模擬部   http://localhost:%s  (ais/.env の AIS_TX_TOKEN)\n' "$ais_tx_port"
printf '  NMEA受信部       http://localhost:%s  (ais/.env の AIS_RECEIVER_TOKEN)\n' "$ais_rx_port"
if [ -n "$adsb_started" ]; then
  printf '  ADS-Bシミュレータ http://localhost:%s\n' "$ADSB_SIM_WEB_PORT"
  printf '  ADS-B送信模擬部  http://localhost:%s  (adsb/.env の ADSB_TX_TOKEN)\n' "$adsb_tx_port"
  printf '  ADS-B受信部      http://localhost:%s  (adsb/.env の ADSB_RECEIVER_TOKEN)\n' "$adsb_rx_port"
fi
printf '他のアプリとポートが衝突する場合は .env の TCP_HOST_PORT・AIS_SIM_WEB_PORT・ADSB_SIM_WEB_PORT・ADSB_EXTERNAL_PORT、ais/.env の AIS_RECEIVER_WEB_PORT・AIS_TX_WEB_PORT、adsb/.env の ADSB_RECEIVER_WEB_PORT・ADSB_TX_WEB_PORT で変更できます。\n'
if [ -n "$AIS_RTL_TCP" ]; then
  printf 'AIS: 実機RTL-SDR（rtl_tcp %s, 162 MHz）→ NMEA受信部 → TCP:%s → 本体。NMEA受信部の受信は開始済みです。\n' "$AIS_RTL_TCP" "$TCP_HOST_PORT"
else
  printf 'AIS: NMEAシミュレータ → TCP:10113 → NMEA送信模擬部 → RTL-TCP:1235 → NMEA受信部 → TCP:%s → 本体\n' "$TCP_HOST_PORT"
  printf 'NMEA受信部の受信と変調は開始済みです。NMEAシミュレータのWeb画面でデータ送信を開始してください。\n'
fi
if [ -n "$adsb_started" ] && [ -n "$ADSB_RTL_TCP" ]; then
  printf 'ADS-B: 実機RTL-SDR（rtl_tcp %s, 1090 MHz）→ ADS-B受信部 → $PADSB TCP:%s → 本体。ADS-B受信部の受信は開始済み、ADS-B送信模擬部の変調は停止しています。\n' "$ADSB_RTL_TCP" "$TCP_HOST_PORT"
elif [ -n "$adsb_started" ]; then
  printf 'ADS-B: ADS-Bシミュレータ → AVR:30002 → ADS-B送信模擬部 → RTL-TCP:1236 → ADS-B受信部 → $PADSB TCP:%s → 本体。ADS-B受信部の受信と変調は開始済みで、航空機は地図に表示されます。\n' "$TCP_HOST_PORT"
  printf '  他のプログラム（KAI-ORCASなど）の機体は $PADSB で TCP:%s へ\n' "$ADSB_EXTERNAL_PORT"
else
  printf 'ADS-B環境は起動していません（ADSB_ENABLE=0）。\n'
fi

if [ "${SHOW_TOKENS:-1}" != 0 ]; then
  bash "$ROOT/scripts/show-tokens.sh"
else
  printf '\n管理トークンは bash scripts/show-tokens.sh で表示できます。\n'
fi
