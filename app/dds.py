"""Publish the vessels and aircraft heard to SIN-ORCAS over DDS (OMG Data Distribution Service).

With DDS_DOMAIN set (SIN-ORCAS's operations interface is domain 20), the main app joins that domain with
Eclipse Cyclone DDS and keeps two keyed topics up to date (docs/icd-sin-orcas.md, I-3):

* AisVessel (key mmsi): each vessel's latest position and motion merged with what it says about itself
  (AIS Types 1-3, 18, 19, 27 for the position; 5, 19, 24 for the name, call sign, type and size). !AIVDO
  (own ship) and non-vessel messages (base stations, aids to navigation, SAR aircraft) are left out.
* AircraftState (key icao): each aircraft's latest $PADSB.

Both are RELIABLE, KEEP_LAST 1, TRANSIENT_LOCAL: a reader that joins later gets every vessel and aircraft
there is now. A vessel not heard for DDS_AIS_STALE_SECONDS or an aircraft for DDS_ADSB_STALE_SECONDS is
disposed. The types are a copy of sinads::ops in SIN-ORCAS's sin_orcas_ops.idl (the master copy is there:
UeEmon/sin-orcas backend/aqua_drift/ops_interface/sin_orcas_ops.idl; app/sin_orcas_ops.idl holds the copy).

The conversion (VesselTable, AircraftTable) needs no DDS library; only DdsPublisher.start imports cyclonedds,
and when it cannot (not installed, the domain cannot be joined) the app goes on without DDS and says why.
"""
from __future__ import annotations

import dataclasses
import logging
import time
import typing
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, ClassVar

log = logging.getLogger('nmea.dds')

Int64 = Annotated[int, 'int64']
Int32 = Annotated[int, 'int32']
IDL_MODULE = 'sinads::ops'
VESSEL_POSITION_TYPES = {0: 1, 1: 1, 2: 2, 3: 3, 18: 18, 19: 19, 27: 27}   # Type 0 is a legacy Type 1
VESSEL_STATIC_TYPES = {5, 19, 24}


@dataclass
class AisVessel:
    TOPIC: ClassVar[str] = 'AisVessel'
    KEYS: ClassVar[tuple[str, ...]] = ('mmsi',)

    mmsi: Int32 = 0
    source: str = ''
    time_ns: Int64 = 0
    receiver_id: str = ''
    simulated: bool = False
    message_type: Int32 = 0
    has_position: bool = False
    latitude: float = 0.0
    longitude: float = 0.0
    position_time_ns: Int64 = 0
    position_message_type: Int32 = 0
    has_speed: bool = False
    speed_kt: float = 0.0
    has_course: bool = False
    course_deg: float = 0.0
    has_heading: bool = False
    heading_deg: float = 0.0
    has_nav_status: bool = False
    nav_status: Int32 = 0
    name: str = ''
    call_sign: str = ''
    imo: Int32 = 0
    ship_type: Int32 = 0
    has_size: bool = False
    length_m: float = 0.0
    beam_m: float = 0.0
    destination: str = ''


@dataclass
class AircraftState:
    TOPIC: ClassVar[str] = 'AircraftState'
    KEYS: ClassVar[tuple[str, ...]] = ('icao',)

    icao: str = ''
    source: str = ''
    time_ns: Int64 = 0
    receiver_id: str = ''
    simulated: bool = False
    callsign: str = ''
    has_position: bool = False
    latitude: float = 0.0
    longitude: float = 0.0
    has_altitude: bool = False
    altitude_ft: float = 0.0
    has_ground_speed: bool = False
    ground_speed_kt: float = 0.0
    has_track: bool = False
    track_deg: float = 0.0
    has_vertical_rate: bool = False
    vertical_rate_fpm: float = 0.0
    has_category: bool = False
    category: Int32 = 0


TOPIC_TYPES = (AisVessel, AircraftState)


def time_ns(received_at) -> int:
    """A row's received_at (ISO 8601 text or datetime) as UTC nanoseconds."""
    if isinstance(received_at, str): received_at = datetime.fromisoformat(received_at)
    if isinstance(received_at, datetime): return int(received_at.timestamp() * 1e9)
    return time.time_ns()


def _number(value, unavailable=None, low=None, high=None):
    """value as float, or None when missing, the 'not available' code, or out of range."""
    if value is None or isinstance(value, bool): return None
    try: number = float(value)
    except (TypeError, ValueError): return None
    if unavailable is not None and number >= unavailable: return None
    if (low is not None and number < low) or (high is not None and number > high): return None
    return number


def _text(value) -> str:
    return (value or '').replace('@', ' ').strip() if isinstance(value, str) else ''


class VesselTable:
    """MMSI -> AisVessel, merged from the decoded rows (positions and static data come in separate messages)."""

    def __init__(self, source='enmea2000'):
        self.source = source
        self.vessels: dict[int, AisVessel] = {}

    def take(self, row) -> AisVessel | None:
        """The vessel's new state after this row, or None when the row says nothing about a vessel."""
        if row.get('status') != 'ok' or row.get('sentence_type') != 'VDM': return None
        data = row.get('decoded') or {}
        kind, mmsi = data.get('msg_type'), data.get('mmsi')
        if not isinstance(mmsi, int) or not 0 < mmsi < 2**31: return None
        position = kind in VESSEL_POSITION_TYPES
        if not position and kind not in VESSEL_STATIC_TYPES: return None
        at = time_ns(row.get('received_at'))
        old = self.vessels.get(mmsi)
        if old is not None and at < old.time_ns:
            return None      # sent after a line outage: older than what is known
        vessel = dataclasses.replace(old) if old else AisVessel(mmsi=mmsi, source=self.source)
        vessel.time_ns, vessel.message_type = at, kind
        vessel.receiver_id, vessel.simulated = row.get('receiver') or '', bool(row.get('simulated'))
        if position and row.get('latitude') is not None and row.get('longitude') is not None:
            self._position(vessel, data, kind, row['latitude'], row['longitude'], at)
        if kind in VESSEL_STATIC_TYPES: self._static(vessel, data, kind)
        self.vessels[mmsi] = vessel
        return vessel

    @staticmethod
    def _position(vessel, data, kind, lat, lon, at):
        speed = _number(data.get('speed'), 63 if kind == 27 else 102.3, 0)
        course = _number(data.get('course'), 511 if kind == 27 else 360, 0)
        heading = _number(data.get('heading'), 511, 0, 359)
        status = data.get('status') if kind in (0, 1, 2, 3, 27) else None
        status = status if isinstance(status, int) and 0 <= status <= 14 else None
        vessel.has_position, vessel.latitude, vessel.longitude = True, float(lat), float(lon)
        vessel.position_time_ns, vessel.position_message_type = at, VESSEL_POSITION_TYPES[kind]
        vessel.has_speed, vessel.speed_kt = speed is not None, speed or 0.0
        vessel.has_course, vessel.course_deg = course is not None, course or 0.0
        vessel.has_heading, vessel.heading_deg = heading is not None, heading or 0.0
        vessel.has_nav_status, vessel.nav_status = status is not None, status or 0

    @staticmethod
    def _static(vessel, data, kind):
        if kind == 24 and data.get('partno') == 0:
            vessel.name = _text(data.get('shipname')) or vessel.name
            return
        if kind in (5, 19): vessel.name = _text(data.get('shipname')) or vessel.name
        if kind in (5, 24): vessel.call_sign = _text(data.get('callsign')) or vessel.call_sign
        if kind == 5:
            vessel.imo = data.get('imo') if isinstance(data.get('imo'), int) and 0 < data['imo'] < 2**31 else vessel.imo
            vessel.destination = _text(data.get('destination')) or vessel.destination
        ship_type = data.get('ship_type')
        if isinstance(ship_type, int) and 0 < ship_type < 256: vessel.ship_type = ship_type
        # An auxiliary craft (MMSI 98...) carries its mother ship's MMSI where the size would be (Type 24 part B).
        if kind == 24 and vessel.mmsi // 10_000_000 == 98: return
        dims = [data.get(k) for k in ('to_bow', 'to_stern', 'to_port', 'to_starboard')]
        if all(isinstance(d, int) for d in dims) and (dims[0] + dims[1]) > 0:
            vessel.has_size, vessel.length_m, vessel.beam_m = True, float(dims[0] + dims[1]), float(dims[2] + dims[3])

    def stale(self, now_ns, max_age_s) -> list[AisVessel]:
        """Remove and return the vessels not heard for max_age_s."""
        limit = now_ns - int(max_age_s * 1e9)
        gone = [v for v in self.vessels.values() if v.time_ns < limit]
        for vessel in gone: del self.vessels[vessel.mmsi]
        return gone


class AircraftTable:
    """ICAO -> AircraftState from the $PADSB rows."""

    def __init__(self, source='enmea2000'):
        self.source = source
        self.aircraft: dict[str, AircraftState] = {}

    def take(self, row) -> AircraftState | None:
        if row.get('status') != 'ok' or row.get('sentence_type') != 'ADSB' or not row.get('icao'): return None
        data = row.get('decoded') or {}
        at = time_ns(row.get('received_at'))
        old = self.aircraft.get(row['icao'])
        if old is not None and at < old.time_ns: return None
        state = AircraftState(icao=row['icao'], source=self.source, time_ns=at, receiver_id=row.get('receiver') or '',
                              simulated=bool(row.get('simulated')), callsign=data.get('callsign') or '')
        if row.get('latitude') is not None and row.get('longitude') is not None:
            state.has_position, state.latitude, state.longitude = True, float(row['latitude']), float(row['longitude'])
        for name, value in (('altitude', 'altitude_ft'), ('ground_speed', 'ground_speed_kt'), ('track', 'track_deg'),
                            ('vertical_rate', 'vertical_rate_fpm')):
            if data.get(value) is not None:
                setattr(state, f'has_{name}', True)
                setattr(state, value, float(data[value]))
        if data.get('category') is not None: state.has_category, state.category = True, int(data['category'])
        self.aircraft[state.icao] = state
        return state

    def stale(self, now_ns, max_age_s) -> list[AircraftState]:
        limit = now_ns - int(max_age_s * 1e9)
        gone = [a for a in self.aircraft.values() if a.time_ns < limit]
        for state in gone: del self.aircraft[state.icao]
        return gone


# ---------------------------------------------------------------- DDS (Cyclone DDS)
def idl_struct(message_type):
    """The IdlStruct (typename sinads::ops::<name>, @appendable) with the same fields as the dataclass."""
    from cyclonedds.idl import make_idl_struct
    from cyclonedds.idl import types as idl
    from cyclonedds.idl.annotations import appendable

    def idl_type(hint):
        if typing.get_origin(hint) is typing.Annotated:
            base, *extra = typing.get_args(hint)
            return idl.int64 if 'int64' in extra else idl.int32
        return {float: idl.float64, bool: bool, str: str, int: idl.int32}[hint]

    cache = idl_struct.__dict__.setdefault('cache', {})
    if message_type not in cache:
        hints = typing.get_type_hints(message_type, include_extras=True)
        fields = {f.name: idl_type(hints[f.name]) for f in dataclasses.fields(message_type)}
        name = message_type.__name__
        cls = make_idl_struct(name, f'{IDL_MODULE}::{name}', fields,
                              field_annotations={key: {'key': True} for key in message_type.KEYS})
        cls.__module__ = __name__
        cache[message_type] = appendable(cls)
    return cache[message_type]


def to_idl(message):
    return idl_struct(type(message))(**{f.name: getattr(message, f.name) for f in dataclasses.fields(message)})


def from_idl(sample, message_type):
    return message_type(**{f.name: getattr(sample, f.name) for f in dataclasses.fields(message_type)})


class DdsPublisher:
    def __init__(self, domain, source='enmea2000', ais_stale_s=600.0, adsb_stale_s=60.0):
        self.domain, self.source = domain, source
        self.ais_stale_s, self.adsb_stale_s = ais_stale_s, adsb_stale_s
        self.vessels, self.aircraft = VesselTable(source), AircraftTable(source)
        self.participant = None
        self.writers = {}
        self.error = None
        self.metrics = {'dds_samples': 0, 'dds_disposed': 0, 'dds_errors': 0}

    @property
    def running(self): return self.participant is not None

    def start(self):
        """Join the domain. On failure, keep the reason (shown on the system screen) and stay off."""
        try:
            from cyclonedds.core import Policy, Qos
            from cyclonedds.domain import DomainParticipant
            from cyclonedds.pub import DataWriter
            from cyclonedds.topic import Topic
            from cyclonedds.util import duration
            qos = Qos(Policy.Reliability.Reliable(duration(milliseconds=100)), Policy.History.KeepLast(1),
                      Policy.Durability.TransientLocal)
            participant = DomainParticipant(self.domain)
            for message_type in TOPIC_TYPES:
                topic = Topic(participant, message_type.TOPIC, idl_struct(message_type), qos=qos)
                self.writers[message_type] = DataWriter(participant, topic, qos=qos)
            self.participant = participant
            self.error = None
            log.info('DDS: domain %s, publishing %s', self.domain, ', '.join(t.TOPIC for t in TOPIC_TYPES))
        except Exception as exc:  # noqa: BLE001 - no cyclonedds, or the domain cannot be joined
            self.error = f'{type(exc).__name__}: {exc}'[:240]
            self.writers = {}
            log.warning('DDS を開けないため、DDS への配信をしません: %s', self.error)

    def publish(self, rows):
        if not self.running: return
        for row in rows:
            message = self.vessels.take(row) or self.aircraft.take(row)
            if message is None: continue
            try:
                self.writers[type(message)].write(to_idl(message))
                self.metrics['dds_samples'] += 1
            except Exception:  # noqa: BLE001 - one failed write must not stop ingest
                self.metrics['dds_errors'] += 1
                log.exception('DDS write failed')

    def sweep(self, now_ns=None):
        """Dispose the vessels and aircraft not heard for their stale time."""
        if not self.running: return
        now_ns = now_ns or time.time_ns()
        for table, max_age in ((self.vessels, self.ais_stale_s), (self.aircraft, self.adsb_stale_s)):
            for message in table.stale(now_ns, max_age):
                try:
                    writer, sample = self.writers[type(message)], to_idl(message)
                    writer.dispose(sample)
                    writer.unregister_instance(sample)
                    self.metrics['dds_disposed'] += 1
                except Exception:  # noqa: BLE001
                    self.metrics['dds_errors'] += 1
                    log.exception('DDS dispose failed')

    def subscribers(self) -> int:
        """Readers matched (the larger of the two topics): 0 means nobody in the domain is reading."""
        if not self.running: return 0
        return max(w.get_publication_matched_status().current_count for w in self.writers.values())

    def status(self) -> dict[str, Any]:
        return {'domain': self.domain, 'running': self.running, 'error': self.error,
                'vessels': len(self.vessels.vessels), 'aircraft': len(self.aircraft.aircraft),
                'subscribers': self.subscribers(), **self.metrics}

    def close(self):
        self.writers = {}
        self.participant = None
