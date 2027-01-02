# 実運用構成（常設のLinux機）

常設のLinux機（Docker Engine）でeNMEA2000を実運用するための起動構成と、自動復旧の仕組みです。
macOS（Docker Desktop）の常設機は [deploy/macos/README.md](macos/README.md) を見てください。
試験用の `Loop-Back.sh` とは別に使います。日々の運用は [運用手順書](../docs/operations.md)、SIN-ORCAS との取り決めは [接続仕様](../docs/icd-sin-orcas.md) を見てください。検討の経緯は「eNMEA2000 実運用化に向けた検討事項」を参照してください。

## 構成

| Composeプロジェクト | 中身 | 役割 |
|---|---|---|
| `nmea-observatory`（ルートの `compose.yaml`） | 本体 `app`、`db` | 受信部（各設置場所）からの受信、保存、画面、SIN-ORCAS等への出力 |
| `enmea-adsb`（`adsb/compose.yaml` ＋ `deploy/compose.adsb.yaml`） | ADS-Bシミュレータ・送信模擬部・受信部 | SIN-ORCASが送るA/C（TCP 30010）を本体へ届ける模擬経路。シミュレータ自身の試験機は0機 |
| `enmea-ops`（`deploy/compose.yaml`） | 監視役 `watchdog` | 応答しないコンテナの自動再起動と記録 |

AISの試験系（NMEAシミュレータ・NMEA送信模擬部、`enmea-ais`）は起動しません。動いていれば停止します（保存データは残ります）。
実際の無線機は各設置場所の受信部から、ネットワーク経由で本体の TCP 10111（ADS-BのAVRは10115）へ送ります。
この構成では本体は登録した受信部だけを受け付けます（次節）。UDP 10110 は受け付けません。

## 受信部の登録

受信部は本体へ接続した直後に、受信部IDとトークンを1行（`$PENMR,<ID>,<トークン>*hh`）で名乗ります。
本体は登録された受信部だけを受け付け（`RECEIVER_AUTH=required`、この構成の既定）、受信履歴の入力元を `rx:<ID>` として残します。
名乗りの行は保存も10120への中継もしません。トークンは本体にはハッシュだけを残します。

```bash
# 本体に登録（新しいトークンを1度だけ表示します）
docker compose -p nmea-observatory exec app python -m app.receivers set site-1 --name '第1受信所'
docker compose -p nmea-observatory exec app python -m app.receivers list
docker compose -p nmea-observatory exec app python -m app.receivers remove site-1
```

設置場所の受信部の `.env` に、表示されたIDとトークンを書きます。

| 受信部 | ID | トークン | 名乗る宛先（既定） |
|---|---|---|---|
| NMEA受信部（`ais/.env`） | `AIS_RECEIVER_ID` | `AIS_RECEIVER_ENMEA_TOKEN` | `AIS_RECEIVER_HELLO_TARGETS`（`host.docker.internal:10111`） |
| ADS-B受信部（`adsb/.env`） | `ADSB_RECEIVER_ID` | `ADSB_RECEIVER_ENMEA_TOKEN` | `ADSB_RECEIVER_HELLO_TARGETS`（本体のTCPとAVRの宛先） |

宛先が別のホストなら、名乗る宛先にその `ホスト:ポート` を書きます。名乗る宛先に無い出力先（iPad等）にはトークンを送りません。

ADS-B模擬経路（SIN-ORCASのA/C）は起動のたびに `adsb/.env` のIDとトークンで「模擬」として登録され、画面では模擬の記号で表示します。

同じ航空機を複数の受信部が受けたときは、最初に受けた受信部の分だけを保存・中継し、
その受信部から10秒（`ADSB_DEDUP_SECONDS`）届かなければ次の受信部に切り替えます（AISは従来どおり同一文の重複を除去）。
受信部ごとの接続状態と受信数は `GET /api/receivers` で見られます。

## 初回の準備

1. Docker Engine と Docker Compose プラグインを入れ、`docker` が起動時に立ち上がるようにします（`systemctl enable docker`）。
2. リポジトリを置きます（例：`/opt/eNMEA2000`）。
3. `deploy/production.env.example` を見て、必要な行をルートの `.env` に書きます。`.env` が無ければ初回の起動で作られるので、
   一度起動してから追記して再実行しても構いません。
   - `UDP_ALLOW_CIDRS`：受信部（VPNのアドレス等）だけを許可します。**空のままだと起動しません**（`ALLOW_OPEN_INPUT=1` で回避）。
   - `RAW_OUT_BIND`・`RAW_OUT_ALLOW_CIDRS`：TCP 10120（受信原文）・10121（ADS-B AVR）をSIN-ORCASのホストだけに出します。
   - `ADSB_EXTERNAL_BIND`・`ADSB_EXTERNAL_ALLOW_CIDRS`：SIN-ORCASからのA/C（TCP 30010）を受けます。
   - `RETENTION_HOURS=72`：受信履歴の保存期間（3日）。指定が無くてもこの構成では72時間が初期値です。
     画面の「保存期間設定」で一度保存した値がある場合は、そちらが優先されます。
4. 起動します。

```bash
bash deploy/production.sh            # 起動（再実行しても保存データ・秘密情報は保持）
bash deploy/production.sh status     # 状態と監視役の記録
bash deploy/production.sh stop       # 停止（コンテナ・保存データは保持）
```

5. 最初の管理者アカウントを作り、画面を開く端末にHTTPSのルート証明書を入れます（次節）。
6. 起動時に自動で立ち上がるようにします。

```bash
sudo bash deploy/install-systemd.sh
```

## アカウントとHTTPS

画面には**管理者**と**利用者**のアカウントで入ります。

| | 利用者 | 管理者 |
|---|---|---|
| 地図・センテンス・航跡の表示、GeoJSON/JSONL/原文の出力 | ○ | ○ |
| 特定船舶の監視リスト | ○ | ○ |
| 受信の開始・停止、保存データ削除、保存期間設定、ファイル解析 | | ○ |
| システム管理画面（`/system`）、アカウント・受信部の管理 | | ○ |

```bash
# 最初の管理者（パスワードを1度だけ表示します。--password-stdin で標準入力から渡すこともできます）
docker compose -p nmea-observatory exec app python -m app.accounts set ops --role admin
docker compose -p nmea-observatory exec app python -m app.accounts list
```

2人目以降は、システム管理画面の「アカウント」で作れます（役割の変更、停止、パスワード再設定、削除も）。
利用者は自分のパスワードを受信画面の「パスワード変更」で変えられます。パスワードを変えたり停止したりすると、そのアカウントの他のログインはすぐに切れます。
同じ接続元からログインに5回失敗すると5分間受け付けず、失敗はシステム管理画面の履歴に残ります。

セットアップのアクセストークン（`.env` の `APP_TOKEN`）でも管理者として入れます。管理者アカウントを作ったら、
`.env` に `TOKEN_LOGIN=off` を書いて `bash deploy/production.sh` を再実行し、止めてください。

**ログインなしの閲覧**：既定では、ログインしないと何も見られません。`PUBLIC_VIEW=on` にすると、だれでもライブ表示を見られます。

- 見えるのは「模擬」として登録した受信部（`python -m app.receivers set ID --simulated`、またはシステム管理画面の種類「模擬」）のデータだけです。実機の受信部、登録のない入力、ファイル解析のデータは出しません（件数の合計には含まれます）。
- 出力、監視リスト、ファイル解析、システム管理、すべての変更は、これまでどおりログインが必要です。
- 同時に見られるのは100接続までです（`PUBLIC_VIEW_MAX`）。

**HTTPS**：この構成では Caddy（`deploy/compose.app.yaml` の `https`）が TCP 443（`HTTPS_PORT`）で受け、本体へ渡します。
HTTP 18081 はこのホストからだけ使えるようになり、ログインのCookieはHTTPSでしか送られません。

- 証明書は既定で Caddy の内部CAが発行します。起動時にルート証明書を `deploy/https-root.crt` に取り出すので、
  画面を開くPC・iPadに「信頼するルート証明書」として入れてください（入れるまではブラウザが警告を出します）。
- 名前・アドレスは既定でこのホストのアドレスとホスト名です。別の名前で開くときは `HTTPS_SITES=https://enmea.local, https://192.168.10.5` のように書きます。
- 組織の証明書を使うときは `deploy/https/certs/` に `cert.pem`・`key.pem` を置き、`HTTPS_TLS=/certs/cert.pem /certs/key.pem` を書きます。
- HTTPSを使わない場合は `HTTPS=off`（Cookieも通常に戻ります。LANで使うなら `WEB_BIND=0.0.0.0`）。

## 回線断と受信時刻

受信部は本体あて（名乗る宛先）の各行の前に、現地で受けた時刻を NMEA 4.10 の TAGブロックで付けます（`\c:<UNIX秒>*hh\!AIVDM,...`）。
本体はこの時刻を受信時刻として保存し、TAGブロックを外してから保存・中継します。10120 に出る文は受けたときのままです。

本体への回線が切れている間、受信部は本体あての行を捨てずに溜め（既定20万行、`AIS_RECEIVER_BUFFER_LINES`・`ADSB_RECEIVER_BUFFER_LINES`）、
つながり直すと名乗ってから古い順に送ります。TCPの送信が成功しても、相手が消えていれば届かないことがあるため
（切断の知らせが受信部に届かない経路がある）、本体は受け取った行数を `$PENMA,<行数>*hh` で返し、受信部は受領を確認するまで行を持ち続けます。
40秒受領が無ければつなぎ直して、未確認の分から送り直します。送り直しで同じ行が二度届いても、本体は1つだけ保存します。溜まった行は現地の受信時刻で保存されますが、
着いた時点で30秒（`RELAY_MAX_AGE_SECONDS`）より古い行は 10120 には出しません（SIN-ORCAS等へは今のデータだけを出すため）。

- 受信部の時刻が本体より60秒以上進んでいる、または7日より古い場合は、その時刻を使わず本体の受信時刻にします（システム管理画面に「時刻のずれ」として記録）。受信部・本体ともNTPで時刻を合わせてください。
- 溜めた行は受信部のメモリにあります。回線断の間に受信部自身が再起動すると、それまでの分は失われます。
- ADS-B の AVR（10115→10121）は中継だけなので、時刻も付けず溜めもしません。
- 本体あて以外の出力先（iPad等）はこれまでどおり、時刻なし・切れている間は捨てます。

## システム管理画面

本体の `/system`（受信画面の右上「システム管理」）で、システムの状態を構成図で見られます。5秒ごとに更新します。

- **構成図**：受信部（各設置場所）、SIN-ORCAS → ADS-B模擬経路、本体、DB、出力（10120・10121・画面）、監視役。
  部品ごとに稼働状態（✓ 稼働／! 注意／× 異常／– 未接続）を、線ごとに通信状態と通信量（件/分）を表示します。部品を選ぶと詳細が出ます。
- **概要**：全体の状態、受信・出力の件数/分、DB量と件数、ディスクの空き。
- **推移**：通信量とDB量。3時間／24時間／3日で切り替えます。1分ごとの記録を受信履歴と同じ期間（`SYSTEM_HISTORY_HOURS`、既定は `RETENTION_HOURS`）残します。
- **コンテナ**：状態、CPU、メモリ、送受信量、監視役による再起動回数（監視役が30秒ごとに読みます）。
- **障害・接続の履歴**：監視役の再起動・停止・回復、受信部の接続・切断、DB書き込み失敗、受信待ちのあふれ、名乗りの拒否。30日分残します。

本体は監視役の状態APIを、`deploy/production.sh` が作る `enmea-ops-link` ネットワーク越しに読みます（`deploy/compose.app.yaml`）。
`Loop-Back.sh` の試験構成では監視役が無いので、コンテナ・ディスクの欄は空になります。

## 自動復旧

落ち方ごとに次の仕組みで戻ります。

| 落ち方 | 戻り方 |
|---|---|
| コンテナのプロセスが終了した | Dockerの `restart: unless-stopped` が再起動 |
| コンテナは動いているが応答しない（unhealthy） | 監視役が再起動。2回目以降は間隔を倍ずつ延ばし（既定60秒・120秒…）、1時間に3回で止めて「自動再起動停止中」として記録・通知。正常に戻れば監視を再開 |
| 受信部のコンテナが再起動した | 受信部が「受信開始」の状態を覚えていて、10秒以内に受信を再開（AIS・ADS-Bとも） |
| ホストの再起動・停電からの復帰 | Dockerが各コンテナを起動し、systemd の `enmea2000.service` が設定を当て直す |
| 本体への接続が切れた | 受信部・SIN-ORCASが自動で再接続 |

監視役は eNMEA2000 の3つのComposeプロジェクトだけを見ます。同じホストの他のアプリ（SIN-ORCAS等）には触りません。
DockerのソケットをRW で使うため、状態API（`/status`）は `127.0.0.1:8099` だけで待ち受けます。

| 設定（`.env`） | 既定 | 内容 |
|---|---|---|
| `WATCHDOG_INTERVAL` | 10 | 確認の間隔（秒） |
| `WATCHDOG_MAX_RESTARTS` | 3 | `WATCHDOG_WINDOW` 秒のうちに再起動する上限 |
| `WATCHDOG_WINDOW` | 3600 | 上の回数を数える時間（秒） |
| `WATCHDOG_BACKOFF` | 60 | 2回目の再起動までの秒数（以後倍ずつ） |
| `WATCHDOG_NOTIFY_URL` | なし | 再起動・停止・回復を `{"text": "..."}` でPOSTするWebhook（Slack互換） |

記録は `enmea-ops_watchdog-data` ボリュームの `events.jsonl` に残り、監視役が再起動しても消えません。

### ホスト側で設定しておくこと

アプリの外側の復旧は、ホストの設定で行います。

- **停電からの自動起動**：BIOS/UEFIの「AC電源復帰時に電源ON（Restore on AC Power Loss: Power On）」を有効にします。
- **ハードウェアウォッチドッグ**：OSごと固まったときに再起動させます。`/etc/systemd/system.conf` に `RuntimeWatchdogSec=30s` を書き、
  `sudo systemctl daemon-reexec` を実行します（ウォッチドッグを持つ機種のみ。`ls /dev/watchdog` で確認）。
- **時刻同期**：`timedatectl` で `System clock synchronized: yes` を確認します。受信時刻はこのホストの時計で記録されます。
- **UPS**：停電時に安全に止める場合は、UPSの管理ソフト（NUT等）から `systemctl stop enmea2000` を呼びます。

## 障害試験（受け入れ時に一度行う）

| 試験 | 操作 | 期待する結果 |
|---|---|---|
| プロセス終了 | `docker kill nmea-observatory-app-1` | 数秒で再起動し、受信が続く |
| 応答なし | `python3 deploy/smoke.py`（受信部のプロセスをSIGSTOPで止める） | 約1分でunhealthy→監視役が再起動、`status` に記録 |
| 受信部の再起動 | `docker restart enmea-adsb-receiver-1` | 10秒程度で受信再開、A/Cが地図に戻る |
| ホスト再起動 | `sudo reboot` | 起動後に全コンテナが healthy、受信再開 |

`python3 deploy/smoke.py` は、SIN-ORCAS相当のA/Cが本体の出力に届くこと、応答しないコンテナの自動再起動、受信部の再起動後の受信再開を続けて確かめます。
`docker pause` で一時停止したコンテナは、運用者が意図して止めたものとして監視役は再起動しません（ヘルスチェックも止まるため）。
