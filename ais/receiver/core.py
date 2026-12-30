"""NMEA forwarding primitives; no application/database dependency."""
import collections
import json
import logging
import logging.handlers
import os
import queue
import re
import select
import socket
import threading
import time
from pathlib import Path


def host(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:\-]{1,253}', value) or value.startswith('-'):
        raise ValueError('Invalid host')
    return value


def integer(value, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f'Expected integer {low}..{high}')
    return value


def validate(config):
    c = json.loads(json.dumps(config))
    inp = c['input']
    if inp['kind'] not in ('rtltcp', 'spyserver', 'usb', 'file'):
        raise ValueError('Invalid input kind')
    inp['host'] = host(inp.get('host', 'host.docker.internal'))
    inp['port'] = integer(inp.get('port', 1234), 1, 65535)
    inp['sample_rate'] = integer(inp.get('sample_rate', 1536000), 96000, 10000000)
    inp['ppm'] = integer(inp.get('ppm', 0), -150, 150)
    gain = inp.get('gain', 'auto')
    if gain != 'auto':
        if isinstance(gain, bool) or not isinstance(gain, (float, int)) or not 0 <= gain <= 50:
            raise ValueError('Gain must be auto or 0..50')
    inp['gain'] = gain
    serial = inp.get('serial', '')
    if not isinstance(serial, str) or not re.fullmatch(r'[A-Za-z0-9_-]{0,64}', serial):
        raise ValueError('Invalid USB serial')
    inp['serial'] = serial
    if inp.get('format', 'CU8') not in ('CU8', 'CS8', 'CS16', 'CF32'):
        raise ValueError('Invalid IQ format')
    inp['format'] = inp.get('format', 'CU8')
    name = inp.get('file', '')
    if not isinstance(name, str) or (name and (Path(name).name != name or name in ('.', '..') or len(name) > 200)):
        raise ValueError('Select a file directly under /iq')
    inp['file'] = name
    if not isinstance(c['destinations'], list) or len(c['destinations']) > 16:
        raise ValueError('Maximum 16 destinations')
    seen = set()
    for d in c['destinations']:
        d['host'] = host(d['host'])
        d['port'] = integer(d['port'], 1, 65535)
        if d['protocol'] not in ('tcp', 'udp') or not isinstance(d['enabled'], bool):
            raise ValueError('Invalid destination')
        key = (d['protocol'], d['host'], d['port'])
        if key in seen:
            raise ValueError('Duplicate destination')
        seen.add(key)
    c['log_mb'] = integer(c.get('log_mb', 100), 1, 1000)
    return c


DEFAULT = {'input': {'kind': 'rtltcp', 'host': 'host.docker.internal', 'port': 1234},
           'destinations': [{'host': 'host.docker.internal', 'port': 10111, 'protocol': 'tcp', 'enabled': True}], 'log_mb': 100}


def atomic_json(path, value):
    path = Path(path)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(path)


def sentence(raw):
    """Accept only checked AIVDM, never turn over-air traffic into own position."""
    raw = raw.strip()
    if len(raw) > 1024:
        return None
    if not re.fullmatch(rb'!AIVDM,[1-9],[1-9],[0-9]?,[AB12]?,[0-9:;<=>?@A-W`a-w]+,[0-5]\*[0-9A-Fa-f]{2}', raw):
        return None
    body, checksum = raw[1:].split(b'*')
    check = 0
    for b in body:
        check ^= b
    fields = body.split(b',')
    if check != int(checksum, 16) or int(fields[2]) > int(fields[1]):
        return None
    return raw + b'\r\n'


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
    """Independent bounded queue. Anything queued during a disconnect is discarded."""
    def __init__(self, config):
        self.config = config
        self.queue = queue.Queue(512)
        self.stop = threading.Event()
        self.connected = False
        self.sent = self.dropped = self.failures = 0
        self.error = ''
        self.sock = None
        # The main app (an introduction target): lines are stamped and kept across disconnects (keep()).
        self.main = config.get('protocol') == 'tcp' and hello_line(config['host'], config['port']) is not None
        self.backlog = collections.deque()
        self.cond = threading.Condition()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def offer(self, data):
        if self.main:
            self.keep(data)
            return
        if not self.connected:
            self.dropped += 1
            return
        try:
            self.queue.put_nowait((time.monotonic(), data))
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
        while not self.stop.is_set():
            try:
                d = self.config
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
                        if d['protocol'] == 'tcp':
                            if select.select([self.sock], [], [], 0)[0] and not self.sock.recv(1):
                                raise ConnectionError('Peer closed connection')
                        continue
                    if time.monotonic() - stamp > 2:
                        self.dropped += 1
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
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / 'config.json'
        self.config = validate(json.loads(path.read_text()) if path.exists() else DEFAULT)
        self.lock = threading.RLock()
        self.outputs = []
        self.received = self.invalid = 0
        self.channels = collections.Counter()
        self.last_received = None
        self.handler = None
        self.configure(self.config)

    def configure(self, config):
        config = validate(config)
        with self.lock:
            atomic_json(self.directory / 'config.json', config)
            for output in self.outputs:
                output.close()
            self.outputs = [Destination(d) for d in config['destinations'] if d['enabled']]
            self.config = config
            if self.handler:
                self.handler.close()
            # Four files total; total storage bounded by configured MB (plus one sentence).
            self.handler = logging.handlers.RotatingFileHandler(self.directory / 'received.nmea',
                          maxBytes=config['log_mb'] * 1024 * 1024 // 4, backupCount=3)
            self.handler.setFormatter(logging.Formatter('%(message)s'))
            self.handler.terminator = '\r\n'
            # When lowering the cap, retain the most recent files that fit it.
            limit = config['log_mb'] * 1024 * 1024
            files = [self.directory / ('received.nmea' + suffix) for suffix in ('.3', '.2', '.1', '')]
            total = sum(p.stat().st_size for p in files if p.exists())
            for p in files:
                if total <= limit:
                    break
                if p.exists():
                    total -= p.stat().st_size
                    if p.name == 'received.nmea':
                        self.handler.close()
                        p.write_bytes(b'')
                        self.handler.stream = self.handler._open()
                    else:
                        p.unlink()

    def ingest(self, packet):
        with self.lock:
            for raw in packet.splitlines():
                line = sentence(raw)
                if not line:
                    self.invalid += 1
                    continue
                self.received += 1
                self.last_received = time.time()
                self.channels[line.split(b',')[4].decode() or '?'] += 1
                self.handler.emit(logging.LogRecord('nmea', logging.INFO, '', 0, line.decode().strip(), (), None))
                for output in self.outputs:
                    output.offer(line)

    def status(self):
        with self.lock:
            return {'received': self.received, 'invalid': self.invalid, 'channels': dict(self.channels),
                    'last_received': self.last_received, 'destinations': [o.status() for o in self.outputs]}

    def close(self):
        with self.lock:
            for output in self.outputs:
                output.close()
            self.handler.close()
