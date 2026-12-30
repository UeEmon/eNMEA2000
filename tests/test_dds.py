"""DDS output to SIN-ORCAS (app.dds): the types match the IDL copy, rows become each vessel's / aircraft's latest
state, and (with cyclonedds installed) the samples cross a real DDS domain and stale ones are disposed."""
import dataclasses
import os
import re
import time
import typing
from pathlib import Path

import pytest
from pyais.encode import encode_dict

from app import dds
from app.parser import Decoder, checksum

IDL = Path(dds.__file__).with_name('sin_orcas_ops.idl')
T0 = '2026-12-30T12:00:00+00:00'
NS = 1_000_000_000
T0_NS = 1_798_632_000 * NS


def vdm(fields):
    """One !AIVDM sentence (or several) of these AIS fields, as a receiver hears another ship."""
    return [s.replace('!AIVDO', '!AIVDM')[:-2] + checksum(s.replace('!AIVDO', '!AIVDM')[1:-3])
            for s in encode_dict(fields, radio_channel='A')]


def rows(sentences, at=T0, **extra):
    decoder, out = Decoder(), []
    for sentence in sentences:
        row = decoder.parse(sentence, 'tcp:test', at)
        row.update(extra)
        out.append(row)
    return out


def padsb(body):
    return '$' + body + '*' + checksum(body)


# ---------------------------------------------------------------- types
def parse_idl(text):
    text = re.sub(r'//[^\n]*', '', text)
    structs = {}
    for name, body in re.findall(r'struct\s+(\w+)\s*\{(.*?)\};', text, re.DOTALL):
        fields = []
        for line in filter(None, (part.strip() for part in body.split(';'))):
            key = line.startswith('@key')
            idl_type, field = line.removeprefix('@key').strip().rsplit(None, 1)
            fields.append((' '.join(idl_type.split()), field, key))
        structs[name] = fields
    return structs


def idl_name(hint):
    if typing.get_origin(hint) is typing.Annotated:
        return 'long long' if 'int64' in typing.get_args(hint)[1:] else 'long'
    return {float: 'double', bool: 'boolean', str: 'string'}[hint]


def test_types_have_the_fields_of_the_idl_in_the_same_order():
    structs = parse_idl(IDL.read_text(encoding='utf-8'))
    assert list(structs) == [t.__name__ for t in dds.TOPIC_TYPES]
    for message_type in dds.TOPIC_TYPES:
        hints = typing.get_type_hints(message_type, include_extras=True)
        ours = [(idl_name(hints[f.name]), f.name, f.name in message_type.KEYS) for f in dataclasses.fields(message_type)]
        assert ours == structs[message_type.__name__], message_type.__name__


# ---------------------------------------------------------------- vessels
def test_position_and_static_data_are_merged_into_one_vessel():
    table = dds.VesselTable()
    position = vdm({'type': 1, 'mmsi': 431000001, 'speed': 12.3, 'course': 271.5, 'heading': 270, 'status': 0,
                    'lat': 35.1, 'lon': 139.6})
    static = vdm({'type': 5, 'mmsi': 431000001, 'imo': 9134270, 'callsign': 'JABC', 'shipname': 'SAKURA MARU',
                  'ship_type': 70, 'to_bow': 100, 'to_stern': 20, 'to_port': 10, 'to_starboard': 10,
                  'destination': 'TOKYO'})
    first = table.take(rows(position, receiver='ais-1')[0])
    assert first.has_position and first.latitude == pytest.approx(35.1) and first.longitude == pytest.approx(139.6)
    assert first.speed_kt == pytest.approx(12.3) and first.course_deg == pytest.approx(271.5) and first.heading_deg == 270
    assert first.has_nav_status and first.nav_status == 0 and first.position_message_type == 1
    assert first.receiver_id == 'ais-1' and first.time_ns == first.position_time_ns == T0_NS and not first.name
    later = '2026-12-30T12:00:05+00:00'
    merged = [table.take(r) for r in rows(static, at=later)][-1]          # the second fragment completes it
    assert merged.name == 'SAKURA MARU' and merged.call_sign == 'JABC' and merged.imo == 9134270
    assert merged.ship_type == 70 and merged.has_size and (merged.length_m, merged.beam_m) == (120.0, 20.0)
    assert merged.destination == 'TOKYO' and merged.message_type == 5
    assert merged.has_position and merged.position_time_ns == T0_NS and merged.time_ns == T0_NS + 5 * NS


def test_class_b_long_range_and_unavailable_values():
    table = dds.VesselTable()
    b = table.take(rows(vdm({'type': 18, 'mmsi': 431000002, 'speed': 102.3, 'course': 360, 'heading': 511,
                             'lat': 35.0, 'lon': 139.0}))[0])
    assert b.has_position and not b.has_speed and not b.has_course and not b.has_heading and not b.has_nav_status
    assert b.position_message_type == 18
    no_position = table.take(rows(vdm({'type': 18, 'mmsi': 431000003, 'lat': 91, 'lon': 181}))[0])
    assert not no_position.has_position
    far = table.take(rows(vdm({'type': 27, 'mmsi': 431000004, 'speed': 63, 'course': 511, 'status': 15,
                               'lat': 35, 'lon': 139}))[0])
    assert far.has_position and not far.has_speed and not far.has_course and not far.has_nav_status
    part_a = table.take(rows(vdm({'type': 24, 'mmsi': 431000005, 'partno': 0, 'shipname': 'HANA'}))[0])
    part_b = table.take(rows(vdm({'type': 24, 'mmsi': 431000005, 'partno': 1, 'ship_type': 37, 'callsign': 'JA1',
                                  'to_bow': 5, 'to_stern': 5, 'to_port': 2, 'to_starboard': 2}))[0])
    assert part_a.name == 'HANA' and (part_b.name, part_b.call_sign, part_b.ship_type) == ('HANA', 'JA1', 37)
    assert part_b.length_m == 10.0 and not part_b.has_position


def test_own_ship_other_messages_and_errors_are_not_vessels():
    table = dds.VesselTable()
    own = encode_dict({'type': 1, 'mmsi': 431000009, 'lat': 35, 'lon': 139}, radio_channel='A')
    assert table.take(rows(own)[0]) is None                                   # !AIVDO
    assert table.take(rows(vdm({'type': 4, 'mmsi': 4310000, 'lat': 35, 'lon': 139}))[0]) is None   # base station
    assert table.take(rows(vdm({'type': 21, 'mmsi': 993100001, 'lat': 35, 'lon': 139}))[0]) is None
    bad = vdm({'type': 1, 'mmsi': 431000001, 'lat': 35, 'lon': 139})[0][:-2] + '00'
    assert table.take(rows([bad])[0]) is None and not table.vessels


def test_an_older_line_does_not_overwrite_a_newer_state():
    table = dds.VesselTable()
    new = vdm({'type': 1, 'mmsi': 431000001, 'lat': 35.2, 'lon': 139.6})
    old = vdm({'type': 1, 'mmsi': 431000001, 'lat': 35.0, 'lon': 139.6})
    table.take(rows(new, at='2026-12-30T12:01:00+00:00')[0])
    assert table.take(rows(old)[0]) is None                                   # sent after a line outage
    assert table.vessels[431000001].latitude == pytest.approx(35.2)


def test_vessels_not_heard_go_stale():
    table = dds.VesselTable()
    table.take(rows(vdm({'type': 1, 'mmsi': 431000001, 'lat': 35, 'lon': 139}))[0])
    assert table.stale(T0_NS + 599 * NS, 600) == []
    assert [v.mmsi for v in table.stale(T0_NS + 601 * NS, 600)] == [431000001] and not table.vessels


# ---------------------------------------------------------------- aircraft
def test_aircraft_state_from_padsb():
    table = dds.AircraftTable()
    row = rows([padsb('PADSB,B0AC01,ORCAS 01,35.549400,139.779800,1500,120.0,287.0,,')], receiver='adsb-local',
               simulated=True)[0]
    state = table.take(row)
    assert (state.icao, state.callsign, state.receiver_id, state.simulated) == ('B0AC01', 'ORCAS 01', 'adsb-local', True)
    assert state.has_position and state.latitude == pytest.approx(35.5494)
    assert state.has_altitude and state.altitude_ft == 1500 and state.ground_speed_kt == 120.0 and state.track_deg == 287.0
    assert not state.has_vertical_rate and not state.has_category
    assert table.take(rows(vdm({'type': 1, 'mmsi': 431000001, 'lat': 35, 'lon': 139}))[0]) is None
    assert [a.icao for a in table.stale(T0_NS + 61 * NS, 60)] == ['B0AC01']


def test_without_cyclonedds_or_a_domain_the_app_goes_on(monkeypatch):
    import builtins
    real = builtins.__import__

    def refuse(name, *args, **kwargs):
        if name.startswith('cyclonedds'): raise ImportError('no cyclonedds')
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', refuse)
    publisher = dds.DdsPublisher(20)
    publisher.start()
    assert not publisher.running and 'no cyclonedds' in publisher.error
    publisher.publish(rows(vdm({'type': 1, 'mmsi': 431000001, 'lat': 35, 'lon': 139})))   # does nothing
    assert publisher.status()['subscribers'] == 0 and not publisher.vessels.vessels


# ---------------------------------------------------------------- over DDS
def test_samples_cross_dds_and_stale_ones_are_disposed():
    pytest.importorskip('cyclonedds')
    from cyclonedds.core import InstanceState, Policy, Qos
    from cyclonedds.domain import DomainParticipant
    from cyclonedds.sub import DataReader
    from cyclonedds.topic import Topic
    from cyclonedds.util import duration

    domain = 100 + os.getpid() % 30
    publisher = dds.DdsPublisher(domain, ais_stale_s=600, adsb_stale_s=60)
    publisher.start()
    assert publisher.running, publisher.error
    try:
        publisher.publish(rows(vdm({'type': 1, 'mmsi': 431000001, 'speed': 12.3, 'lat': 35.1, 'lon': 139.6}))
                          + rows([padsb('PADSB,B0AC01,ORCAS 01,35.5,139.7,1500,120.0,287.0,,')]))
        # A reader that joins afterwards still gets the latest state (TRANSIENT_LOCAL).
        qos = Qos(Policy.Reliability.Reliable(duration(milliseconds=100)), Policy.History.KeepLast(1),
                  Policy.Durability.TransientLocal)
        participant = DomainParticipant(domain)
        readers = {t: DataReader(participant, Topic(participant, t.TOPIC, dds.idl_struct(t), qos=qos), qos=qos)
                   for t in dds.TOPIC_TYPES}
        got, deadline = {}, time.monotonic() + 10
        while len(got) < 2 and time.monotonic() < deadline:
            for message_type, reader in readers.items():
                for sample in reader.take(N=10):
                    if isinstance(sample, dds.idl_struct(message_type)): got[message_type] = dds.from_idl(sample, message_type)
            time.sleep(0.05)
        assert got[dds.AisVessel].mmsi == 431000001 and got[dds.AisVessel].speed_kt == pytest.approx(12.3)
        assert got[dds.AircraftState].icao == 'B0AC01' and got[dds.AircraftState].source == 'enmea2000'
        assert publisher.subscribers() == 1
        publisher.sweep(T0_NS + 120 * NS)                                    # the aircraft only
        reader, disposed = readers[dds.AircraftState], False
        while not disposed and time.monotonic() < deadline:
            for sample in reader.take(N=10):
                disposed |= sample.sample_info.instance_state != InstanceState.Alive
            time.sleep(0.05)
        assert disposed and publisher.metrics['dds_disposed'] == 1 and publisher.vessels.vessels
    finally:
        publisher.close()
