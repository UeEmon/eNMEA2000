# 検証記録

2026-12-30：回線断の間の受信部での蓄積と、現地の受信時刻。

| 項目 | 結果 |
|---|---|
| pytest・unittest | TAGブロックの付与・解釈（チェックサム誤りは時刻を使わない）、本体あての行だけを溜めて名乗りの後に古い順に送ること（AVR・他の出力先は溜めない）、現地時刻での保存、30秒より古い行を10120に出さないこと、進みすぎた時刻を使わないことを確認 |
| 受領確認 | GitHub Actions では本体を止めても受信部に切断が伝わらず、TCPの送信は成功したまま溜めた分が失われた（ローカルのDockerでは切断が伝わっていた）。本体からの受領確認（`$PENMA`）と再送分の重複除去を加え、本体を `docker pause`（受け取るが読まない状態）にしても回線断の間の受信が重複なく保存されることを確認 |
| Docker Engine（Linux、クラウドの作業環境） | `deploy/smoke.py` の4項目目で本体を60秒止め、その間にSIN-ORCASから送ったA/Cが受信部に溜まり、再開後に現地の受信時刻で保存され（遅着の印つき）、10120に出ないことを確認 |

2026-12-30：管理者と利用者の分離、HTTPS。

| 項目 | 結果 |
|---|---|
| pytest | パスワードのハッシュ（scrypt）、アカウントのCLI、利用者が表示・出力・監視リストはでき、受信停止・削除・保存期間・ファイル解析・システム管理・アカウント・受信部の操作は403になること、パスワード変更・停止で以前のログインが切れること、`TOKEN_LOGIN=off` でアクセストークンを拒否し最後の管理者を守ること、ログイン失敗5回で429、画面からの受信部の登録を確認 |
| Docker Engine（Linux、クラウドの作業環境） | `bash deploy/production.sh` で Caddy が起動し、取り出したルート証明書で `https://localhost` を検証して接続、ログインのCookieがSecureであることを確認（`deploy/smoke.py`）。ブラウザで利用者には管理者の操作が表示されずシステム管理画面に入れないこと、管理者がアカウントと受信部を管理できることを確認 |

2026-12-30：システム管理画面（`/system`）。

| 項目 | 結果 |
|---|---|
| pytest | 1分ごとの記録と件数/分の計算、本体の再起動をまたぐ区間の扱い、3日分を720点にまとめること、72時間より古い記録の削除、受信部の切断・DB書き込み失敗の記録、監視役の状態と記録の取り込み（接続できないときは1回だけ記録）、監視役のCPU・メモリ・送受信量とディスク空きの報告、`/api/system`・`/api/system/history` を確認 |
| Docker Engine（Linux、クラウドの作業環境） | `bash deploy/production.sh` で起動し、SIN-ORCASのA/Cを模した入力を流して画面を表示。構成図・概要・推移・コンテナ・履歴に実際の値が出ること、本体が `enmea-ops-link` 越しに監視役を読めることを確認（`deploy/smoke.py` に追加） |

2026-12-30：受信部のIDとトークン、ADS-Bの受信部ごとの重複除去、模擬経路の模擬表示。

| 項目 | 結果 |
|---|---|
| pytest | 名乗りの行の検証、登録（CLI・保存）、名乗った受信部の入力元 `rx:<ID>`、名乗りの行が保存・10120に出ないこと、`RECEIVER_AUTH=required` で名乗らない接続・誤ったトークン・UDPを拒否すること、同じ航空機を2つの受信部から受けたとき1つだけ残すこと、受信部が本体の宛先にだけ名乗ることを確認 |
| Docker Engine（Linux、クラウドの作業環境） | `bash deploy/production.sh` で ADS-B模擬経路が `adsb-local`（模擬）として登録され、TCP・AVRの両接続が名乗って受け付けられること（拒否0件）、`python3 deploy/smoke.py` の3項目が成功することを確認 |

2026-12-30：実運用構成（`deploy/`）と自動復旧の確認。

| 項目 | 結果 |
|---|---|
| pytest | 監視役（`tests/test_watchdog.py`）、受信部の受信自動再開（AIS・ADS-B）、30010の接続元制限、AIS送信模擬部の変調状態の保持を含め成功 |
| Docker Engine（Linux、クラウドの作業環境） | `bash deploy/production.sh` で本体・ADS-B模擬経路・監視役が起動。`python3 deploy/smoke.py` で、30010へ送ったA/Cが本体のTCP 10120に出ること、プロセスを止めた受信部を監視役が再起動してhealthyに戻ること、受信部の再起動後に受信が自動で再開することを確認。作業環境からDebianのパッケージ取得ができないため、ADS-Bイメージの `rtl-sdr` を外してビルドした（USB直結以外には影響しない）。CIでは外さずに同じ試験を行う（`.github/workflows/production.yml`） |
| 実機の常設Linux機・systemd・停電復帰 | 未確認 |

2026-10-03：AIS全Type対応の追加確認。

| 項目 | 結果 |
|---|---|
| Python 3.12 pytest | 65件成功。Type 0〜28の固定センテンス、Type 25/26の全4形式とType 26の分割大容量データ・通信状態、Type 17の負の座標・位置利用不可、Type 22/23の地域座標、Type 24 Part A/B・補助船、Type 19/24船名と既知IMOの保持、UDP/TCP/ファイル→WebSocket→SQLite→JSONLを確認 |
| 確認用ファイル | `samples/ais-all-types.log`。正常31件・断片待機1件・エラー0件を期待する再現用サンプル |
| Docker・PostgreSQL・Cesium | GitHub Actionsに全TypeのUDP/TCP/ファイル入力、JSONL、Type表示、地図位置、Type 24船名保持のブラウザ試験を追加。実行結果は対象PRのCIで確認 |
| Mac Docker Desktop | 端末での実行は未確認。CIのUbuntuでの検証と区別する |

以下は既存機能の検証記録です。

2026-09-24時点。

| 項目 | 結果 |
|---|---|
| Python 3.12 pytest | 13件成功。GIS航路追従・経路編集API、UDP/TCP実ソケット、WebSocket、ファイル入力、AIS分割と期限切れ、GPS、JSONL/GeoJSON、ログイン、SQLite永続化 |
| Pythonコンパイル・JS構文・bash構文 | 成功 |
| CloudFormation cfn-lint | 成功。テンプレートの静的検証 |
| GitHub Actions | PR #1の初回実行でPythonジョブとDockerジョブがともに成功。DockerジョブではPostgreSQL、UDP、ファイル解析、GeoJSONのスモーク試験を実行。最新のCIで両ジョブ成功。独立ComposeからTCP→PostgreSQL、航路追従、Cesium素材配信、Chromiumで地図クリックによる航路点・開始位置設定を確認 |
| Docker Compose実行 | GitHub ActionsのUbuntu上で起動・スモーク成功。この実行環境にはDocker Engineがなく、ユーザー端末のDocker Desktopでの確認は未実施 |
| PostgreSQL結合 | 初期版はGitHub ActionsのDockerスモークで成功。最新のCIで再実行成功。この環境のpytestはSQLiteを使用 |
| AWS実デプロイ | 認証されたAWSアカウント、VPC、2つのサブネット、ACM証明書、許可するCIDRが未指定のため未実施 |
| ブラウザ視覚検証 | GitHub ActionsのChromium/PlaywrightでCesium表示、航路点・開始位置のクリック設定を確認。この環境ではブラウザ実体を取得できず、Docker Desktop端末での目視確認は未実施 |

注意：本ファイルの「成功」は上記の実行条件で観測した結果であり、Docker Desktop／AWSでの動作実績を意味しません。
