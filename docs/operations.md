# 運用手順書（実運用構成）

常設のLinux機で eNMEA2000 を運用する人のための手順です。構成と設定の説明は [deploy/README.md](../deploy/README.md)、
SIN-ORCAS との取り決めは [icd-sin-orcas.md](icd-sin-orcas.md) にあります。コマンドはリポジトリの置き場所（例：`/opt/eNMEA2000`）で実行します。

## 1. 毎日の確認（管理者、5分）

システム管理画面（`https://<ホスト>/system`）を開きます。

| 見るところ | 正常 | そうでなければ |
|---|---|---|
| 全体の状態 | ✓ 正常 | 「! 注意」「× 異常」の部品を構成図で選び、詳細を見る（3節） |
| 構成図の受信部 | すべて ✓ 受信中、件数/分がいつもと同じくらい | × 未接続：その設置場所の回線・受信部（3.1）。! 接続・無信号：アンテナ・無線機 |
| 現地の受信時刻との差 | 数秒以内 | 大きいまま：溜めた分を送っている途中か、時刻のずれ（3.4） |
| SIN-ORCAS（受信原文） | 接続 1 以上 | SIN-ORCAS 側の外部接続の管理画面で `enmea2000` を確認 |
| DB量・ディスク空き | DB量が3日分で頭打ち、ディスク空き20%以上 | 4節 |
| 障害・接続の履歴 | 前日から新しい「再起動」「停止」が無い | 3節。「自動再起動停止中」は必ず手で対処 |

## 2. 起動・停止・更新

```bash
bash deploy/production.sh status     # 状態（コンテナ、監視役の記録）
bash deploy/production.sh stop       # 停止（データは残る）
bash deploy/production.sh            # 起動・設定の当て直し（何度実行してもよい）
```

ホストを起動すると systemd の `enmea2000.service` が自動で起動します（`sudo systemctl status enmea2000`）。

**更新**（新しい版を入れる）：

1. 受信を止めずにバックアップを取る（5節）。
2. `git pull`（または指定の版を `git checkout`）。
3. `bash deploy/production.sh`。イメージを作り直して入れ替えます。止まるのは本体で数十秒で、その間の受信は各受信部が溜めて、戻ったら送ります。
4. システム管理画面で全体の状態が ✓ 正常に戻ったことを確かめる。

## 3. 障害のとき

### 3.1 受信部が「× 未接続」

1. 障害・接続の履歴で、切れた時刻と「名乗りを拒否しました」が無いかを見る。
2. 拒否がある：受信部の `.env` の ID・トークンが本体の登録と合っていない。システム管理画面の「受信部の登録」で「トークン再発行」し、受信部の `.env`（`AIS_RECEIVER_ENMEA_TOKEN` または `ADSB_RECEIVER_ENMEA_TOKEN`）に書いて受信部を再起動。
3. 拒否が無い：設置場所への回線（VPN）と受信部の機械を確認。受信部は切れている間の受信を溜めているので（既定20万行）、回線が戻れば自動で送ります。受信部の機械を再起動すると溜めた分は失われるので、回線の復旧を先にします。
4. 本体の `.env` の `UDP_ALLOW_CIDRS` に設置場所のアドレスが入っているか（入っていないと接続をすぐ閉じ、「許可外の接続元」に数えます）。

### 3.2 コンテナが「自動再起動停止中」

監視役が1時間に3回再起動しても戻らなかったものです。

```bash
bash deploy/production.sh status
docker compose -p nmea-observatory logs --tail=200 app      # 本体なら。ADS-B模擬経路は -p enmea-adsb、サービス名は status の表示
```

原因（ディスク満杯、DB の停止、設定の誤りなど）を直してから `bash deploy/production.sh` を実行します。正常に戻れば監視役は自動で監視を再開します。

### 3.3 「DBへの書き込みに失敗しました」「受信待ちがあふれ」

- DB のコンテナの状態とディスク空きを確認（4節）。
- 受信待ちのあふれが続くときは、受信量に対して DB が追いついていません。受信部の数・件数/分の推移と、ホストの CPU・ディスクの負荷を確認します。

### 3.4 「受信部の時刻がずれている」

その受信部の時刻が本体より60秒以上進んでいます。受信時刻には本体の時刻を使っています。受信部の機械で NTP（`timedatectl status`）を確認します。

### 3.5 画面に入れない

| 症状 | 対処 |
|---|---|
| ブラウザが証明書の警告を出す | その端末に `deploy/https-root.crt` を信頼するルート証明書として入れる（deploy/README.md「アカウントとHTTPS」） |
| 「ログインの失敗が続いた」 | 5分待つ。続くなら障害・接続の履歴の「ログインに失敗」の接続元を確認 |
| パスワードを忘れた（利用者） | 管理者がアカウントの「パスワード再設定」 |
| 管理者が全員入れない | ホストで `docker compose -p nmea-observatory exec app python -m app.accounts set <名前> --role admin`（新しいパスワードを表示） |

### 3.6 SIN-ORCAS に A/C が出ない・船が届かない

[icd-sin-orcas.md](icd-sin-orcas.md) の「障害時のふるまい」を見ます。eNMEA2000 側では、構成図の「SIN-ORCAS → ADS-B模擬経路」と受信部 `adsb-local` が ✓ か、
10120 の接続が1以上かを確かめます。

## 4. 容量

- 受信履歴は3日（`RETENTION_HOURS=72`）で自動削除します。画面の「保存期間設定」で変えた値があればそちらが優先です。
- 推移の記録は受信履歴と同じ期間、障害・接続の履歴は30日で消えます。
- ディスク空きが20%を切ったら：古いバックアップ（`backups/`）を別の場所へ移す、`docker system df` で使っていないイメージを確かめて `docker image prune` する。
  DB量が3日分で頭打ちにならず増え続けるときは、保存期間設定の自動削除が有効かを確認します。

## 5. バックアップと戻し方

```bash
bash scripts/backup.sh                      # backups/<日時>/ に DB（nmea.dump）と本体のデータ（raw-data.tar.gz）
```

受信を止めずに取れます。`.env`（秘密情報）・`ais/.env`・`adsb/.env` と `deploy/https-root.crt` は別に、鍵のかかる場所へ控えます。

**戻し方**（新しい機械に移すときも同じ）：

1. リポジトリを置き、控えた `.env` 類を戻して `bash deploy/production.sh`。
2. `docker compose -p nmea-observatory exec -T db pg_restore -U nmea -d nmea --clean --if-exists < backups/<日時>/nmea.dump`
3. `docker compose -p nmea-observatory exec -T app tar -C /data -xzf - < backups/<日時>/raw-data.tar.gz`
4. `bash deploy/production.sh` をもう一度実行し、システム管理画面で確認。

HTTPS の内部CAは `nmea-observatory_https-data` ボリュームにあります。新しい機械では新しいCAになるので、端末に新しい `deploy/https-root.crt` を入れ直します。

## 6. 受信部・アカウントの追加と削除

- **受信部を足す**：システム管理画面「受信部の登録」で ID と名前を入れて登録し、表示されたトークン（1度だけ）を設置場所の受信部の `.env` に書く。
  本体の `.env` の `UDP_ALLOW_CIDRS` に設置場所のアドレスを足して `bash deploy/production.sh`。
- **受信部をやめる**：「受信部の登録」で削除。以後その受信部からの接続は拒否します（保存済みの履歴は残ります）。
- **アカウント**：システム管理画面「アカウント」。辞めた人のアカウントは停止または削除します（すぐにログインが切れます）。
- 管理者アカウントを作ったら、`.env` に `TOKEN_LOGIN=off` を書いて `bash deploy/production.sh`（セットアップのトークンでのログインを止める）。

## 7. 受け入れ時・定期の障害試験

[deploy/README.md](../deploy/README.md) の「障害試験」を受け入れ時と年に1回行います。自動の試験は `python3 deploy/smoke.py` です
（SIN-ORCAS の A/C の経路、システム管理画面、HTTPS、監視役による復旧、受信部の再開、60秒の回線断）。
