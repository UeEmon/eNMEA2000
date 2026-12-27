"""ADS-B receiver: AVR text or CU8 I/Q in, aircraft rows / $PADSB out (never converted to AIS).

    # from dump1090/readsb raw output (or adsb.simulator --tcp 30002)
    python -m adsb.receiver --avr-tcp localhost:30002 --forward localhost:10111
    # from an I/Q recording made by adsb.simulator --iq or rtl_sdr -s 2000000 -f 1090e6
    python -m adsb.receiver --iq traffic.cu8
    # live I/Q from adsb.sdrtx (software) or a real `rtl_tcp -s 2000000`
    python -m adsb.receiver --rtltcp localhost:1236 --forward localhost:10111
    # USB RTL-SDR on this machine (needs the rtl_sdr tool)
    python -m adsb.receiver --rtlsdr 0 --forward localhost:10111
    # several destinations at once: eNMEA2000 (TCP) and an iPad (UDP), both $PADSB
    python -m adsb.receiver --rtltcp localhost:1236 \
        --output tcp://localhost:10111,udp://192.168.1.30:10110
    # also hand the received frames to eNMEA2000 as raw AVR (*HEX;); the main app re-emits them
    # to tar1090/readsb/VRS, so every external output leaves from the main app
    python -m adsb.receiver --rtltcp localhost:1236 --forward localhost:10111 --avr-forward localhost:10115

    # with the settings page (token in ADSB_RECEIVER_TOKEN, extra outputs kept in /data/receiver.json)
    python -m adsb.receiver --rtltcp tx:1236 --output tcp://host.docker.internal:10111 --web 80 --data /data

Settings page API (X-ADSB-Token header, see adsb.admin):
    GET  /api/status   receiving state, counts, outputs with their counters, aircraft being tracked
    GET  /api/config   {"outputs": [{"enabled", "protocol", "host", "port"}, ...]} extra $PADSB outputs
    POST /api/config   replace the extra outputs (the --output ones, e.g. the main app, always stay)
    POST /api/start    start / stop handling received frames (saved, so it survives a restart)
    POST /api/stop

AVR forwarding passes only 112-bit frames whose CRC is correct; an AVR input line is sent exactly as
received (including an @timestamp prefix), and a frame demodulated from I/Q is sent as *HEX;.
"""
from __future__ import annotations

import argparse
import json
import ipaddress
import socket
import sys
import threading
import time
from . import admin, mapping, modes, ppm, rtltcp
from .tracker import Tracker


def avr_lines(lines):
    """Yield (frame hex, original AVR line) for each *...; or @...; line."""
    for line in lines:
        line = line.strip()
        if line.startswith(('*', '@')) and line.endswith(';'):
            body = line[1:-1]
            yield (body[12:] if line[0] == '@' else body), line   # @ = 48-bit timestamp prefix


def frames_from_avr(lines):
    for frame, _ in avr_lines(lines):
        yield frame


def crc_ok(frame: str) -> bool:
    """True for a 112-bit frame whose parity checks out (a 56-bit frame cannot be verified alone)."""
    if len(frame) != 28:
        return False
    try:
        return modes.crc24(bytes.fromhex(frame)) == 0
    except ValueError:
        return False


class Output:
    """One $PADSB destination: TCP (reconnects after a failure) or UDP datagrams."""

    def __init__(self, protocol, address, retry=5.0):
        if protocol not in ('tcp', 'udp'):
            raise ValueError(f'unsupported output protocol {protocol}')
        self.protocol, self.address, self.retry = protocol, address, retry
        self.sock, self.next_try = None, 0.0
        self.stats = {'sent': 0, 'failures': 0}
        self.error = ''

    def __repr__(self):
        return f'{self.protocol}://{self.address[0]}:{self.address[1]}'

    def send(self, sentence):
        now = time.monotonic()
        if self.sock is None and now < self.next_try:
            return
        data = (sentence + '\r\n').encode()
        try:
            if self.protocol == 'udp':
                if self.sock is None:
                    self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self.sock.sendto(data, self.address)
            else:
                if self.sock is None:
                    self.sock = socket.create_connection(self.address, timeout=5)
                self.sock.sendall(data)
            self.stats['sent'] += 1
        except OSError as exc:
            print(f'output {self} failed: {exc}', file=sys.stderr)
            self.stats['failures'] += 1
            self.error = str(exc)
            self.close()
            self.next_try = now + self.retry

    def close(self):
        if self.sock:
            self.sock.close()
        self.sock = None

    def status(self):
        return dict(self.stats, protocol=self.protocol, host=self.address[0], port=self.address[1],
                    connected=self.sock is not None if self.protocol == 'tcp' else None, error=self.error)


MAX_EXTRA_OUTPUTS = 16


def destinations(value):
    """Validated extra outputs from the settings page: [{enabled, protocol, host, port}, ...]."""
    if not isinstance(value, list) or len(value) > MAX_EXTRA_OUTPUTS:
        raise ValueError(f'配信先は最大{MAX_EXTRA_OUTPUTS}件のリストで指定してください')
    result = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError('配信先の形式が不正です')
        protocol = str(item.get('protocol', 'tcp')).lower()
        host = str(item.get('host', '')).strip()
        if protocol not in ('tcp', 'udp'):
            raise ValueError('方式は TCP または UDP です')
        if not host or len(host) > 253 or not all(c.isalnum() or c in '.-_:' for c in host):
            raise ValueError(f'宛先ホストが不正です: {host!r}')
        if ':' in host:
            ipaddress.ip_address(host)       # only an IPv6 address may contain ':'
        port = item.get('port')
        if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
            raise ValueError(f'ポートが不正です: {port!r}')
        result.append({'enabled': item.get('enabled', True) is not False, 'protocol': protocol,
                       'host': host, 'port': port})
    return result


def parse_outputs(value):
    """'tcp://host:port,udp://host:port'; a bare host:port is TCP."""
    outputs = []
    for item in filter(None, (v.strip() for v in value.split(','))):
        protocol, sep, rest = item.partition('://')
        if not sep:
            protocol, rest = 'tcp', item
        outputs.append(Output(protocol.lower(), _hostport(rest)))
    return outputs


class Receiver:
    def __init__(self, source='adsb', forward=None, ref=None, bridge_interval=1.0, outputs=(),
                 avr_outputs=(), state=None, input_name=''):
        self.tracker, self.source = Tracker(ref=ref), source
        self.fixed = list(outputs) + ([Output('tcp', forward)] if forward else [])
        self.avr_outputs = list(avr_outputs)
        self.sent = {}
        self.bridge_interval = bridge_interval
        self.stats = {'frames': 0, 'decoded': 0, 'errors': 0, 'avr_sent': 0, 'avr_rejected': 0, 'ignored': 0}
        self.lock = threading.RLock()
        self.state, self.input_name, self.last_frame = state, input_name, None
        self.enabled, self.extra_config, self.extra = True, [], []
        saved = admin.load(state) if state else {}
        if saved:
            self.enabled = saved.get('enabled', True) is not False
            try:
                self._set_extra(destinations(saved.get('outputs', [])))
            except ValueError as exc:
                print(f'saved outputs ignored: {exc}', file=sys.stderr)
        self.outputs = self.fixed + self.extra

    def _set_extra(self, config):
        old = self.extra
        self.extra_config = config
        self.extra = [Output(d['protocol'], (d['host'], d['port'])) for d in config if d['enabled']]
        self.outputs = self.fixed + self.extra
        for out in old:
            out.close()

    def _save(self):
        if self.state:
            admin.save(self.state, {'enabled': self.enabled, 'outputs': self.extra_config})

    def set_outputs(self, value):
        config = destinations(value)
        with self.lock:
            self._set_extra(config)
            self._save()
        return self.config()

    def set_enabled(self, enabled: bool):
        with self.lock:
            self.enabled = enabled
            self._save()

    def config(self):
        return {'outputs': self.extra_config,
                'fixed': [{'protocol': o.protocol, 'host': o.address[0], 'port': o.address[1]} for o in self.fixed]}

    def status(self):
        with self.lock:
            self.tracker.expire()
            aircraft = sorted(({k: v for k, v in ac.items() if k not in ('even', 'odd', 'seen')}
                               for ac in self.tracker.aircraft.values()), key=lambda a: a['icao'])
            return {'enabled': self.enabled, 'input': self.input_name, 'last_frame': self.last_frame,
                    'stats': dict(self.stats), 'aircraft': aircraft,
                    'outputs': [dict(o.status(), fixed=o in self.fixed) for o in self.outputs],
                    'avr_outputs': [o.status() for o in self.avr_outputs]}

    def api(self, method, path, body):
        if method == 'GET' and path == '/api/status':
            return 200, self.status()
        if path == '/api/config':
            if method == 'POST':
                self.set_outputs(body.get('outputs') if isinstance(body, dict) else None)
            return 200, self.config()
        if method == 'POST' and path in ('/api/start', '/api/stop'):
            self.set_enabled(path == '/api/start')
            return 200, self.status()
        return 404, {'error': 'not found'}

    def forward_avr(self, frame: str, line: str | None = None):
        """Hand a CRC-valid frame to eNMEA2000 unchanged: the AVR line as received, else *HEX;."""
        if not self.avr_outputs:
            return
        if not crc_ok(frame):
            self.stats['avr_rejected'] += 1
            return
        line = line or f'*{frame.upper()};'
        for out in self.avr_outputs:
            out.send(line)
        self.stats['avr_sent'] += 1

    def handle(self, frame: str, line: str | None = None):
        with self.lock:
            if not self.enabled:
                self.stats['ignored'] += 1      # receiving stopped from the settings page
                return None
            self.last_frame = time.time()
            return self._handle(frame, line)

    def _handle(self, frame: str, line: str | None = None):
        self.stats['frames'] += 1
        self.forward_avr(frame, line)
        if len(frame) != 28:
            return None
        try:
            msg = modes.decode(frame)
        except ValueError:
            self.stats['errors'] += 1
            return None
        self.stats['decoded'] += 1
        ac = self.tracker.update(msg)
        row = mapping.event_row(frame, msg, ac, self.source)
        self._bridge(ac)
        return row

    def _bridge(self, ac):
        if not self.outputs or ac.get('lat') is None:
            return
        now = time.monotonic()
        if now - self.sent.get(ac['icao'], 0) < self.bridge_interval:
            return
        self.sent[ac['icao']] = now
        sentence = mapping.padsb(ac)
        for out in self.outputs:
            out.send(sentence)


def avr_tcp(address, retry=5.0, with_lines=False):
    """Yield frames (or (frame, AVR line) pairs) from a raw AVR feed, reconnecting when it drops."""
    while True:
        try:
            with socket.create_connection(address, timeout=30) as sock:
                print(f'connected to {address[0]}:{address[1]}', file=sys.stderr)
                pairs = avr_lines(sock.makefile('r'))
                yield from (pairs if with_lines else (frame for frame, _ in pairs))
        except OSError as exc:
            print(f'AVR source {address[0]}:{address[1]}: {exc}', file=sys.stderr)
        time.sleep(retry)


def demodulated(blocks):
    demod = ppm.StreamDemodulator()
    for block in blocks:
        yield from demod.feed(block)


def _hostport(value):
    host, port = value.rsplit(':', 1)
    if not host or not 0 < int(port) < 65536:
        raise ValueError(f'bad host:port {value!r}')
    return host, int(port)


def main(argv=None):
    p = argparse.ArgumentParser(description='ADS-B 1090ES receiver')
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument('--avr-tcp', type=_hostport, help='host:port of AVR raw feed (30002)')
    src.add_argument('--avr-file', help='file with *...; lines ("-" for stdin)')
    src.add_argument('--iq', help='CU8 I/Q file at 2 Msps')
    src.add_argument('--rtltcp', type=_hostport, help='host:port of rtl_tcp I/Q (adsb.sdrtx 1236 or rtl_tcp)')
    src.add_argument('--rtlsdr', metavar='DEVICE', help='USB RTL-SDR index or serial (rtl_sdr tool)')
    p.add_argument('--forward', type=_hostport, help='send aircraft to eNMEA2000 TCP (10111)')
    p.add_argument('--output', action='append', default=[], metavar='LIST',
                   help='comma-separated tcp://host:port or udp://host:port; repeatable '
                        '(e.g. eNMEA2000 and iPads at once, all $PADSB)')
    p.add_argument('--avr-forward', action='append', default=[], metavar='LIST',
                   help='eNMEA2000 AVR input (tcp://host:10115) for the received frames as raw AVR; '
                        'the main app re-emits them on its AVR output port')
    p.add_argument('--ref', type=lambda v: tuple(map(float, v.split(','))), help='receiver lat,lon')
    p.add_argument('--quiet', action='store_true', help='no JSON rows on stdout')
    p.add_argument('--web', type=int, help='settings page port (admin token in ADSB_RECEIVER_TOKEN)')
    p.add_argument('--data', default='/data', help='directory for the saved settings (receiver.json)')
    args = p.parse_args(argv)
    try:
        outputs = [o for value in args.output for o in parse_outputs(value)]
    except ValueError as exc:
        p.error(f'--output: {exc}')
    try:
        avr_outputs = [o for value in args.avr_forward for o in parse_outputs(value)]
    except ValueError as exc:
        p.error(f'--avr-forward: {exc}')
    token = admin.token_from_env('ADSB_RECEIVER_TOKEN') if args.web else ''
    for name in ('avr_tcp', 'avr_file', 'iq', 'rtltcp', 'rtlsdr'):
        value = getattr(args, name)
        if value is not None:
            kind = name.replace('_', '-')
            input_name = f'{kind} {value[0]}:{value[1]}' if isinstance(value, tuple) else f'{kind} {value}'
    rx = Receiver(forward=args.forward, ref=args.ref, outputs=outputs, avr_outputs=avr_outputs,
                  state=f'{args.data}/receiver.json' if args.web else None, input_name=input_name)
    if args.web:
        admin.serve(rx.api, 'receiver', token, args.web)
        print(f'settings page on {args.web}', file=sys.stderr)
    for out in rx.outputs:
        print(f'output {out}', file=sys.stderr)
    for out in rx.avr_outputs:
        print(f'AVR forward {out}', file=sys.stderr)
    if args.iq:
        with open(args.iq, 'rb') as f:
            frames = ppm.demodulate(f.read())
    elif args.rtltcp:
        frames = demodulated(rtltcp.stream(args.rtltcp, ppm.RATE))
    elif args.rtlsdr is not None:
        frames = demodulated(rtltcp.usb(args.rtlsdr, ppm.RATE))
    elif args.avr_file:
        frames = avr_lines(sys.stdin if args.avr_file == '-' else open(args.avr_file))
    else:
        frames = avr_tcp(args.avr_tcp, with_lines=True)
    for item in frames:
        frame, line = item if isinstance(item, tuple) else (item, None)
        row = rx.handle(frame, line)
        if row and not args.quiet:
            print(json.dumps(row, ensure_ascii=False), flush=True)
    print(json.dumps(rx.stats), file=sys.stderr)


if __name__ == '__main__':
    main()
