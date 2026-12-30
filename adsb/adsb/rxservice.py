"""ADS-B受信部 HTTP services, one module for two containers (SDR_ROLE):

  receiver  internal API on 8001 that owns the decoder process (no token; not published)
  router    authenticated API on 8002 behind receiver-web (X-SDR-Token = ADSB_RECEIVER_TOKEN),
            UDP 10116 for the decoder's frames

    SDR_ROLE=router SDR_TOKEN=... python -m adsb.rxservice
"""
from __future__ import annotations

import hmac
import json
import os
import signal
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .rxcore import ROUTER_UDP, Engine, Router, validate

ROLE = os.environ.get('SDR_ROLE', 'router')
TOKEN = os.environ.get('SDR_TOKEN', '')
AGENT = os.environ.get('ADSB_RECEIVER_AGENT', 'http://receiver:8001')
IQ_ROOT = os.environ.get('ADSB_IQ', '/iq')
router = None
engine = None
control_lock = threading.RLock()


def agent(path, data=None):
    request = urllib.request.Request(AGENT + path,
        data=None if data is None else json.dumps(data).encode(),
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def iq_files():
    root = Path(IQ_ROOT)
    return sorted(p.name for p in root.iterdir() if p.is_file() and not p.is_symlink() and not p.name.startswith('.'))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def reply(self, status, value, content_type='application/json'):
        body = json.dumps(value, ensure_ascii=False).encode() if content_type == 'application/json' else value
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.handle_request(False)

    def do_POST(self):
        self.handle_request(True)

    def handle_request(self, post):
        path = self.path.split('?')[0]
        if path == '/health' and not post:
            return self.reply(200, {'ok': True})
        if ROLE == 'router' and (not TOKEN or not hmac.compare_digest(self.headers.get('X-SDR-Token', ''), TOKEN)):
            return self.reply(401, {'error': '管理トークンが一致しません'})
        try:
            data = None
            if post:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 32768:
                    return self.reply(413, {'error': 'Request body size'})
                data = json.loads(self.rfile.read(length))
            if ROLE == 'receiver':
                return self.receiver_api(path, post, data)
            return self.router_api(path, post, data)
        except urllib.error.HTTPError as exc:
            self.reply(502, {'error': exc.read(4096).decode(errors='replace')})
        except (ValueError, KeyError, TypeError) as exc:
            self.reply(400, {'error': str(exc)})
        except FileNotFoundError:
            self.reply(404, {'error': 'File not found'})
        except (OSError, RuntimeError) as exc:
            self.reply(503, {'error': str(exc)})

    def receiver_api(self, path, post, data):
        if path == '/status' and not post:
            return self.reply(200, engine.status())
        if path == '/files' and not post:
            return self.reply(200, iq_files())
        if path == '/start' and post:
            engine.start(validate(data))
            return self.reply(200, engine.status())
        if path == '/stop' and post:
            engine.stop()
            return self.reply(200, engine.status())
        self.reply(404, {'error': 'Not found'})

    def router_api(self, path, post, data):
        if path == '/api/status' and not post:
            status = router.status()
            try:
                status['receiver'] = agent('/status')
            except (OSError, ValueError):
                status['receiver'] = {'state': 'unreachable'}
            return self.reply(200, status)
        if path == '/api/config' and not post:
            return self.reply(200, router.config)
        if path == '/api/files' and not post:
            return self.reply(200, agent('/files'))
        if path == '/api/logs' and not post:
            return self.reply(200, [n for n in router.log_names() if (router.directory / n).exists()])
        if path.startswith('/api/logs/') and not post:
            name = path[len('/api/logs/'):]
            if name not in router.log_names():
                return self.reply(404, {'error': 'Not found'})
            with router.lock:
                router.handler.flush()
                content = (router.directory / name).read_bytes()
            return self.reply(200, content, 'text/plain; charset=utf-8')
        with control_lock:
            if path == '/api/config' and post:
                # Saving stops reception, as on the NMEA受信部; press 受信開始 afterwards.
                config = validate(dict(data, running=False))
                agent('/stop', {})
                router.configure(config)
                return self.reply(200, config)
            if path in ('/api/start', '/api/reconnect') and post:
                result = agent('/start', router.config)
                router.set_running(True)
                return self.reply(200, result)
            if path == '/api/stop' and post:
                result = agent('/stop', {})
                router.set_running(False)
                return self.reply(200, result)
        self.reply(404, {'error': 'Not found'})


KEEP_RUNNING_INTERVAL = float(os.environ.get('SDR_KEEP_RUNNING_INTERVAL', '10'))


def ensure_running():
    """Start reception again when it should run but the receiver container came back stopped
    (after a restart of the receiver, the router or the whole host). Returns True when it started it."""
    with control_lock:
        if not router.config['running']:
            return False
        if agent('/status').get('state') != 'stopped':
            return False
        agent('/start', router.config)
        return True


def keep_running():
    """Reception that was running keeps running: checked at start and then every KEEP_RUNNING_INTERVAL s."""
    while True:
        try:
            if ensure_running():
                print('reception started again after a restart', flush=True)
        except (OSError, ValueError):
            pass                                   # receiver not answering yet: try again
        time.sleep(KEEP_RUNNING_INTERVAL)


def receive():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(('0.0.0.0', ROUTER_UDP))
        while True:
            packet, _ = sock.recvfrom(65535)
            router.ingest(packet)


def main():
    global router, engine
    if ROLE == 'receiver':
        engine = Engine(IQ_ROOT)
    else:
        if len(TOKEN) < 16:
            raise SystemExit('SDR_TOKEN (ADSB_RECEIVER_TOKEN in adsb/.env) requires at least 16 characters. '
                             'Run python3 adsb/setup.py.')
        router = Router(os.environ.get('SDR_DATA', '/data'))
        threading.Thread(target=receive, daemon=True).start()
        threading.Thread(target=keep_running, daemon=True).start()
    server = ThreadingHTTPServer(('0.0.0.0', 8001 if ROLE == 'receiver' else 8002), Handler)

    def shutdown(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if engine:
            engine.stop()
        else:
            router.close()


if __name__ == '__main__':
    main()
