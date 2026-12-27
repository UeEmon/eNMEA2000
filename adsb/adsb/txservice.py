"""ADS-B送信模擬部 with its settings page, the counterpart of the NMEA送信模擬部 (ais/tx).

AVR frames in (ADS-Bシミュレータ 30002) -> 1090 MHz PPM I/Q out as rtl_tcp (1236), software only.
The page and API on 8080 need the X-SDR-TX-Token header (ADSB_TX_TOKEN in adsb/.env); settings and
the 変調開始/停止 state are kept in /data/settings.json.

    SDR_TX_TOKEN=... python -m adsb.txservice
"""
from __future__ import annotations

import hmac
import json
import os
import signal
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import ppm
from .receiver import avr_lines
from .rxcore import atomic_json, host, hostport, integer
from .sdrtx import Transmitter, serve

STATIC = Path(__file__).with_name('static') / 'tx'
FILES = {'/': ('index.html', 'text/html; charset=utf-8'), '/index.html': ('index.html', 'text/html; charset=utf-8'),
         '/app.js': ('app.js', 'text/javascript; charset=utf-8'), '/style.css': ('style.css', 'text/css; charset=utf-8')}
SECURITY = {'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
            'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; "
                                       "connect-src 'self'; frame-ancestors 'none'"}


def number(value, low, high, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f'{name} must be {low}..{high}')
    return float(value)


def settings(data):
    if not isinstance(data, dict):
        raise ValueError('Invalid settings')
    enabled = data.get('enabled', True)
    if not isinstance(enabled, bool):
        raise ValueError('Invalid enabled flag')
    return {'source_host': host(data.get('source_host', 'simulator')),
            'source_port': integer(data.get('source_port', 30002), 1, 65535),
            'amplitude': number(data.get('amplitude', 0.6), 0.01, 0.9, 'amplitude'),
            'noise': number(data.get('noise', 0.02), 0, 0.3, 'noise'),
            'offset': number(data.get('offset', 0), -50000, 50000, 'offset'),
            'enabled': enabled}


def default_settings(env=os.environ):
    _, name, port = hostport(env.get('ADSB_TX_SOURCE') or 'simulator:30002')
    return settings({'source_host': name, 'source_port': port,
                     'amplitude': float(env.get('ADSB_TX_AMPLITUDE') or 0.6),
                     'noise': float(env.get('ADSB_TX_NOISE') or 0.02)})


class State:
    def __init__(self, directory, defaults=None):
        self.path = Path(directory) / 'settings.json'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.changed = threading.Event()
        self.tx = Transmitter()
        self.source_connected = False
        self.error = ''
        self.last_frame = None
        self.settings = settings(json.loads(self.path.read_text()) if self.path.exists()
                                 else (defaults or default_settings()))
        self.apply(self.settings)

    def apply(self, config):
        config = settings(config)
        with self.lock:
            atomic_json(self.path, config)
            source_changed = (config['source_host'], config['source_port']) != \
                (self.settings['source_host'], self.settings['source_port'])
            self.settings = config
            self.tx.amplitude, self.tx.noise, self.tx.offset = config['amplitude'], config['noise'], config['offset']
            self.tx.enabled = config['enabled']
            if not config['enabled']:
                while not self.tx.frames.empty():
                    self.tx.frames.get_nowait()
        if source_changed:
            self.changed.set()
        return config

    def feed(self, stop=None):
        """Read AVR from the configured source; reconnect after a loss or a change of source."""
        stop = stop or threading.Event()
        while not stop.is_set():
            self.changed.clear()
            address = (self.settings['source_host'], self.settings['source_port'])
            try:
                with socket.create_connection(address, timeout=5) as sock:
                    sock.settimeout(1)
                    self.source_connected, self.error, pending = True, '', b''
                    while not stop.is_set() and not self.changed.is_set():
                        try:
                            data = sock.recv(65536)
                        except socket.timeout:
                            continue
                        if not data:
                            raise ConnectionError('AVR source closed the connection')
                        *lines, pending = (pending + data).split(b'\n')
                        pending = pending[-4096:]
                        for frame, _ in avr_lines(line.decode('ascii', errors='replace') for line in lines):
                            self.tx.ingest(frame)
                            self.last_frame = time.time()
            except OSError as exc:
                self.error = f'{address[0]}:{address[1]}: {exc}'
            finally:
                self.source_connected = False
            if not self.changed.is_set():
                stop.wait(2)

    def status(self):
        with self.lock:
            return {'enabled': self.settings['enabled'], 'client': self.tx.client,
                    'source': f"{self.settings['source_host']}:{self.settings['source_port']}",
                    'source_connected': self.source_connected, 'sample_rate': ppm.RATE,
                    'queue': self.tx.frames.qsize(), 'counts': dict(self.tx.counts),
                    'last_frame': self.last_frame, 'last_error': self.error}


state = None
TOKEN = os.environ.get('SDR_TX_TOKEN', '')


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def reply(self, status, value, mime='application/json'):
        body = json.dumps(value, ensure_ascii=False).encode() if mime == 'application/json' else value
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for key, value in SECURITY.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.route(False)

    def do_POST(self):
        self.route(True)

    def route(self, post):
        path = self.path.split('?')[0]
        if path == '/health' and not post:
            return self.reply(200, {'ok': True})
        if path in FILES and not post:
            name, mime = FILES[path]
            return self.reply(200, (STATIC / name).read_bytes(), mime)
        if not path.startswith('/api/'):
            return self.reply(404, {'error': 'Not found'})
        if not TOKEN or not hmac.compare_digest(self.headers.get('X-SDR-TX-Token', ''), TOKEN):
            return self.reply(401, {'error': '管理トークンが一致しません'})
        try:
            data = None
            if post:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 16384:
                    return self.reply(413, {'error': 'Request body size'})
                data = json.loads(self.rfile.read(length))
            if path == '/api/status' and not post:
                return self.reply(200, state.status())
            if path == '/api/config' and not post:
                return self.reply(200, state.settings)
            if path == '/api/config' and post:
                # Saving stops modulation, as on the NMEA送信模擬部; press 変調開始 afterwards.
                return self.reply(200, state.apply(dict(data, enabled=False)))
            if path == '/api/start' and post:
                state.apply(dict(state.settings, enabled=True))
                return self.reply(200, state.status())
            if path == '/api/stop' and post:
                state.apply(dict(state.settings, enabled=False))
                return self.reply(200, state.status())
            self.reply(404, {'error': 'Not found'})
        except (ValueError, KeyError, TypeError) as exc:
            self.reply(400, {'error': str(exc)})
        except OSError as exc:
            self.reply(503, {'error': str(exc)})


def main():
    global state
    if len(TOKEN) < 16:
        raise SystemExit('SDR_TX_TOKEN (ADSB_TX_TOKEN in adsb/.env) requires at least 16 characters. '
                         'Run python3 adsb/setup.py.')
    state = State(os.environ.get('ADSB_TX_DATA', '/data'))
    stop = threading.Event()
    threading.Thread(target=state.feed, args=(stop,), daemon=True).start()
    serve(state.tx, int(os.environ.get('ADSB_TX_RTLTCP_PORT', '1236')))
    web = ThreadingHTTPServer(('0.0.0.0', int(os.environ.get('ADSB_TX_WEB', '8080'))), Handler)

    def shutdown(*_):
        stop.set()
        threading.Thread(target=web.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        web.serve_forever()
    finally:
        web.server_close()


if __name__ == '__main__':
    main()
