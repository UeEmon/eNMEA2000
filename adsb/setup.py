"""Create adsb/.env (admin tokens and ports of the ADS-B受信部 and ADS-B送信模擬部), like ais/setup.py.

An existing adsb/.env is never overwritten; tokens it lacks are appended (adsb/.env from before the
settings pages had none).
"""
import secrets
from pathlib import Path

HERE = Path(__file__).resolve().parent

DEFAULTS = {
    'ADSB_RECEIVER_TOKEN': None,
    'ADSB_RECEIVER_BIND': '127.0.0.1',
    'ADSB_RECEIVER_WEB_PORT': '18084',
    'ADSB_TX_TOKEN': None,
    'ADSB_TX_WEB_BIND': '127.0.0.1',
    'ADSB_TX_WEB_PORT': '18085',
    # The ADS-B受信部 introduces itself to the main app with this ID and token (registered by Loop-Back.sh /
    # deploy/production.sh, or on the main app with: python -m app.receivers set ID).
    'ADSB_RECEIVER_ID': 'adsb-local',
    'ADSB_RECEIVER_ENMEA_TOKEN': None,
}


def values(path):
    try:
        lines = path.read_text(encoding='utf8').splitlines()
    except OSError:
        return {}
    return dict(line.split('=', 1) for line in lines if '=' in line and not line.lstrip().startswith('#'))


def main():
    path = HERE / '.env'
    existing = values(path)
    missing = {k: v or secrets.token_urlsafe(32) for k, v in DEFAULTS.items() if k not in existing}
    if not missing:
        print('adsb/.env already exists; preserved.')
        return
    text = ''.join(f'{k}={v}\n' for k, v in missing.items())
    if path.exists():
        current = path.read_text(encoding='utf8')
        path.write_text(current + ('' if current.endswith('\n') or not current else '\n') + text, encoding='utf8')
    else:
        with path.open('x', encoding='utf8') as f:
            f.write(text)
    path.chmod(0o600)
    ports = {**existing, **missing}
    print(f'{"Updated" if existing else "Created"} adsb/.env. '
          f'ADS-B受信部 ADSB_RECEIVER_TOKEN: http://localhost:{ports["ADSB_RECEIVER_WEB_PORT"]}'
          f'  ADS-B送信模擬部 ADSB_TX_TOKEN: http://localhost:{ports["ADSB_TX_WEB_PORT"]}')


if __name__ == '__main__':
    main()
