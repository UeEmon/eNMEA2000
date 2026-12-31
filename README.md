# NMEA Observatory — NMEA0183解析Webシステム

AWS運用とDocker Desktopでの確認に対応する初期実装です。
UDP/TCP受信・ファイル解析・データ保存・WebSocketライブ表示に共通の解析エンジンを使います。
GIS表示にはCesiumJSを使用し、配布イメージに組み込んだNatural Earthの背景図を表示します。
画面は日本語で、PC／スマートフォンの両方に対応します。

開発・運用を引き継ぐ担当者は [開発・運用引き継ぎ書](docs/HANDOVER.md) を参照してください。
常設のLinux機で実運用する場合は、試験用の `Loop-Back.sh` ではなく [実運用構成](deploy/README.md)（`bash deploy/production.sh`、自動復旧つき）を使います。システムの状態は本体の `/system`（システム管理画面）で見られます。運用の手順は [運用手順書](docs/operations.md)、SIN-ORCAS との取り決めは [接続仕様](docs/icd-sin-orcas.md) にあります。

## 1. Docker Desktopで起動

前提：Docker Desktopを起動し、Linuxコンテナを使用してください。
Windowsでは本フォルダでPowerShellを開き、次を実行します。

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

macOS／Linux：

```bash
bash start.sh
```

macOSで本体とNMEAシミュレータをまとめて構築し、DB保存まで自動確認する場合は、リポジトリのルートから次を実行します。ホスト側のPythonは不要です。Docker Desktopを起動してから実行してください。

```bash
bash verify-macos.sh
```

成功すると本体 `http://localhost:18081`、NMEAシミュレータ `http://localhost:8090` が利用できます。`.env` の `APP_TOKEN` で本体にログインします。スクリプトの試験では疑似データを送信・保存するため、検証用のDBで実行してください。M1/M2/M3/M4系MacとIntel MacではDocker Desktopの各CPU向けLinuxコンテナを使用します。終了時は `docker compose -f ais/compose.yaml down` と `docker compose down` を実行します（データを残す場合、`-v` は付けません）。端末のDocker Desktop上での実動作は端末で確認してください。

1. 初回のみイメージのダウンロードとビルドを行います。インターネット接続が必要です。
2. `http://localhost:18081` を開きます。
3. 自動生成された `.env` の `APP_TOKEN=` 以降をログイン画面に入力します。
4. `.env` は秘密情報です。共有用ZIPやGitに含めないでください。

Pythonが端末に入っていなくても起動スクリプトを利用できます。
コマンドが失敗した場合は、`docker compose logs --tail=100` で確認してください。
Webは既定で端末内のみ、UDP 10110とTCP 10111は端末の全IPv4インターフェースで待ち受けます。
LAN内の別端末から画面を確認する場合、`.env` の `WEB_BIND=0.0.0.0` に変更して再起動してください。
AWSではHTTPSを使用します。

本体Webの公開ポートはホスト側18081番／コンテナ内80番です。80番はコンテナのネットワーク名前空間で非rootユーザーが待ち受けられるよう設定しています。

### 本体・AIS・ADS-Bを一括起動

macOS／Linux（WindowsではWSLのBashとDocker Desktop連携を使用）で、Dockerを起動してから実行します。

```bash
git clone https://github.com/UeEmon/eNMEA2000.git
cd eNMEA2000
bash Loop-Back.sh
```

既に取得済みなら、リポジトリ内で `git pull --ff-only` の後に `bash Loop-Back.sh` を実行します。
AISとADS-Bをすべて一度に起動します。ADS-Bは [adsb/](adsb/README.md) にあります（`ADSB_ENABLE=0` でADS-Bを起動しません）。
起動完了後に、各画面の管理トークン（`APP_TOKEN`、`AIS_RECEIVER_TOKEN`、`AIS_TX_TOKEN`、`ADSB_RECEIVER_TOKEN`、`ADSB_TX_TOKEN`）を表示します。あとから確認するときは `bash scripts/show-tokens.sh` を実行します。表示したくない場合は `SHOW_TOKENS=0 bash Loop-Back.sh` とします。
ホストへのPython・Node.jsのインストールは不要です。初回はビルドに時間がかかります。
本体（DBを含む）と、AIS・ADS-Bの2系統を起動し、起動完了を待ちます。2系統は同じ形にそろえてあります。

| 役割 | AIS（`ais/`、Composeプロジェクト `enmea-ais`） | ADS-B（`adsb/`、Composeプロジェクト `enmea-adsb`） |
|---|---|---|
| シミュレータ | NMEAシミュレータ（サービス `simulator`） | ADS-Bシミュレータ（サービス `simulator`） |
| 送信模擬部 | NMEA送信模擬部（サービス `tx`、管理画面） | ADS-B送信模擬部（サービス `tx`、管理画面） |
| 受信部 | NMEA受信部（サービス `receiver`、`receiver-router`、`receiver-web`） | ADS-B受信部（サービス `receiver`、`receiver-router`、`receiver-web`） |
| 管理トークン・Webポート | `ais/.env`（`ais/setup.py` が生成） | `adsb/.env`（`adsb/setup.py` が生成） |

受信部はどちらも、復調エンジンを動かす `receiver`（AISはAIS-catcher、ADS-Bは1090ES復調）、転送と管理APIの `receiver-router`、管理画面の `receiver-web` の3コンテナです。管理画面も同じ操作（入力方式の選択、配信先、受信開始・停止、接続状況、受信ログ）にそろえてあります。受信部だけを動かすときは、`docker compose -f ais/compose.yaml up -d --build --wait receiver-web` または `docker compose -f adsb/compose.yaml up -d --build --wait receiver-web` とします。
不足する `.env`・`ais/.env`・`adsb/.env`（不足するキーだけを追記）を生成し、既存の秘密情報・保存データは保持します。再実行も可能です。

以前の構成（`emulator/`・`sdr-tx/`・`sdr/` とADS-Bの `eadsb2000`）で動かしていた場合も、`git pull` の後に `bash Loop-Back.sh` を実行するだけで移行できます。旧構成のコンテナを停止し、保存データ（ボリューム）はそのまま新しい構成で使います。`sdr/.env`・`sdr-tx/.env` のトークンとWebポートは `ais/.env` に引き継ぎます。

| 環境 | 既定のWeb URL | ログイン用トークン |
|---|---|---|
| 本体 | http://localhost:18081 | `.env` の `APP_TOKEN` |
| NMEAシミュレータ | http://localhost:8090 | 不要 |
| ADS-Bシミュレータ | http://localhost:8091 | 不要 |
| NMEA受信部 | http://localhost:18082 | `ais/.env` の `AIS_RECEIVER_TOKEN` |
| NMEA送信模擬部 | http://localhost:18083 | `ais/.env` の `AIS_TX_TOKEN` |
| ADS-B受信部 | http://localhost:18084 | `adsb/.env` の `ADSB_RECEIVER_TOKEN` |
| ADS-B送信模擬部 | http://localhost:18085 | `adsb/.env` の `ADSB_TX_TOKEN` |

他のアプリが18082／18083を使っている場合は、`ais/.env` の `AIS_RECEIVER_WEB_PORT`・`AIS_TX_WEB_PORT` を空いている番号に変えて `bash Loop-Back.sh` を再実行します（例：`AIS_RECEIVER_WEB_PORT=18092`、`AIS_TX_WEB_PORT=18093`）。ADS-B側の18084／18085は `adsb/.env` の `ADSB_RECEIVER_WEB_PORT`・`ADSB_TX_WEB_PORT` で変更します。起動完了時の表示も変更後の番号になります。
本体のNMEA受信（TCP 10111）、NMEAシミュレータのWeb（8090）、ADS-BシミュレータのWeb（8091）、ADS-Bシミュレータの外部機体入力（30010）が他のアプリと重なる場合は、ルートの `.env` に `TCP_HOST_PORT`・`AIS_SIM_WEB_PORT`・`ADSB_SIM_WEB_PORT`・`ADSB_EXTERNAL_PORT` を書いて再実行します（例：`TCP_HOST_PORT=10131`、`AIS_SIM_WEB_PORT=18090`、`ADSB_SIM_WEB_PORT=18091`）。以前の名前 `EMULATOR_WEB_PORT`・`ADSB_WEB_PORT` もそのまま使えます。NMEA受信部・ADS-B受信部・NMEAシミュレータの送り先も自動で合わせます。外部機器から本体へ送る場合も変更後の番号を使います。

起動後、次の経路を自動設定し、本体の受信、NMEA受信部の受信、変調を開始します。

`NMEAシミュレータ → TCP:10113 → NMEA送信模擬部 → RTL-TCP:1235 → NMEA受信部 → TCP:10111 → 本体`

NMEAシミュレータのWeb画面でメッセージ送信を開始すると、この経路で本体に届きます。
起動スクリプトは試験メッセージを生成・送信しません。送信模擬部の出力はソフトウェアI/Qです。
各連接先は `host.docker.internal` を使用します。NMEA受信部の入力はRTL-TCP、288000サンプル/秒、PPM補正0、自動ゲインに設定します。
変調は振幅0.65、雑音0、周波数ずれ0、CRC破損なしに設定します。
NMEAシミュレータの出力先、NMEA受信部の入力・転送先、変調設定は保存され、一括起動のたびにこの経路へ設定し直します。
その他の受信ログ設定や保存データ、秘密情報は保持します。
NMEA受信部から本体へのTCP接続と、送信模擬部へのI/Q接続を確認できない場合、シェルは失敗として終了します。
SDRデータの公開バインドを変更した場合は、コンテナから公開ポート1235、10113へ接続できる設定にしてください。
SDR模擬試験の接続設定は [ais/tx/README.md](ais/tx/README.md) を参照してください。
LinuxのUSB直結用 `ais/compose.usb.yaml` はこのシェルでは適用しません。通常のネットワーク入力構成で起動します。
失敗時は処理中の環境を表示して終了し、それまでに起動したコンテナは保持します。
該当ディレクトリで `docker compose logs --tail=100` を確認して原因を解消後、再実行してください。

全環境を停止してコンテナを削除する場合（保存データは保持）:

```bash
docker compose -f adsb/compose.yaml down
docker compose -f ais/compose.yaml down
docker compose down
```

## 2. 動作確認

コンテナ内から受信・保存・ファイル解析を確認：

```bash
docker compose exec app python scripts/smoke.py
```

サンプルUDPを連続送信：

```bash
docker compose --profile demo up -d simulator
```

停止：

```bash
docker compose --profile demo stop simulator
```

`simulator` はDocker内部ネットワークで送信します。Docker Desktopの公開UDPポートの確認には、端末にPythonがある場合、次を使います。

```bash
python scripts/send_udp.py --host 127.0.0.1 --repeat
```

外部NMEA機器からは、**Docker Desktop端末のLAN側IPアドレス、UDP 10110またはTCP 10111** にユニキャスト送信します。
TCPでは改行（CRLFまたはLF）で区切ったNMEAセンテンスを送ります。1接続を保持して複数文を送信できます。
端末のファイアウォールで、利用するプロトコルのUDP 10110またはTCP 10111受信を許可してください。
初期版ではブロードキャスト／マルチキャスト参加は実装していません。

ファイル解析は画面で `samples/demo.log` を選択します。
このファイルは意図的なチェックサム不正を1件含みます。正常40件の位置センテンス、AIS Type 5の分割2行、エラー1行から構成されます。
結果は正常41件、断片待機1件、エラー1件です。「断片待機」は受信時点の履歴であり、後で再構成が完了してもその履歴は書き換えません。

AIS全Typeの確認には `samples/ais-all-types.log` をアップロードします。Type 0〜28とType 24 Part B／補助船のサンプルを含み、正常31件・断片待機1件・エラー0件になります。Type 17の基準局位置も地図に表示され、位置のない通報は受信一覧と解析詳細で確認できます。

## 3. 実装内容

| 機能 | 動作 |
|---|---|
| UDP | 10110/UDP、送信元ごとの処理、有界キュー、受信停止・再開 |
| TCP | 10111/TCP、改行区切りのセンテンス、有界読み取り、再接続元別の処理 |
| NMEA | チェックサム検証、pynmea2による対応センテンス解析、GP/GN等のトーカ識別 |
| 位置 | GGA/RMC/GLL等の有効位置、RMCから日付付きUTC時刻を抽出 |
| AIS | AIS Type 1〜28と旧形式Type 0を解析。pyais 3.2.3と座標・可変長バイナリの補正処理を使用。Type 6/8/25/26のバイナリ、Type 24のPart A/B／補助船、分割再構成とタイムアウトに対応 |
| ファイル | 最大100 MB、同時2件、進捗・停止・結果保持。行単位のTXT/LOG/NMEA/CSV内のセンテンス抽出 |
| 記録 | 元センテンス、受信・解析時刻、送信元、チェックサム結果、解析属性、位置、MMSI |
| データベース | Docker/AWSはPostgreSQL 17。軽量テスト用にSQLiteにも対応 |
| 画面 | 受信統計、最新500件、入力／文字列フィルター、解析詳細、Cesiumの位置・航跡・針路ベクトル |
| 配信 | WebSocket。切断後の再接続、配信遅延時の最新履歴再取得 |
| 出力 | JSONL全項目、GeoJSON位置情報、NMEA原文（受信したセンテンスをそのまま）。APIでsource/MMSI/ICAOによる絞り込み可 |
| 原文中継 | 受信したセンテンスを変更せずTCP 10120、ADS-BのAVRフレームをTCP 10121で配信、指定UDP宛先へも送信（[受信フォーマットのまま出力](#受信フォーマットのまま出力)） |
| DDS出力 | 船（`AisVessel`）と航空機（`AircraftState`）の最新をSIN-ORCASの運用界面（DDS ドメイン20）へ配信（[DDSで出力](#ddsで出力sin-orcas)） |
| 認証 | ランダムトークンでログイン、有効期限12時間の署名Cookie、Origin検査 |
| 保持 | Dockerボリューム／AWS EBS、ファイルジョブ情報。中断ジョブは再起動時に明示 |

未知センテンスは `unsupported` として原文・フィールドを残します。未知のメッセージまで意味解析できるという保証ではありません。
AIVDM/AIVDOの受信行には `ais_type` と `ais_type_name` を付加し、受信一覧・航跡詳細でTypeを表示します。ITU-R M.1371-6のType 1〜28と旧形式Type 0を受信・保存します。Type 24 Part Aの船名とType 19の船名をMMSI単位の船舶情報DBへ反映し、Part B受信後も船名・既知IMOを保持します。Part Bの呼出符号・寸法・補助船の母船MMSIなどは個別イベントに保存します。

Type 17の基準局座標とType 22/23の対象地域座標は符号付きの度へ統一します。Type 25/26は宛先・構造化フラグに応じた全4形式に対応し、宛先の予備ビットとType 26末尾の通信状態をアプリケーションデータから分離します。バイナリは16進文字列で保存し、Type 17/25/26には `data_bit_length` も保存します。Type 26は `radio`、`communication_state_selector`、`communication_state` を保持します。アプリケーション固有バイナリの意味解析はライブラリの既知DAC/FIDに限り、未知の応用データはバイト列として確認できます。

## 4. データ処理上のルール

- UDPデータグラムに複数センテンスがある場合は、それぞれ保存します。
- センテンス単位の送信を前提とし、任意のUDPデータグラムをまたぐ文字列の結合はしません。IPフラグメントはOSの処理範囲です。
- AIS分割は送信元IP/ポート・トーカ・チャネル・シーケンス番号・総断片数をキーにします。UDPは30秒、ファイルは3600秒の処理時間で期限切れにします。
- 識別子なしのAIS分割は順序通りの到着を前提とします。同一送信元・チャネルで識別子なしの複数メッセージが交錯すると完全な識別はできません。
- ファイルごとに独立した再構成器を使います。別ファイルやライブ受信の断片は結合しません。
- 先頭断片を受信していない後続AIS断片はエラーとします。順序逆転を万能に復元する処理ではありません。
- NMEAチェックサム必須。欠落、不正、位置未取得の状態は記録します。有効測位でないGGA/RMC/GLLは位置表示しません。
- `received_at` はサーバ受信／ファイル解析時刻。`event_time` は日付のあるRMC等から確定できる場合のみです。
- ファイル先頭の独自タイムスタンプやCSVの時刻列は自動で日時として採用しません。AISの秒フィールドだけから絶対日時を推測しません。
- ファイルは入力順に処理します。UTC日時のないデータを恣意的に時刻ソートしません。
- UDPの欠落数はNMEA文字列だけでは確定できません。画面の破棄数はアプリのキュー上限／DB失敗／配信破棄で検知できた分です。
- 元データ保存後に画面へ配信します。ブラウザは最新500件だけ保持し、GeoJSON/JSONLはDBの履歴を逐次出力します。
- Cesiumの地球にNatural Earthの背景図を表示します。海図ではなく、距離や航行判断に利用できません。日付変更線をまたぐ航跡の分割処理は未対応です。
- Cesiumの実行ファイルと背景図はDockerイメージに同梱します。Cesium ionのアカウントは不要です。
- TCPとUDPには共通の受信停止スイッチと送信元CIDR制限を適用します。TCPは切断後の自動再送を提供しません。

## 5. 起動・停止・保存

画面右上の「保存データ削除」では、現在の件数を確認し「全件削除」と入力した後、DB内の受信履歴とファイル解析ジョブ情報を全件削除します。削除中は受信・新規アップロードを止め、解析中のジョブがある場合は削除できません。削除後も受信は停止したままです。アップロードした元ファイルはディスクに残り、DBのテーブル構造と認証設定も保持します。履歴削除は復元できないため、必要なら先に出力またはバックアップを行ってください。API `DELETE /api/data` はログインに加え、`{"confirm":"全件削除","expected_total":現在の件数}` の指定が必要です。

画面右上の「保存期間設定」で、受信・ファイル解析の履歴（`events`）と監視通知履歴（`watch_alerts`）の保存期間（時間）と自動削除の有効／無効を切り替えられます。初期値は **保存期間24時間・自動削除有効** です。自動削除は約60秒ごとに受信時刻（UTC）が保存期間を過ぎた行を削除し、設定を短くした場合は保存時にすぐ適用します。監視リスト、船舶情報（`ais_identities`）、ファイル解析ジョブ情報、アップロードした元ファイルは削除しません。設定はDBの `settings` テーブルに保存され、再起動後も保持されます（全件削除でも消えません）。API は `GET /api/retention`、`PUT /api/retention`（`{"hours":24,"auto_delete":true}`）です。DBに設定が無い場合の初期値は環境変数 `RETENTION_HOURS`・`AUTO_DELETE` で、実行間隔は `RETENTION_INTERVAL_SECONDS` で変更できます。ディスクが限られたホスト向けに、上限を2つ設定できます（`0` は上限なし）。`RETENTION_MAX_HOURS` は「保存期間設定」で選べる期間の上限で、超える値は保存できません（422）。`MAX_EVENTS` は保存する履歴の件数の上限で、超えた分は古い順に削除します（自動削除が無効でも働きます）。`GET /api/retention` は `max_hours`・`max_events` で上限を返します。既存環境を更新すると、初回起動時に24時間より古い履歴が削除されるため、残す場合は先に出力・バックアップするか、起動後すぐに自動削除を無効にしてください。

```bash
docker compose stop
docker compose start
docker compose logs --tail=100 app
docker compose down
```

`down` は通常、名前付きボリュームを保持します。`down -v` は保存データを削除するため通常運用では使わないでください。
UDP受信器とAIS断片状態を単一プロセスで管理するため、**Uvicorn workers=1** とします。
複数プロセス・複数EC2へ増やす場合は受信器の独立化、共有キュー、DB・配信の分離が必要です。

バックアップ（bash環境）：

```bash
bash scripts/backup.sh
```

`nmea.dump` はPostgreSQLカスタム形式、`raw-data.tar.gz` は取り込んだファイルです。
厳密に対応したバックアップが必要な場合は、シミュレーターを止め、UDPを停止し、全インポート完了後に実行してください。
空の復元先DBでの例：

```bash
docker compose stop app
docker compose exec -T db pg_restore -U nmea -d nmea --no-owner < backups/YOUR_BACKUP/nmea.dump
docker compose run --rm --no-deps -T app tar -C /data -xzf - < backups/YOUR_BACKUP/raw-data.tar.gz
docker compose start app
```

既存データのあるDBへ上書きするコマンドは含めていません。復元先は別の新規環境を使ってください。
自動削除を無効にした場合は、空き容量を監視して定期的にバックアップしてください。

## 6. NMEAシミュレータ単体で確認

本体を起動したまま、別のターミナルで次を実行します。NMEAシミュレータはAIS系統のComposeプロジェクト（`ais/compose.yaml`、`enmea-ais`）の `simulator` サービスで、本体とは別のネットワーク、別のイメージです。

```bash
python3 ais/setup.py   # 初回のみ。ais/.env を作成
docker compose -f ais/compose.yaml up -d --build --wait simulator
```

`http://localhost:8090` を開き、緯度・経度・速度・針路・AIS船舶数・送信間隔を指定して「送信開始」を選びます。
送信先は `host.docker.internal:10111` です。Docker Desktopのホスト公開ポートを通って本体へTCP接続します。
画面の「TCP接続中」を確認し、本体の `http://localhost:18081` にAISとGPSが表示されることを確認してください。
NMEAシミュレータの画面は既定でホスト自身からしか開けません。別のホストへ接続する場合は、起動前に `NMEA_TARGET_HOST` と `NMEA_TARGET_PORT` を指定します。

端末のPythonで端末間の自動連接確認を実行できます。

```bash
python scripts/smoke_emulator.py
```

停止：

```bash
docker compose -f ais/compose.yaml down
```

## 7. AWSへの配置

詳細は [aws/README.md](aws/README.md) を参照してください。
AWS側も同じDockerイメージ・同じPostgreSQLメジャーバージョンを使います。
この配布物はAWSのリソースを自動で作成したものではなく、構築に必要なコードを含むものです。

## 8. 開発・テスト

Python 3.12で：

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
cfn-lint aws/cloudformation.json
```

PythonのテストはSQLiteを使用し、UDP/TCPソケット、WebSocket、ファイル入力、永続化を確認します。GitHub ActionsはPostgreSQLと2つのComposeプロジェクトで連接試験を行い、ブラウザでエミュレータのCesium地図操作を確認します。
Docker Desktop／PostgreSQL／AWSでの実行結果と区別した検証記録は [VERIFICATION.md](VERIFICATION.md) に記載しています。

## 9. 初期版の範囲外

海図・オンライン地形、KML/KMZ/CZML、履歴アニメーション、AIS静的情報の船舶マスタへの全項目統合、国籍別統計、複数UDPポート、複数ユーザー権限、高可用性、10万隻規模の性能保証は次段階です。
AIS Type 24のPart A/Bは個別イベントとして保持し、Part Aの船名はMMSI単位の船舶情報へ反映します。Type 5のIMO・船名、Type 19の船名も同じ情報へ統合します。
再起動時にAISの未完了断片は保持しません。

## 10. 参照資料

- [Dockerポート公開](https://docs.docker.com/engine/network/port-publishing/)
- [AWS ALBリスナーとWebSocket](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-listeners.html)
- [AWS Network Load BalancerのUDP対応](https://docs.aws.amazon.com/elasticloadbalancing/latest/network/load-balancer-listeners.html)
- [CesiumJS](https://cesium.com/learn/cesiumjs-learn/cesiumjs-quickstart/)
- [pyais](https://github.com/M0r13n/pyais)
- [ITU-R M.1371-6（AIS Type 1〜28、座標・バイナリの定義）](https://www.itu.int/rec/R-REC-M.1371/en)
- [FastAPI](https://fastapi.tiangolo.com/)

NMEA0183規格そのものの全文は同梱していません。利用ライブラリの対応範囲は規格全項目の適合認証とは異なります。

### 特定船舶の監視

本体画面の「特定船舶の監視」でMMSI（9桁）またはIMO番号（7桁）を登録・編集・削除できます。リストは受信履歴とは別の `watch_vessels` テーブルに保存され、履歴の全件削除後も保持されます。IMOはAIS Type 5で受け取ったMMSIとの対応を `ais_identities` に記録し、以後のAIS位置通報にも照合します。監視対象を受信すると通知履歴を保存し、WebSocket経由で画面に通知します。同じ登録対象の通知間隔は60秒です。地図上のAISシンボルを右クリックすると、その船舶を監視リストへ登録できます。MMSIまたはIMOが既に登録されている場合は更新または取りやめを選択します。

### GISシンボルの表示設定

本体・エミュレータの地図の「表示設定 → シンボル形式」で **MIL-STD-2525D**（初期値）または **APP-6D** を選択できます。変更は即時反映され、ブラウザの各接続先ごとに保存されます。アラートからの選択・中央表示と右クリック操作も利用できます。

AIS受信船舶は識別不明の汎用水上目標、自船のGPS位置は友軍の汎用水上シンボルで表示します。AISから敵味方を推定しません。監視対象は橙、アラートで選択した対象は黄の外枠で強調します。エミュレータはシミュレーション区分で描画し、航路点は従来の点表示です。汎用水上シンボルは両規格で同じ形になる場合があります。

描画には MIT ライセンスの [milsymbol 3.0.3](https://github.com/spatialillusions/milsymbol/tree/v3.0.3) をバージョン固定で同梱します。地図・シンボルとも配備後の外部CDNアクセスは不要です。ライセンスは `/static/milsymbol-LICENSE.txt` で確認できます。変更の反映には本体・NMEAシミュレータのDockerイメージを再ビルドしてください。

### 受信シンボルの航跡詳細

本体GISの受信シンボルをクリックすると、同一画面の右側に航跡詳細を表示します。船名・MMSI・IMO、最新受信時刻、入力元、緯度経度、対地針路・速力、船首方位、監視登録状態、位置履歴、最新受信データを確認できます。未受信・利用不可の値は「—」です。

選択対象の最新500件以内のメッセージをDBから取得し、位置履歴は最新20件を表示します。受信継続中は詳細と選択位置が更新され、アラートや右クリック選択とも連動します。「選択解除」または地図の空白をクリックすると解除します。狭い画面では詳細欄を地図の下に配置します。

## iPad単体アプリ

UDP/TCP受信、ファイル解析、端末内SQLite保存、オフラインCesium、監視アラートを備えるSwift版です。Macでのビルド・インストールは [ipad/README.md](ipad/README.md) を参照してください。

## SDRによるAIS受信

[NMEA受信部のDocker構築・接続手順](ais/receiver/README.md)。Mac / Windows / Linux対応の独立環境で、管理画面は `http://localhost:18082`、コンテナ内Webは80です。

## NMEA受信部の変調・復調試験

[NMEA送信模擬部の構築・接続手順](ais/tx/README.md)。NMEAシミュレータからのAISをGMSK変調し、I/QストリームまたはファイルでNMEA受信部を試験できます。管理画面は `http://localhost:18083` です。

## ADS-B（航空機）の受信・表示

航空機のADS-Bシミュレータ・ADS-B送信模擬部・ADS-B受信部は [adsb/](adsb/README.md) にあります（旧 [eADS-B2000](https://github.com/UeEmon/eADS-B2000) リポジトリを履歴ごと統合）。受信部が独自センテンス `$PADSB` をTCP 10111（またはUDP 10110）へ送ると、本体が航空機として保存・表示します。

```
$PADSB,ICAO,呼出符号,緯度,経度,気圧高度ft,対地速度kt,対地航跡度,昇降率ft/min,カテゴリ*hh
$PADSB,86D3A1,JAL123,35.549400,139.779800,12500,420.0,287.0,-1472,3*hh
```

- 緯度経度は符号付きの度です（NMEAの度分形式ではありません）。不明な項目は空欄にします。チェックサムは必須です。
- DBの `events` テーブルに `icao` 列を追加しました。既存のDBには起動時に列を自動で追加し、保存データはそのまま残ります。API `GET /api/events?icao=86D3A1`（大文字16進6桁）で絞り込めます。
- 地図では航空機シンボル（MIL-STD-2525D／APP-6Dの航空）に「呼出符号 FL高度」を表示します。クリックすると、右側にICAO・高度・速度・航跡・昇降率を表示します。航跡はICAO単位でまとめます。
- `bash Loop-Back.sh` はADS-B環境（`adsb/compose.yaml`）も起動します。
- ADS-Bの既定経路は、シミュレータ → ADS-B用ADS-B送信模擬部（RTL-TCP 1236）→ ADS-B受信部 → `$PADSB` → 本体（TCP 10111）です。

## 実機RTL-SDRで受信（Loop-Back.sh）

模擬部の代わりに実機のRTL-SDRを使う場合は、端末で `rtl_tcp` を起動してから、接続先を環境変数で渡します。**AIS（162 MHz）とADS-B（1090 MHz）を同時に受けるにはドングルが2本必要です**（`-d 0`／`-d 1` で指定）。

```bash
brew install librtlsdr   # Mac。LinuxはOSのrtl-sdrパッケージ
rtl_tcp -a 0.0.0.0 -p 1234 -f 162000000  -s 1536000 -d 0 &   # AIS
rtl_tcp -a 0.0.0.0 -p 1237 -f 1090000000 -s 2000000 -d 1 &   # ADS-B
AIS_RTL_TCP=host.docker.internal:1234 ADSB_RTL_TCP=host.docker.internal:1237 bash Loop-Back.sh
```

- `AIS_RTL_TCP` を指定すると、NMEA受信部の入力を実機のrtl_tcp（1536 kS/s）にし、AIS送信模擬部の変調は開始しません。
- `ADSB_RTL_TCP` を指定すると、ADS-Bは受信部だけを起動し、実機のI/Qを復調して `$PADSB` を本体へ送ります。
- どちらか一方だけの指定もできます。ホストの1235／1236は送信模擬部が使うため、実機のrtl_tcpには別のポートを使います。`rtl_tcp -a 0.0.0.0` はLANに公開されるので、必要な範囲だけで使ってください。
- LinuxでUSBをコンテナへ直結する場合は、[ais/receiver/README.md](ais/receiver/README.md) と [adsb/compose.usb.yaml](adsb/compose.usb.yaml) を参照してください。

## 受信部から複数の出力先へ送る（本体＋iPad等）

AISのNMEA受信部とADS-B受信部は、本体以外の宛先（iPad版など）へも同時に出力できます。iPadの宛先はLANのIPアドレスで、iPad版の受信設定（初期値UDP 10110／TCP 10111）に合わせます。

```bash
AIS_OUTPUTS="udp://192.168.1.30:10110" \
ADSB_OUTPUTS="tcp://host.docker.internal:10111,udp://192.168.1.30:10110" \
bash Loop-Back.sh
```

- **AIS**（`AIS_OUTPUTS`）：`tcp://ホスト:ポート` または `udp://ホスト:ポート` をカンマ区切りで指定します。受信部は最大16件まで出力できます。NMEA受信部の管理画面（`http://localhost:18082`）でも追加・削除できます。`Loop-Back.sh` を再実行しても、画面で追加した宛先は残ります。本体（TCP 10111）は常に先頭に入ります。
- **ADS-B**（`ADSB_OUTPUTS`）：本体・iPad版とも `$PADSB` を受け、AISとは別の航空機として表示します（AIS Type 9には変換しません）。詳細は [ADS-Bの設計書](adsb/docs/ADSB_DESIGN.md) 7.3節を参照してください。
- 1つの宛先が落ちても、他の宛先への送信は続きます。

### 複数のSDR受信部で同じAISを受けたとき

複数の受信部が同じAIS送信を受けると、本体には同じメッセージが受信部の数だけ届きます。本体は、別の受信部から10秒以内に届いた同じAISメッセージ（ペイロード・フィルビットが同じもの）を重複として扱い、**最初に届いた1件だけをDBに保存し、一覧と地図に表示**します。地図の船舶はMMSIごとに1つのシンボル・航跡にまとめます。

- 重複分はDB・履歴ファイル出力・画面には残りません。受信原文の出力（TCP 10120・`RAW_OUT_UDP`）には受信したまま出します。
- 以前に保存済みのデータはそのままです。
- 分割AISの連番・チャネル表記は受信部ごとに違ってよく、判定には使いません。分割AISは全断片がそろった時点でメッセージ全体を比べます（2番目以降の断片は船が違っても同じ文字列になることがあるため、単独では比べません）。同じ受信部から同じ行が繰り返し届いた場合は重複扱いしません。
- 判定時間は `AIS_DEDUP_SECONDS`（既定10秒、`0` で無効）で変えられます。除外件数は画面の「AIS重複除外」と `/api/stats` の `ais_duplicates` で確認できます。
- 対象はUDP 10110／TCP 10111のライブ受信です。ファイル取込は対象外です。

## 受信フォーマットのまま出力

本体が受信した正常なセンテンス（NMEA 0183、AISの `!AIVDM`／`!AIVDO`、ADS-Bの `$PADSB`、未対応センテンスを含む）と、ADS-BのAVRフレームを、**1文字も変えずに**外部へ出力できます。不正なものは出力しません。**外部への出力はすべて本体から行います**（ADS-B受信部はAVRフレームを本体へ渡すだけで、外部へは出しません）。解析結果ではなく受信原文なので、OpenCPN等の海事ソフトや別の解析系へそのまま渡せます。

| 出力 | 内容 | 設定 |
|---|---|---|
| TCPライブ配信 | TCP 10120へ接続したクライアントに、受信順に1行1センテンス（CRLF区切り）で配信。複数接続可 | `RAW_OUT_BIND`（既定 `127.0.0.1`、LANへ出すときは `0.0.0.0`）、`RAW_OUT_ALLOW_CIDRS` |
| UDP送信 | 1センテンス1データグラムで指定宛先へ送信 | `RAW_OUT_UDP="192.168.1.30:10110,udp://host:port"` |
| ADS-B AVR（TCP 10121） | ADS-B受信部から本体のTCP 10115に届いたAVRフレーム（`*HEX;`）を、CRCが正しいものだけ受信したまま配信。tar1090・readsb・Virtual Radar Serverが読める形式。DBには保存しない | `RAW_OUT_BIND`・`RAW_OUT_ALLOW_CIDRS`（10120と共通）、`AVR_OUT_UDP` |
| 履歴ファイル | `GET /api/export/nmea`（画面の「NMEA原文出力」）。保存期間内の受信履歴を原文で出力 | `source`・`mmsi`・`icao` で絞り込み |

```bash
# 動作確認：受信原文をそのまま表示
nc 127.0.0.1 10120
# ADS-BのAVRフレーム
nc 127.0.0.1 10121
```

- ADS-Bは、`$PADSB`（10120・履歴）とAVRフレーム（10121）の両方で出します。一般的なADS-Bソフトへは10121を使います。AVRは112ビットでCRCが正しいフレームだけで、56ビットの短いフレームは単独で検証できないため出しません。
- 対象はUDP 10110／TCP 10111のライブ受信です。ファイル取込の行はライブ配信せず、履歴ファイル出力に含まれます。
- チェックサムが無い・一致しない行と、解析でエラーになった行（範囲外の値など）は出力しません。件数は `/api/stats` の `raw_out.raw_out_invalid_skipped` で確認できます。未対応センテンスとAISの分割途中の行は、チェックサムが正しければ出力します。
- 受信停止中は出力も止まります。遅いTCPクライアントは古い行から破棄され（`/api/stats` の `raw_out.raw_out_dropped`）、受信・保存を止めません。
- TCP 10120は認証がありません。LANへ公開するときは `RAW_OUT_ALLOW_CIDRS` で接続元を絞ってください。
- `RAW_OUT_UDP` に本体自身のUDP 10110（`127.0.0.1`・`localhost`・`host.docker.internal`）を指定すると無限ループになるため、起動時に拒否します。
- 設定は `.env` に書き、`docker compose up -d` で反映します。

## DDSで出力（SIN-ORCAS）

受信したAISの船とADS-Bの航空機を、DDS（OMG Data Distribution Service、Eclipse Cyclone DDS）でSIN-ORCASの運用界面（ドメイン20）へ出せます（`app/dds.py`）。船は MMSI ごとの最新（`AisVessel`、位置と船名・船種・大きさなどをまとめたもの）、航空機は ICAO 番号ごとの最新（`AircraftState`）で、後から加わった受け手にも今いる分が届きます。型はSIN-ORCASの `sin_orcas_ops.idl` が正本です。

```bash
# .env
WITH_DDS=1        # Cyclone DDS 入りのイメージを作る（既定 0 は入れない）
DDS_DOMAIN=20     # 空なら出さない
docker compose up -d --build
```

別ホストのSIN-ORCASへ出すときは `DDS_BIND=0.0.0.0` と `CYCLONEDDS_URI`（相手のアドレスとこのホストのLANアドレス）を設定します。取り決めと設定例は [SIN-ORCASとの接続仕様の I-3](docs/icd-sin-orcas.md#i-3-船航空機ddsドメイン-20) を見てください。状態はシステム管理画面の「SIN-ORCAS（DDS）」に出ます。
