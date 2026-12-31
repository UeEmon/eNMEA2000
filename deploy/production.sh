#!/usr/bin/env bash
# Production layout of eNMEA2000 on a permanently running Linux host (Docker Engine):
#   本体 (nmea-observatory: app + db)          receives from the receiver sites over the network
#   ADS-B模擬経路 (enmea-adsb)                 carries the A/C that SIN-ORCAS sends to TCP 30010; no test aircraft
#   監視役 (enmea-ops: watchdog)               restarts unhealthy containers, records it (127.0.0.1:8099/status)
# The AIS test chain (NMEAシミュレータ・NMEA送信模擬部) is not started; a running enmea-ais stack is stopped
# so that simulated ships never reach the production data. Real receivers run at the sites.
#
#   bash deploy/production.sh [start]   start or re-apply (safe to run again; data and secrets are kept)
#   bash deploy/production.sh stop      stop everything (containers kept, data kept)
#   bash deploy/production.sh status    containers, health and the watchdog's latest events
#
# Settings: the root .env (see deploy/production.env.example). Start at boot: sudo bash deploy/install-systemd.sh
# (macOS with Docker Desktop: bash deploy/macos/install-launchd.sh production, see deploy/macos/README.md)
#   ADSB_SIM_CHAIN=0   do not start the ADS-B chain for SIN-ORCAS
#   ALLOW_OPEN_INPUT=1 start even though UDP_ALLOW_CIDRS is empty (inputs open to every sender)
set -Eeuo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
action="${1:-start}"
phase='Dockerの確認'
trap 'printf "失敗しました: %s。既に起動したコンテナと保存データは保持しています。\n" "$phase" >&2' ERR

command -v docker >/dev/null || { printf 'Docker Engine をインストールして起動してください。\n' >&2; exit 1; }
docker info >/dev/null
docker compose version >/dev/null

# The shell environment wins over the root .env, as in docker compose.
env_value() { local v="${!1:-}"; [ -n "$v" ] || v="$(sed -n "s/^$1=//p" "$ROOT/.env" 2>/dev/null | tail -n 1)"; printf '%s' "${v:-$2}"; }
compose_in() ( cd "$ROOT/$1"; shift; docker compose -f compose.yaml "$@" )
main() ( cd "$ROOT"; docker compose -f compose.yaml -f deploy/compose.app.yaml "$@" )
adsb() ( cd "$ROOT/adsb"; docker compose -f compose.yaml -f ../deploy/compose.adsb.yaml "$@" )
ops() { docker compose --env-file "$ROOT/.env" -f "$ROOT/deploy/compose.yaml" "$@"; }

case "$action" in
  stop)
    phase='停止'
    ops stop || true
    adsb stop || true
    COMPOSE_PROFILES=https main stop
    printf '停止しました（コンテナと保存データは保持しています）。\n'
    exit 0 ;;
  status)
    phase='状態の確認'
    COMPOSE_PROFILES=https main ps
    adsb ps
    ops ps
    port="$(env_value WATCHDOG_PORT 8099)"
    if command -v python3 >/dev/null; then
      python3 - "$port" <<'PY' || printf '監視役に接続できません（127.0.0.1:%s）。\n' "$port"
import json, sys, urllib.request
s = json.load(urllib.request.urlopen(f'http://127.0.0.1:{sys.argv[1]}/status', timeout=5))
print(f"\n監視役: 最終確認 {s['last_check']}" + (f"  Docker接続エラー: {s['docker_error']}" if s['docker_error'] else ''))
for c in s['containers']:
    mark = '自動再起動停止中' if c['given_up'] else ''
    print(f"  {c['name']:<36} {c['state']:<8} {c['health']:<10} 再起動{c['restarts_in_window']}回 {mark}")
for e in s['events'][-10:]:
    print(f"  {e['time']} {e['kind']:<15} {e['container']}: {e['message']}")
PY
    fi
    exit 0 ;;
  start) ;;
  *) printf '使い方: bash deploy/production.sh [start|stop|status]\n' >&2; exit 2 ;;
esac

phase='設定ファイルの作成'
if [ ! -f .env ] || ! grep -q '^ADSB_RECEIVER_TOKEN=' adsb/.env 2>/dev/null || ! grep -q '^ADSB_TX_TOKEN=' adsb/.env \
    || ! grep -q '^ADSB_RECEIVER_ENMEA_TOKEN=' adsb/.env; then
  docker run --rm --user "$(id -u):$(id -g)" \
    --mount "type=bind,source=$ROOT,target=/work" -w /work \
    python:3.12-slim python -c \
    'import runpy; [runpy.run_path(p, run_name="__main__") for p in ("scripts/setup.py", "adsb/setup.py")]'
fi

phase='実運用の設定確認'
if [ -z "$(env_value UDP_ALLOW_CIDRS '')" ] && [ "${ALLOW_OPEN_INPUT:-0}" != 1 ]; then
  printf '.env の UDP_ALLOW_CIDRS が空です。受信部（VPNのアドレス等）だけから受けるように設定してください。\n' >&2
  printf '例: UDP_ALLOW_CIDRS=10.8.0.0/24（deploy/production.env.example を参照）。全送信元を許す場合は ALLOW_OPEN_INPUT=1。\n' >&2
  exit 1
fi
if [ "$(env_value RAW_OUT_BIND 127.0.0.1)" != 127.0.0.1 ] && [ -z "$(env_value RAW_OUT_ALLOW_CIDRS '')" ]; then
  printf '注意: TCP 10120/10121 をLANに開いていますが RAW_OUT_ALLOW_CIDRS が空です（全接続元に出力します）。\n' >&2
fi
if [ "$(env_value ADSB_EXTERNAL_BIND 127.0.0.1)" != 127.0.0.1 ] && [ -z "$(env_value ADSB_EXTERNAL_ALLOW_CIDRS '')" ]; then
  printf '注意: TCP 30010 をLANに開いていますが ADSB_EXTERNAL_ALLOW_CIDRS が空です（誰でも航空機を送れます）。\n' >&2
fi

# Values of the root .env that the other projects need (they read only their own .env otherwise).
RETENTION_HOURS="$(env_value RETENTION_HOURS 72)"
# Only receivers registered with an ID and token are read (python -m app.receivers); UDP input is refused.
RECEIVER_AUTH="$(env_value RECEIVER_AUTH required)"
export RECEIVER_AUTH
# HTTPS (deploy/compose.app.yaml, Caddy): on unless HTTPS=off. The plain HTTP port 18081 then stays on this host.
HTTPS="$(env_value HTTPS on)"
HTTPS_PORT="$(env_value HTTPS_PORT 443)"
host_ip="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
# macOS has no hostname -I: the address of the default route's interface.
if [ -z "$host_ip" ] && command -v ipconfig >/dev/null; then
  host_ip="$(ipconfig getifaddr "$(route -n get default 2>/dev/null | awk '/interface:/{print $2}')" 2>/dev/null || true)"
fi
if [ "$HTTPS" = on ]; then
  export COMPOSE_PROFILES=https
  sites="https://${host_ip:-127.0.0.1}"     # https://localhost is always served as well (deploy/https/Caddyfile)
  host_name="$(hostname 2>/dev/null || true)"
  [ -z "$host_name" ] || [ "$host_name" = localhost ] || sites="$sites, https://$host_name"
  WEB_BIND="$(env_value WEB_BIND 127.0.0.1)"
  HTTPS_SITES="$(env_value HTTPS_SITES "$sites")"
  HTTPS_DEFAULT_SNI="$(env_value HTTPS_DEFAULT_SNI "${host_ip:-localhost}")"
  COOKIE_SECURE=true
  export WEB_BIND HTTPS_SITES HTTPS_DEFAULT_SNI COOKIE_SECURE
else
  COOKIE_SECURE="$(env_value COOKIE_SECURE false)"
  export COOKIE_SECURE
fi
TCP_HOST_PORT="$(env_value TCP_HOST_PORT 10111)"
ENMEA_TARGET="${ENMEA_TARGET:-host.docker.internal:$TCP_HOST_PORT}"
export RETENTION_HOURS TCP_HOST_PORT ENMEA_TARGET
for key in AUTO_DELETE ADSB_EXTERNAL_BIND ADSB_EXTERNAL_ALLOW_CIDRS ADSB_EXTERNAL_PORT ADSB_SIM_WEB_PORT \
           ADSB_LAT ADSB_LON ADSB_RADIUS_NM ADSB_OUTPUTS; do
  value="$(env_value "$key" '')"
  if [ -n "$value" ]; then export "$key=$value"; fi
done

phase='監視役との接続網の作成'
docker network inspect enmea-ops-link >/dev/null 2>&1 || docker network create enmea-ops-link >/dev/null

phase='Compose設定の確認'
main config --quiet
adsb config --quiet
ops config --quiet

if [ -n "$(docker ps -q --filter label=com.docker.compose.project=enmea-ais)" ]; then
  phase='AIS試験系の停止'
  printf 'AISの試験系（enmea-ais）を停止します。保存データは残ります。\n'
  docker compose -p enmea-ais stop
fi

phase='本体の起動'
printf '\n起動中: 本体（保存期間の初期値 %s 時間）\n' "$RETENTION_HOURS"
main up -d --build --wait
compose_in . exec -T app python - main < scripts/configure-sdr-chain.py

adsb_started=''
if [ "${ADSB_SIM_CHAIN:-1}" != 0 ]; then
  phase='ADS-B模擬経路の登録'
  adsb_id="$(sed -n 's/^ADSB_RECEIVER_ID=//p' adsb/.env | tail -n 1)"
  adsb_id="${adsb_id:-adsb-local}"
  sed -n 's/^ADSB_RECEIVER_ENMEA_TOKEN=//p' adsb/.env | tail -n 1 \
    | compose_in . exec -T app python -m app.receivers set "$adsb_id" --simulated \
        --name 'ADS-B模擬経路（SIN-ORCASのA/C）' --token-stdin
  phase='ADS-B模擬経路の起動'
  printf '\n起動中: ADS-B模擬経路（SIN-ORCASのA/C用）\n'
  adsb up -d --build --wait --remove-orphans
  adsb exec -T -e ADSB_OUTPUTS="${ADSB_OUTPUTS:-}" -e MAIN_TCP_PORT="$TCP_HOST_PORT" receiver-router \
    python - adsb-receiver < scripts/configure-sdr-chain.py
  adsb exec -T tx python - adsb-transmitter-start < scripts/configure-sdr-chain.py
  adsb_started=1
fi

phase='監視役の起動'
printf '\n起動中: 監視役（watchdog）\n'
ops up -d --build --wait

if [ "$HTTPS" = on ] && [ "$(env_value HTTPS_TLS internal)" = internal ]; then
  # The root certificate of Caddy's local CA: install it on the PCs/iPads that open the screen (deploy/README.md).
  phase='HTTPSのルート証明書の取り出し'
  for _ in $(seq 30); do
    main cp https:/data/caddy/pki/authorities/local/root.crt deploy/https-root.crt >/dev/null 2>&1 && break
    sleep 1
  done
fi
accounts="$(compose_in . exec -T app python -m app.accounts list | grep -c . || true)"

printf '\n実運用構成で起動しました。\n'
if [ "$HTTPS" = on ]; then
  port_part=''; [ "$HTTPS_PORT" = 443 ] || port_part=":$HTTPS_PORT"
  printf '  本体            https://%s%s/（HTTP 18081 はこのホストのみ）\n' "${host_ip:-localhost}" "$port_part"
  [ ! -f deploy/https-root.crt ] || printf '  HTTPSのルート証明書  deploy/https-root.crt（画面を開く端末に入れる）\n'
else
  printf '  本体            http://%s:18081\n' "${host_ip:-localhost}"
fi
if [ "${accounts:-0}" = 0 ]; then
  printf '  アカウント      まだありません。管理者を作ってください:\n'
  printf '                  docker compose -p nmea-observatory exec app python -m app.accounts set <名前> --role admin\n'
fi
printf '  受信入力        TCP %s（許可: %s、受信部の認証: %s）\n' "$TCP_HOST_PORT" "$(env_value UDP_ALLOW_CIDRS 全送信元)" "$RECEIVER_AUTH"
printf '  原文出力        TCP 10120 / AVR 10121（%s）\n' "$(env_value RAW_OUT_BIND 127.0.0.1)"
if [ -n "$(env_value DDS_DOMAIN '')" ]; then
  printf '  DDS出力         ドメイン %s・UDP 12410-12411（%s）\n' "$(env_value DDS_DOMAIN '')" "$(env_value DDS_BIND 127.0.0.1)"
fi
if [ -n "$adsb_started" ]; then
  printf '  SIN-ORCASのA/C  TCP %s（%s）→ ADS-B模擬経路 → 本体\n' "$(env_value ADSB_EXTERNAL_PORT 30010)" "$(env_value ADSB_EXTERNAL_BIND 127.0.0.1)"
fi
printf '  監視役          http://127.0.0.1:%s/status\n' "$(env_value WATCHDOG_PORT 8099)"
printf '  システム管理    本体の /system（構成図・通信量・DB量・障害の履歴）\n'
printf '状態の確認: bash deploy/production.sh status\n'
