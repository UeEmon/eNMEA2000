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
    # also re-emit the received frames as raw AVR (*HEX;) for tar1090/readsb/VRS:
    # listen on 30102 like dump1090's 30002, and/or push to destinations
    python -m adsb.receiver --rtltcp localhost:1236 --raw-listen 30102 --raw-output tcp://vrs:30002

Raw output passes only 112-bit frames whose CRC is correct; an AVR input line is sent exactly as
received (including an @timestamp prefix), and a frame demodulated from I/Q is sent as *HEX;.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import queue
import socket
import sys
import threading
import time
from . import mapping, modes, ppm, rtltcp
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


class RawServer:
    """TCP port that hands every client the raw AVR lines, like dump1090's 30002.

    Each client has its own bounded queue and sender thread, so a slow client loses its own
    oldest lines and never stalls demodulation.
    """

    def __init__(self, port, host='0.0.0.0', queue_size=5000):
        self.sock = socket.create_server((host, port))
        self.port = self.sock.getsockname()[1]
        self.queue_size, self.clients, self.lock = queue_size, set(), threading.Lock()
        self.stats = {'clients': 0, 'dropped': 0}
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            q = queue.Queue(self.queue_size)
            with self.lock:
                self.clients.add(q)
                self.stats['clients'] = len(self.clients)
            threading.Thread(target=self._serve, args=(conn, q), daemon=True).start()

    def _serve(self, conn, q):
        conn.settimeout(10)
        try:
            while True:
                data = q.get()
                if data is None:
                    break
                conn.sendall(data)
        except OSError:
            pass
        finally:
            with self.lock:
                self.clients.discard(q)
                self.stats['clients'] = len(self.clients)
            conn.close()

    def send(self, line):
        data = (line + '\r\n').encode()
        with self.lock:
            clients = list(self.clients)
        for q in clients:
            try:
                q.put_nowait(data)
            except queue.Full:
                with contextlib.suppress(queue.Empty):
                    q.get_nowait()
                self.stats['dropped'] += 1
                with contextlib.suppress(queue.Full):
                    q.put_nowait(data)

    def close(self):
        self.sock.close()
        with self.lock:
            for q in self.clients:
                with contextlib.suppress(queue.Full):
                    q.put_nowait(None)


class Output:
    """One $PADSB destination: TCP (reconnects after a failure) or UDP datagrams."""

    def __init__(self, protocol, address, retry=5.0):
        if protocol not in ('tcp', 'udp'):
            raise ValueError(f'unsupported output protocol {protocol}')
        self.protocol, self.address, self.retry = protocol, address, retry
        self.sock, self.next_try = None, 0.0
        self.stats = {'sent': 0, 'failures': 0}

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
            self.close()
            self.next_try = now + self.retry

    def close(self):
        if self.sock:
            self.sock.close()
        self.sock = None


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
                 raw_outputs=(), raw_server=None):
        self.tracker, self.source = Tracker(ref=ref), source
        self.outputs = list(outputs) + ([Output('tcp', forward)] if forward else [])
        self.raw_outputs, self.raw_server = list(raw_outputs), raw_server
        self.sent = {}
        self.bridge_interval = bridge_interval
        self.stats = {'frames': 0, 'decoded': 0, 'errors': 0, 'raw_sent': 0, 'raw_rejected': 0}

    def relay_raw(self, frame: str, line: str | None = None):
        """Pass a CRC-valid frame on unchanged: the AVR line as received, else *HEX;."""
        if not self.raw_outputs and not self.raw_server:
            return
        if not crc_ok(frame):
            self.stats['raw_rejected'] += 1
            return
        line = line or f'*{frame.upper()};'
        for out in self.raw_outputs:
            out.send(line)
        if self.raw_server:
            self.raw_server.send(line)
        self.stats['raw_sent'] += 1

    def handle(self, frame: str, line: str | None = None):
        self.stats['frames'] += 1
        self.relay_raw(frame, line)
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
    p.add_argument('--raw-listen', type=int, metavar='PORT',
                   help='TCP port serving the received frames as raw AVR (*HEX;), e.g. 30102')
    p.add_argument('--raw-output', action='append', default=[], metavar='LIST',
                   help='comma-separated tcp://host:port or udp://host:port for raw AVR frames')
    p.add_argument('--ref', type=lambda v: tuple(map(float, v.split(','))), help='receiver lat,lon')
    p.add_argument('--quiet', action='store_true', help='no JSON rows on stdout')
    args = p.parse_args(argv)
    try:
        outputs = [o for value in args.output for o in parse_outputs(value)]
    except ValueError as exc:
        p.error(f'--output: {exc}')
    try:
        raw_outputs = [o for value in args.raw_output for o in parse_outputs(value)]
    except ValueError as exc:
        p.error(f'--raw-output: {exc}')
    raw_server = RawServer(args.raw_listen) if args.raw_listen else None
    rx = Receiver(forward=args.forward, ref=args.ref, outputs=outputs,
                  raw_outputs=raw_outputs, raw_server=raw_server)
    for out in rx.outputs:
        print(f'output {out}', file=sys.stderr)
    for out in rx.raw_outputs:
        print(f'raw AVR output {out}', file=sys.stderr)
    if raw_server:
        print(f'raw AVR listening on TCP {raw_server.port}', file=sys.stderr)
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
