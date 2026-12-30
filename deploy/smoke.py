"""End-to-end and recovery check of the production layout (run on the host after deploy/production.sh).

1. An aircraft sent like SIN-ORCAS ($PADSB to TCP 30010) comes out of the main app's raw output (TCP 10120).
2. A container whose process hangs (SIGSTOP, still running) is restarted by the watchdog and becomes healthy again.
3. After a restart of the ADS-B receiver container, reception starts again by itself and the aircraft flows again.

    python3 deploy/smoke.py [--skip-recovery]
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import ssl
from pathlib import Path
import urllib.error
import urllib.request

ICAO = 'B0AC99'


def padsb(lat: float) -> bytes:
    body = f'PADSB,{ICAO},SMOKE01,{lat:.6f},139.900000,3000,180.0,90.0,0,1'
    check = 0
    for c in body:
        check ^= ord(c)
    return f'${body}*{check:02X}\r\n'.encode()


class Feeder(threading.Thread):
    """Sends the aircraft once a second, reconnecting as SIN-ORCAS does."""

    def __init__(self, port: int):
        super().__init__(daemon=True)
        self.port, self.stop = port, threading.Event()

    def run(self):
        lat = 35.0
        while not self.stop.is_set():
            try:
                with socket.create_connection(('127.0.0.1', self.port), 5) as s:
                    while not self.stop.is_set():
                        lat += 0.0005
                        s.sendall(padsb(lat))
                        time.sleep(1)
            except OSError:
                time.sleep(2)


def wait_raw(port: int, timeout: float) -> str:
    """The first $PADSB line of our aircraft on the raw output."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(('127.0.0.1', port), 5) as s:
                s.settimeout(2)
                pending = b''
                while time.monotonic() < deadline:
                    try:
                        data = s.recv(65536)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    *lines, pending = (pending + data).split(b'\n')
                    for line in lines:
                        if line.startswith(b'$PADSB,' + ICAO.encode()):
                            return line.decode().strip()
        except OSError:
            time.sleep(1)
    raise AssertionError(f'no $PADSB of {ICAO} on TCP {port} within {timeout:.0f} s')


HANG = ("import os, signal, sys\n"
        "for p in os.listdir('/proc'):\n"
        "    if p.isdigit() and int(p) not in (1, os.getpid()):\n"
        "        try: cmd = open(f'/proc/{p}/cmdline', 'rb').read()\n"
        "        except OSError: continue\n"
        "        if sys.argv[1].encode() in cmd and b'import os, signal' not in cmd: os.kill(int(p), signal.SIGSTOP)\n")


def hang(container: str, process: str):
    """Freeze the service process: the container keeps running, but the healthcheck gets no answer."""
    docker('exec', container, 'python', '-c', HANG, process)


def docker(*args: str) -> str:
    return subprocess.run(['docker', *args], check=True, capture_output=True, text=True).stdout.strip()


def health(container: str) -> str:
    return docker('inspect', '-f', '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}', container)


def watchdog_events(port: int) -> list[dict]:
    return json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/status', timeout=5))['events']


IDENTIFIED = """
import os
from app.store import Store
rows = Store(os.environ['DATABASE_URL']).recent(limit=1, icao='B0AC99')
print(rows[0]['source'], 'simulated' if rows[0].get('simulated') else 'real') if rows else print('none')
"""


SYSTEM = """
import json, os, urllib.request
login = urllib.request.Request('http://127.0.0.1/api/login', data=json.dumps({'token': os.environ['APP_TOKEN']}).encode(),
                               headers={'Content-Type': 'application/json'})
with urllib.request.urlopen(login, timeout=10) as resp:      # Secure-only cookie behind HTTPS: pass it back by hand
    cookie = resp.headers.get('Set-Cookie', '').split(';', 1)[0]
req = urllib.request.Request('http://127.0.0.1/api/system', headers={'Cookie': cookie})
print(urllib.request.urlopen(req, timeout=10).read().decode())
"""


def system_status() -> dict:
    """What the system screen (/system) gets from the main app, which reads the watchdog over enmea-ops-link."""
    app = docker('ps', '-q', '--filter', 'label=com.docker.compose.project=nmea-observatory',
                 '--filter', 'label=com.docker.compose.service=app')
    for _ in range(30):                       # the main app asks the watchdog every 10 s
        out = json.loads(subprocess.run(['docker', 'exec', '-i', app, 'python', '-'], input=SYSTEM, text=True,
                                        capture_output=True, check=True).stdout)
        if out['watchdog']['containers']:
            return out
        time.sleep(2)
    return out


def check_https(port: int, root: Path) -> str:
    """The screen over HTTPS, trusted through the exported root certificate; the session cookie is Secure-only."""
    ctx = ssl.create_default_context(cafile=str(root))
    base = f'https://localhost:{port}'
    with urllib.request.urlopen(base + '/health', context=ctx, timeout=10) as resp:
        assert resp.status == 200 and 'max-age' in resp.headers.get('Strict-Transport-Security', '')
    token = next(line.split('=', 1)[1].strip() for line in (Path(__file__).resolve().parents[1] / '.env').read_text().splitlines()
                 if line.startswith('APP_TOKEN='))
    req = urllib.request.Request(base + '/api/login', data=json.dumps({'token': token}).encode(),
                                 headers={'Content-Type': 'application/json', 'Origin': base})
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:
            cookie = resp.headers.get('Set-Cookie', '')
        assert 'Secure' in cookie and 'HttpOnly' in cookie, cookie
        return f'{base} で証明書を検証して接続、ログインのCookieはSecure'
    except urllib.error.HTTPError as e:      # TOKEN_LOGIN=off: the setup token is refused, HTTPS itself works
        assert e.code == 401, e
        return f'{base} で証明書を検証して接続（アクセストークンでのログインは停止中）'


KEPT = """
import json, os, sys
from app.store import Store
since, until = sys.argv[1], sys.argv[2]
rows = Store(os.environ['DATABASE_URL']).recent(limit=2000, icao='B0AC99')
inside = [r for r in rows if since <= r['received_at'] <= until]
print(json.dumps({'inside': len(inside), 'late': sum(1 for r in inside if r.get('late')),
                  'arrived_after': all(r.get('arrived_at', '') > until for r in inside)}))
"""


def wait_kept(app: str, since: float, until: float) -> int:
    """Rows of the test aircraft whose site receive time falls inside the outage: kept, stamped, marked late."""
    from datetime import datetime, timezone
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    out = {}
    for _ in range(60):
        out = json.loads(subprocess.run(['docker', 'exec', '-i', app, 'python', '-', iso(since), iso(until)], input=KEPT,
                                        text=True, capture_output=True, check=True).stdout)
        if out['inside'] >= (until - since) * 0.8:
            break
        time.sleep(2)
    assert out['inside'] >= (until - since) * 0.8 and out['late'] == out['inside'] and out['arrived_after'], out
    return out['inside']


def identified_source() -> str:
    """The source the main app stored for the test aircraft (rx:<receiver id> once the receiver introduced itself)."""
    app = docker('ps', '-q', '--filter', 'label=com.docker.compose.project=nmea-observatory',
                 '--filter', 'label=com.docker.compose.service=app')
    return subprocess.run(['docker', 'exec', '-i', app, 'python', '-'], input=IDENTIFIED, text=True,
                          capture_output=True, check=True).stdout.strip()


def wait_for(what: str, predicate, timeout: float):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except Exception:
            pass
        time.sleep(2)
    raise AssertionError(f'timed out: {what}')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--external-port', type=int, default=30010)
    p.add_argument('--raw-port', type=int, default=10120)
    p.add_argument('--watchdog-port', type=int, default=8099)
    p.add_argument('--https-port', type=int, default=int(os.getenv('HTTPS_PORT', '443')))
    p.add_argument('--skip-recovery', action='store_true')
    p.add_argument('--outage', type=int, default=60, help='seconds the main app is stopped in step 4')
    args = p.parse_args()

    feeder = Feeder(args.external_port)
    feeder.start()
    print('1. SIN-ORCASのA/C → 30010 → ADS-B模擬経路 → 本体 → 10120:', wait_raw(args.raw_port, 120), flush=True)
    source = identified_source()
    assert source.startswith('rx:') and source.endswith(' simulated'), f'ADS-B模擬経路が模擬の受信部として名乗っていません: {source}'
    print(f'   本体は受信部 {source.split()[0]}（模擬）として受け付けました', flush=True)
    system = system_status()
    names = {c['name'] for c in system['watchdog']['containers']}
    assert not system['watchdog']['error'] and 'nmea-observatory/app' in names, f'システム管理画面が監視役を読めません: {system["watchdog"]}'
    print(f"   システム管理画面: コンテナ {len(names)} 件、DB {system['db']['bytes']:,} バイト", flush=True)
    root = Path(__file__).resolve().parent / 'https-root.crt'
    if root.exists():
        print('   HTTPS:', check_https(args.https_port, root), flush=True)
    if args.skip_recovery:
        return

    router = docker('ps', '-q', '--filter', 'label=com.docker.compose.project=enmea-adsb',
                    '--filter', 'label=com.docker.compose.service=receiver-router')
    restarted = lambda: len([e for e in watchdog_events(args.watchdog_port)
                             if e['kind'] == 'restarted' and e['container'] == 'enmea-adsb/receiver-router'])
    before = restarted()
    hang(router, 'adsb.rxservice')
    print('2. ADS-B受信部（receiver-router）のプロセスを止めて（SIGSTOP）応答しない状態にしました。監視役の再起動を待ちます…',
          flush=True)
    wait_for('watchdog restart', lambda: restarted() > before, 240)
    wait_for('healthy again', lambda: health(router) == 'healthy', 120)
    print('   監視役が再起動し、healthy に戻りました', flush=True)

    receiver = docker('ps', '-q', '--filter', 'label=com.docker.compose.project=enmea-adsb',
                      '--filter', 'label=com.docker.compose.service=receiver')
    docker('restart', receiver)
    print('3. ADS-B受信部（receiver）を再起動しました。受信の自動再開を待ちます…', flush=True)
    time.sleep(5)
    print('   受信再開:', wait_raw(args.raw_port, 120), flush=True)

    app = docker('ps', '-q', '--filter', 'label=com.docker.compose.project=nmea-observatory',
                 '--filter', 'label=com.docker.compose.service=app')
    docker('stop', app)
    down_at = time.time()                       # stopped (docker stop waits for the graceful shutdown)
    print(f'4. 本体を{args.outage}秒止めて回線断を再現しました（受信部はその間の受信データを溜めます）…', flush=True)
    time.sleep(args.outage)
    up_at = time.time()
    docker('start', app)
    wait_for('main app healthy', lambda: health(app) == 'healthy', 180)
    # Lines older than RELAY_MAX_AGE (30 s) when they arrive count as late; the last 30 s before the restart may not.
    kept = wait_kept(app, down_at + 2, up_at - 30)
    print(f'   回線断の間の受信 {kept} 件が現地の受信時刻で保存され、10120には出していません', flush=True)
    feeder.stop.set()
    print('OK')


if __name__ == '__main__':
    try:
        main()
    except (AssertionError, subprocess.CalledProcessError) as e:
        print(f'FAILED: {e}', file=sys.stderr)
        sys.exit(1)
