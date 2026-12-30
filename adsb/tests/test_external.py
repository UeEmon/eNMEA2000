import socket
import time
import pytest
from adsb import external, mapping, modes, simulator

CENTRE = (35.5494, 139.7798)
AC = {'icao': 'B0AC01', 'callsign': 'KAI L1', 'lat': 35.0, 'lon': 140.0, 'altitude_ft': 1500,
      'ground_speed_kt': 212.4, 'track_deg': 87.0}


def padsb(**change):
    return mapping.padsb(dict(AC, **change))


def empty(path=None):
    return simulator.Simulation([], CENTRE, 40, path)


def test_an_external_aircraft_is_on_the_air_where_it_was_last_reported():
    sim = empty()
    sim.put_external(external.parse_padsb(padsb()))
    sim.tick(0.5)
    sim.put_external(external.parse_padsb(padsb(lat=35.01)))
    frames = [f for _ in range(20) for f in sim.tick(0.5)]
    seen = [modes.decode(f) for f in frames]
    assert {m['icao'] for m in seen} == {'B0AC01'}
    now, = sim.snapshot()['external']
    assert (now['lat'], now['lon'], now['callsign']) == (35.01, 140.0, 'KAI L1')      # not dead-reckoned
    assert len(frames) == 42                    # position + velocity twice a second, the callsign every 5 s


def test_it_disappears_when_no_longer_reported(monkeypatch):
    sim, now = empty(), [100.0]
    monkeypatch.setattr(simulator.time, 'monotonic', lambda: now[0])
    sim.put_external(external.parse_padsb(padsb()))
    now[0] += simulator.EXTERNAL_TIMEOUT_S
    assert sim.tick(0.5)
    now[0] += 1
    assert not sim.tick(0.5) and not sim.snapshot()['external']


def test_the_fleet_and_its_file_stay_apart(tmp_path):
    path = str(tmp_path / 'fleet.json')
    sim = empty(path)
    sim.replace([{'icao': 'B0AC01', 'callsign': 'OLD', 'lat': 35.5, 'lon': 139.8}])
    sim.put_external(external.parse_padsb(padsb()))
    sim.randomize(0, CENTRE, 40)
    assert [a['callsign'] for a in sim.snapshot()['external']] == ['KAI L1']
    sim.replace([{'icao': 'B0AC01', 'callsign': 'OLD', 'lat': 35.5, 'lon': 139.8}])
    assert len(sim.tick(0.5)) == 3              # one aircraft for one address
    assert 'KAI L1' not in (tmp_path / 'fleet.json').read_text()


@pytest.mark.parametrize('line', [
    '', '$PADSB,B0AC01', padsb()[:-2] + '00', padsb(lat=None), padsb(altitude_ft=60000), padsb(icao='XYZ'),
    padsb(lat=91.0), '$GPGGA,1*00'])
def test_bad_sentences_are_refused(line):
    with pytest.raises(ValueError):
        empty().put_external(external.parse_padsb(line))


def test_the_port_skips_bad_lines_and_keeps_the_connection():
    sim = empty()
    server = external.serve(sim, 0, '127.0.0.1')
    try:
        with socket.create_connection(server.server_address, 5) as s:
            s.sendall(('garbage\r\n\xff\r\n' + padsb() + '\r\n').encode('latin-1') + (padsb(icao='B0AC02') + '\n').encode())
            deadline = time.time() + 5
            while len(sim.snapshot()['external']) < 2 and time.time() < deadline:
                time.sleep(0.02)
            assert [a['icao'] for a in sim.snapshot()['external']] == ['B0AC01', 'B0AC02']
            s.sendall(b'x' * 1000)              # not a sentence: closed
            s.settimeout(5)
            try:
                assert s.recv(1) == b''
            except ConnectionResetError:
                pass
    finally:
        server.shutdown()
        server.server_close()


def test_senders_outside_the_allowed_networks_are_closed():
    sim = empty()
    server = external.serve(sim, 0, '127.0.0.1', allow=external.allowed_networks('192.0.2.0/24'))
    try:
        with socket.create_connection(server.server_address, 5) as s:
            s.sendall((padsb() + '\n').encode())
            s.settimeout(5)
            try:
                assert s.recv(1) == b''
            except ConnectionResetError:
                pass
        assert not sim.snapshot()['external']
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize('address, text, expected', [
    ('10.0.0.5', '', True), ('10.0.0.5', '10.0.0.0/24', True), ('10.0.1.5', '10.0.0.0/24, 192.0.2.1', False),
    ('192.0.2.1', '10.0.0.0/24, 192.0.2.1', True), ('::ffff:10.0.0.5', '10.0.0.0/24', True), ('bad', '10.0.0.0/8', False)])
def test_allowed_networks(address, text, expected):
    assert external.is_allowed(address, external.allowed_networks(text)) is expected
