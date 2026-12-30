"""Receivers introducing themselves ($PENMR) and one receiver per aircraft for ADS-B."""
import pytest
from app import receivers
from app.parser import AdsbDuplicateFilter, Decoder, checksum

TOKEN = 'A' * 20


def padsb(icao='86D3A1', lat=35.5):
    body = f'PADSB,{icao},JAL123,{lat:.6f},139.779800,12500,420.0,287.0,-1472,3'
    return f'${body}*{checksum(body)}'


def test_hello_round_trip_and_rejects():
    line = receivers.hello_line('site-1', TOKEN)
    assert receivers.is_hello(line) and receivers.parse_hello(line + '\r\n') == ('site-1', TOKEN)
    assert receivers.parse_hello(line[:-2] + '00') is None                       # checksum
    assert receivers.parse_hello(receivers.hello_line('bad id', TOKEN)) is None  # id characters
    assert receivers.parse_hello(receivers.hello_line('x', 'short')) is None     # token length
    assert receivers.parse_hello(padsb()) is None


def test_verify_compares_the_hash():
    registry = {'site-1': {'id': 'site-1', 'token_hash': receivers.token_hash(TOKEN)}}
    assert receivers.verify(registry, 'site-1', TOKEN)['id'] == 'site-1'
    assert receivers.verify(registry, 'site-1', 'B' * 20) is None
    assert receivers.verify(registry, 'other', TOKEN) is None
    assert receivers.receiver_of(receivers.source_of('site-1')) == 'site-1'
    assert receivers.receiver_of('tcp:1.2.3.4:5') is None


def test_registry_in_the_store(tmp_path):
    from app.store import Store
    store = Store(f'sqlite:///{tmp_path}/r.db')
    store.set_receiver('adsb-sim', 'ADS-B模擬', 'simulated', receivers.token_hash(TOKEN))
    assert store.receivers()[0] == {**store.receivers()[0], 'id': 'adsb-sim', 'kind': 'simulated'}
    assert 'token_hash' not in store.receivers()[0]
    created = store.receivers()[0]['created_at']
    store.set_receiver('adsb-sim', 'ADS-B模擬経路', 'simulated', receivers.token_hash('C' * 20))
    assert store.receivers()[0]['created_at'] == created and store.receivers()[0]['name'] == 'ADS-B模擬経路'
    assert store.receiver('adsb-sim')['token_hash'] == receivers.token_hash('C' * 20)
    assert store.delete_receiver('adsb-sim') and not store.delete_receiver('adsb-sim')


def test_cli_registers_with_a_token_from_stdin(tmp_path, monkeypatch, capsys):
    import io
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}/cli.db')
    monkeypatch.setattr('sys.stdin', io.StringIO(TOKEN + '\n'))
    assert receivers.main(['set', 'adsb-sim', '--simulated', '--token-stdin', '--name', '模擬']) == 0
    assert TOKEN not in capsys.readouterr().out
    assert receivers.main(['set', 'site-1']) == 0
    assert 'トークン' in capsys.readouterr().out
    receivers.main(['list'])
    out = capsys.readouterr().out
    assert 'adsb-sim' in out and 'simulated' in out and 'site-1' in out
    assert receivers.main(['remove', 'nobody']) == 1


def test_adsb_one_receiver_per_aircraft():
    now = [0.0]
    f, d = AdsbDuplicateFilter(window=10, clock=lambda: now[0]), Decoder()
    assert 'duplicate_of' not in f.mark(d.parse(padsb(), 'rx:a'))
    assert f.mark(d.parse(padsb(lat=35.51), 'rx:b'))['duplicate_of'] == 'rx:a'
    assert 'duplicate_of' not in f.mark(d.parse(padsb(icao='86D3A2'), 'rx:b'))   # another aircraft
    now[0] = 5
    assert 'duplicate_of' not in f.mark(d.parse(padsb(lat=35.52), 'rx:a'))         # its own receiver
    now[0] = 16                                                                     # rx:a silent for 11 s
    assert 'duplicate_of' not in f.mark(d.parse(padsb(lat=35.53), 'rx:b'))
    assert f.mark(d.parse(padsb(lat=35.54), 'rx:a'))['duplicate_of'] == 'rx:b'
    assert f.flagged == 2
    assert 'duplicate_of' not in AdsbDuplicateFilter(window=0).mark(d.parse(padsb(), 'rx:b'))


def test_introduction_flags_and_acknowledgements():
    line = receivers.hello_line('site-1', TOKEN, 'A')
    assert receivers.parse_hello(line) == ('site-1', TOKEN) and receivers.hello_flags(line) == 'A'
    assert receivers.hello_flags(receivers.hello_line('site-1', TOKEN)) == ''
    assert receivers.hello_flags(line[:-2] + '00') == ''                 # a bad checksum has no flags
    assert receivers.ack_line(42) == b'$PENMA,42*' + receivers.checksum('PENMA,42').encode() + b'\r\n'
