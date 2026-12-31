import json
import socket
import time
import pytest
from pyais.encode import encode_dict
from app.parser import AIS_TYPE_NAMES, Decoder, checksum

GGA='$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47'
def sentence(body): return '$'+body+'*'+checksum(body)

def test_gga_and_invalid_checksum():
    d=Decoder(); r=d.parse(GGA,'a')
    assert r['status']=='ok' and r['latitude']==pytest.approx(48.1173)
    assert r['longitude']==pytest.approx(11.5166667)
    assert d.parse(GGA[:-2]+'00','a')['status']=='error'
    assert d.parse(GGA.split('*')[0],'a')['checksum_valid'] is None

def test_gn_rmc_invalid_fix_and_time():
    d=Decoder()
    r=d.parse(sentence('GNRMC,120000.00,A,3530.000,N,13942.000,E,12.4,90.0,230926,,,A'),'a')
    assert r['event_time']=='2026-09-23T12:00:00+00:00'
    assert r['latitude']==35.5
    r=d.parse(sentence('GNRMC,120000.00,V,3530.000,N,13942.000,E,12.4,90.0,230926,,,A'),'a')
    assert r['latitude'] is None

def test_unsupported_retained():
    r=Decoder().parse(sentence('GPXYZ,1,2,3'),'a')
    assert r['status']=='unsupported' and r['raw'].startswith('$GPXYZ')

def test_ais_multipart_source_isolation_and_expiry():
    parts=encode_dict({'msg_type':5,'mmsi':431234567,'shipname':'TEST SHIP'},talker_id='AI')
    assert len(parts)==2
    d=Decoder(ttl=.01)
    assert d.parse(parts[0],'a')['status']=='pending'
    assert d.parse(parts[1],'b')['status']=='error'
    r=d.parse(parts[1],'a')
    assert r['status']=='ok' and r['mmsi']=='431234567' and 'TEST SHIP' in r['decoded']['shipname']
    d.parse(parts[0],'a'); time.sleep(.02); d.expire()
    assert not d.groups and d.expired==1

def test_ais_unavailable_position():
    p=encode_dict({'msg_type':1,'mmsi':431234567,'lat':91,'lon':181},talker_id='AI')[0]
    r=Decoder().parse(p,'a');assert r['status']=='ok' and r['latitude'] is None


def test_legacy_ais_type_zero_is_retained():
    p='!AIVDM,1,1,,B,0S9edj0P03PecbBN`ja@0?w42cFC,0*7C'
    r=Decoder().parse(p,'legacy')
    assert r['status']=='ok' and r['ais_type']==0


AIS_TYPE_SAMPLES = {
    0: '!AIVDM,1,1,,B,0S9edj0P03PecbBN`ja@0?w42cFC,0*7C',
    1: '!AIVDO,1,1,,A,1S9edj?003PecbBN`ja@0?w5R000,0*24',
    2: '!AIVDM,1,1,,A,23aFfl0P00PCR?0MEB@h0?w020S7,0*68',
    3: '!AIVDM,1,1,,A,35NSH95001G?wopE`beasVk@0E5:,0*6F',
    4: '!AIVDO,1,1,,A,44R33:1uUK2F`q?mP0@@GoQ00000,0*08',
    5: (
        '!AIVDM,2,1,0,B,55?MbV02;H;s<HtKP00EHE:0@T4@Dl0000000000L961O5Gf0P3QEp6ClRh0,0*75',
        '!AIVDM,2,2,0,B,00000000000,2*27',
    ),
    6: '!AIVDM,1,1,,B,6B?n;be:cbapald3c;i6?Ow4,0*78',
    7: '!AIVDO,1,1,,A,739UOj0jFs9R0000000000000000,0*6D',
    8: '!AIVDM,1,1,,B,85Mwp`1Kf0>dg4Huwt@,2*5B',
    9: '!AIVDO,1,1,,A,91b55wi;hbOS@OdQAC062Ch2089h,0*31',
    10: '!AIVDO,1,1,,A,:6TMCD1GOS60,0*5A',
    11: '!AIVDM,1,1,,B,;4R33:1uUK2F`q?mOt@@GoQ00000,0*5D',
    12: '!AIVDO,1,1,,A,<42Lati0W:Ov=C7P6B?=Pjoihhjhqq,0*1B',
    13: '!AIVDM,1,1,,A,=39UOj0jFs9R,0*65',
    14: '!AIVDO,1,1,,A,>5?Per18=HB1U:1@E=B0m<L,2*53',
    15: '!AIVDO,1,1,,A,?h3Ovn1GP<K0<P@59a00000000000,2*05',
    16: '!AIVDO,1,1,,A,@01uEO@mMk7P<P0007R@0000,0*0F',
    17: '!AIVDO,1,1,,A,A0476BQ>J@`<h0>dg4Huwt@,2*36',
    18: '!AIVDO,1,1,,A,B5NJ;PP2aUl4ot5Isbl6GwsUkP06,0*35',
    19: '!AIVDO,1,1,,A,C5N3SRP0=nJGEBT>NhWAwwo862PaLELTBJ:V00000000S0D:R220,0*25',
    20: '!AIVDO,1,1,,A,D028rqP<QNfp000000000000000,2*0E',
    21: '!AIVDO,1,1,,A,E4eHJhPR37q0000000000000000KUOSc=rq4h00000a@2000000000000000,4*39',
    22: '!AIVDO,1,1,,A,F0@W>gCP00PH=JrN84000?hB0000,0*75',
    23: '!AIVDO,1,1,,A,G02:Kn01R`sn@291nj600000900,2*13',
    24: '!AIVDO,1,1,,A,H52KMe@Pm>0Htt85800000000000,0*36',
    25: '!AIVDM,1,1,,A,I6Ki`kuVv6HT4SBbE@,4*49',
    26: '!AIVDM,1,1,,A,J6Ki`kuVv6HT4SBbE@Rck@,4*50',
    27: '!AIVDO,1,1,,A,K35E2b@U19PFdLbL,0*71',
    28: '!AIVDO,1,1,,A,L1mg=5@@G:uk?S:I0@ph>A5E>L@1,0*43',
}


@pytest.mark.parametrize('message_type', range(29))
def test_all_ais_message_types_are_decoded(message_type):
    decoder=Decoder()
    sample=AIS_TYPE_SAMPLES[message_type]
    parts=sample if isinstance(sample, tuple) else (sample,)
    rows=[decoder.parse(part, f'type:{message_type}') for part in parts]
    row=rows[-1]
    assert row['status']=='ok', (message_type, row)
    assert row['decoded']['msg_type']==message_type
    assert row['ais_type']==message_type
    assert row['ais_type_name']==AIS_TYPE_NAMES[message_type]


# Fixed wire fixtures include the addressed spare bits and variable Type 26
# trailer in ITU-R M.1371-6 tables 79/81. They intentionally do not use the
# pyais encoder, which omits those spare fields in version 3.2.3.
@pytest.mark.parametrize('message_type,addressed,structured,frame', [
    (25,False,False,'!AIVDM,1,1,,A,I6Ki`kjbE@,4*79'),
    (25,False,True, '!AIVDM,1,1,,A,I6Ki`klB=:aE,0*7D'),
    (25,True,False, '!AIVDM,1,1,,A,I6Ki`kqVv6HTbUD,2*7A'),
    (25,True,True,  '!AIVDM,1,1,,A,I6Ki`kuVv6HT4SBbE@,4*49'),
    (26,False,False,'!AIVDM,1,1,,A,J6Ki`kjbE@Rck@,4*60'),
    (26,False,True, '!AIVDM,1,1,,A,J6Ki`klB=:aE2:g=,0*2C'),
    (26,True,False, '!AIVDM,1,1,,A,J6Ki`kqVv6HTbUD8btl,2*3B'),
    (26,True,True,  '!AIVDM,1,1,,A,J6Ki`kuVv6HT4SBbE@Rck@,4*50'),
])
def test_binary_variants_keep_only_application_bits(message_type,addressed,structured,frame):
    row=Decoder().parse(frame,'binary')
    assert row['status']=='ok',row
    data=row['decoded']
    assert data['msg_type']==message_type
    assert data['addressed'] is addressed and data['structured'] is structured
    assert data['data']=='aa55' and data['data_bit_length']==16
    assert row['latitude'] is None and row['longitude'] is None
    if addressed:
        assert data['dest_mmsi']==431888777 and data['destination_spare']==0
    if structured:
        assert data['app_id']==0x1234 and data['dac']==72 and data['fid']==52
    else:
        assert 'app_id' not in data
    if message_type==26:
        assert data['radio']==0x8abcd and data['radio_spare']==0
        assert data['communication_state_selector']==1 and data['communication_state']==0xabcd
    assert json.loads(json.dumps(row))['decoded']==data


@pytest.mark.parametrize('frame', [
    '!AIVDM,1,1,,A,J6Ki`kjbE@Rck@,4*60',
    '!AIVDM,1,1,,A,I6Ki`kuVv6HT4SBbE@,4*49',
])
def test_binary_truncation_is_an_error(frame):
    fields=frame[1:].split('*')[0].split(',')
    fields[5]=fields[5][:8]
    fields[6]='0'
    body=','.join(fields)
    row=Decoder().parse('!'+body+'*'+checksum(body),'truncated')
    assert row['status']=='error' and row['raw'].startswith('!AIVDM')


def test_type26_multipart_preserves_large_binary_and_radio():
    frames=["!AIVDM,3,1,7,A,J6Ki`kuVv6HT4SBbEJaEbUFbEJaEbUFbEJaEbUFbEJaEbUFbEJaEbUFbEJaE,0*6D","!AIVDM,3,2,7,A,bUFbEJaEbUFbEJaEbUFbEJaEbUFbEJaEbUFbEJaEbUFbEJaEbUFbEJaEbUFb,0*3B","!AIVDM,3,3,7,A,EJaEbUFbEJaEbUFbEJaEbUFbEJaEbUFbEJaEbUFbEJaE2:g=,0*50"]
    decoder=Decoder()
    rows=[decoder.parse(frame,'multi-binary') for frame in frames]
    assert [row['status'] for row in rows]==['pending','pending','ok']
    data=rows[-1]['decoded']
    assert data['data']=='aa55'*56 and data['data_bit_length']==896
    assert data['dest_mmsi']==431888777 and data['app_id']==0x1234
    assert data['radio']==0x8abcd and data['radio_spare']==0


def test_type17_signed_coordinates_and_no_correction_position():
    row=Decoder().parse('!AIVDM,1,1,,A,A6Ki`kjp>CChh0,4*68','reference')
    assert row['status']=='ok'
    assert row['latitude']==-37.75 and row['longitude']==-122.5
    assert row['decoded']['data']=='' and row['decoded']['data_bit_length']==0
    unavailable=Decoder().parse('!AIVDM,1,1,,A,A6Ki`kib3Qba00,4*16','reference')
    assert unavailable['status']=='ok' and unavailable['latitude'] is None
    assert unavailable['decoded']['lat']==91 and unavailable['decoded']['lon']==181
    positive=Decoder().parse(AIS_TYPE_SAMPLES[17],'reference')
    assert positive['longitude']==pytest.approx(133.82)
    assert positive['latitude']==pytest.approx(34.303333)


@pytest.mark.parametrize('frame,message_type', [
    ('!AIVDO,1,1,,A,F6Ki`kh00005hLQJ?;NS2gj00000,0*09',22),
    ('!AIVDO,1,1,,A,G6Ki`kjp>@e7UgAQGq000000000,2*6C',23),
])
def test_region_coordinates_use_degrees_without_vessel_position(frame,message_type):
    row=Decoder().parse(frame,'area');data=row['decoded']
    assert row['status']=='ok' and data['msg_type']==message_type
    assert (data['ne_lon'],data['ne_lat'],data['sw_lon'],data['sw_lat'])==(-122.5,38.5,-123.5,37.5)
    assert row['latitude'] is None and row['longitude'] is None


def test_type24_parts_auxiliary_and_type19_preserve_identity(tmp_path):
    from app.store import Store
    store=Store(f'sqlite:///{tmp_path}/identities.db')
    decoder=Decoder();mmsi=431777999
    def save(fields):
        rows=[decoder.parse(part,'identity') for part in encode_dict(fields,talker_id='AI')]
        assert rows[-1]['status']=='ok',rows[-1]
        store.add(rows)
        return rows[-1]
    try:
        save({'msg_type':5,'mmsi':mmsi,'shipname':'INITIAL','imo':1234567})
        save({'msg_type':19,'mmsi':mmsi,'shipname':'CLASS B','lat':35.65,'lon':139.75})
        save({'msg_type':24,'mmsi':mmsi,'partno':0,'shipname':'PART A'})
        part_b=save({'msg_type':24,'mmsi':mmsi,'partno':1,'callsign':'CALL123','ship_type':70,'to_bow':40})
        assert part_b['decoded']['callsign']=='CALL123' and part_b['decoded']['to_bow']==40
        save({'msg_type':24,'mmsi':mmsi,'partno':0,'shipname':'@@ @'})
        assert store.identity(str(mmsi))=={'mmsi':str(mmsi),'imo':'1234567','shipname':'PART A'}
        auxiliary=save({'msg_type':24,'mmsi':981234567,'partno':1,'mothership_mmsi':431888777})
        assert auxiliary['decoded']['mothership_mmsi']==431888777
        persisted=store.recent(mmsi=str(mmsi))
        assert any(r['decoded'].get('callsign')=='CALL123' for r in persisted)
    finally:
        store.engine.dispose()

@pytest.fixture(scope='module')
def client(tmp_path_factory):
    import os
    root=tmp_path_factory.mktemp('server')
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as tcp:
        tcp.bind(('127.0.0.1',0)); tcp_port=tcp.getsockname()[1]
    ports=[]
    for _ in range(3):
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as raw:
            raw.bind(('127.0.0.1',0)); ports.append(raw.getsockname()[1])
    raw_port,avr_in,avr_out=ports
    os.environ.update(APP_TOKEN='test-token-with-at-least-24-chars',DATA_DIR=str(root),
                      DATABASE_URL=f'sqlite:///{root}/test.db',UDP_PORT=str(port),TCP_PORT=str(tcp_port),
                      RAW_OUT_PORT=str(raw_port),AVR_IN_PORT=str(avr_in),AVR_OUT_PORT=str(avr_out))
    import app.main as main
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c: yield c,main,port

def login(c):
    assert c.post('/api/login',json={'token':'test-token-with-at-least-24-chars'}).status_code==200

def test_auth_and_origin(client):
    c,_,_=client
    assert c.get('/api/stats').status_code==401
    assert c.post('/api/login',json={'token':'wrong'}).status_code==401
    login(c)
    assert c.post('/api/udp/stop',headers={'Origin':'https://evil.example'}).status_code==403
    assert c.get('/ready').status_code==200

def test_real_udp_ws_and_export(client):
    c,main,port=client;login(c)
    with c.websocket_connect('/ws') as ws:
        assert ws.receive_json()['type']=='hello'
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.sendto((GGA+'\r\n'+GGA+'\r\n').encode(),('127.0.0.1',port))
        msg=ws.receive_json();assert msg['type']=='events' and len(msg['rows'])==2
    assert c.get('/api/stats').json()['runtime']['datagrams']==1
    geo=c.get('/api/export/geojson').json()
    assert len(geo['features'])==2 and geo['features'][0]['geometry']['coordinates'][0]==pytest.approx(11.5166667)
    assert len(c.get('/api/export/jsonl').text.splitlines())==2
    assert c.get('/api/events?limit=0').status_code==422

def test_file_progress_errors_and_persistence(client):
    c,main,_=client;login(c)
    r=c.post('/api/files?filename=../../example.log',content=(GGA+'\nBAD\n'+GGA[:-2]+'00\n').encode())
    assert r.status_code==202;job_id=r.json()['id']
    for _ in range(200):
        job=next(j for j in c.get('/api/jobs').json() if j['id']==job_id)
        if job['status']=='completed': break
        time.sleep(.01)
    assert job['status']=='completed' and job['ok']==1 and job['error']==2
    assert job['filename']=='example.log'
    events=c.get('/api/events',params={'source':'file:'+job_id}).json()
    assert len(events)==3
    from app.store import Store
    store=Store(str(main.state.store.engine.url))
    assert store.stats()['total']>=5 and store.load_jobs()[0]['id']==job_id
    store.engine.dispose()

def test_upload_limit_and_pause(client):
    c,main,port=client;login(c)
    assert c.post('/api/files',content=b'a',headers={'Content-Length':str(main.MAX_FILE+1)}).status_code==413
    c.post('/api/udp/stop');before=c.get('/api/stats').json()['runtime']['datagrams']
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s: s.sendto(GGA.encode(),('127.0.0.1',port))
    time.sleep(.05)
    assert c.get('/api/stats').json()['runtime']['datagrams']==before
    c.post('/api/udp/start')

def test_emulator_tcp_end_to_end(client):
    c,main,_=client;login(c)
    import sys
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ais'/'simulator'))
    from server import Simulator
    emulator=Simulator()
    emulator.config.interval=.2
    frames=emulator.generate()
    assert any(line.startswith('!AIVDM') for line in frames)
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
        sock.connect(('127.0.0.1',main.TCP_PORT))
        sock.sendall(('\r\n'.join(frames)+'\r\n').encode())
        for _ in range(200):
            if c.get('/api/stats').json()['runtime']['tcp_sentences']>=len(frames):break
            time.sleep(.01)
    for _ in range(200):
        events=c.get('/api/events?limit=100').json()
        if any(r['source'].startswith('tcp:') and r['mmsi']=='431234567' for r in events):break
        time.sleep(.01)
    assert any(r['source'].startswith('tcp:') and r['sentence_type']=='RMC' and r['latitude'] for r in events)
    assert any(r['source'].startswith('tcp:') and r['sentence_type']=='VDM' and r['mmsi']=='431234567' for r in events)
    assert c.get('/health').json()['tcp_port']==main.TCP_PORT


@pytest.mark.parametrize('input_kind',['udp','tcp','file'])
def test_all_types_ingest_publish_persist_and_export(client,input_kind,monkeypatch):
    c,main,port=client;login(c)
    # Each input kind resends the same frames from a new source; this test is about ingest, not dedup.
    monkeypatch.setattr(main.state.ais_dedup,'window',0)
    frames=[];expected={}
    for message_type,sample in AIS_TYPE_SAMPLES.items():
        parts=sample if isinstance(sample,tuple) else (sample,)
        frames.extend(parts)
        decoder=Decoder()
        expected[message_type]=[decoder.parse(part,'expected') for part in parts][-1]['decoded']
    payload=('\r\n'.join(frames)+'\r\n').encode()
    with c.websocket_connect('/ws') as ws:
        assert ws.receive_json()['type']=='hello'
        if input_kind=='file':
            response=c.post('/api/files?filename=ais-all-types.log',content=payload)
            assert response.status_code==202
            job_id=response.json()['id'];source='file:'+job_id
            for _ in range(200):
                job=next(j for j in c.get('/api/jobs').json() if j['id']==job_id)
                if job['status']=='completed':break
                time.sleep(.01)
            assert job['status']=='completed' and job['ok']==29 and job['pending']==1 and job['error']==0
        else:
            protocol=socket.SOCK_DGRAM if input_kind=='udp' else socket.SOCK_STREAM
            with socket.socket(socket.AF_INET,protocol) as sock:
                sock.connect(('127.0.0.1',port if input_kind=='udp' else main.TCP_PORT))
                source=f'{input_kind}:127.0.0.1:{sock.getsockname()[1]}'
                sock.sendall(payload)
        published=[]
        while len(published)<len(frames):
            message=ws.receive_json()
            assert message['type']=='events'
            published.extend(message['rows'])
        assert {r['ais_type'] for r in published if r['status']=='ok'}==set(range(29))
    for _ in range(200):
        events=c.get('/api/events',params={'source':source,'limit':100}).json()
        if len(events)==len(frames):break
        time.sleep(.01)
    assert len(events)==len(frames)
    assert {r['raw'] for r in events}==set(frames)
    actual={r['ais_type']:r['decoded'] for r in events if r['status']=='ok'}
    assert actual==expected
    exported=[json.loads(line) for line in c.get('/api/export/jsonl',params={'source':source}).text.splitlines()]
    assert {r['ais_type']:r['decoded'] for r in exported if r['status']=='ok'}==expected
    from app.store import Store
    reopened=Store(str(main.state.store.engine.url))
    try:
        assert {r['ais_type']:r['decoded'] for r in reopened.recent(100,source=source) if r['status']=='ok'}==expected
    finally:
        reopened.engine.dispose()

def test_watchlist_matches_mmsi_and_imo_and_persists_alerts(client):
    c,main,port=client;login(c)
    a={'mmsi':'431555111','name':'監視船A','notes':'確認対象'}
    b={'imo':'1234567','name':'監視船B','notes':''}
    assert c.post('/api/watchlist',json={'name':'no identifiers'}).status_code==422
    assert c.post('/api/watchlist',json={'mmsi':'123','name':'bad'}).status_code==422
    first=c.post('/api/watchlist',json=a);second=c.post('/api/watchlist',json=b)
    assert first.status_code==201 and second.status_code==201
    conflict=c.post('/api/watchlist',json={'mmsi':a['mmsi'],'name':'duplicate'})
    assert conflict.status_code==409 and conflict.json()['existing'][0]['id']==first.json()['id']
    assert c.put('/api/watchlist/'+str(first.json()['id']),json={'imo':b['imo'],'name':'collision'}).status_code==409
    parts=encode_dict({'msg_type':5,'mmsi':a['mmsi'],'imo':int(b['imo']),'shipname':'WATCH VESSEL'},talker_id='AI')
    with c.websocket_connect('/ws') as ws:
        assert ws.receive_json()['type']=='hello'
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.sendto(('\r\n'.join(parts)+'\r\n').encode(),('127.0.0.1',port))
        alerts=[]
        for _ in range(3):
            msg=ws.receive_json()
            alerts+=msg.get('alerts',[])
            if len(alerts)==2:break
        assert {v['matched_by'] for v in alerts}=={'MMSI','IMO'}
    assert c.get('/api/identities/'+a['mmsi']).json()['imo']==b['imo']
    assert len(c.get('/api/watch-alerts').json())==2
    # Type 1 has no IMO field; matching uses the Type 5 identity learned above.
    from datetime import datetime, timedelta, timezone
    with main.state.store.engine.begin() as db:
        db.execute(main.state.store.watch.update().where(main.state.store.watch.c.id==second.json()['id'])
                   .values(last_alert_at=(datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat()))
    position=encode_dict({'msg_type':1,'mmsi':a['mmsi'],'lat':35.65,'lon':139.75},talker_id='AI')[0]
    main.state.store.add([Decoder().parse(position,'test:identity')])
    assert c.get('/api/watch-alerts').json()[0]['matched_by']=='IMO'
    location=c.get('/api/vessels/'+a['mmsi']+'/position')
    assert location.status_code==200 and location.json()['latitude']==pytest.approx(35.65)
    assert c.get('/api/vessels/431999999/position').status_code==404
    assert c.get('/api/vessels/invalid/position').status_code==422
    assert c.put('/api/watchlist/'+str(first.json()['id']),json={**a,'name':'更新済み'}).json()['name']=='更新済み'
    assert c.delete('/api/watchlist/'+str(first.json()['id'])).status_code==200
    assert c.delete('/api/watchlist/'+str(second.json()['id'])).status_code==200
    assert c.get('/api/watchlist').json()==[]

def test_delete_saved_database_data_requires_confirmation_and_pauses_ingest(client):
    c,main,port=client
    c.cookies.clear()
    assert c.request('DELETE','/api/data',json={'confirm':'全件削除','expected_total':0}).status_code==401
    login(c)
    total=c.get('/api/stats').json()['total']
    watched=c.post('/api/watchlist',json={'mmsi':'431777333','name':'保持対象'}).json()
    assert total>0 and c.get('/api/jobs').json()
    assert c.request('DELETE','/api/data',json={'confirm':'全件削除','expected_total':total},
                    headers={'Origin':'https://evil.example'}).status_code==403
    assert c.request('DELETE','/api/data',json={'confirm':'wrong','expected_total':total}).status_code==400
    main.state.jobs['busy']={'status':'running'}
    try:
        assert c.request('DELETE','/api/data',json={'confirm':'全件削除','expected_total':total}).status_code==409
    finally:
        main.state.jobs.pop('busy')
    assert c.get('/api/stats').json()['total']==total
    with c.websocket_connect('/ws') as ws:
        assert ws.receive_json()['type']=='hello'
        response=c.request('DELETE','/api/data',json={'confirm':'全件削除','expected_total':total})
        assert response.status_code==200
        assert response.json()['events_deleted']==total
        assert response.json()['jobs_deleted']>=1
        assert response.json()['source_files_kept']
        assert ws.receive_json()['type']=='reset'
    assert c.get('/api/stats').json()['total']==0
    assert not c.get('/api/stats').json()['udp_enabled']
    assert c.get('/api/events').json()==[] and c.get('/api/jobs').json()==[]
    assert main.state.store.load_jobs()==[]
    assert c.get('/api/watchlist').json()[0]['id']==watched['id']
    assert c.get('/api/watch-alerts').json()==[]
    c.delete('/api/watchlist/'+str(watched['id']))
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        s.sendto(GGA.encode(),('127.0.0.1',port))
    time.sleep(.02)
    assert c.get('/api/stats').json()['total']==0
    assert c.post('/api/udp/start').status_code==200
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
        s.sendto(GGA.encode(),('127.0.0.1',port))
    for _ in range(200):
        if c.get('/api/stats').json()['total']==1:break
        time.sleep(.01)
    assert c.get('/api/stats').json()['total']==1


def test_padsb_over_tcp_and_icao_filter(client):
    c,main,_=client;login(c)
    jal='$'+'PADSB,86D3A1,JAL123,35.549400,139.779800,12500,420.0,287.0,-1472,3'
    jal+='*'+checksum(jal[1:])
    with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:
        sock.sendall((jal+'\r\n').encode())
        for _ in range(200):
            rows=c.get('/api/events?icao=86D3A1').json()
            if rows:break
            time.sleep(.01)
    assert rows and rows[0]['icao']=='86D3A1' and rows[0]['source'].startswith('tcp:')
    assert c.get('/api/events?icao=86d3a1').status_code==422

def test_store_purge_removes_only_expired_history(tmp_path):
    from datetime import datetime, timedelta, timezone
    from app.store import Store
    store=Store(f'sqlite:///{tmp_path}/purge.db')
    now=datetime.now(timezone.utc)
    store.watch_save({'mmsi':'431000001','name':'保持'})
    rows=[]
    for hours in (30,25,1):
        row=Decoder().parse(GGA,'a',(now-timedelta(hours=hours)).isoformat()); rows.append(row)
    store.add(rows)
    with store.engine.begin() as c:
        c.execute(store.alerts.insert().values(watch_id=1,event_id=rows[0]['id'],received_at=rows[0]['received_at']))
    result=store.purge(now-timedelta(hours=24),chunk=1)
    assert result=={'events_deleted':2,'alerts_deleted':1}
    assert [r['id'] for r in store.recent()]==[rows[2]['id']]
    assert len(store.watchlist())==1
    store.set_setting('retention',{'hours':6,'auto_delete':False})
    assert store.get_setting('retention')=={'hours':6,'auto_delete':False}
    assert store.get_setting('missing',{'x':1})=={'x':1}

def test_store_trim_keeps_the_newest_events(tmp_path):
    from datetime import datetime, timedelta, timezone
    from app.store import Store
    store=Store(f'sqlite:///{tmp_path}/trim.db')
    now=datetime.now(timezone.utc)
    rows=[Decoder().parse(GGA,'a',(now-timedelta(minutes=m)).isoformat()) for m in (5,4,3,2,1)]
    store.add(rows)
    with store.engine.begin() as c:
        c.execute(store.alerts.insert().values(watch_id=1,event_id=rows[0]['id'],received_at=rows[0]['received_at']))
    assert store.trim(2,chunk=2)=={'events_deleted':3,'alerts_deleted':1}
    assert sorted(r['id'] for r in store.recent())==sorted(r['id'] for r in rows[3:])
    assert store.trim(2)=={'events_deleted':0,'alerts_deleted':0}

def test_retention_limits_cap_period_and_event_count(client, monkeypatch):
    from datetime import datetime, timezone
    c,main,_=client;login(c)
    monkeypatch.setattr(main,'RETENTION_MAX_HOURS',48.0)
    monkeypatch.setattr(main,'MAX_EVENTS',2)
    r=c.put('/api/retention',json={'hours':72,'auto_delete':True})
    assert r.status_code==422 and '48' in r.json()['detail']
    assert c.get('/api/retention').json()['max_hours']==48.0
    now=datetime.now(timezone.utc).isoformat()
    main.state.store.add([Decoder().parse(GGA,f'cap{i}',now) for i in range(4)])
    r=c.put('/api/retention',json={'hours':48,'auto_delete':False}).json()
    assert r['max_events']==2 and r['last']['events_deleted']>=2
    assert len(main.state.store.recent())<=2
    c.put('/api/retention',json={'hours':24,'auto_delete':True})

def test_retention_settings_default_update_and_purge(client):
    from datetime import datetime, timedelta, timezone
    c,main,_=client;login(c)
    r=c.get('/api/retention').json()
    assert r['hours']==24 and r['auto_delete'] is True
    old=Decoder().parse(GGA,'old',(datetime.now(timezone.utc)-timedelta(hours=3)).isoformat())
    main.state.store.add([old])
    assert c.put('/api/retention',json={'hours':0,'auto_delete':True}).status_code==422
    assert c.put('/api/retention',json={'hours':12,'auto_delete':True},headers={'Origin':'https://evil.example'}).status_code==403
    r=c.put('/api/retention',json={'hours':5,'auto_delete':False}).json()
    assert r=={'hours':5,'auto_delete':False,'last':r['last'],'max_hours':None,'max_events':None}
    r=c.put('/api/retention',json={'hours':2,'auto_delete':False}).json()
    assert c.get('/api/events',params={'source':'old'}).json()  # disabled: nothing removed
    r=c.put('/api/retention',json={'hours':2,'auto_delete':True}).json()
    assert r['last']['events_deleted']>=1 and r['last']['run_at']
    assert c.get('/api/events',params={'source':'old'}).json()==[]
    assert main.state.store.get_setting('retention')=={'hours':2,'auto_delete':True}
    c.put('/api/retention',json={'hours':24,'auto_delete':True})


def test_raw_output_relays_received_text_unchanged_and_exports_it(client):
    c,main,_=client;login(c)
    adsb='$'+'PADSB,86D3A2,ANA456,35.600000,139.800000,8000,300.0,90.0,0,3'
    adsb+='*'+checksum(adsb[1:])
    sent=[GGA, adsb, sentence('GPXYZ,raw,as,is'), '!AIVDM,1,1,,B,0S9edj0P03PecbBN`ja@0?w42cFC,0*7C']
    invalid=[GGA[:-2]+'00', GGA.split('*')[0], sentence('PADSB,86D3A2,ANA456,95,139,1,1,1,1,3')]
    with socket.create_connection(('127.0.0.1',main.state.relay.port),timeout=5) as out:
        for _ in range(200):
            if c.get('/api/stats').json()['raw_out']['raw_out_clients']==1: break
            time.sleep(.01)
        with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:
            mixed=[sent[0],invalid[0],sent[1],invalid[1],sent[2],invalid[2],sent[3]]
            sock.sendall(''.join(line+'\r\n' for line in mixed).encode())
        received=b''
        while received.count(b'\r\n')<len(sent): received+=out.recv(65536)
    assert received.decode().split('\r\n')[:-1]==sent
    stats=c.get('/api/stats').json()['raw_out']
    assert stats['raw_out_sentences']>=len(sent) and stats['raw_out_dropped']==0
    assert stats['raw_out_invalid_skipped']>=len(invalid)
    # The relay sends before the DB write, so the history export can trail the live output briefly.
    for _ in range(200):
        exported=c.get('/api/export/nmea'); lines=exported.text.split('\r\n')
        if all(line in lines for line in sent): break
        time.sleep(.01)
    assert exported.headers['content-type'].startswith('text/plain')
    assert all(line in lines for line in sent) and not any(line in lines for line in invalid)
    assert c.get('/api/export/nmea?icao=86D3A2').text==adsb+'\r\n'
    assert c.get('/api/export/xml').status_code==400

def test_raw_output_udp_destinations_and_loop_guard():
    import asyncio
    from app.relay import RawRelay, parse_destinations
    assert parse_destinations('udp://192.168.1.30:10110, host.docker.internal:2000')==[
        ('192.168.1.30',10110),('host.docker.internal',2000)]
    for bad in ('127.0.0.1:10110','localhost:10110','nohost','x:99999'):
        with pytest.raises(ValueError): parse_destinations(bad,10110)
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as rx:
        rx.bind(('127.0.0.1',0)); rx.settimeout(2)
        async def run():
            relay=RawRelay(0,udp=[('127.0.0.1',rx.getsockname()[1])])
            await relay.start()
            relay.publish([{'raw':GGA+'\r\n','checksum_valid':True,'status':'ok'},
                           {'raw':GGA[:-2]+'00','checksum_valid':False,'status':'error'},
                           {'raw':GGA,'checksum_valid':True,'status':'error'}])
            await asyncio.sleep(.05); await relay.stop()
            return relay.metrics
        metrics=asyncio.run(run())
        assert rx.recv(1024)==(GGA+'\r\n').encode()
        rx.settimeout(.1)
        with pytest.raises(socket.timeout): rx.recv(1024)
    assert metrics['raw_out_sentences']==1 and metrics['raw_out_invalid_skipped']==2


def test_adsb_avr_frames_leave_from_main_app_unchanged_crc_valid_only(client):
    c,main,_=client;login(c)
    ident='8D4840D6202CC371C32CE0576098'; pos='8D40621D58C382D690C8AC2863A7'
    stamped='@0123456789AB'+pos+';'
    corrupt='*'+pos[:-1]+('0' if pos[-1]!='0' else '1')+';'
    with socket.create_connection(('127.0.0.1',main.state.avr_relay.port),timeout=5) as out:
        for _ in range(200):
            if c.get('/api/stats').json()['avr_out']['raw_out_clients']==1: break
            time.sleep(.01)
        with socket.create_connection(('127.0.0.1',main.AVR_IN_PORT)) as sock:
            sock.sendall(''.join(l+'\r\n' for l in
                [f'*{ident};',corrupt,'*8D4840D6;',stamped,'garbage',f'*{ident[:-2]}ZZ;']).encode())
        received=b''
        while received.count(b'\r\n')<2: received+=out.recv(4096)
    assert received.decode().split('\r\n')[:-1]==[f'*{ident};',stamped]
    stats=c.get('/api/stats').json()
    assert stats['runtime']['avr_frames']>=2 and stats['runtime']['avr_rejected']>=4
    assert stats['avr_out']['raw_out_sentences']>=2
    from app.relay import avr_line
    assert avr_line(f' *{ident.lower()}; ')==f'*{ident.lower()};\r\n' and avr_line('@12'+pos+';') is None

def test_ais_duplicate_filter_flags_copies_from_other_receivers():
    from app.parser import AisDuplicateFilter
    now=[0.0];dedup=AisDuplicateFilter(window=10,clock=lambda:now[0])
    parts_a=encode_dict({'msg_type':5,'mmsi':431999001,'shipname':'DEDUP TEST'},talker_id='AI',seq_id=1,radio_channel='A')
    parts_b=encode_dict({'msg_type':5,'mmsi':431999001,'shipname':'DEDUP TEST'},talker_id='AI',seq_id=7,radio_channel='B')
    da,db=Decoder(),Decoder()
    def mark(decoder,text,source):
        row=decoder.parse(text,source);return dedup.mark(row,decoder.completed_parts)
    first=[mark(da,p,'tcp:10.0.0.1:5000') for p in parts_a]
    assert first[-1]['status']=='ok' and not any('duplicate_of' in r for r in first)
    # Another receiver numbers the fragments and labels the channel differently: still the same message.
    copy=[mark(db,p,'tcp:10.0.0.2:6000') for p in parts_b]
    assert copy[-1]['status']=='ok' and all(r['duplicate_of']=='tcp:10.0.0.1:5000' for r in copy)
    # The same receiver repeating itself is not a cross-receiver duplicate.
    assert 'duplicate_of' not in dedup.mark(Decoder().parse(parts_a[0],'tcp:10.0.0.1:5000'))
    single=encode_dict({'msg_type':1,'mmsi':431999002,'lat':35.0,'lon':139.0},talker_id='AI')[0]
    assert 'duplicate_of' not in dedup.mark(Decoder().parse(single,'udp:a'))
    now[0]=5
    assert dedup.mark(Decoder().parse(single,'udp:b'))['duplicate_of']=='udp:a'
    now[0]=16
    assert 'duplicate_of' not in dedup.mark(Decoder().parse(single,'udp:c'))
    assert dedup.flagged==len(parts_b)+1
    # Different vessels: the second fragments can be identical text, which must not count as a copy.
    other=encode_dict({'msg_type':5,'mmsi':431999009,'shipname':'OTHER SHIP'},talker_id='AI',seq_id=2)
    assert other[1].split(',')[5]==parts_a[1].split(',')[5]
    dc=Decoder();assert not any('duplicate_of' in mark(dc,p,'tcp:10.0.0.3:7000') for p in other)
    gga=dedup.mark(Decoder().parse(GGA,'udp:x'));gga2=dedup.mark(Decoder().parse(GGA,'udp:y'))
    assert 'duplicate_of' not in gga and 'duplicate_of' not in gga2
    assert 'duplicate_of' not in AisDuplicateFilter(window=0).mark(Decoder().parse(single,'udp:z'))

def test_ais_from_two_receivers_is_stored_once(client):
    c,main,port=client;login(c)
    line=encode_dict({'msg_type':1,'mmsi':431999003,'lat':34.5,'lon':138.5},talker_id='AI')[0]
    sources=[]
    for _ in range(2):
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
            sock.connect(('127.0.0.1',main.TCP_PORT));sources.append(f'tcp:127.0.0.1:{sock.getsockname()[1]}')
            sock.sendall((line+'\r\n').encode())
    for _ in range(200):
        if c.get('/api/stats').json()['ais_duplicates']>=1:break
        time.sleep(.01)
    assert c.get('/api/stats').json()['ais_duplicates']>=1
    for _ in range(200):
        events=c.get('/api/events',params={'mmsi':'431999003'}).json()
        if events:break
        time.sleep(.01)
    assert len(events)==1 and events[0]['source']==sources[0] and 'duplicate_of' not in events[0]


def _hello(receiver_id, token):
    from app.receivers import hello_line
    return (hello_line(receiver_id, token) + '\r\n').encode()


def _padsb(icao, lat=35.5):
    body = f'PADSB,{icao},JAL123,{lat:.6f},139.779800,12500,420.0,287.0,-1472,3'
    return ('$' + body + '*' + checksum(body) + '\r\n').encode()


def _wait_rows(c, icao, count=1):
    for _ in range(300):
        rows = c.get(f'/api/events?icao={icao}').json()
        if len(rows) >= count: return rows
        time.sleep(.01)
    return rows


def test_receiver_introduction_tags_rows_and_is_not_relayed(client):
    from app.receivers import token_hash
    c,main,_=client;login(c)
    main.state.store.set_receiver('adsb-sim', 'ADS-B模擬経路', 'simulated', token_hash('S'*24))
    with socket.create_connection(('127.0.0.1',main.state.relay.port),timeout=5) as out:
        time.sleep(.1)
        with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:
            sock.sendall(_hello('adsb-sim','S'*24)+_padsb('B0AC01'))
            rows=_wait_rows(c,'B0AC01')
        out.settimeout(3)
        relayed=out.recv(65536).decode()
    assert rows[0]['source']=='rx:adsb-sim' and rows[0]['receiver']=='adsb-sim' and rows[0]['simulated'] is True
    assert '$PADSB,B0AC01' in relayed and 'PENMR' not in relayed and 'S'*24 not in relayed
    listed={r['id']:r for r in c.get('/api/receivers').json()['receivers']}
    assert listed['adsb-sim']['kind']=='simulated' and listed['adsb-sim']['sentences']>=1
    assert 'token_hash' not in listed['adsb-sim']
    # A wrong token in RECEIVER_AUTH=off: kept as an anonymous source.
    with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:
        sock.sendall(_hello('adsb-sim','W'*24)+_padsb('B0AC02'))
        rows=_wait_rows(c,'B0AC02')
    assert rows[0]['source'].startswith('tcp:') and 'simulated' not in rows[0]
    assert c.get('/api/stats').json()['runtime']['receiver_rejected']>=1


def test_received_aircraft_go_to_dds_once_per_received_line(client):
    """DDS (app.dds) gets the rows after the cross-receiver copies are taken out, from the live ingest path."""
    from app.dds import AircraftTable
    c,main,_=client;login(c)

    class Recorder:
        def __init__(self): self.aircraft=AircraftTable()
        def publish(self,rows):
            for row in rows: self.aircraft.take(row)
    main.state.dds=Recorder()
    try:
        with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:
            sock.sendall(_padsb('B0AC30'))
            assert _wait_rows(c,'B0AC30')
        assert main.state.dds.aircraft.aircraft['B0AC30'].has_position
    finally:
        main.state.dds=None


def test_adsb_from_two_receivers_is_stored_once(client):
    from app.receivers import token_hash
    c,main,_=client;login(c)
    main.state.store.set_receiver('site-a', 'A', 'real', token_hash('A'*24))
    main.state.store.set_receiver('site-b', 'B', 'real', token_hash('B'*24))
    with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as a, socket.create_connection(('127.0.0.1',main.TCP_PORT)) as b:
        a.sendall(_hello('site-a','A'*24)+_padsb('B0AC03',35.5))
        assert _wait_rows(c,'B0AC03')
        b.sendall(_hello('site-b','B'*24)+_padsb('B0AC03',35.51))
        a.sendall(_padsb('B0AC03',35.52))
        rows=_wait_rows(c,'B0AC03',2)
        time.sleep(.2)
        rows=c.get('/api/events?icao=B0AC03').json()
    assert {r['source'] for r in rows}=={'rx:site-a'} and len(rows)==2
    assert c.get('/api/stats').json()['adsb_duplicates']>=1


def test_receiver_auth_required(client, monkeypatch):
    from app.receivers import token_hash
    c,main,port=client;login(c)
    main.state.store.set_receiver('site-r', 'R', 'real', token_hash('R'*24))
    monkeypatch.setattr(main,'RECEIVER_AUTH','required')
    before=c.get('/api/stats').json()['runtime']
    with socket.create_connection(('127.0.0.1',main.TCP_PORT),timeout=5) as sock:   # no introduction: closed
        sock.sendall(_padsb('B0AC04'))
        assert sock.recv(1)==b''
    with socket.create_connection(('127.0.0.1',main.TCP_PORT),timeout=5) as sock:   # wrong token: closed
        sock.sendall(_hello('site-r','X'*24)+_padsb('B0AC04'))
        assert sock.recv(1)==b''
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:                      # UDP refused
        s.sendto(_padsb('B0AC04'),('127.0.0.1',port))
    with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:
        sock.sendall(_hello('site-r','R'*24)+_padsb('B0AC05'))
        rows=_wait_rows(c,'B0AC05')
    assert rows[0]['source']=='rx:site-r'
    time.sleep(.1)
    assert not c.get('/api/events?icao=B0AC04').json()
    after=c.get('/api/stats').json()['runtime']
    assert after['receiver_rejected']-before['receiver_rejected']==2 and after['udp_refused']>before['udp_refused']


def test_system_screen_api(client):
    from app.receivers import token_hash
    c,main,_=client;login(c)
    main.state.store.set_receiver('adsb-sim', 'ADS-B模擬経路', 'simulated', token_hash('S'*24))
    with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:
        sock.sendall(_padsb('B0AC10'))
        assert _wait_rows(c,'B0AC10')
    main.state.monitor.sample()
    body=c.get('/api/system').json()
    assert body['counters']['tcp_sentences']>=1 and body['counters']['stored']>=1
    assert body['db']['bytes']>0 and body['db']['rows']>=1 and body['db']['retention_hours']>0
    assert body['outputs']['raw']['port']==main.state.relay.port and body['watchdog']['configured'] is False
    assert body['outputs']['dds']=={'domain':None,'running':False}      # DDS_DOMAIN not set
    assert any(r['id']=='adsb-sim' for r in body['receivers'])
    assert c.get('/system').status_code==200
    hist=c.get('/api/system/history?hours=1').json()
    assert hist['hours']==1 and any(e['kind']=='started' for e in hist['events'])
    assert c.get('/api/system/history?hours=0').status_code==422


def _session(main, name, password):
    from fastapi.testclient import TestClient
    other = TestClient(main.app)
    r = other.post('/api/login', json={'name': name, 'password': password})
    return other, r


def test_admins_and_users(client, monkeypatch):
    c,main,_=client;login(c)
    assert c.get('/api/me').json()['role']=='admin' and c.get('/api/me').json()['setup_token'] is True
    assert c.post('/api/accounts',json={'name':'viewer','role':'user','password':'short'}).status_code==422
    assert c.post('/api/accounts',json={'name':'viewer','role':'user','password':'viewer-password'}).status_code==201
    assert c.post('/api/accounts',json={'name':'viewer','role':'user','password':'viewer-password'}).status_code==409
    assert 'password_hash' not in c.get('/api/accounts').json()['accounts'][0]
    user,r=_session(main,'viewer','viewer-password')
    assert r.status_code==200 and r.json()['role']=='user'
    assert user.get('/api/me').json()['role_label']=='利用者'
    assert user.get('/api/events').status_code==200 and user.get('/api/stats').status_code==200
    assert user.get('/api/export/jsonl').status_code==200
    assert user.post('/api/watchlist',json={'mmsi':'431999001','name':'利用者の登録','notes':''}).status_code==201
    for method,path in [('post','/api/udp/stop'),('put','/api/retention'),('delete','/api/data'),('post','/api/files'),
                        ('get','/api/system'),('get','/api/accounts'),('get','/api/receivers'),('post','/api/receivers')]:
        assert getattr(user,method)(path).status_code==403,(method,path)
    with user.websocket_connect('/ws') as ws: assert ws.receive_json()['type']=='hello'
    # A changed password ends the earlier sessions.
    assert user.post('/api/me/password',json={'current':'wrong','new':'viewer-password-2'}).status_code==400
    old=user.cookies.get('session')
    assert user.post('/api/me/password',json={'current':'viewer-password','new':'viewer-password-2'}).status_code==200
    assert user.get('/api/me').status_code==200
    from fastapi.testclient import TestClient
    stale=TestClient(main.app);stale.cookies.set('session',old)
    assert stale.get('/api/me').status_code==401
    # Disabled by an administrator: signed out at once, cannot sign in.
    assert c.put('/api/accounts/viewer',json={'disabled':True}).status_code==200
    assert user.get('/api/me').status_code==401
    assert _session(main,'viewer','viewer-password-2')[1].status_code==401
    assert c.put('/api/accounts/viewer',json={'disabled':False,'role':'admin'}).status_code==200
    promoted,r=_session(main,'viewer','viewer-password-2')
    assert r.json()['role']=='admin' and promoted.get('/api/system').status_code==200
    events=[e['kind'] for e in c.get('/api/system/history?hours=1').json()['events']]
    assert 'account_changed' in events and 'login_failed' in events
    main.state.login_failures.clear()


def test_visitors_without_sign_in(client, monkeypatch):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from app.receivers import token_hash
    c,main,_=client;login(c)
    main.state.store.set_receiver('pv-sim', 'S', 'simulated', token_hash('P'*24))
    main.state.store.set_receiver('pv-real', 'R', 'real', token_hash('Q'*24))
    guest=TestClient(main.app)
    # Off (the default): nothing without sign-in.
    for path in ('/api/me','/api/stats','/api/events'): assert guest.get(path).status_code==401
    with pytest.raises(WebSocketDisconnect):
        with guest.websocket_connect('/ws') as ws: ws.receive_json()
    monkeypatch.setattr(main,'PUBLIC_VIEW','on')
    me=guest.get('/api/me').json()
    assert me['role']=='guest' and not me['setup_token'] and c.get('/api/me').json()['role']=='admin'
    with guest.websocket_connect('/ws') as ws:
        assert ws.receive_json()['type']=='hello'
        for rid,token,icao in (('pv-real','Q'*24,'C0AC01'),('pv-sim','P'*24,'C0AC02')):
            with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:
                sock.sendall(_hello(rid,token)+_padsb(icao)); assert _wait_rows(c,icao)
        with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:      # no introduction: not simulated
            sock.sendall(_padsb('C0AC03')); assert _wait_rows(c,'C0AC03')
        msg=ws.receive_json()
        assert msg['type']=='events' and [r['icao'] for r in msg['rows']]==['C0AC02'] and msg['alerts']==[]
    rows=guest.get('/api/events?limit=2000').json()
    assert rows and all(r['simulated'] is True and r['source'].startswith('rx:') for r in rows)
    assert guest.get('/api/events?icao=C0AC02').json()
    for query in ('icao=C0AC01','icao=C0AC03','source=rx:pv-real'): assert guest.get('/api/events?'+query).json()==[]
    # Rows kept from when a receiver was real stay hidden after it is registered again as simulated.
    main.state.store.set_receiver('pv-real', 'R', 'simulated', token_hash('Q'*24))
    assert guest.get('/api/events?icao=C0AC01').json()==[]
    assert guest_rows_have_no_watch_names(main)
    stats=guest.get('/api/stats').json()
    assert stats['total']>=1 and not {'raw_out','avr_out','receiver_auth'} & set(stats)
    for method,path in [('get','/api/export/jsonl'),('get','/api/watchlist'),('get','/api/watch-alerts'),('get','/api/jobs'),
                        ('get','/api/retention'),('get','/api/identities/431999001'),('get','/api/vessels/431999001/position'),
                        ('get','/api/system'),('get','/api/accounts'),('get','/api/receivers'),('post','/api/watchlist'),
                        ('post','/api/files'),('post','/api/udp/stop'),('put','/api/retention'),('delete','/api/data'),
                        ('post','/api/me/password'),('post','/api/events'),('post','/api/logout')]:
        assert getattr(guest,method)(path).status_code==401,(method,path)
    monkeypatch.setattr(main,'PUBLIC_VIEW_MAX',0)
    with pytest.raises(WebSocketDisconnect):
        with guest.websocket_connect('/ws') as ws: ws.receive_json()
    assert main.state.guests==0


def guest_rows_have_no_watch_names(main):
    return main.guest_rows([{'simulated':True,'raw':'x','watch_alerts':[{'name':'secret'}]},{'simulated':False},{}])==[{'simulated':True,'raw':'x'}]


def test_receivers_from_the_screen(client):
    c,main,_=client;login(c)
    r=c.post('/api/receivers',json={'id':'site-9','name':'第9受信所','kind':'real'})
    assert r.status_code==201 and len(r.json()['token'])>=32
    from app.receivers import token_hash
    assert main.state.store.receiver('site-9')['token_hash']==token_hash(r.json()['token'])
    assert c.post('/api/receivers',json={'id':'bad id'}).status_code==422
    assert c.delete('/api/receivers/site-9').status_code==200 and c.delete('/api/receivers/site-9').status_code==404


def test_without_the_setup_token(client, monkeypatch):
    c,main,_=client;login(c)
    c.post('/api/accounts',json={'name':'boss','role':'admin','password':'boss-password'})
    for a in main.state.store.accounts():
        if a['role']=='admin' and a['name']!='boss': main.state.store.delete_account(a['name'])
    main.forget_accounts()
    monkeypatch.setattr(main,'TOKEN_LOGIN','off')
    assert c.get('/api/me').status_code==401                                  # setup-token sessions end
    r=c.post('/api/login',json={'token':'test-token-with-at-least-24-chars'})
    assert r.status_code==401 and 'アカウント' in r.json()['detail']
    boss,r=_session(main,'boss','boss-password');assert r.status_code==200
    assert boss.put('/api/accounts/boss',json={'role':'user'}).status_code==400   # not yourself
    assert boss.delete('/api/accounts/boss').status_code==400
    main.state.login_failures.clear()


def test_sign_in_failures_are_limited(client):
    c,main,_=client
    main.state.login_failures.clear()
    for _ in range(5): assert c.post('/api/login',json={'name':'nobody','password':'x'*12}).status_code==401
    assert c.post('/api/login',json={'token':'test-token-with-at-least-24-chars'}).status_code==429
    main.state.login_failures.clear()
    login(c)


def _stamped(line, at):
    from app.parser import checksum as cs
    body = f'c:{int(at)}'
    return ('\\' + body + '*' + cs(body) + '\\').encode() + line


def test_site_time_stamps_and_lines_kept_during_an_outage(client):
    from app.receivers import token_hash
    c,main,_=client;login(c)
    main.state.store.set_receiver('site-t', 'T', 'real', token_hash('T'*24))
    now = time.time()
    with socket.create_connection(('127.0.0.1',main.state.relay.port),timeout=5) as out:
        time.sleep(.1)
        with socket.create_connection(('127.0.0.1',main.TCP_PORT)) as sock:
            sock.sendall(_hello('site-t','T'*24)
                         + _stamped(_padsb('B0AC20'), now - 600)         # kept during an outage: 10 min old
                         + _stamped(_padsb('B0AC21'), now - 1)           # live
                         + _stamped(_padsb('B0AC22'), now + 3600))       # clock an hour ahead: not believed
            old=_wait_rows(c,'B0AC20');live=_wait_rows(c,'B0AC21');ahead=_wait_rows(c,'B0AC22')
        out.settimeout(2)
        relayed=b''
        try:
            while b'B0AC22' not in relayed: relayed+=out.recv(65536)
        except socket.timeout: pass
    from datetime import datetime
    assert abs(datetime.fromisoformat(old[0]['received_at']).timestamp()-(now-600))<2 and old[0]['late'] is True
    assert old[0]['site_delay_s']>=599 and old[0]['arrived_at']>old[0]['received_at']
    assert 'late' not in live[0] and live[0]['site_delay_s']<5
    assert ahead[0]['site_time_rejected'] is True and abs(datetime.fromisoformat(ahead[0]['received_at']).timestamp()-now)<5
    assert b'B0AC20' not in relayed and b'B0AC21' in relayed and b'\\c:' not in relayed   # tags never go out
    r={x['id']:x for x in c.get('/api/receivers').json()['receivers']}['site-t']
    assert r['site_time_rejected']==1 and r['delay_s'] is not None
    stats=c.get('/api/stats').json()['runtime']
    assert stats['late_not_relayed']>=1 and stats['site_time_rejected']>=1


def test_acknowledgements_for_receivers_that_ask(client):
    from app.receivers import hello_line, token_hash
    c,main,_=client;login(c)
    main.state.store.set_receiver('site-k', 'K', 'real', token_hash('K'*24))
    with socket.create_connection(('127.0.0.1',main.TCP_PORT),timeout=5) as sock:
        sock.sendall((hello_line('site-k','K'*24,'A')+'\r\n').encode()+_padsb('B0AC30')+_padsb('B0AC31',35.6))
        data=b''
        while b'$PENMA,2*' not in data: data+=sock.recv(100)          # within about a second
    assert _wait_rows(c,'B0AC31')
    with socket.create_connection(('127.0.0.1',main.TCP_PORT),timeout=2) as sock:   # not asked: nothing comes back
        sock.sendall(_hello('site-k','K'*24)+_padsb('B0AC32'))
        assert _wait_rows(c,'B0AC32')
        try: assert sock.recv(10)==b''
        except socket.timeout: pass


def test_lines_sent_again_after_a_lost_acknowledgement_are_stored_once(client):
    from app.receivers import hello_line, token_hash
    c,main,_=client;login(c)
    main.state.store.set_receiver('site-d', 'D', 'real', token_hash('D'*24))
    line=_stamped(_padsb('B0AC40'), time.time()-100)
    for _ in range(2):                                   # the receiver re-sends what was not acknowledged
        with socket.create_connection(('127.0.0.1',main.TCP_PORT),timeout=5) as sock:
            sock.sendall((hello_line('site-d','D'*24,'A')+'\r\n').encode()+line)
            data=b''
            while b'$PENMA,1*' not in data: data+=sock.recv(100)
    time.sleep(.3)
    assert len(c.get('/api/events?icao=B0AC40').json())==1
    assert c.get('/api/stats').json()['runtime']['resent_duplicates']>=1

