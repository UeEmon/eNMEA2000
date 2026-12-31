# eNMEA2000 と SIN-ORCAS の接続仕様

eNMEA2000（実運用構成、`deploy/`）と SIN-ORCAS（UeEmon/sin-orcas の `external-gateway`）の間の取り決めです。
データの流れは **eNMEA2000 → SIN-ORCAS の一方向**です。ただし、SIN-ORCAS の A/C（設標者）を eNMEA2000 の地図に出すために、
SIN-ORCAS が eNMEA2000 の ADS-B 模擬経路の入口（シミュレーターの口）へ A/C を送ります。I-1・I-2 は TCP で、つなぐのは SIN-ORCAS 側です。
I-3 は I-1 の代わりに使える DDS（OMG Data Distribution Service）の接続で、SIN-ORCAS の運用界面（ドメイン 20）に船と航空機の最新を出します。

| 接続 | 向き | eNMEA2000 の口 | SIN-ORCAS の接続 id | 内容 |
|---|---|---|---|---|
| I-1 受信原文 | eNMEA2000 → SIN-ORCAS | TCP 10120（本体の原文出力） | `enmea2000` | 受信した文を原文のまま。SIN-ORCAS は `!AIVDM` だけを使う |
| I-2 A/C の位置 | SIN-ORCAS → eNMEA2000 | TCP 30010（ADS-B模擬経路の外部入力） | `aircraft` | `$PADSB` を毎秒 |
| I-3 船・航空機（DDS） | eNMEA2000 → SIN-ORCAS | DDS ドメイン 20（UDP 12410・12411） | `enmea2000`（`GATEWAY_ENMEA_BUS=dds`） | `AisVessel`・`AircraftState`（1 隻・1 機ごとの最新） |
| （参考）ADS-B AVR | eNMEA2000 → 外部 | TCP 10121 | 使っていない | CRC の通った ADS-B のフレーム |

## I-1 受信原文（TCP 10120）

| 項目 | 取り決め |
|---|---|
| 接続 | SIN-ORCAS が eNMEA2000 の 10120 につなぎ、つないだまま受ける。eNMEA2000 からは送るだけで、届いたものは読み捨てる |
| 接続元の制限 | eNMEA2000 の `.env` の `RAW_OUT_BIND`（LANに出すなら `0.0.0.0`）と `RAW_OUT_ALLOW_CIDRS`（SIN-ORCAS のホストのアドレスだけ） |
| 形式 | NMEA 0183 の文を1行ずつ、CRLF 区切り、ASCII。受けたときの文字のまま（TAGブロックは外してある） |
| 出す文 | チェックサムが正しく、解析で誤りにならなかった文だけ。AIS（`!AIVDM`・`!AIVDO`）、ADS-B（`$PADSB`）、その他の NMEA 0183 |
| 出さない文 | チェックサム誤り・解析誤り、受信部の名乗り（`$PENMR`）※ |
| 今のデータだけ | 回線断の間に受信部が溜め、着いた時点で30秒（`RELAY_MAX_AGE_SECONDS`）より古い文は出さない（本体には現地の受信時刻で保存する） |
| 遅い受け手 | 1接続あたり2000まとまりの待ち行列。あふれたら古い方から捨て、システム管理画面の「出力の破棄」に数える。取り込みは止めない |
| 複数の受け手 | 何本つないでも同じものが届く |
| SIN-ORCAS 側 | `!AIVDM` の位置通報と静的情報だけを使い、`!AIVDO`・`$PADSB` などは読み飛ばす。切れたら5秒から倍ずつ（60秒まで）つなぎ直す |

※ 複数の受信部が受けた同じ AIS・同じ航空機は、保存は1つにしますが、10120 には受けた分をすべて出します。

## I-2 A/C の位置（TCP 30010）

| 項目 | 取り決め |
|---|---|
| 接続 | SIN-ORCAS が eNMEA2000 の 30010 につなぎ、送り続ける。飛んでいる A/C がないときはつながない |
| 接続元の制限 | `ADSB_EXTERNAL_BIND`（LANに出すなら `0.0.0.0`）と `ADSB_EXTERNAL_ALLOW_CIDRS`（SIN-ORCAS のホストだけ）。許可外の接続はすぐ閉じる |
| 形式 | `$PADSB,<ICAO>,<呼出符号>,<緯度>,<経度>,<高度ft>,<対地速力kt>,<対地針路°>,<昇降率ft/min>,<カテゴリ>*hh` CRLF 区切り |
| ICAO 番号 | `B0AC01` から（L1、L2…）。先頭4ビット `1011` の留保番号で、実在の機体と重ならない |
| 呼出符号 | `ORCAS 01`… 8文字まで |
| 周期 | 中身が変わったとき（毎秒）。一時停止中は10秒ごとに同じ位置。30秒届かない機体は模擬経路が消す |
| 経路 | シミュレーター → 送信模擬部（変調）→ 受信部（復調）→ 受信部ルータ → 本体（受信部 `adsb-local`、模擬として登録）→ 10120・10121・画面 |
| 届いたかの確認 | SIN-ORCAS は送った文が 10120 に30秒戻らなければ `failing` にする。eNMEA2000 の受信停止、模擬経路の停止、ADS-B受信部を実機に切り替えたときに分かる |
| ループしない | 戻った `$PADSB` は SIN-ORCAS が読み捨てる。eNMEA2000 は 30010 に受けたものを送り返さない |
| 画面の表示 | 模擬の受信部から来たので、地図では模擬の記号（SIDC の simulation）、センテンスモニターでは「受信部 adsb-local（模擬）」 |

## I-3 船・航空機（DDS、ドメイン 20）

2026-12-30 ユーザー指示「DDS対応」「SIN-ORCAS」。I-1 と同じ受信データを、SIN-ORCAS の運用界面のトピックとして出します（`app/dds.py`）。
SIN-ORCAS 側は外部連携ゲートウェイが `GATEWAY_ENMEA_BUS=dds` で読み、I-1 の代わりに船の台帳へ入れます（I-1 は既定のまま残ります）。

| 項目 | 取り決め |
|---|---|
| 型 | `module sinads::ops` の `AisVessel`（キー `mmsi`）と `AircraftState`（キー `icao`）、どちらも `@appendable`。正本は SIN-ORCAS の `backend/aqua_drift/ops_interface/sin_orcas_ops.idl`、写しは `app/sin_orcas_ops.idl` |
| QoS | RELIABLE・KEEP_LAST 1・TRANSIENT_LOCAL（後から加わった読み手にも今いる船・航空機が届く） |
| 出す時 | 受けるたびに、その船・機体の最新を 1 件。位置（Type 1・2・3・18・19・27）と静的情報（Type 5・19・24）は船ごとにまとめる |
| 出さないもの | 自船（`!AIVDO`）、船でない AIS（基地局・航路標識・SAR 機）、チェックサム誤り・解析誤り、別の受信部が受けた同じ文（重複は I-1 にはすべて出る） |
| 古い文 | 回線断の後に届いた、今の状態より古い文は出さない（I-1 と違い、遅れて届いた文でも新しければ出す） |
| 破棄 | `DDS_AIS_STALE_SECONDS`（600 秒）受けない船、`DDS_ADSB_STALE_SECONDS`（60 秒）受けない機体は dispose |
| 時刻 | `time_ns` は受信部の現地の受信時刻（UTC ナノ秒）。船の `position_time_ns` は位置を受けた時刻 |
| 模擬 | 模擬の受信部（ADS-B模擬経路など）から来たものは `simulated`、受信部の id は `receiver_id`。SIN-ORCAS が送った A/C（ICAO `B0AC..`）も戻る。SIN-ORCAS はこれで本体に届いたことを確かめる |
| 発見 | 別ホストの間ではマルチキャストを使わない。`CYCLONEDDS_URI` の `Peers` に相手のアドレス、`ExternalNetworkAddress` にこのホストの LAN アドレス、`ParticipantIndex` は 0（UDP 12410・12411。`DDS_BIND` で LAN に出す）。SIN-ORCAS 側も eNMEA2000 のアドレスを `Peers` に書く |
| 安全 | DDS には接続元の制限がない。ホストのファイアウォールで UDP 12410・12411 を SIN-ORCAS のホストだけに絞る。DDS Security を使う構成では身元 `enmea2000`（2 つのトピックを出すだけ）で参加する（証明書は SIN-ORCAS の `python -m aqua_drift.core.dds_security make` が作る） |
| 状態 | システム管理画面の構成図「SIN-ORCAS（DDS）」に、ドメイン・読み手の数・配信中の船と航空機の数・配信の量 |

設定（`.env`）:

```sh
WITH_DDS=1          # Cyclone DDS 入りのイメージを作る（Apple Silicon ではソースからビルドするので初回は数分かかる）
DDS_DOMAIN=20
DDS_BIND=0.0.0.0
CYCLONEDDS_URI=<CycloneDDS><Domain Id="any"><General><AllowMulticast>false</AllowMulticast><MaxMessageSize>1400B</MaxMessageSize><FragmentSize>1200B</FragmentSize><ExternalNetworkAddress>192.168.10.10</ExternalNetworkAddress></General><Discovery><ParticipantIndex>0</ParticipantIndex><Peers><Peer Address="192.168.10.20"/></Peers></Discovery></Domain></CycloneDDS>
```

`MaxMessageSize`・`FragmentSize` は、DDS のメッセージを 1 つの UDP パケットに収まる大きさに分けさせる設定です。DDS Security の認証では証明書を
送るので、既定（約 14 KB）のままだと IP で分割された大きなパケットになり、Docker の NAT を通るときに落ちて認証が終わりません。SIN-ORCAS 側の
`CYCLONEDDS_URI` にも同じ 2 つを入れます（Security なしなら、なくても動きます）。

試験の範囲: 型が IDL の写しと同じ項目・順であること、受信の行から船・航空機の最新を作ること、Cyclone DDS で同じホストの別の参加者へ届き、後から加わった読み手にも届き、古い機体が破棄されること、SIN-ORCAS のゲートウェイの読み手（`aqua_drift.gateway.enmea_dds`）へ届くことを確かめています。

実機での確認（2026-12-31「実機で確認」「LANをまたぐ確認」）: 本体（`WITH_DDS=1` のイメージ）から SIN-ORCAS の外部連携ゲートウェイ（`GATEWAY_ENMEA_BUS=dds`）へ、
次の構成で船と航空機が届き、ゲートウェイを後から起動し直しても今いる分が届くことを確かめました。

| 構成 | 結果 |
|---|---|
| イメージのビルド（Apple Silicon・Intel の Mac） | どちらも成功（Intel で約 3 分） |
| 同じ Docker ネットワーク（マルチキャストなし、`Peers` だけ） | 届く |
| ルーターでつないだ別のサブネット（マルチキャストなし） | 届く |
| LAN の 2 台（Intel Mac の本体 ↔ Apple Silicon Mac のゲートウェイ）、両方 Docker の NAT 越しで上の設定例の形 | 届く |
| 上の LAN 構成で DDS Security（身元 `enmea2000`・`external-gateway`） | `MaxMessageSize`・`FragmentSize` を入れれば届く。入れないと認証が止まって届かない |
| DDS Security で、本体が Security なし・身元が権限外（`watchdog`） | ねらいどおり拒否される |

注意: 両方が同じ `ExternalNetworkAddress` を名乗ると（1 台のホストで両方を `host.docker.internal` 経由でつなぐなど）、Cyclone DDS は相手の
アドレスを自分の中のアドレスに読み替えてしまい、発見に失敗します。同じホストに置くときは、Docker のネットワークを共有させてください。

## 時刻

- eNMEA2000 は、受信部が付けた現地の受信時刻（NMEA 4.10 TAGブロック `\c:<UNIX秒>*hh\`）を受信時刻として保存します。A/C は模擬経路の受信部ルータで復調した時刻です。
- 10120 に出す文には時刻を付けません。SIN-ORCAS は届いた時刻で扱います。
- eNMEA2000・SIN-ORCAS・各受信部のホストは NTP で時刻を合わせます。

## 障害時のふるまい

| 起きたこと | eNMEA2000 | SIN-ORCAS |
|---|---|---|
| SIN-ORCAS が止まった | 10120 の受け手がいなくなるだけ。取り込み・保存は続く | — |
| eNMEA2000 の本体が止まった | 監視役・Docker が戻す。各受信部は溜めて、戻ったら古い順に送る（10120 には今のデータだけ） | `enmea2000` が切れ、倍ずつ間隔を延ばしてつなぎ直す。A/C は 10120 に戻らず `failing` |
| ADS-B模擬経路が止まった | 監視役が戻す。30010 が閉じる | `aircraft` が `failing`、つなぎ直す |
| 回線が遅い | 10120 の待ち行列があふれた分を捨てて数える | 受けた分だけを使う |

状態は eNMEA2000 のシステム管理画面（`/system`、管理者）の構成図「SIN-ORCAS（受信原文）」「SIN-ORCAS → ADS-B模擬経路」で見られます。

## 変えるとき

I-3 の型を変えるときは、先に SIN-ORCAS の `sin_orcas_ops.idl` を直し（末尾にだけ足す）、その後でこのリポジトリの `app/sin_orcas_ops.idl` と `app/dds.py` に写します。
ポート・形式・ICAO 番号の範囲を変えるときは、両方のリポジトリのこの文書と `docs/external-gateway.md`（SIN-ORCAS）を同時に直します。
SIN-ORCAS 側の設定は `GATEWAY_ENMEA_ADDRESS`（既定 `host.docker.internal:10120`）と `GATEWAY_AIRCRAFT_ADDRESS`（既定 `host.docker.internal:30010`）、
または SIN-ORCAS の外部接続の管理画面の「接続先の設定」です。
