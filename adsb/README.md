# ADS-B（旧 eADS-B2000）

[eNMEA2000](../README.md)（NMEA0183/AIS受信システム）の構成を流用した、ADS-B（1090ES）受信システムと航空機トラフィックシミュレータです。コーディング補助にローカルLLM（Ollama）を使います。

旧 eADS-B2000 リポジトリを履歴ごと eNMEA2000 の `adsb/` に統合しました。以下のコマンドはこのディレクトリ（`cd adsb`）で実行します。

設計・使い方・段階計画は [docs/ADSB_DESIGN.md](docs/ADSB_DESIGN.md) を参照してください。

## すぐ試す

Python 3.9以上（macOS標準の `python3` でも動きます）：

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q

# シミュレータ → 受信部
python -m adsb.simulator --count 20 --tcp 30002 &
python -m adsb.receiver --avr-tcp localhost:30002

# eNMEA2000本体（TCP 10111）の地図へ航空機を表示（$PADSB）
python -m adsb.receiver --avr-tcp localhost:30002 --forward localhost:10111 --quiet
```

シミュレータのWeb画面（`--web 8091`、Dockerでは http://localhost:8091 ）で、複数機の諸元を表やCSVで一括設定できます。位置は時間の経過に合わせて推測位置で更新します（設計書6.2節）。

Dockerの場合は、eNMEA2000本体を起動してから、このディレクトリで `python3 setup.py` の後に `docker compose up -d --build --wait` を実行します。シミュレータ → ADS-B送信模擬部（rtl_tcp 1236）→ 受信部 → 本体（TCP 10111）の順につながります。

ADS-B送信模擬部と受信部には、NMEA送信模擬部・NMEA受信部と同じ形の管理画面があります。ログインには `adsb/.env` のトークンを使います（`setup.py` または `bash Loop-Back.sh` が生成）。

| 画面 | 既定のURL | トークン | できること |
|---|---|---|---|
| ADS-B送信模擬部 | http://localhost:18085 | `ADSB_TX_TOKEN` | 変調の開始・停止、振幅・雑音・周波数ずれ、AVRフレームの直接入力、入力・変調・破棄件数 |
| ADS-B受信部 | http://localhost:18084 | `ADSB_RECEIVER_TOKEN` | 受信の開始・停止、$PADSBの配信先の追加（iPadなど、最大16件）、配信先ごとの送信数、受信中の航空機一覧 |

画面で保存した設定はDockerボリューム（`tx-data`・`receiver-data`）に保存し、再起動後も引き継ぎます。送信模擬部の信号条件は、保存後は `ADSB_TX_AMPLITUDE`・`ADSB_TX_NOISE` より優先します。本体への配信（`ADSB_OUTPUTS`）は画面から削除できません。ポートは `adsb/.env` の `ADSB_TX_WEB_PORT`・`ADSB_RECEIVER_WEB_PORT` で変更できます。リポジトリ直下の `bash Loop-Back.sh` は、ADS-Bもまとめて起動します。設定は設計書の7.1節を参照してください。

実機RTL-SDRは、Macなら端末で `rtl_tcp -a 0.0.0.0 -p 1234 -s 2000000 -f 1090000000` を動かし、`ADSB_SOURCE=host.docker.internal:1234 docker compose up -d --build --no-deps receiver` で切り替えます。Linuxは `compose.usb.yaml` でUSBを直結できます（設計書7.2節）。AISと同時に受けるにはドングルが2本必要です。

出力先は複数指定できます。例：`ADSB_OUTPUTS="tcp://host.docker.internal:10111,udp://192.168.1.30:10110"` で、本体とiPadへ同時に `$PADSB` を送ります（設計書7.3節）。ADS-BはAISとは別に扱い、AIS Type 9には変換しません。

受信部は、受信したフレームをそのままAVR形式（`*HEX;`）でも本体のTCP 10115へ渡します（`--avr-forward`、Composeの既定は `ENMEA_AVR_TARGET=host.docker.internal:10115`）。**外部への出力は本体から行い**、本体がTCP 10121でtar1090・readsb・Virtual Radar Server等へ配信します（[本体READMEの受信フォーマットのまま出力](../README.md#受信フォーマットのまま出力)）。

- CRCが正しい112ビットのフレーム（DF17/18等）だけを渡し、CRC不正や長さ不正のフレームは渡しません。本体でも同じ検査をします。
- AVR入力（`--avr-tcp`・`--avr-file`）は受信した行をそのまま（`@`タイムスタンプ付きも含めて）渡し、I/Q入力（`--rtltcp`・`--rtlsdr`・`--iq`）は復調したフレームを `*HEX;` で渡します。

## 構成

| モジュール | 役割 |
|---|---|
| `adsb/modes.py` | CRC-24、DF17/18の解析・生成、CPR符号化／復号 |
| `adsb/tracker.py` | ICAO単位の航空機状態 |
| `adsb/mapping.py` | `$PADSB`、eNMEA2000イベント行 |
| `adsb/simulator.py` | 航空機トラフィック生成（AVR/TCP 30002、CU8 I/Q）、推測航法 |
| `adsb/simweb.py`、`adsb/static/sim.html` | シミュレータWeb画面・API（8091） |
| `adsb/external.py` | 他のプログラムの機体を `$PADSB` で受ける口（TCP 30010、設計書6.3節） |
| `adsb/ppm.py` | 1090 MHz PPM 変調・最小復調（2 Msps） |
| `adsb/sdrtx.py` | ADS-B送信模擬部（AVR → PPM I/Q → rtl_tcp 1236） |
| `adsb/admin.py`、`adsb/static/tx.*`・`receiver.*`・`admin.css` | ADS-B送信模擬部・ADS-B受信部の管理画面（トークン認証、`adsb/.env`） |
| `setup.py` | `adsb/.env`（管理トークン・Webポート）の生成。既存の値は保持し、不足するキーだけを追記 |
| `adsb/rtltcp.py` | rtl_tcpクライアント、USB RTL-SDR（`rtl_sdr`）入力 |
| `adsb/receiver.py` | AVR/I/Q/rtl_tcp/RTL-SDR入力 → JSON行・eNMEA2000本体へ転送 |
| `adsb/ollama_assist.py` | ローカルOllamaによるコーディング補助 |

```bash
python -m adsb.ollama_assist "TC5-8の地上位置デコードを追加して" --file adsb/modes.py --model gpt-oss:20b
```

I/Q出力はソフトウェア試験専用です。1090 MHzでの電波発射は行いません。
