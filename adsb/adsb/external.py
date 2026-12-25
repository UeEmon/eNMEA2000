"""Aircraft fed into the simulator from another program (python -m adsb.simulator --external-tcp 30010).

The feeder connects over TCP and sends the ``$PADSB`` sentence of adsb.mapping, one per line,
about once a second per aircraft. The simulator puts the aircraft on the air like its own:
AVR -> I/Q -> receiver -> eNMEA2000. Bad lines are skipped; nothing is sent back.
Used by KAI-ORCAS for its simulated aircraft. No login: the compose file binds the port to localhost.
"""
from __future__ import annotations

import socketserver
import sys
import threading

MAX_LINE = 256
IDLE_TIMEOUT_S = 120
FIELDS = ('icao', 'callsign', 'lat', 'lon', 'altitude_ft', 'speed_kt', 'track_deg', 'vertical_rate_fpm', 'category')


def parse_padsb(line: str) -> dict:
    """The row adsb.simulator.aircraft_from_dict takes. Raises ValueError."""
    body, star, given = line.strip().partition('*')
    if not star or not body.startswith('$PADSB,'):
        raise ValueError('not a $PADSB sentence with a checksum')
    total = 0
    for c in body[1:]:
        total ^= ord(c)
    if given.upper() != f'{total:02X}':
        raise ValueError('checksum mismatch')
    values = body.split(',')[1:]
    if len(values) != len(FIELDS):
        raise ValueError('wrong number of fields')
    row = dict(zip(FIELDS, values))
    for name in ('lat', 'lon', 'altitude_ft', 'speed_kt', 'track_deg'):
        if not row[name]:
            raise ValueError(f'{name} is missing')
    row['vertical_rate_fpm'] = row['vertical_rate_fpm'] or 0
    row['category'] = row['category'] or 0      # 0: no category information
    return row


def serve(sim, port: int, host: str = '0.0.0.0') -> socketserver.ThreadingTCPServer:
    class Handler(socketserver.StreamRequestHandler):
        timeout = IDLE_TIMEOUT_S

        def handle(self):
            reported = False
            try:
                while True:
                    line = self.rfile.readline(MAX_LINE + 1)
                    if not line:
                        return
                    if len(line) > MAX_LINE:
                        print(f'external {self.client_address[0]}: line too long, closed', file=sys.stderr, flush=True)
                        return
                    if not line.strip():
                        continue
                    try:
                        sim.put_external(parse_padsb(line.decode('ascii')))
                    except ValueError as e:             # UnicodeDecodeError is a ValueError
                        if not reported:                # once per connection, not once a second
                            print(f'external {self.client_address[0]}: {e}', file=sys.stderr, flush=True)
                            reported = True
            except OSError:                             # idle for too long, or the peer went away
                return

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = Server((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
