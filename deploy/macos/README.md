# macOSの常設機（Docker Desktop）

Mac を eNMEA2000 の常設の動作端末にするための手順です。Linux機の構成（[deploy/README.md](../README.md)）と同じ起動スクリプトを使い、
Linux の systemd の代わりに launchd（ログイン時の LaunchAgent）で起動します。Intel Mac・Apple Silicon Mac のどちらでも使えます
（イメージはその Mac で作るので、CPU の違いは気にしなくてよい）。

## Linux機との違い

| | Linux機 | macOS |
|---|---|---|
| Docker | Docker Engine（OS起動時に起動） | Docker Desktop（**ユーザーのログイン時**に起動） |
| 起動時の再適用 | systemd `enmea2000.service`（`deploy/install-systemd.sh`） | LaunchAgent `com.enmea2000.start`（`deploy/macos/install-launchd.sh`） |
| 再起動後に自動で立ち上がる条件 | 電源が入ればよい | **自動ログイン**が必要（下の1） |
| スリープ | 無し | 防ぐ必要あり。LaunchAgent `com.enmea2000.keepawake`（`caffeinate -i -s`）が電源接続中のスリープを止める |
| USBのSDR受信機 | コンテナへ渡せる（`compose.usb.yaml`） | **コンテナへ渡せない**。Mac側で `rtl_tcp` を動かし、受信部の入力を `host.docker.internal:<ポート>` にする（`Loop-Back.sh` の `AIS_RTL_TCP`・`ADSB_RTL_TCP`） |
| `production.sh` のホストのアドレス | `hostname -I` | 既定の経路のインターフェースのアドレス（`ipconfig getifaddr`） |
| 接続元の制限（`*_ALLOW_CIDRS`） | 効く | **効かない**（下の3） |

## 1. 管理者が一度だけ行う設定

管理者パスワードが要るので、Mac の前で行います。

1. **自動ログイン**：システム環境設定 → ユーザとグループ → ログインオプション → 自動ログイン で、eNMEA2000 を動かすユーザーを選ぶ。
   FileVault が有効だと選べません（`fdesetup status` で確認）。
2. **停電からの復帰**（デスクトップ機のみ）：システム環境設定 → 省エネルギー → 「停電後に自動的に起動」。
   MacBook はバッテリーで動き続けるので不要ですが、**蓋を閉じるとスリープ**します。蓋を開けたまま電源につないでおきます。
3. **アドレスの固定**：SIN-ORCAS や受信部がこの Mac のアドレスへつなぐので、ルーターの DHCP 予約（または手動設定）でアドレスを固定します。
4. （任意）スリープを OS の設定でも止める：`sudo pmset -c sleep 0 disksleep 0`。LaunchAgent のスリープ防止だけでも電源接続中は止まります。

## 2. 起動と自動起動の登録

Docker Desktop を入れて一度起動し、リポジトリを置いてから（例：`~/Projects/eNMEA2000`）、ログインするユーザーで実行します（sudo は付けない）。

```bash
bash deploy/macos/install-launchd.sh            # 試験構成（Loop-Back.sh）。シミュレータ・送信模擬部・受信部も起動
bash deploy/macos/install-launchd.sh production # 実運用構成（deploy/production.sh）
bash deploy/macos/install-launchd.sh uninstall  # 自動起動とスリープ防止を外す（コンテナとデータは残る）
```

登録するとすぐに1回起動します。以後はログインのたびに、Docker Desktop を開き、Docker が応答するまで待って（最大10分）、
起動スクリプトを実行します。記録は `~/Library/Logs/enmea2000/start.log` にあります。
コンテナ自体は Docker Desktop が起動すれば `restart: unless-stopped` で戻り、起動スクリプトは受信部の登録や受信の開始を当て直します。

## 3. LANから使うときの設定

既定では画面や出力はその Mac の中（127.0.0.1）からしか開けません。別の端末や SIN-ORCAS から使うものだけ、各 `.env` で開きます。

| 使い方 | `.env` | 設定 |
|---|---|---|
| 本体の画面を別の端末で開く（試験構成） | ルート | `WEB_BIND=0.0.0.0`（実運用構成は HTTPS の 443 で開く） |
| SIN-ORCAS が受信原文（10120・10121）を読む | ルート | `RAW_OUT_BIND=0.0.0.0`、`RAW_OUT_ALLOW_CIDRS=<SIN-ORCASのアドレス>/32` |
| SIN-ORCAS が A/C を送る（30010） | `adsb/.env` | `ADSB_EXTERNAL_BIND=0.0.0.0`、`ADSB_EXTERNAL_ALLOW_CIDRS=<SIN-ORCASのアドレス>/32` |
| シミュレータ・送信模擬部・受信部の画面 | `ais/.env`・`adsb/.env` | `AIS_SIM_WEB_BIND`・`AIS_TX_WEB_BIND`・`AIS_RECEIVER_BIND`・`ADSB_BIND`・`ADSB_TX_WEB_BIND`・`ADSB_RECEIVER_BIND` を `0.0.0.0` |

**注意：接続元の制限が効きません。** Docker Desktop（少なくとも 4.15・Docker 20.10.21 の Intel Mac で確認）は、公開したポートへの接続を
Docker の内部のゲートウェイ（例：`172.17.0.1`）から来たものとしてコンテナへ渡します。そのため `RAW_OUT_ALLOW_CIDRS`・`ADSB_EXTERNAL_ALLOW_CIDRS`・
`UDP_ALLOW_CIDRS` に相手の LAN のアドレスを書くと、その相手も含めて全部の接続を断ります（空なら全部を受けます）。
相手を絞るのは、信頼できる LAN に置く、ルーター・macOS のファイアウォールで絞る、などコンテナの外で行います。
確かめるには、`-p 19999:19999` で接続元を返す小さなコンテナを動かし、別の端末から `nc <Macのアドレス> 19999` でつないで、表示されるアドレスを見ます。

変えたら起動スクリプト（`bash Loop-Back.sh` または `bash deploy/production.sh`）を実行し直します。
SIN-ORCAS 側では、外部接続の宛先（`GATEWAY_ENMEA_ADDRESS`・`GATEWAY_AIRCRAFT_ADDRESS`）をこの Mac の `アドレス:10120`・`アドレス:30010` にします。

## 4. 別のMacから移すとき

CPU が違っても、DB は `pg_dumpall` で、その他の保存データはボリュームの中身を tar で移せば引き継げます。イメージは移さず、移した先で作ります。

```bash
# 元のMac（eNMEA2000 を止めてから。db だけ起動して取り出す）
docker compose up -d db
docker compose exec -T db sh -c 'pg_dumpall -U "$POSTGRES_USER"' | gzip > pg_dumpall.sql.gz
for v in nmea-observatory_raw-data enmea-adsb_receiver-data enmea-adsb_tx-data eadsb2000_sim-data \
         nmea-emulator_emulator-settings nmea-sdr-tx_tx-data nmea-sdr_sdr-data; do
  docker run --rm -v "$v:/v:ro" -v "$PWD:/b" alpine tar czf "/b/vol_$v.tgz" -C /v .
done
# .env、ais/.env、adsb/.env も一緒に移す（秘密情報。権限 600 のまま）

# 移す先のMac（リポジトリを置き、3つの .env を置いてから）
for f in vol_*.tgz; do v="${f#vol_}"; v="${v%.tgz}"
  docker volume create "$v" >/dev/null
  docker run --rm -v "$v:/v" -v "$PWD:/b:ro" alpine tar xzf "/b/$f" -C /v
done
docker compose up -d db          # 初回の初期化が終わるまで数秒待つ
gunzip -c pg_dumpall.sql.gz | docker compose exec -T db sh -c 'psql -q -U "$POSTGRES_USER" -d postgres'
bash deploy/macos/install-launchd.sh
```

移した後、両方で表ごとの件数（`select count(*) from events` など）が同じことを確かめてから、元の Mac のコンテナとボリュームを消します。

## 本体をクラウドに置き、このMacは受信部だけにする

本体（画面・保存）をクラウド（例：`https://enmea.ueemon.com`、UeEmon/oracle-cloud-deploy の `chuck-1`）で動かし、このMacではAIS・ADS-Bの受信部（とシミュレータ）だけを動かす構成です。受信部はSSHトンネルでクラウドの本体へ送ります。インターネットに新しいポートは開けません。

| このMac | → | サーバー |
|---|---|---|
| 127.0.0.1:`TCP_HOST_PORT`（NMEA・$PADSB） | SSH | 127.0.0.1:10111 |
| 127.0.0.1:10115（ADS-BのAVR） | SSH | 127.0.0.1:10115 |

受信部の宛先と名乗りの宛先は、Loop-Back.sh が設定したまま（`host.docker.internal:<TCP_HOST_PORT>` と `:10115`）です。Docker Desktop は `host.docker.internal` をこのMacの127.0.0.1へつなぐので、トンネルは127.0.0.1だけで待ち受けます。

切り替えの手順（このMacで、Loop-Back.sh で一度起動してある状態から）:

```bash
# 1. 本体のデータを控えてから、本体とDBを止める（ボリュームは残す）
docker compose exec -T db pg_dumpall -U nmea > ~/enmea-backups/before-cloud-$(date +%Y%m%d).sql
docker compose stop app db
# 2. 受信部のトークンをクラウドの本体に登録する（値は画面に出さない。サーバー側で実行）
sed -n 's/^AIS_RECEIVER_ENMEA_TOKEN=//p' ais/.env | ssh <user@server> 'cd ~/oracle-cloud-deploy && docker compose -p enmea --env-file env/enmea.env -f apps/eNMEA2000/compose.yaml -f overrides/enmea.yaml exec -T app python -m app.receivers set ais-local --name "NMEA受信部（Intel Mac）" --simulated --token-stdin'
# ADS-B受信部も同じく（ADSB_RECEIVER_ENMEA_TOKEN、adsb-local）
# 3. トンネルを登録する（初回は authorized_keys に足す1行を表示）
bash deploy/macos/install-tunnel.sh <user@server>
# 4. ログイン時の起動を「cloud」に切り替える（本体を起動しない）
bash deploy/macos/install-launchd.sh cloud
```

戻すときは `bash deploy/macos/install-tunnel.sh uninstall` と `bash deploy/macos/install-launchd.sh loopback` です。

`cloud` のログイン時の起動では、本体を止めたまま、受信部の連接設定（Loop-Back.sh と同じもの）をトンネルあてにかけ直し、AIS・ADS-Bのシミュレータを動かします（AISシミュレータは画面に保存された設定で始めます）。

`install-launchd.sh cloud` は見張り役 `com.enmea2000.chainwatch`（`chain-watch.sh`、2分ごと）も登録します。受信部が3分（`CHAIN_STALE_SECONDS`）何も受信していなければ、その連接のシミュレータ・送信模擬部・受信部を再起動して設定をかけ直します（同じ連接は10分に1回まで）。負荷の高いMacで、AIS受信部が送信模擬部のI/Qに追いつけず切られる（「Slow IQ client」）と、連接が止まったままになるためです。記録は `~/Library/Logs/enmea2000/chainwatch.log`。

2027-01-02から、AIS・ADS-Bのシミュレータもクラウド（oracle-cloud-deploy `overrides/enmea-sim.yaml`）で動かします。このMacのシミュレータは止めたままにし、同じトンネルで、クラウドのAISシミュレータから送信模擬部（10113、逆向きの転送）へNMEAを受け取り、ADS-B送信模擬部はクラウドのADS-Bシミュレータ（ここの127.0.0.1:10132）を読みます。トンネルの鍵の行には `permitopen="127.0.0.1:30002",permitlisten="127.0.0.1:10113"` を足します（`install-tunnel.sh` が表示します）。
