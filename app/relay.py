"""Re-emit received sentences exactly as they arrived (NMEA 0183 / AIS / $PADSB raw text).

TCP: any number of clients connect to RAW_OUT_PORT and receive every live sentence, CRLF terminated,
in receive order. UDP: each sentence is also sent as one datagram to every RAW_OUT_UDP destination.
Invalid input is never relayed: only lines with a verified checksum that did not fail parsing
(see is_valid) go out, while their text stays byte-for-byte as received.
A slow TCP client never stalls ingest: its bounded queue drops the oldest output and counts it.
"""
import asyncio
import contextlib
import ipaddress
import logging
import socket

log = logging.getLogger('nmea.relay')
LOOPBACK_NAMES = {'localhost', 'host.docker.internal', '0.0.0.0'}


def parse_destinations(text, own_udp_port=None):
    """'host:port,udp://host:port' -> [(host, port)]. Refuses an obvious loop back into our own UDP input."""
    out = []
    for item in (text or '').split(','):
        item = item.strip()
        if not item: continue
        if item.startswith('udp://'): item = item[6:]
        host, _, port = item.rpartition(':')
        host = host.strip('[]')
        if not host or not port.isdigit() or not 0 < int(port) < 65536:
            raise ValueError(f'RAW_OUT_UDP の宛先が不正です: {item}')
        port = int(port)
        if own_udp_port and port == own_udp_port and (host in LOOPBACK_NAMES or _is_loopback(host)):
            raise ValueError(f'RAW_OUT_UDP {item} は本体自身のUDP入力へ戻るためループします')
        out.append((host, port))
    return out


def _is_loopback(host):
    with contextlib.suppress(ValueError): return ipaddress.ip_address(host).is_loopback
    return False


def is_valid(row):
    """Checksum verified and not rejected by the parser (ok, unsupported, or an AIS fragment awaiting its pair)."""
    return row.get('checksum_valid') is True and row.get('status') != 'error'


def raw_line(row):
    """The received text plus CRLF, or None when the row must not be output."""
    raw = (row.get('raw') or '').rstrip('\r\n')
    return raw + '\r\n' if raw and is_valid(row) else None


AVR_GENERATOR = 0x1FFF409


def crc24(data: bytes) -> int:
    """Mode S parity; 0 over a whole 112-bit DF17/18 frame means it arrived intact."""
    crc = 0
    for byte in data:
        crc ^= byte << 16
        for _ in range(8):
            crc <<= 1
            if crc & 0x1000000: crc ^= AVR_GENERATOR
    return crc & 0xFFFFFF


def avr_line(text):
    """An ADS-B AVR line ('*HEX;' or '@<12 hex timestamp>HEX;') plus CRLF, unchanged, if its 112-bit frame
    passes CRC; otherwise None. 56-bit frames cannot be verified on their own and are not passed."""
    line = text.strip()
    if len(line) < 3 or line[0] not in '*@' or line[-1] != ';': return None
    body = line[1:-1]
    frame = body[12:] if line[0] == '@' else body
    if len(frame) != 28 or (line[0] == '@' and len(body) != 40): return None
    try: ok = crc24(bytes.fromhex(frame)) == 0
    except ValueError: return None
    return line + '\r\n' if ok else None


class _Sender(asyncio.DatagramProtocol):
    def __init__(self, relay): self.relay = relay
    def error_received(self, exc): self.relay.metrics['raw_out_udp_errors'] += 1


class RawRelay:
    def __init__(self, port=0, host='0.0.0.0', udp=(), allow=(), queue_size=2000):
        self.port, self.host, self.destinations = port, host, list(udp)
        self.allow, self.queue_size = list(allow), queue_size
        self.clients = {}
        self.server = None
        self.transport = None
        self.targets = []
        self.metrics = {'raw_out_clients': 0, 'raw_out_sentences': 0, 'raw_out_dropped': 0,
                        'raw_out_invalid_skipped': 0, 'raw_out_rejected': 0, 'raw_out_udp_errors': 0}

    async def start(self):
        if self.port:
            self.server = await asyncio.start_server(self._client, host=self.host, port=self.port)
            self.port = self.server.sockets[0].getsockname()[1]
        if self.destinations:
            loop = asyncio.get_running_loop()
            self.transport, _ = await loop.create_datagram_endpoint(lambda: _Sender(self), family=socket.AF_INET)
            for host, port in self.destinations:
                try:
                    info = await loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM)
                    self.targets.append(info[0][4])
                except OSError as exc:
                    self.metrics['raw_out_udp_errors'] += 1
                    log.error('RAW_OUT_UDP %s:%s を解決できません: %s', host, port, exc)

    async def stop(self):
        if self.server:
            self.server.close()
            for writer in list(self.clients.values()): writer.close()
            await self.server.wait_closed()
        if self.transport: self.transport.close()

    def lines(self, rows):
        for row in rows:
            line = raw_line(row)
            if line: yield line
            elif row.get('raw'): self.metrics['raw_out_invalid_skipped'] += 1

    def publish(self, rows):
        if not self.clients and not self.targets: return
        self.send_lines(list(self.lines(rows)))

    def send_lines(self, lines):
        """Send already-validated CRLF-terminated lines to every client and destination."""
        if not lines or (not self.clients and not self.targets): return
        lines = [line.encode('ascii', errors='replace') for line in lines]
        self.metrics['raw_out_sentences'] += len(lines)
        if self.transport:
            for line in lines:
                for addr in self.targets: self.transport.sendto(line, addr)
        if self.clients:
            chunk = b''.join(lines)
            for q in list(self.clients):
                if q.full():
                    dropped = q.get_nowait()
                    self.metrics['raw_out_dropped'] += dropped.count(b'\n')
                q.put_nowait(chunk)

    def addresses(self):
        """'ip:port' of every connected TCP client (for the system screen)."""
        out = []
        for writer in list(self.clients.values()):
            peer = writer.get_extra_info('peername') or ('?', 0)
            out.append(f'{peer[0]}:{peer[1]}')
        return sorted(out)

    async def _client(self, reader, writer):
        ip = writer.get_extra_info('peername')[0]
        if self.allow and not any(ipaddress.ip_address(ip) in net for net in self.allow):
            self.metrics['raw_out_rejected'] += 1
            writer.close()
            return
        q = asyncio.Queue(maxsize=self.queue_size)
        self.clients[q] = writer
        self.metrics['raw_out_clients'] = len(self.clients)

        async def discard_input():
            # Output-only port: read and drop whatever the client sends, so EOF is noticed.
            while await reader.read(4096): pass
        closed = asyncio.create_task(discard_input())
        try:
            while not closed.done():
                get = asyncio.create_task(q.get())
                await asyncio.wait({get, closed}, return_when=asyncio.FIRST_COMPLETED)
                if not get.done():
                    get.cancel()
                    break
                writer.write(get.result())
                await asyncio.wait_for(writer.drain(), 10)
        except (ConnectionError, asyncio.TimeoutError, OSError): pass
        finally:
            closed.cancel()
            self.clients.pop(q, None)
            self.metrics['raw_out_clients'] = len(self.clients)
            writer.close()
            with contextlib.suppress(Exception): await writer.wait_closed()
