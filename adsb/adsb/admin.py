"""Token-protected settings pages for the ADS-B送信模擬部 and ADS-B受信部.

The same model as the NMEA送信模擬部 / NMEA受信部 (ais/tx, ais/receiver): the page itself and
/health need no login; every /api/ call needs the admin token from adsb/.env in the
X-ADSB-Token header. Settings are saved as JSON under the data directory (a Docker volume).

    serve(api, page, token, port)    api(method, path, body) -> (status, value)
"""
from __future__ import annotations

import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STATIC = Path(__file__).with_name('static')
MAX_BODY = 1 << 17
HEADER = 'X-ADSB-Token'
CSP = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'"


def load(path):
    """Saved settings, or {} when none were saved (or the file is unreadable)."""
    try:
        value = json.loads(Path(path).read_text(encoding='utf8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf8')
    os.replace(temp, path)


def number(data, key, low, high):
    try:
        value = float(data[key])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f'{key} は数値で指定してください')
    if not low <= value <= high:
        raise ValueError(f'{key} は {low}～{high} の範囲で指定してください')
    return value


def make_handler(api, page, token):
    assets = {'/': (page + '.html', 'text/html; charset=utf-8'),
              '/app.js': (page + '.js', 'text/javascript; charset=utf-8'),
              '/style.css': ('admin.css', 'text/css; charset=utf-8')}

    class Handler(BaseHTTPRequestHandler):
        server_version = 'eNMEA2000-adsb'

        def setup(self):
            super().setup()
            self.connection.settimeout(20)

        def log_message(self, *args):
            pass

        def reply(self, status, value, ctype='application/json; charset=utf-8'):
            body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', CSP)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.route('GET')

        def do_POST(self):
            self.route('POST')

        def route(self, method):
            path = self.path.split('?')[0]
            if method == 'GET' and path == '/health':
                return self.reply(200, {'ok': True})
            if method == 'GET' and path in assets:
                name, ctype = assets[path]
                return self.reply(200, (STATIC / name).read_bytes(), ctype)
            if not token or not hmac.compare_digest(self.headers.get(HEADER, ''), token):
                return self.reply(401, {'error': '管理トークンが一致しません'})
            try:
                body = None
                if method == 'POST':
                    length = int(self.headers.get('Content-Length') or 0)
                    if not 0 < length <= MAX_BODY:
                        raise ValueError('リクエストの大きさが不正です')
                    body = json.loads(self.rfile.read(length))
                status, value = api(method, path, body)
            except (ValueError, TypeError, KeyError) as exc:   # json.JSONDecodeError is a ValueError
                return self.reply(400, {'error': str(exc)})
            except OSError as exc:
                return self.reply(503, {'error': str(exc)})
            self.reply(status, value)

    return Handler


def serve(api, page, token, port, host='0.0.0.0'):
    httpd = ThreadingHTTPServer((host, port), make_handler(api, page, token))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def token_from_env(name):
    """The admin token, which must be set (python3 adsb/setup.py writes it to adsb/.env)."""
    value = os.environ.get(name, '')
    if len(value) < 16:
        raise SystemExit(f'{name} が未設定です。python3 adsb/setup.py を実行してください')
    return value
