"""Create adsb/.env (admin tokens and ports of the ADS-B送信模擬部 / ADS-B受信部), like ais/setup.py.

Adds only the keys that are missing, so an existing adsb/.env (for example one with ADSB_INPUT or
ADSB_SOURCE written by hand) keeps every value it already has.
"""
import secrets
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    path = HERE / '.env'
    try:
        text = path.read_text(encoding='utf8')
    except FileNotFoundError:
        text = ''
    lines = text.splitlines()
    present = {line.split('=', 1)[0].strip() for line in lines if '=' in line and not line.lstrip().startswith('#')}
    defaults = {
        'ADSB_RECEIVER_TOKEN': secrets.token_urlsafe(32),
        'ADSB_RECEIVER_BIND': '127.0.0.1',
        'ADSB_RECEIVER_WEB_PORT': '18084',
        'ADSB_TX_TOKEN': secrets.token_urlsafe(32),
        'ADSB_TX_WEB_BIND': '127.0.0.1',
        'ADSB_TX_WEB_PORT': '18085',
    }
    missing = {k: v for k, v in defaults.items() if k not in present}
    if not missing:
        print('adsb/.env already exists; preserved.')
        return
    created = not path.exists()
    with path.open('a', encoding='utf8') as f:
        if text and not text.endswith('\n'):
            f.write('\n')
        f.write(''.join(f'{k}={v}\n' for k, v in missing.items()))
    path.chmod(0o600)
    values = dict(defaults)
    for line in lines:
        if '=' in line and not line.lstrip().startswith('#'):
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip()
    print(f'{"Created" if created else "Updated"} adsb/.env.'
          f' ADS-B受信部 ADSB_RECEIVER_TOKEN: http://localhost:{values["ADSB_RECEIVER_WEB_PORT"]}'
          f'  ADS-B送信模擬部 ADSB_TX_TOKEN: http://localhost:{values["ADSB_TX_WEB_PORT"]}')


if __name__ == '__main__':
    main()
