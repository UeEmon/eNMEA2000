"""ADS-B受信部: settings, the decoder process and $PADSB / AVR forwarding.

The same split as the NMEA受信部 (ais/receiver):
  receiver         runs the decoder (python -m adsb.receiver) on the configured SDR input and hands every
                   CRC-valid frame to the router as an AVR line over UDP 10116
  receiver-router  tracks aircraft, sends $PADSB and AVR to the configured destinations, keeps the
                   received-frame log and serves the authenticated API
  receiver-web     the settings page (nginx)
"""
from __future__ import annotations

import collections
import json
import logging
import logging.handlers
import os
import queue
import re
import select
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from .receiver import Receiver, avr_lines

INPUT_KINDS = ('rtltcp', 'avr', 'usb', 'file')
FORMATS = ('padsb', 'avr')
MAX_DESTINATIONS = 16
ROUTER_UDP = 10116


def host(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:\-]{1,253}', value) or value.startswith('-'):
        raise ValueError('Invalid host')
    return value


def integer(value, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f'Expected integer {low}..{high}')
    return value


def hostport(value):
    """'host:port' (also 'tcp://host:port') -> (protocol, host, port)."""
    protocol, sep, rest = value.strip().partition('://')
    if not sep:
        protocol, rest = 'tcp', value.strip()
    name, _, port = rest.rpartition(':')
    if protocol not in ('tcp', 'udp') or not port.isdigit():
        raise ValueError(f'Expected tcp://host:port or udp://host:port: {value}')
    return protocol, host(name), integer(int(port), 1, 65535)


def validate(config):
    c = json.loads(json.dumps(config))
    inp = c.get('input')
    if not isinstance(inp, dict) or inp.get('kind') not in INPUT_KINDS:
        raise ValueError('Invalid input kind')
    inp['host'] = host(inp.get('host', 'tx'))
    inp['port'] = integer(inp.get('port', 1236), 1, 65535)
    gain = inp.get('gain', 'auto')
    if gain != 'auto':
        if isinstance(gain, bool) or not isinstance(gain, (float, int)) or not 0 <= gain <= 50:
            raise ValueError('Gain must be auto or 0..50')
    inp['gain'] = gain
    serial = inp.get('serial', '')
    if not isinstance(serial, str) or not re.fullmatch(r'[A-Za-z0-9_-]{0,64}', serial):
        raise ValueError('Invalid USB serial')
    inp['serial'] = serial
    name = inp.get('file', '')
    if not isinstance(name, str) or (name and (Path(name).name != name or name in ('.', '..') or len(name) > 200)):
        raise ValueError('Select a file directly under /iq')
    inp['file'] = name
    destinations = c.get('destinations')
    if not isinstance(destinations, list) or len(destinations) > MAX_DESTINATIONS:
        raise ValueError(f'Maximum {MAX_DESTINATIONS} destinations')
    seen = set()
    for d in destinations:
        if not isinstance(d, dict):
            raise ValueError('Invalid destination')
        d['host'] = host(d.get('host'))
        d['port'] = integer(d.get('port'), 1, 65535)
        d.setdefault('format', 'padsb')
        if d.get('protocol') not in ('tcp', 'udp') or not isinstance(d.get('enabled'), bool) \
                or d['format'] not in FORMATS:
            raise ValueError('Invalid destination')
        key = (d['format'], d['protocol'], d['host'], d['port'])
        if key in seen:
            raise ValueError('Duplicate destination')
        seen.add(key)
    c['log_mb'] = integer(c.get('log_mb', 100), 1, 1000)
    running = c.get('running', True)
    if not isinstance(running, bool):
        raise ValueError('Invalid running flag')
    c['running'] = running
    return c


def default_config(env=os.environ):
    """First start only (no saved settings): the Compose variables of the earlier single-container receiver."""
    kind = 'avr' if env.get('ADSB_INPUT', '--rtltcp') == '--avr-tcp' else 'rtltcp'
    _, src_host, src_port = hostport(env.get('ADSB_SOURCE') or 'tx:1236')
    destinations = []
    for item in filter(None, (v.strip() for v in (env.get('ADSB_OUTPUTS') or
                                                  env.get('ENMEA_TARGET') or 'host.docker.internal:10111').split(','))):
        protocol, name, port = hostport(item)
        destinations.append({'enabled': True, 'protocol': protocol, 'host': name, 'port': port, 'format': 'padsb'})
    protocol, name, port = hostport(env.get('ENMEA_AVR_TARGET') or 'host.docker.internal:10115')
    destinations.append({'enabled': True, 'protocol': protocol, 'host': name, 'port': port, 'format': 'avr'})
    return validate({'input': {'kind': kind, 'host': src_host, 'port': src_port},
                     'destinations': destinations[:MAX_DESTINATIONS], 'log_mb': 100, 'running': True})


def atomic_json(path, value):
    path = Path(path)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(path)


def command(config, iq_root='/iq', router=None):
    """The decoder process for the configured input; frames go to the router as AVR over UDP."""
    inp = validate(config)['input']
    router = router or os.environ.get('ADSB_ROUTER', f'receiver-router:{ROUTER_UDP}')
    args = [sys.executable, '-m', 'adsb.receiver']
    kind = inp['kind']
    if kind == 'rtltcp':
        args += ['--rtltcp', f"{inp['host']}:{inp['port']}"]
    elif kind == 'avr':
        args += ['--avr-tcp', f"{inp['host']}:{inp['port']}"]
    elif kind == 'usb':
        gain = inp['gain']
        args += ['--rtlsdr', inp['serial'] or '0', '--gain', '0' if gain == 'auto' else str(gain)]
    else:
        root = Path(iq_root).resolve()
        path = (root / inp['file']).resolve()
        if path.parent != root or not path.is_file() or not inp['file']:
            raise ValueError('IQ file not found under /iq')
        args += ['--iq', str(path)]
    return args + ['--avr-forward', f'udp://{router}', '--quiet']


class Engine:
    """Owns the decoder subprocess (no shell, no Docker socket)."""

    def __init__(self, iq_root='/iq', router=None):
        self.iq_root, self.router = iq_root, router
        self.lock = threading.RLock()
        self.process = None
        self.worker = None
        self.stop_event = threading.Event()
        self.state = 'stopped'
        self.exit_code = None
        self.restarts = 0
        self.messages = collections.deque(maxlen=100)

    def start(self, config):
        args = command(config, self.iq_root, self.router)
        with self.lock:
            self.stop()
            self.stop_event.clear()
            self.state = 'starting'
            self.worker = threading.Thread(target=self.run, args=(args, config['input']['kind'] == 'file'),
                                           daemon=True)
            self.worker.start()

    def run(self, args, replay):
        while not self.stop_event.is_set():
            try:
                self.process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                self.state = 'running'
                while True:
                    line = self.process.stderr.readline(4096)
                    if not line:
                        break
                    self.messages.append(line.decode(errors='replace').rstrip())
                self.exit_code = self.process.wait()
                self.process.stderr.close()
                if replay:
                    self.state = 'finished' if self.exit_code == 0 else 'error'
                    break
            except OSError as exc:
                self.messages.append(str(exc))
            if self.stop_event.is_set():
                break
            self.state = 'retrying'
            self.restarts += 1
            if self.stop_event.wait(3):
                break

    def stop(self):
        with self.lock:
            self.stop_event.set()
            for _ in range(60):
                proc = self.process
                if proc and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(1)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                if not self.worker or not self.worker.is_alive():
                    break
                self.worker.join(.1)
            if self.worker and self.worker.is_alive():
                raise RuntimeError('Receiver did not stop')
            self.state = 'stopped'

    def status(self):
        return {'state': self.state, 'exit_code': self.exit_code, 'restarts': self.restarts,
                'diagnostics': list(self.messages),
                'note': 'running is process status, not proof of RF reception'}


def hello_line(host, port, env=None, flags=''):
    """The introduction ($PENMR,id,token) for a TCP destination listed in RECEIVER_HELLO_TARGETS, else None.

    The main app knows the receiver by this ID (app.receivers). The token stays in the environment: it is never
    saved in the settings, shown on the page or sent to the other destinations (iPads etc.).
    """
    env = os.environ if env is None else env
    receiver_id, token = env.get('RECEIVER_ID', '').strip(), env.get('RECEIVER_TOKEN', '').strip()
    targets = {t.strip().lower() for t in env.get('RECEIVER_HELLO_TARGETS', '').split(',') if t.strip()}
    if not receiver_id or not token or f'{host}:{port}'.lower() not in targets:
        return None
    body = f'PENMR,{receiver_id},{token}' + (f',{flags}' if flags else '')
    check = 0
    for c in body:
        check ^= ord(c)
    return f'${body}*{check:02X}\r\n'.encode()


# The main app acknowledges lines ($PENMA,<count>); unacknowledged lines are sent again after reconnecting.
ACK_TIMEOUT = float(os.getenv('RECEIVER_ACK_TIMEOUT', '40'))
ACK_WINDOW = int(os.getenv('RECEIVER_ACK_WINDOW', '5000'))


def ack_count(line):
    """The count in the main app's $PENMA,<count>*hh acknowledgement (bytes), or None."""
    try:
        text = line.decode('ascii').strip()
        body, given = text[1:].split('*')
        check = 0
        for c in body:
            check ^= ord(c)
        kind, count = body.split(',')
        if text[0] == '$' and kind == 'PENMA' and f'{check:02X}' == given.upper():
            return int(count)
    except (ValueError, UnicodeDecodeError):
        pass
    return None


# Lines for the main app wait here while the line to it is down (oldest dropped past this many).
BUFFER_LINES = int(os.getenv('RECEIVER_BUFFER_LINES', '200000'))


def tag_block(line, at):
    """NMEA 4.10 TAG block with this site's receive time (UNIX seconds) in front of a sentence (bytes).

    Only the main app gets it (it stores this time as the receive time and removes the block before passing the
    sentence on); the other destinations get the sentence unchanged.
    """
    body = f'c:{int(at)}'
    check = 0
    for c in body:
        check ^= ord(c)
    return f'\\{body}*{check:02X}\\'.encode() + line


class Destination:
    """One destination with its own bounded queue and thread; lines queued while disconnected are dropped."""

    def __init__(self, config):
        self.config = config
        self.queue = queue.Queue(512)
        self.stop = threading.Event()
        self.connected = False
        self.sent = self.dropped = self.failures = 0
        self.error = ''
        self.sock = None
        # The main app (an introduction target): lines are stamped and kept across disconnects (keep()).
        # AVR frames are only relayed live (never stored), so they are neither stamped nor kept.
        self.main = (config.get('protocol') == 'tcp' and config.get('format', 'padsb') != 'avr'
                     and hello_line(config['host'], config['port']) is not None)
        self.backlog = collections.deque()
        self.cond = threading.Condition()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def send(self, line):
        """Called by adsb.receiver.Receiver with one $PADSB sentence or AVR line."""
        if self.main:
            self.keep((line + '\r\n').encode())
            return
        if not self.connected:
            self.dropped += 1
            return
        try:
            self.queue.put_nowait((time.monotonic(), (line + '\r\n').encode()))
        except queue.Full:
            self.dropped += 1

    def clear(self):
        while True:
            try:
                self.queue.get_nowait()
                self.dropped += 1
            except queue.Empty:
                break

    def run(self):
        d = self.config
        while not self.stop.is_set():
            try:
                if d['protocol'] == 'tcp':
                    self.sock = socket.create_connection((d['host'], d['port']), timeout=2)
                    hello = hello_line(d['host'], d['port'], flags='A' if self.main else '')
                    if hello:
                        self.sock.sendall(hello)
                else:
                    info = socket.getaddrinfo(d['host'], d['port'], type=socket.SOCK_DGRAM)[0]
                    self.sock = socket.socket(info[0], info[1], info[2])
                    self.sock.settimeout(2)
                    self.sock.connect(info[4])
                self.clear()
                self.connected = True
                self.error = ''
                if self.main:
                    self.send_backlog()
                    continue
                while not self.stop.is_set():
                    try:
                        stamp, data = self.queue.get(timeout=.2)
                    except queue.Empty:
                        if d['protocol'] == 'tcp' and select.select([self.sock], [], [], 0)[0] \
                                and not self.sock.recv(1):
                            raise ConnectionError('Peer closed connection')
                        continue
                    if time.monotonic() - stamp > 2:
                        self.dropped += 1       # an old position is worse than none
                        continue
                    try:
                        if d['protocol'] == 'tcp':
                            self.sock.sendall(data)
                        else:
                            self.sock.send(data)
                        self.sent += 1
                    except OSError:
                        self.dropped += 1
                        raise
            except OSError as exc:
                self.failures += 1
                self.error = str(exc)
            finally:
                self.connected = False
                self.clear()
                if self.sock:
                    self.sock.close()
                    self.sock = None
            self.stop.wait(1)

    def keep(self, data):
        """The main app's destination: stamp the line and keep it until it is sent, even across a disconnect."""
        with self.cond:
            if len(self.backlog) >= BUFFER_LINES:
                self.backlog.popleft()
                self.dropped += 1
            self.backlog.append(tag_block(data, time.time()))
            self.cond.notify()

    def send_backlog(self):
        """Send the kept lines in order while connected, and forget them only once the main app acknowledges them.

        A TCP send can "succeed" into the kernel's buffer and still be lost when the main app goes away without a
        reset reaching us, so sent lines wait in `unacked` until $PENMA,<count> says the main app has them. On any
        failure, or when no acknowledgement comes for ACK_TIMEOUT seconds, they go back to the front of the backlog
        and are sent again after reconnecting (the main app may then get a few twice).
        """
        unacked = collections.deque()
        sent_here = acked_here = 0
        last_progress = time.monotonic()
        pending = b''
        batch = []
        try:
            while not self.stop.is_set():
                if select.select([self.sock], [], [], 0)[0]:
                    data = self.sock.recv(4096)
                    if not data:
                        raise ConnectionError('Peer closed connection')
                    pending += data
                    *lines, pending = pending.split(b'\r\n')
                    for line in lines:
                        count = ack_count(line)
                        if count is not None and acked_here < count <= sent_here:
                            for _ in range(count - acked_here):
                                unacked.popleft()
                            acked_here, last_progress = count, time.monotonic()
                if unacked and time.monotonic() - last_progress > ACK_TIMEOUT:
                    raise ConnectionError(f'no acknowledgement for {ACK_TIMEOUT:.0f} s')
                if len(unacked) >= ACK_WINDOW:
                    self.stop.wait(.05)
                    continue
                with self.cond:
                    if not self.backlog:
                        self.cond.wait(.2)
                    batch = [self.backlog.popleft() for _ in range(min(len(self.backlog), 200))]
                if not batch:
                    continue
                if not unacked:
                    last_progress = time.monotonic()
                self.sock.sendall(b''.join(batch))
                unacked.extend(batch)
                sent_here += len(batch)
                self.sent += len(batch)
                batch = []
        finally:
            with self.cond:
                self.backlog.extendleft(reversed(list(unacked) + batch))

    def close(self):
        self.stop.set()
        self.thread.join(4)

    def status(self):
        return {**self.config, 'connected': self.connected, 'sent': self.sent,
                'dropped': self.dropped, 'failures': self.failures, 'error': self.error,
                'main': self.main, 'buffered': len(self.backlog)}


class Router:
    LOG = 'received.avr'

    def __init__(self, directory, defaults=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / 'config.json'
        self.config = validate(json.loads(path.read_text()) if path.exists() else (defaults or default_config()))
        self.lock = threading.RLock()
        self.receiver = Receiver(source='adsb')
        self.destinations = []
        self.received = self.invalid = 0
        self.last_received = None
        self.handler = None
        self.configure(self.config)

    def log_names(self):
        return [self.LOG + suffix for suffix in ('', '.1', '.2', '.3')]

    def configure(self, config):
        config = validate(config)
        with self.lock:
            atomic_json(self.directory / 'config.json', config)
            for d in self.destinations:
                d.close()
            self.destinations = [Destination(d) for d in config['destinations'] if d['enabled']]
            self.receiver.outputs = [d for d in self.destinations if d.config['format'] == 'padsb']
            self.receiver.avr_outputs = [d for d in self.destinations if d.config['format'] == 'avr']
            self.config = config
            if self.handler:
                self.handler.close()
            # Four files; total storage bounded by the configured MB.
            self.handler = logging.handlers.RotatingFileHandler(self.directory / self.LOG,
                          maxBytes=config['log_mb'] * 1024 * 1024 // 4, backupCount=3)
            self.handler.setFormatter(logging.Formatter('%(message)s'))
            self.handler.terminator = '\r\n'
            limit = config['log_mb'] * 1024 * 1024
            files = [self.directory / name for name in reversed(self.log_names())]
            total = sum(p.stat().st_size for p in files if p.exists())
            for p in files:
                if total <= limit:
                    break
                if p.exists():
                    total -= p.stat().st_size
                    if p.name == self.LOG:
                        self.handler.close()
                        p.write_bytes(b'')
                        self.handler.stream = self.handler._open()
                    else:
                        p.unlink()

    def set_running(self, running):
        with self.lock:
            self.configure(dict(self.config, running=running))

    def ingest(self, packet):
        with self.lock:
            lines = packet.decode('ascii', errors='replace').splitlines()
            frames = list(avr_lines(lines))
            self.invalid += sum(1 for line in lines if line.strip()) - len(frames)
            for frame, line in frames:
                if not re.fullmatch(r'[0-9A-Fa-f]{14}|[0-9A-Fa-f]{28}', frame):
                    self.invalid += 1
                    continue
                self.received += 1
                self.last_received = time.time()
                self.handler.emit(logging.LogRecord('avr', logging.INFO, '', 0, line, (), None))
                self.receiver.handle(frame, line)

    def status(self):
        with self.lock:
            self.receiver.tracker.expire()
            stats = self.receiver.stats
            return {'received': self.received, 'invalid': self.invalid, 'decoded': stats['decoded'],
                    'errors': stats['errors'], 'aircraft': len(self.receiver.tracker.aircraft),
                    'positions': sum(1 for ac in self.receiver.tracker.aircraft.values() if ac.get('lat') is not None),
                    'last_received': self.last_received, 'running': self.config['running'],
                    'aircraft_list': [{k: ac.get(k) for k in ('icao', 'callsign', 'lat', 'lon', 'altitude_ft',
                                                              'ground_speed_kt', 'track_deg', 'messages')}
                                      for ac in sorted(self.receiver.tracker.aircraft.values(),
                                                       key=lambda a: a['icao'])[:100]],
                    'destinations': [d.status() for d in self.destinations]}

    def close(self):
        with self.lock:
            for d in self.destinations:
                d.close()
            self.handler.close()
