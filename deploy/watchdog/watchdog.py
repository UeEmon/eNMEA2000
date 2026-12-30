"""eNMEA2000 watchdog: restarts containers that are running but unhealthy, and records what happened.

Docker's restart policy (restart: unless-stopped) only restarts a container whose process exited. A container
that is still running but no longer answers its healthcheck stays "unhealthy" forever. This service watches the
containers of the eNMEA2000 Compose projects and restarts those, with a growing delay between restarts and a
limit per hour; past the limit it stops trying and reports the container as given up until it is healthy again.

Only the standard library is used. Docker is reached through its Unix socket (read the containers, restart one).

Environment:
  WATCHDOG_PROJECTS        Compose projects to watch (comma-separated)
  WATCHDOG_INTERVAL        seconds between checks (10)
  WATCHDOG_MAX_RESTARTS    restarts allowed per container within WATCHDOG_WINDOW (3)
  WATCHDOG_WINDOW          seconds (3600)
  WATCHDOG_BACKOFF         seconds before the second restart; doubled for each later one (60)
  WATCHDOG_NOTIFY_URL      optional webhook; gets {"text": "..."} (Slack-compatible) for restarts and give-ups
  WATCHDOG_DATA            directory for events.jsonl (/data)
  WATCHDOG_PORT            status API port (8099): GET /health, GET /status
  WATCHDOG_STATS_INTERVAL  seconds between resource readings (CPU, memory, network) of each container (30)

GET /status also lists every container (the watchdog included) with its resource use and the free space of the
disk that holds the Docker volumes, for the main app's system screen.
"""
from __future__ import annotations

import http.client
import http.server
import json
import os
import shutil
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PROJECTS = 'nmea-observatory,enmea-adsb,enmea-ais,enmea-ops'
MAX_EVENTS = 1000


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float = 30):
        super().__init__('localhost', timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class Docker:
    """The two calls the watchdog needs from the Docker Engine API."""

    def __init__(self, socket_path: str = '/var/run/docker.sock'):
        self.socket_path = socket_path

    def _call(self, method: str, path: str, timeout: float = 30):
        conn = UnixHTTPConnection(self.socket_path, timeout)
        try:
            conn.request(method, path)
            resp = conn.getresponse()
            body = resp.read()
            if resp.status >= 300:
                raise RuntimeError(f'docker {method} {path}: HTTP {resp.status} {body[:200]!r}')
            return json.loads(body) if body else None
        finally:
            conn.close()

    def containers(self, projects: list[str]) -> list[dict]:
        found = {}
        for project in projects:
            filters = json.dumps({'label': [f'com.docker.compose.project={project}']})
            for c in self._call('GET', '/containers/json?all=1&filters=' + urllib.parse.quote(filters)):
                found[c['Id']] = c
        return list(found.values())

    def stats(self, container_id: str) -> dict:
        return self._call('GET', f'/containers/{container_id}/stats?stream=false', timeout=20)

    def restart(self, container_id: str, timeout_s: int = 20):
        self._call('POST', f'/containers/{container_id}/restart?t={timeout_s}', timeout=timeout_s + 30)


def health_of(container: dict) -> str:
    """'healthy', 'unhealthy', 'starting' or 'none' (no healthcheck), from the list call's Status text."""
    status = container.get('Status', '')
    if container.get('State') != 'running':
        return 'none'
    for word in ('unhealthy', 'healthy', 'health: starting'):
        if f'({word})' in status:
            return 'starting' if word == 'health: starting' else word
    return 'none'


def usage_of(stats: dict) -> dict:
    """CPU % (of one core = 100), memory and network bytes from one Docker stats reading."""
    cpu, pre = stats.get('cpu_stats') or {}, stats.get('precpu_stats') or {}
    cpu_delta = (cpu.get('cpu_usage') or {}).get('total_usage', 0) - (pre.get('cpu_usage') or {}).get('total_usage', 0)
    system_delta = cpu.get('system_cpu_usage', 0) - pre.get('system_cpu_usage', 0)
    cores = cpu.get('online_cpus') or len((cpu.get('cpu_usage') or {}).get('percpu_usage') or []) or 1
    memory = stats.get('memory_stats') or {}
    cache = (memory.get('stats') or {}).get('inactive_file', 0)
    networks = (stats.get('networks') or {}).values()
    return {'cpu_percent': round(cpu_delta / system_delta * cores * 100, 1) if system_delta > 0 and cpu_delta >= 0 else 0.0,
            'memory_bytes': max(0, memory.get('usage', 0) - cache), 'memory_limit': memory.get('limit'),
            'net_rx_bytes': sum(n.get('rx_bytes', 0) for n in networks),
            'net_tx_bytes': sum(n.get('tx_bytes', 0) for n in networks), 'read_at': utcnow()}


def name_of(container: dict) -> str:
    labels = container.get('Labels') or {}
    project, service = labels.get('com.docker.compose.project'), labels.get('com.docker.compose.service')
    if project and service:
        return f'{project}/{service}'
    names = container.get('Names') or ['?']
    return names[0].lstrip('/')


class Watchdog:
    def __init__(self, docker, projects, max_restarts=3, window_s=3600.0, backoff_s=60.0,
                 notify=None, events_path: Path | None = None, clock=time.monotonic):
        self.docker, self.projects = docker, projects
        self.max_restarts, self.window_s, self.backoff_s = max_restarts, window_s, backoff_s
        self.notify, self.events_path, self.clock = notify, events_path, clock
        self.restarts: dict[str, deque] = {}      # container name -> monotonic times of our restarts
        self.given_up: set[str] = set()
        self.events: deque = deque(maxlen=MAX_EVENTS)
        self.snapshot: list[dict] = []
        self.usage: dict[str, dict] = {}            # container name -> latest usage_of reading
        self.disk_path: Path | None = events_path.parent if events_path else None
        self.last_check: str | None = None
        self.last_error: str | None = None
        self.lock = threading.Lock()
        if events_path and events_path.exists():
            for line in events_path.read_text(encoding='utf-8').splitlines()[-MAX_EVENTS:]:
                try:
                    self.events.append(json.loads(line))
                except ValueError:
                    pass

    def record(self, kind: str, container: str, message: str):
        event = {'time': utcnow(), 'kind': kind, 'container': container, 'message': message}
        with self.lock:
            self.events.append(event)
        print(f'[watchdog] {kind} {container}: {message}', file=sys.stderr, flush=True)
        if self.events_path:
            try:
                self.events_path.parent.mkdir(parents=True, exist_ok=True)
                with self.events_path.open('a', encoding='utf-8') as f:
                    f.write(json.dumps(event, ensure_ascii=False) + '\n')
                if self.events_path.stat().st_size > 2_000_000:        # keep the file small
                    lines = self.events_path.read_text(encoding='utf-8').splitlines()[-MAX_EVENTS:]
                    self.events_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            except OSError as e:
                print(f'[watchdog] cannot write {self.events_path}: {e}', file=sys.stderr, flush=True)
        if self.notify and kind in ('restarted', 'gave_up', 'recovered', 'restart_failed'):
            self.notify(f'eNMEA2000 {container}: {message}')

    def next_allowed(self, name: str) -> float:
        """Monotonic time from which another restart of this container is allowed."""
        times = self.restarts.get(name)
        if not times:
            return 0.0
        return times[-1] + self.backoff_s * (2 ** (len(times) - 1))

    def check(self):
        try:
            containers = self.docker.containers(self.projects)
        except Exception as e:                      # Docker not reachable: report, try again next time
            self.last_error = str(e)
            return
        self.last_error = None
        now = self.clock()
        snapshot = []
        for c in containers:
            name, health = name_of(c), health_of(c)
            entry = {'name': name, 'id': c['Id'][:12], 'state': c.get('State'), 'health': health,
                     'status': c.get('Status'), 'image': c.get('Image'), 'created': c.get('Created')}
            if (c.get('Labels') or {}).get('com.docker.compose.service') == 'watchdog':
                snapshot.append({**entry, 'restarts_in_window': 0, 'given_up': False})
                continue                                # never restart ourselves
            times = self.restarts.setdefault(name, deque())
            while times and now - times[0] > self.window_s:
                times.popleft()
            if health == 'healthy' and name in self.given_up:
                self.given_up.discard(name)
                self.record('recovered', name, '正常に戻りました')
            if health == 'unhealthy' and name not in self.given_up:
                if len(times) >= self.max_restarts:
                    self.given_up.add(name)
                    self.record('gave_up', name,
                                f'{self.window_s / 60:.0f}分間に{self.max_restarts}回再起動しても回復しないため、'
                                '自動再起動を止めました。手動で確認してください')
                elif now >= self.next_allowed(name):
                    try:
                        self.docker.restart(c['Id'])
                        times.append(now)
                        self.record('restarted', name, f'応答がない（unhealthy）ため再起動しました（{len(times)}回目）')
                    except Exception as e:
                        times.append(now)                 # also back off after a failed attempt
                        self.record('restart_failed', name, f'再起動に失敗しました: {e}')
            snapshot.append({**entry, 'restarts_in_window': len(times), 'given_up': name in self.given_up})
        with self.lock:
            self.snapshot = sorted(snapshot, key=lambda s: s['name'])
            self.last_check = utcnow()

    def read_usage(self):
        """One resource reading of every running container in the last snapshot (slow: about 1 s each)."""
        with self.lock:
            running = [(c['name'], c['id']) for c in self.snapshot if c['state'] == 'running']
        usage = {}
        for name, container_id in running:
            try:
                usage[name] = usage_of(self.docker.stats(container_id))
            except Exception as e:
                print(f'[watchdog] stats {name}: {e}', file=sys.stderr, flush=True)
        with self.lock:
            self.usage = usage

    def disk(self) -> dict | None:
        if not self.disk_path or not self.disk_path.exists():
            return None
        total, used, free = shutil.disk_usage(self.disk_path)
        return {'total_bytes': total, 'used_bytes': used, 'free_bytes': free}

    def status(self) -> dict:
        disk = self.disk()
        with self.lock:
            containers = [{**c, 'usage': self.usage.get(c['name'])} for c in self.snapshot]
            return {'last_check': self.last_check, 'docker_error': self.last_error, 'projects': self.projects,
                    'limits': {'max_restarts': self.max_restarts, 'window_s': self.window_s,
                               'backoff_s': self.backoff_s},
                    'containers': containers, 'disk': disk, 'events': list(self.events)[-200:]}


def webhook(url: str):
    def send(text: str):
        def post():
            try:
                req = urllib.request.Request(url, data=json.dumps({'text': text}).encode(),
                                             headers={'Content-Type': 'application/json'})
                urllib.request.urlopen(req, timeout=10).close()
            except Exception as e:
                print(f'[watchdog] notify failed: {e}', file=sys.stderr, flush=True)
        threading.Thread(target=post, daemon=True).start()
    return send


def serve(dog: Watchdog, port: int):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/health':
                body, code = {'ok': True}, 200
            elif self.path == '/status':
                body, code = dog.status(), 200
            else:
                body, code = {'error': 'not found'}, 404
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('0.0.0.0', port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    projects = [p.strip() for p in os.getenv('WATCHDOG_PROJECTS', DEFAULT_PROJECTS).split(',') if p.strip()]
    notify_url = os.getenv('WATCHDOG_NOTIFY_URL', '').strip()
    dog = Watchdog(Docker(os.getenv('DOCKER_SOCKET', '/var/run/docker.sock')), projects,
                   max_restarts=int(os.getenv('WATCHDOG_MAX_RESTARTS', '3')),
                   window_s=float(os.getenv('WATCHDOG_WINDOW', '3600')),
                   backoff_s=float(os.getenv('WATCHDOG_BACKOFF', '60')),
                   notify=webhook(notify_url) if notify_url else None,
                   events_path=Path(os.getenv('WATCHDOG_DATA', '/data')) / 'events.jsonl')
    serve(dog, int(os.getenv('WATCHDOG_PORT', '8099')))
    stats_interval = float(os.getenv('WATCHDOG_STATS_INTERVAL', '30'))

    def read_usage_forever():
        while True:
            dog.read_usage()
            time.sleep(stats_interval)
    threading.Thread(target=read_usage_forever, daemon=True).start()
    interval = float(os.getenv('WATCHDOG_INTERVAL', '10'))
    dog.record('started', 'watchdog', f'監視を開始しました（対象: {", ".join(projects)}）')
    while True:
        dog.check()
        time.sleep(interval)


if __name__ == '__main__':
    main()
