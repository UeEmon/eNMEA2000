"""Create ais/.env (admin tokens and ports) without overwriting an existing one.

Before the AIS chain was merged into one Compose project, the tokens lived in sdr/.env and
sdr-tx/.env. Those files are untracked, so they stay after git pull; their tokens and web ports
are carried over so existing browsers and bookmarks keep working.
"""
import secrets
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def old_values(path):
    try:
        lines = path.read_text(encoding='utf8').splitlines()
    except OSError:
        return {}
    return dict(line.split('=', 1) for line in lines if '=' in line and not line.lstrip().startswith('#'))


def main():
    path = HERE / '.env'
    if path.exists():
        print('ais/.env already exists; preserved.')
        return
    rx, tx = old_values(ROOT / 'sdr' / '.env'), old_values(ROOT / 'sdr-tx' / '.env')
    values = {
        'AIS_RECEIVER_TOKEN': rx.get('SDR_TOKEN') or secrets.token_urlsafe(32),
        'AIS_RECEIVER_BIND': rx.get('SDR_BIND', '127.0.0.1'),
        'AIS_RECEIVER_WEB_PORT': rx.get('SDR_WEB_PORT', '18082'),
        'AIS_TX_TOKEN': tx.get('SDR_TX_TOKEN') or secrets.token_urlsafe(32),
        'AIS_TX_WEB_BIND': tx.get('SDR_TX_WEB_BIND', '127.0.0.1'),
        'AIS_TX_WEB_PORT': tx.get('SDR_TX_WEB_PORT', '18083'),
        'AIS_TX_DATA_BIND': tx.get('SDR_TX_DATA_BIND', '0.0.0.0'),
    }
    with path.open('x', encoding='utf8') as f:
        f.write(''.join(f'{k}={v}\n' for k, v in values.items()))
    path.chmod(0o600)
    carried = ' (sdr/.env・sdr-tx/.env の設定を引き継ぎました)' if rx or tx else ''
    print(f'Created ais/.env{carried}. NMEA受信部 AIS_RECEIVER_TOKEN: http://localhost:{values["AIS_RECEIVER_WEB_PORT"]}'
          f'  NMEA送信模擬部 AIS_TX_TOKEN: http://localhost:{values["AIS_TX_WEB_PORT"]}')


if __name__ == '__main__':
    main()
