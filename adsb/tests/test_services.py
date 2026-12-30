"""ADS-B受信部 (rxcore/rxservice) and ADS-B送信模擬部 (txservice): settings, forwarding and the token API."""
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from adsb import modes, rxcore, rxservice, txservice

FRAME = modes.encode_position(0x86D3A1, 35.5, 139.8, 12000, False)
FRAME_ODD = modes.encode_position(0x86D3A1, 35.5, 139.8, 12000, True)


def config(**changes):
    c = {'input': {'kind': 'rtltcp', 'host': 'tx', 'port': 1236},
         'destinations': [{'enabled': True, 'protocol': 'tcp', 'host': '127.0.0.1', 'port': 10111}]}
    c.update(changes)
    return c


def test_validate_defaults_and_rejects():
    c = rxcore.validate(config())
    assert c['destinations'][0]['format'] == 'padsb'
    assert c['input']['gain'] == 'auto' and c['log_mb'] == 100 and c['running'] is True
    for bad in (config(input={'kind': 'spyserver'}),
                config(input={'kind': 'rtltcp', 'host': '-x'}),
                config(input={'kind': 'file', 'file': '../etc/passwd'}),
                config(destinations=[{'enabled': True, 'protocol': 'tcp', 'host': 'a', 'port': 1, 'format': 'x'}]),
                config(destinations=[{'enabled': True, 'protocol': 'tcp', 'host': 'a', 'port': 1}] * 2),
                config(destinations=[{'enabled': True, 'protocol': 'udp', 'host': 'a', 'port': i + 1}
                                     for i in range(17)]),
                config(running='yes')):
        with pytest.raises((ValueError, KeyError, TypeError)):
            rxcore.validate(bad)
    # The same host:port may receive both $PADSB and AVR.
    both = [{'enabled': True, 'protocol': 'tcp', 'host': 'a', 'port': 1, 'format': f} for f in ('padsb', 'avr')]
    assert len(rxcore.validate(config(destinations=both))['destinations']) == 2


def test_default_config_from_compose_variables():
    c = rxcore.default_config({})
    assert c['input'] == {'kind': 'rtltcp', 'host': 'tx', 'port': 1236, 'gain': 'auto', 'serial': '', 'file': ''}
    assert [(d['format'], d['host'], d['port']) for d in c['destinations']] == [
        ('padsb', 'host.docker.internal', 10111), ('avr', 'host.docker.internal', 10115)]
    c = rxcore.default_config({'ADSB_INPUT': '--avr-tcp', 'ADSB_SOURCE': 'dump1090:30002',
                               'ENMEA_TARGET': 'host.docker.internal:10131',
                               'ADSB_OUTPUTS': 'tcp://host.docker.internal:10131,udp://192.168.1.30:10110'})
    assert c['input']['kind'] == 'avr' and c['input']['host'] == 'dump1090'
    assert [(d['format'], d['protocol'], d['port']) for d in c['destinations']] == [
        ('padsb', 'tcp', 10131), ('padsb', 'udp', 10110), ('avr', 'tcp', 10115)]


def test_command_for_each_input(tmp_path):
    (tmp_path / 'rec.cu8').write_bytes(b'\x7f' * 10)
    tail = ['--avr-forward', 'udp://router:10116', '--quiet']
    cmd = lambda inp: rxcore.command(config(input=inp), str(tmp_path), 'router:10116')[1:]
    assert cmd({'kind': 'rtltcp', 'host': 'tx', 'port': 1236}) == ['-m', 'adsb.receiver', '--rtltcp', 'tx:1236'] + tail
    assert cmd({'kind': 'avr', 'host': 'h', 'port': 30002})[2:4] == ['--avr-tcp', 'h:30002']
    assert cmd({'kind': 'usb', 'serial': '00000001', 'gain': 40})[2:6] == ['--rtlsdr', '00000001', '--gain', '40']
    assert cmd({'kind': 'usb'})[2:6] == ['--rtlsdr', '0', '--gain', '0']
    assert cmd({'kind': 'file', 'file': 'rec.cu8'})[2:4] == ['--iq', str(tmp_path / 'rec.cu8')]
    with pytest.raises(ValueError):
        cmd({'kind': 'file', 'file': 'missing.cu8'})


def listener():
    server = socket.socket()
    server.bind(('127.0.0.1', 0))
    server.listen()
    server.settimeout(10)
    return server


def wait(predicate, seconds=10):
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(.05)


def test_router_forwards_padsb_and_avr_and_logs(tmp_path):
    padsb, avr = listener(), listener()
    router = rxcore.Router(tmp_path, config(destinations=[
        {'enabled': True, 'protocol': 'tcp', 'host': '127.0.0.1', 'port': padsb.getsockname()[1]},
        {'enabled': True, 'protocol': 'tcp', 'host': '127.0.0.1', 'port': avr.getsockname()[1], 'format': 'avr'},
        {'enabled': False, 'protocol': 'udp', 'host': '127.0.0.1', 'port': 9}]))
    try:
        a, _ = padsb.accept()
        b, _ = avr.accept()
        wait(lambda: all(d.connected for d in router.destinations))
        assert len(router.destinations) == 2
        router.ingest(f'*{FRAME};\n*{FRAME_ODD};\nnot avr\n'.encode())
        a.settimeout(10)
        b.settimeout(10)
        assert a.recv(4096).startswith(b'$PADSB,86D3A1,')
        got = b''
        while got.count(b'\r\n') < 2:
            got += b.recv(4096)
        assert got == f'*{FRAME};\r\n*{FRAME_ODD};\r\n'.encode()
        s = router.status()
        assert (s['received'], s['invalid'], s['aircraft'], s['positions']) == (2, 1, 1, 1)
        assert s['aircraft_list'][0]['icao'] == '86D3A1' and round(s['aircraft_list'][0]['lat'], 1) == 35.5
        router.handler.flush()
        assert (tmp_path / 'received.avr').read_text().split() == [f'*{FRAME};', f'*{FRAME_ODD};']
        saved = json.loads((tmp_path / 'config.json').read_text())
        router.set_running(False)
        assert saved['running'] and not rxcore.Router(tmp_path).config['running']
    finally:
        router.close()
        padsb.close()
        avr.close()


def test_engine_runs_decoder_on_iq_file(tmp_path):
    """The receiver container's engine: decoder subprocess -> AVR over UDP to the router."""
    from adsb import ppm
    import numpy as np
    (tmp_path / 'rec.cu8').write_bytes(ppm.cu8(ppm.waveform([FRAME, FRAME_ODD], gap=200), 0.02,
                                               np.random.default_rng(1)))
    sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sink.bind(('127.0.0.1', 0))
    sink.settimeout(20)
    engine = rxcore.Engine(str(tmp_path), f'127.0.0.1:{sink.getsockname()[1]}')
    engine.start(config(input={'kind': 'file', 'file': 'rec.cu8'}))
    got = sink.recv(4096) + sink.recv(4096)
    wait(lambda: engine.state == 'finished', 20)
    assert got == f'*{FRAME.upper()};\r\n*{FRAME_ODD.upper()};\r\n'.encode()
    engine.stop()
    sink.close()


def serve(handler):
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://127.0.0.1:{server.server_address[1]}'


def call(url, header, token, data=None):
    request = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode(),
                                     headers={header: token, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=10) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def test_receiver_router_api_needs_token_and_saving_stops(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(rxservice, 'TOKEN', 'x' * 20)
    monkeypatch.setattr(rxservice, 'ROLE', 'router')
    monkeypatch.setattr(rxservice, 'agent', lambda path, data=None: calls.append(path) or {'state': 'running'})
    monkeypatch.setattr(rxservice, 'router', rxcore.Router(tmp_path, config(destinations=[])))
    server, url = serve(rxservice.Handler)
    try:
        assert call(url + '/api/status', 'X-SDR-Token', 'wrong')[0] == 401
        status, body = call(url + '/api/status', 'X-SDR-Token', 'x' * 20)
        assert status == 200 and body['receiver'] == {'state': 'running'}
        status, body = call(url + '/api/config', 'X-SDR-Token', 'x' * 20, config(destinations=[]))
        assert status == 200 and body['running'] is False and calls == ['/status', '/stop']
        assert call(url + '/api/start', 'X-SDR-Token', 'x' * 20, {})[0] == 200
        assert rxservice.router.config['running'] is True
        assert call(url + '/api/config', 'X-SDR-Token', 'x' * 20, {'input': {'kind': 'bad'}})[0] == 400
        assert call(url + '/api/logs/../config.json', 'X-SDR-Token', 'x' * 20)[0] == 404
    finally:
        server.shutdown()
        rxservice.router.close()


def test_reception_that_should_run_is_started_again_after_a_restart(tmp_path, monkeypatch):
    engine = {'state': 'stopped'}
    calls = []

    def agent(path, data=None):
        calls.append(path)
        if path == '/start':
            engine['state'] = 'running'
        return dict(engine)
    monkeypatch.setattr(rxservice, 'agent', agent)
    monkeypatch.setattr(rxservice, 'router', rxcore.Router(tmp_path, config(destinations=[], running=False)))
    try:
        assert rxservice.ensure_running() is False and calls == []          # never started: left stopped
        rxservice.router.set_running(True)
        assert rxservice.ensure_running() is True and calls == ['/status', '/start']
        assert rxservice.ensure_running() is False                          # already running
        engine['state'] = 'stopped'                                          # the receiver container restarted
        assert rxservice.ensure_running() is True
        engine['state'] = 'retrying'                                         # the engine retries by itself
        assert rxservice.ensure_running() is False
    finally:
        rxservice.router.close()


def test_tx_settings_and_api(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        txservice.settings({'amplitude': 2})
    defaults = txservice.default_settings({'ADSB_TX_AMPLITUDE': '0.5'})
    assert defaults['source_host'] == 'simulator' and defaults['amplitude'] == 0.5 and defaults['enabled']
    state = txservice.State(tmp_path, defaults)
    monkeypatch.setattr(txservice, 'state', state)
    monkeypatch.setattr(txservice, 'TOKEN', 'y' * 20)
    server, url = serve(txservice.Handler)
    try:
        with urllib.request.urlopen(url + '/', timeout=5) as r:
            assert 'ADS-B送信模擬部' in r.read().decode()
        assert call(url + '/api/status', 'X-SDR-TX-Token', 'nope')[0] == 401
        status, body = call(url + '/api/config', 'X-SDR-TX-Token', 'y' * 20,
                            dict(defaults, noise=0.1, enabled=True))
        assert status == 200 and body['enabled'] is False and state.tx.noise == 0.1 and not state.tx.enabled
        assert call(url + '/api/start', 'X-SDR-TX-Token', 'y' * 20, {})[1]['enabled'] is True
        assert state.tx.enabled and txservice.State(tmp_path).settings['noise'] == 0.1
    finally:
        server.shutdown()


def test_tx_feeds_frames_from_avr_source(tmp_path):
    source = listener()
    state = txservice.State(tmp_path, txservice.settings({'source_host': '127.0.0.1',
                                                          'source_port': source.getsockname()[1]}))
    state.tx.client = 'test'
    stop = threading.Event()
    threading.Thread(target=state.feed, args=(stop,), daemon=True).start()
    try:
        conn, _ = source.accept()
        conn.sendall(f'*{FRAME};\r\n@000000000000{FRAME_ODD};\r\n*{FRAME}'.encode())
        wait(lambda: state.tx.counts['frames'] == 2)
        assert state.status()['source_connected']
        state.apply(dict(state.settings, enabled=False))
        conn.sendall(f';\n*{FRAME};\n'.encode())        # completes the split line, then one more
        wait(lambda: state.tx.counts['frames'] == 4)
        assert state.tx.frames.qsize() == 0 and state.tx.counts['dropped'] == 2
        conn.close()
    finally:
        stop.set()
        source.close()


def test_the_receiver_introduces_itself_to_the_main_app_only(monkeypatch):
    env = {'RECEIVER_ID': 'adsb-sim', 'RECEIVER_TOKEN': 'T' * 24,
           'RECEIVER_HELLO_TARGETS': 'host.docker.internal:10111, Host.Docker.Internal:10115'}
    line = rxcore.hello_line('host.docker.internal', 10115, env)
    assert line.startswith(b'$PENMR,adsb-sim,' + b'T' * 24 + b'*') and line.endswith(b'\r\n')
    assert rxcore.hello_line('192.168.1.30', 10110, env) is None                 # an iPad: no token
    assert rxcore.hello_line('host.docker.internal', 10111, dict(env, RECEIVER_TOKEN='')) is None
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        port = listener.getsockname()[1]
        monkeypatch.setenv('RECEIVER_ID', 'adsb-sim')
        monkeypatch.setenv('RECEIVER_TOKEN', 'T' * 24)
        monkeypatch.setenv('RECEIVER_HELLO_TARGETS', f'127.0.0.1:{port}')
        d = rxcore.Destination({'enabled': True, 'protocol': 'tcp', 'host': '127.0.0.1', 'port': port})
        try:
            conn, _ = listener.accept()
            conn.settimeout(5)
            assert conn.recv(200).startswith(b'$PENMR,adsb-sim,')
            conn.close()
        finally:
            d.close()


def test_lines_for_the_main_app_are_stamped_and_kept_across_an_outage(monkeypatch):
    monkeypatch.setenv('RECEIVER_ID', 'site-1')
    monkeypatch.setenv('RECEIVER_TOKEN', 'T' * 24)
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    monkeypatch.setenv('RECEIVER_HELLO_TARGETS', f'127.0.0.1:{port}')
    d = rxcore.Destination({'enabled': True, 'protocol': 'tcp', 'host': '127.0.0.1', 'port': port, 'format': 'padsb'})
    avr = rxcore.Destination({'enabled': True, 'protocol': 'tcp', 'host': '127.0.0.1', 'port': port, 'format': 'avr'})
    try:
        assert d.main and not avr.main
        for i in range(3):                     # nobody listening yet: kept, not dropped
            d.send(f'$PADSB,B0AC0{i}')
        assert d.status()['buffered'] == 3 and d.dropped == 0
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(('127.0.0.1', port))
            listener.listen()
            listener.settimeout(10)
            while True:
                conn, _ = listener.accept()
                conn.settimeout(5)
                data = b''
                try:
                    while data.count(b'\r\n') < 4:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                except socket.timeout:
                    pass
                if data.split(b'\r\n')[0].split(b'*')[0].endswith(b',A'):
                    break                           # the main app's destination asks for acknowledgements
                conn.close()                        # the AVR destination's connection (introduction without A)
            conn.close()
        lines = data.split(b'\r\n')
        assert lines[0].startswith(b'$PENMR,site-1,')
        assert [l.split(b'\\')[2] for l in lines[1:4]] == [b'$PADSB,B0AC00', b'$PADSB,B0AC01', b'$PADSB,B0AC02']
        assert all(l.startswith(b'\\c:') for l in lines[1:4])
    finally:
        d.close()
        avr.close()


def test_unacknowledged_lines_are_sent_again_after_reconnecting(monkeypatch):
    """A send that 'succeeded' is not enough: only lines the main app acknowledged ($PENMA) are forgotten."""
    monkeypatch.setenv('RECEIVER_ID', 'site-1')
    monkeypatch.setenv('RECEIVER_TOKEN', 'T' * 24)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        listener.settimeout(10)
        port = listener.getsockname()[1]
        monkeypatch.setenv('RECEIVER_HELLO_TARGETS', f'127.0.0.1:{port}')

        def read_lines(conn, n):
            data = b''
            while data.count(b'\r\n') < n:
                chunk = conn.recv(4096)
                assert chunk
                data += chunk
            return [l.split(b'\\')[-1] for l in data.split(b'\r\n')[:n]]

        d = rxcore.Destination({'enabled': True, 'protocol': 'tcp', 'host': '127.0.0.1', 'port': port, 'format': 'padsb'})
        try:
            for i in range(3):
                d.send(f'$PADSB,B0AC0{i}')
            conn, _ = listener.accept()
            conn.settimeout(5)
            hello, *lines = read_lines(conn, 4)
            assert hello.startswith(b'$PENMR,site-1,') and hello.split(b'*')[0].endswith(b',A')
            assert lines == [b'$PADSB,B0AC00', b'$PADSB,B0AC01', b'$PADSB,B0AC02']
            conn.sendall(b'$PENMA,2*' + format(rxcore_checksum('PENMA,2'), '02X').encode() + b'\r\n')
            time.sleep(.5)
            conn.close()                                 # the third line was 'sent' but never acknowledged
            d.send('$PADSB,B0AC03')
            conn, _ = listener.accept()
            conn.settimeout(5)
            hello, *lines = read_lines(conn, 3)
            assert lines == [b'$PADSB,B0AC02', b'$PADSB,B0AC03']
            conn.close()
        finally:
            d.close()


def rxcore_checksum(body):
    check = 0
    for c in body:
        check ^= ord(c)
    return check
