"""Check the ADS-B送信模擬部 and ADS-B受信部 pages of a running adsb/compose.yaml (CI and by hand).

    python3 scripts/web_smoke.py      # from adsb/, after docker compose up -d --build --wait
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

env = dict(line.split('=', 1) for line in (Path(__file__).resolve().parent.parent / '.env')
           .read_text(encoding='utf8').splitlines() if '=' in line and not line.startswith('#'))
RX = f"http://127.0.0.1:{env.get('ADSB_RECEIVER_WEB_PORT', '18084')}"
TX = f"http://127.0.0.1:{env.get('ADSB_TX_WEB_PORT', '18085')}"


def get(url, header=None, token=None):
    request = urllib.request.Request(url, headers={header: token} if header else {})
    try:
        with urllib.request.urlopen(request, timeout=10) as r:
            body = r.read().decode()
            return r.status, json.loads(body) if url.rpartition('/')[2] in ('status', 'config') else body
    except urllib.error.HTTPError as e:
        return e.code, None


def main():
    assert 'ADS-B受信部' in get(RX + '/')[1], 'receiver page'
    assert 'ADS-B送信模擬部' in get(TX + '/')[1], 'transmitter page'
    assert get(RX + '/api/status')[0] == 401 and get(TX + '/api/status')[0] == 401, 'API without token'
    assert get(RX + '/api/status', 'X-SDR-Token', 'wrong')[0] == 401, 'API with a wrong token'
    deadline = time.monotonic() + 60
    while True:
        _, tx = get(TX + '/api/status', 'X-SDR-TX-Token', env['ADSB_TX_TOKEN'])
        _, rx = get(RX + '/api/status', 'X-SDR-Token', env['ADSB_RECEIVER_TOKEN'])
        if tx['enabled'] and tx['client'] and rx['receiver']['state'] == 'running' and rx['positions'] > 0:
            break
        if time.monotonic() > deadline:
            print(json.dumps({'tx': tx, 'rx': rx}, ensure_ascii=False, indent=1), file=sys.stderr)
            raise SystemExit('ADS-B chain did not come up')
        time.sleep(2)
    print(f"OK: tx modulated {tx['counts'].get('modulated', 0)}, rx received {rx['received']}, "
          f"aircraft {rx['aircraft']} ({rx['positions']} with position)")


if __name__ == '__main__':
    main()
