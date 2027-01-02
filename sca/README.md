# SCA（Software Communications Architecture）版の模擬の経路

AIS・ADS-Bの「送信模擬部→受信部」を、SDRの標準規格SCAの部品（コンポーネント）として、REDHAWK 4.0.4の上で動かします（オーナー指示、2027-01-02）。電波は出しません。I/Qはコンテナの中だけを流れます。

| 部品 | 役割 | ポート（BulkIO） |
|---|---|---|
| `enmea.AisModulator` | AISシミュレータのNMEA（TCP 10113）→ GMSK変調のCU8 I/Q（288 kS/s、実時間） | `iq_out`（dataOctet） |
| `enmea.AisDemodulator` | I/Q → AIS-catcher（標準入力）→ NMEAをUDPで受信ルーターへ | `iq_in`（dataOctet） |
| `enmea.AdsbModulator` | ADS-BシミュレータのAVR（TCP 30002）→ 1090 MHz PPMのCU8 I/Q（2 MS/s、実時間） | `iq_out`（dataOctet） |
| `enmea.AdsbDemodulator` | I/Q → Mode Sフレーム → AVRをUDPで受信ルーターへ | `iq_in`（dataOctet） |

ウェーブフォーム（SCAのアプリケーション）は `enmea_ais_sim`・`enmea_adsb_sim` の2つです。どちらも変調部品の `iq_out` を、復調部品の `iq_in` につないでいます。受信部の登録・送り先・バッファ・TAGブロックは、これまでの受信ルーター（`receiver-router`）が受け持ちます。

## 動かし方

```
docker build -f sca/Dockerfile -t enmea-sca:local .     # 初回はREDHAWKの組み立てで約15分（8コア）
docker run -d --name enmea-sca -e AIS_ROUTER_HOST=... -e ADSB_ROUTER_HOST=... -e ADSB_SIMULATOR_HOST=... enmea-sca:local
docker exec enmea-sca bash -lc 'python3 /opt/enmea-sca/control.py on'    # ウェーブフォームを作成して開始
docker exec enmea-sca bash -lc 'python3 /opt/enmea-sca/control.py off'   # 停止して解放（部品のプロセスも終わる）
```

- コンテナの中では、CORBAのネームサービス、ドメインマネージャ、デバイスマネージャ（GPP）が動きます（`boot.sh`）。
- 環境変数 `AIS_ROUTER_HOST`・`ADSB_ROUTER_HOST`（既定 `receiver-router`）、`ADSB_SIMULATOR_HOST`（既定 `simulator`）で、データの出どころと送り先を決めます。AISシミュレータは、このコンテナの10113番へ送ります。
- このMac（Apple Silicon）での実測値：
  - 待機時：CPU約1%、メモリ約70MB。
  - 両方のウェーブフォームを動かしているとき：CPU約10%、メモリ約250MB。
  - ADS-B：15秒で315行を復調。AIS：12通中8〜9通を復調。
- REDHAWKの付属プロファイルはx86だけを想定しているので、Dockerfileで、組み立てたマシンのプロセッサ（aarch64など）を追加しています。
- コンテナ内では、GPPの「忙しい」判定がファイル数の上限を読み違えて、すべての部品を拒否します。そのため、判定を切っています（CPUとメモリの上限はDockerで設けます）。

部品の定義ファイル（SPD・SCD・PRF）とウェーブフォーム（SAD）は、`mkxml.py`・`mksad.py` で作れます。`*_base.py` は `redhawk-codegen` が作ったものです。
