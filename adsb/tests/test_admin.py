"""Settings pages of the ADS-B送信模擬部 (adsb.sdrtx) and ADS-B受信部 (adsb.receiver)."""
import json
import socket
import time
import urllib.error
import urllib.request
import pytest
from adsb import admin, modes, sdrtx
from adsb.receiver import Output, Receiver

TOKEN = 'test-token-0123456789'
FRAME = modes.encode_position(0x86D3A1, 35.5, 139.8, 12000, False)


def client(api, page):
    httpd = admin.serve(api, page, TOKEN, 0, '127.0.0.1')
    base = f'http://127.0.0.1:{httpd.server_address[1]}'

    def call(path, body=None, token=TOKEN):
        data = None if body is None else json.dumps(body).encode()
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['X-ADSB-Token'] = token
        req = urllib.request.Request(base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                ctype = r.headers['Content-Type']
                return r.status, json.loads(r.read()) if 'json' in ctype else r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    return httpd, call


@pytest.fixture
def tx(tmp_path):
    transmitter = sdrtx.Transmitter(state=str(tmp_path / 'tx.json'), source='simulator:30002')
    httpd, call = client(transmitter.api, 'tx')
    yield transmitter, call, tmp_path
    httpd.shutdown()


@pytest.fixture
def rx(tmp_path):
    receiver = Receiver(outputs=[Output('tcp', ('127.0.0.1', 1))], state=str(tmp_path / 'receiver.json'),
                        input_name='rtltcp tx:1236')
    httpd, call = client(receiver.api, 'receiver')
    yield receiver, call, tmp_path
    httpd.shutdown()


def test_pages_and_health_need_no_token_but_api_does(tx):
    _, call, _ = tx
    status, page = call('/', token=None)
    assert status == 200 and 'ADS-B送信模擬部' in page and 'ADSB_TX_TOKEN' in page
    assert call('/app.js', token=None)[0] == 200 and call('/style.css', token=None)[0] == 200
    assert call('/health', token=None) == (200, {'ok': True})
    assert call('/api/status', token=None)[0] == 401
    assert call('/api/status', token='wrong-token-0123456789')[0] == 401
    assert call('/api/status')[0] == 200


def test_tx_config_is_validated_saved_and_reloaded(tx):
    transmitter, call, tmp_path = tx
    assert call('/api/config') == (200, {'amplitude': 0.6, 'noise': 0.02, 'offset': 0.0})
    assert call('/api/config', {'amplitude': 2, 'noise': 0, 'offset': 0})[0] == 400
    assert call('/api/config', {'amplitude': 0.5, 'noise': 0.01, 'offset': 200})[0] == 200
    assert (transmitter.amplitude, transmitter.noise, transmitter.offset) == (0.5, 0.01, 200.0)
    status, value = call('/api/stop', {})
    assert status == 200 and value['enabled'] is False
    again = sdrtx.Transmitter(amplitude=0.9, state=str(tmp_path / 'tx.json'))
    assert again.config() == {'amplitude': 0.5, 'noise': 0.01, 'offset': 200.0} and again.enabled is False


def test_tx_stop_drops_frames_and_enqueue_accepts_avr(tx):
    transmitter, call, _ = tx
    transmitter.client = '127.0.0.1:1'           # pretend a receiver is connected
    call('/api/stop', {})
    status, value = call('/api/enqueue', {'avr': f'*{FRAME};'})
    assert status == 200 and value['accepted'] == 1 and transmitter.frames.empty()
    assert value['counts']['dropped'] == 1
    call('/api/start', {})
    status, value = call('/api/enqueue', {'avr': f'*{FRAME};\n@000000000000{FRAME};\nnoise'})
    assert value['accepted'] == 2 and transmitter.frames.qsize() == 2
    assert call('/api/enqueue', {'avr': 'nothing here'})[0] == 400


def test_receiver_status_lists_aircraft_and_outputs(rx):
    receiver, call, _ = rx
    receiver.handle(FRAME)
    status, value = call('/api/status')
    assert status == 200 and value['enabled'] and value['input'] == 'rtltcp tx:1236'
    assert value['stats']['decoded'] == 1 and value['aircraft'][0]['icao'] == '86D3A1'
    assert value['outputs'][0]['fixed'] is True and value['outputs'][0]['port'] == 1


def test_receiver_extra_outputs_are_validated_saved_and_used(rx):
    receiver, call, tmp_path = rx
    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listener.bind(('127.0.0.1', 0))
    listener.settimeout(5)
    port = listener.getsockname()[1]
    assert call('/api/config', {'outputs': [{'protocol': 'udp', 'host': 'bad host', 'port': 1}]})[0] == 400
    assert call('/api/config', {'outputs': [{'protocol': 'http', 'host': 'a', 'port': 1}]})[0] == 400
    assert call('/api/config', {'outputs': [{'protocol': 'udp', 'host': 'a', 'port': 70000}]})[0] == 400
    wanted = [{'enabled': True, 'protocol': 'udp', 'host': '127.0.0.1', 'port': port},
              {'enabled': False, 'protocol': 'tcp', 'host': 'ipad.local', 'port': 10111}]
    status, value = call('/api/config', {'outputs': wanted})
    assert status == 200 and value['outputs'] == wanted and value['fixed'][0]['port'] == 1
    assert len(receiver.outputs) == 2                 # fixed + the enabled extra one
    receiver.handle(modes.encode_position(0x86D3A1, 35.5, 139.8, 12000, True))
    receiver.handle(modes.encode_position(0x86D3A1, 35.5, 139.8, 12000, False))
    assert listener.recv(200).startswith(b'$PADSB,86D3A1')
    listener.close()
    again = Receiver(state=str(tmp_path / 'receiver.json'))
    assert again.config()['outputs'] == wanted and len(again.outputs) == 1


def test_receiver_stop_ignores_frames_until_started(rx):
    receiver, call, tmp_path = rx
    call('/api/stop', {})
    receiver.handle(FRAME)
    assert receiver.stats['frames'] == 0 and receiver.stats['ignored'] == 1
    assert Receiver(state=str(tmp_path / 'receiver.json')).enabled is False
    call('/api/start', {})
    receiver.handle(FRAME)
    assert receiver.stats['frames'] == 1


def test_token_is_required_to_start(monkeypatch):
    monkeypatch.delenv('ADSB_TX_TOKEN', raising=False)
    with pytest.raises(SystemExit):
        admin.token_from_env('ADSB_TX_TOKEN')
    monkeypatch.setenv('ADSB_TX_TOKEN', TOKEN)
    assert admin.token_from_env('ADSB_TX_TOKEN') == TOKEN
