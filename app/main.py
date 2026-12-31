import asyncio
import collections
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
import time
from contextlib import asynccontextmanager
from urllib.parse import urlparse
from uuid import uuid4
from fastapi import FastAPI, Request, HTTPException, WebSocket, WebSocketDisconnect, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pydantic import model_validator
from sqlalchemy.exc import IntegrityError
from .parser import AdsbDuplicateFilter, AisDuplicateFilter, Decoder, SENTENCE, utcnow
from . import accounts, receivers
from .store import Store, WatchConflict
from .relay import RawRelay, avr_line, parse_destinations, raw_line
from .dds import DdsPublisher
from .system import SystemMonitor

log = logging.getLogger('nmea')
DATA = Path(os.getenv('DATA_DIR', './data'))
DATA.mkdir(parents=True, exist_ok=True)
TOKEN = os.getenv('APP_TOKEN', '')
SECURE = os.getenv('COOKIE_SECURE', 'false').lower() == 'true'
UDP_PORT = int(os.getenv('UDP_PORT', '10110'))
TCP_PORT = int(os.getenv('TCP_PORT', '10111'))
MAX_FILE = int(os.getenv('MAX_FILE_MB', '100')) * 1024 * 1024
RETENTION_DEFAULT = {'hours': float(os.getenv('RETENTION_HOURS', '24')),
                     'auto_delete': os.getenv('AUTO_DELETE', 'true').lower() == 'true'}
RETENTION_INTERVAL = float(os.getenv('RETENTION_INTERVAL_SECONDS', '60'))
# Upper limits on stored history, for a host with limited disk (0: none). RETENTION_MAX_HOURS caps the period that
# the 保存期間設定 may choose; MAX_EVENTS keeps at most that many events (the oldest go first), even when automatic
# deletion is off.
RETENTION_MAX_HOURS = float(os.getenv('RETENTION_MAX_HOURS', '0') or 0)
MAX_EVENTS = int(os.getenv('MAX_EVENTS', '0') or 0)
ALLOW = [ipaddress.ip_network(v.strip()) for v in os.getenv('UDP_ALLOW_CIDRS', '').split(',') if v.strip()]
# Raw output: received sentences re-emitted unchanged. RAW_OUT_PORT=0 turns the TCP side off.
RAW_OUT_PORT = int(os.getenv('RAW_OUT_PORT', '10120'))
RAW_OUT_UDP = parse_destinations(os.getenv('RAW_OUT_UDP', ''), UDP_PORT)
# ADS-B frames in AVR form: the ADS-B receiver forwards them to AVR_IN_PORT, and the main app re-emits the
# CRC-valid ones unchanged on AVR_OUT_PORT, so every external output leaves from the main app.
AVR_IN_PORT = int(os.getenv('AVR_IN_PORT', '10115'))
AVR_OUT_PORT = int(os.getenv('AVR_OUT_PORT', '10121'))
AVR_OUT_UDP = parse_destinations(os.getenv('AVR_OUT_UDP', ''))
# AIS heard by several receivers: copies from another source within this many seconds are relayed
# unchanged but not stored or shown. 0 turns the check off.
AIS_DEDUP_SECONDS = float(os.getenv('AIS_DEDUP_SECONDS', '10'))
# ADS-B heard by several receivers: one receiver per aircraft; the others' lines are relayed but not stored.
ADSB_DEDUP_SECONDS = float(os.getenv('ADSB_DEDUP_SECONDS', '10'))
# off: receivers may introduce themselves ($PENMR, app.receivers). required: only introduced receivers, no UDP.
RECEIVER_AUTH = os.getenv('RECEIVER_AUTH', 'off').strip().lower()
if RECEIVER_AUTH not in ('off', 'required'): raise RuntimeError('RECEIVER_AUTH must be off or required')
# Receive time stamped at the site (TAG block c:, app.receivers.split_tag): used when it is at most SITE_CLOCK_AHEAD
# seconds ahead of this host and at most SITE_MAX_AGE old. Lines older than RELAY_MAX_AGE (sent after a line
# outage) are stored with their own time but not passed on to the raw outputs (10120), which carry live data.
SITE_CLOCK_AHEAD = float(os.getenv('SITE_CLOCK_AHEAD_SECONDS', '60'))
SITE_MAX_AGE = float(os.getenv('SITE_MAX_AGE_HOURS', '168')) * 3600
RELAY_MAX_AGE = float(os.getenv('RELAY_MAX_AGE_SECONDS', '30'))
HELLO_TIMEOUT = float(os.getenv('RECEIVER_HELLO_TIMEOUT', '10'))
# The setup token signs in as an administrator while on; turn it off once an administrator account exists.
TOKEN_LOGIN = os.getenv('TOKEN_LOGIN', 'on').strip().lower()
if TOKEN_LOGIN not in ('on', 'off'): raise RuntimeError('TOKEN_LOGIN must be on or off')
# on: visitors who have not signed in may look at the live screen, and see only the rows of receivers registered as
# simulated. Everything not in PUBLIC_READS (writes, exports, watchlist, files, administration) still needs sign-in.
PUBLIC_VIEW = os.getenv('PUBLIC_VIEW', 'off').strip().lower()
if PUBLIC_VIEW not in ('on', 'off'): raise RuntimeError('PUBLIC_VIEW must be on or off')
PUBLIC_READS = ('/api/me', '/api/stats', '/api/events')
PUBLIC_VIEW_MAX = int(os.getenv('PUBLIC_VIEW_MAX', '100'))     # visitors' live connections at the same time
GUEST = {'name': '', 'role': 'guest'}
LOGIN_FAILURES, LOGIN_WINDOW = 5, 300.0     # sign-in failures per address before it is refused for the window
# Users (利用者) may read, export and keep the watchlist; everything else under /api/ is for administrators.
ADMIN_READS = ('/api/system', '/api/accounts', '/api/receivers')
USER_WRITES = ('/api/watchlist', '/api/logout', '/api/me/password')
# System screen: the watchdog's status API (deploy/), and how long the per-minute samples are kept.
WATCHDOG_URL = os.getenv('WATCHDOG_URL', '').strip()
SYSTEM_HISTORY_HOURS = float(os.getenv('SYSTEM_HISTORY_HOURS', os.getenv('RETENTION_HOURS', '72')))
SYSTEM_SAMPLE_SECONDS = float(os.getenv('SYSTEM_SAMPLE_SECONDS', '10'))
# DDS (app.dds): the vessels and aircraft heard, published on this domain (SIN-ORCAS's operations interface is 20).
# Empty: off. Discovery and peers come from CYCLONEDDS_URI (Cyclone DDS XML), see docs/icd-sin-orcas.md.
DDS_DOMAIN = os.getenv('DDS_DOMAIN', '').strip()
if DDS_DOMAIN and not (DDS_DOMAIN.isdigit() and 0 <= int(DDS_DOMAIN) <= 232): raise RuntimeError('DDS_DOMAIN must be 0-232')
DDS_SOURCE = os.getenv('DDS_SOURCE', 'enmea2000').strip() or 'enmea2000'
DDS_AIS_STALE = float(os.getenv('DDS_AIS_STALE_SECONDS', '600'))
DDS_ADSB_STALE = float(os.getenv('DDS_ADSB_STALE_SECONDS', '60'))
RAW_OUT_ALLOW = [ipaddress.ip_network(v.strip()) for v in os.getenv('RAW_OUT_ALLOW_CIDRS', '').split(',') if v.strip()]

class Runtime:
    def __init__(self):
        self.decoder = Decoder()
        self.ais_dedup = AisDuplicateFilter(AIS_DEDUP_SECONDS)
        self.adsb_dedup = AdsbDuplicateFilter(ADSB_DEDUP_SECONDS)
        self.receivers = {}     # receiver id -> what is known since start (connections, last data)
        self.queue = asyncio.Queue(maxsize=int(os.getenv('QUEUE_SIZE','10000')))
        self.clients = set()
        self.jobs = {}
        self.tasks = set()
        self.metrics = {'datagrams':0, 'tcp_connections':0, 'tcp_sentences':0,
                        'queue_dropped':0, 'rejected_sources':0,
                        'socket_errors':0, 'db_errors':0, 'ws_dropped':0, 'last_received':None,
                        'avr_frames':0, 'avr_rejected':0, 'receiver_rejected':0, 'udp_refused':0, 'stored':0,
                        'site_stamped':0, 'late_not_relayed':0, 'site_time_rejected':0, 'resent_duplicates':0}
        self.started_at = utcnow()
        self.monitor = None
        self.login_failures = {}    # address -> times of failed sign-ins
        self.account_cache = (0.0, {})
        self.guests = 0             # visitors' live connections
        self.guest_stats = (0.0, None)
        self.guest_stats_lock = asyncio.Lock()
        self.enabled = True
        self.transport = None
        self.tcp_server = None
        self.failed = False
        self.maintenance = False
        self.reset_lock = asyncio.Lock()
        self.retention = dict(RETENTION_DEFAULT)
        self.retention_last = {'run_at':None, 'events_deleted':0, 'alerts_deleted':0}
        self.relay = None
        self.avr_relay = None
        self.avr_server = None
        self.dds = None

    def receiver_connected(self, known, ip, channel):
        r = self.receivers.setdefault(known['id'], {'id': known['id'], 'connections': {}, 'sentences': 0,
                                                    'last_received': None, 'connected_at': None})
        r.update(name=known['name'], kind=known['kind'], address=ip, connected_at=utcnow())
        r['connections'][channel] = r['connections'].get(channel, 0) + 1

    def receiver_disconnected(self, receiver_id, channel):
        r = self.receivers.get(receiver_id)
        if r: r['connections'][channel] = max(0, r['connections'].get(channel, 0) - 1)

    def tag(self, row):
        """Which receiver a row came from, and whether that receiver is a simulated one."""
        receiver_id = receivers.receiver_of(row.get('source'))
        if receiver_id:
            row['receiver'] = receiver_id
            if (self.receivers.get(receiver_id) or {}).get('kind') == 'simulated': row['simulated'] = True
        return row

    def publish(self, rows):
        alerts=[a for row in rows for a in row.get('watch_alerts',[])]
        for q in list(self.clients):
            if q.full():
                q.get_nowait()
                self.metrics['ws_dropped'] += 1
                # Tell the browser to recover from the durable REST history.
                with contextlib.suppress(asyncio.QueueFull): q.put_nowait({'type':'gap'})
            else: q.put_nowait({'type':'events', 'rows':rows, 'alerts':alerts})

    async def consume(self):
        while True:
            item = await self.queue.get()
            batch = [item]
            while len(batch) < 200 and not self.queue.empty(): batch.append(self.queue.get_nowait())
            rows = []
            for raw, source, at, *extra in batch:
                row = self.tag(self.decoder.parse(raw, source, at))
                if extra and extra[0]: row.update(extra[0])
                row = self.ais_dedup.mark(row, self.decoder.completed_parts)
                rows.append(self.adsb_dedup.mark(row))
            # Relay before the DB write so the raw output keeps flowing even if storage fails.
            if self.relay:
                live = [row for row in rows if not row.get('late')]
                self.metrics['late_not_relayed'] += len(rows) - len(live)
                try: self.relay.publish(live)
                except Exception: log.exception('Raw output relay failed')
            # A cross-receiver AIS / ADS-B copy is relayed above but neither stored nor shown.
            rows = [row for row in rows if not row.get('duplicate_of')]
            # DDS before the DB write too: each vessel's / aircraft's latest state (older lines are skipped there).
            if self.dds:
                try: self.dds.publish(rows)
                except Exception: log.exception('DDS publish failed')
            if not rows:
                for _ in batch: self.queue.task_done()
                continue
            try:
                saved = await asyncio.to_thread(self.store.add, rows)
                self.metrics['stored'] += len(saved)
                self.publish(saved)
            except Exception:
                self.metrics['db_errors'] += len(rows)
                log.exception('Database write failed; UDP rows lost')
            finally:
                for _ in batch: self.queue.task_done()

class UDP(asyncio.DatagramProtocol):
    def __init__(self, state): self.state = state
    def datagram_received(self, data, addr):
        s = self.state
        if not s.enabled: return
        if RECEIVER_AUTH == 'required':        # UDP cannot introduce itself
            s.metrics['udp_refused'] += 1
            return
        if ALLOW and not any(ipaddress.ip_address(addr[0]) in net for net in ALLOW):
            s.metrics['rejected_sources'] += 1
            return
        s.metrics['datagrams'] += 1
        s.metrics['last_received'] = utcnow()
        source = f'udp:{addr[0]}:{addr[1]}'
        text = data.decode('ascii', errors='replace')
        # A datagram is an independent envelope. Never join arbitrary senders/fragments.
        lines = text.splitlines() or ['']
        for line in lines:
            sentences = SENTENCE.findall(line) or [line]
            for raw in sentences:
                try: s.queue.put_nowait((raw[:8192], source, s.metrics['last_received']))
                except asyncio.QueueFull: s.metrics['queue_dropped'] += 1
    def error_received(self, exc):
        self.state.metrics['socket_errors'] += 1
        log.error('UDP error: %s', exc)

async def introduce(reader, ip, port, channel):
    """Read the receiver's introduction ($PENMR) if it sends one.

    Returns (source, first line still to be processed or None, acknowledgements wanted), or None when the
    connection must be closed.
    """
    try:
        first = await asyncio.wait_for(reader.readline(), timeout=HELLO_TIMEOUT if RECEIVER_AUTH == 'required' else 120)
    except (asyncio.TimeoutError, ValueError):
        return None
    if not first: return None
    text = first.decode('ascii', errors='replace')
    anonymous = f'{channel}:{ip}:{port}'
    if not receivers.is_hello(text):
        if RECEIVER_AUTH == 'required':
            state.metrics['receiver_rejected'] += 1
            log.warning('%s %s: closed, no receiver introduction ($PENMR)', channel, ip)
            return None
        return anonymous, first, False
    parsed = receivers.parse_hello(text)
    known = None
    if parsed:
        record = await asyncio.to_thread(state.store.receiver, parsed[0])
        known = receivers.verify({parsed[0]: record} if record else {}, *parsed)
    if not known:
        state.metrics['receiver_rejected'] += 1
        log.warning('%s %s: unknown receiver or wrong token (%s)', channel, ip, parsed[0] if parsed else 'malformed')
        return None if RECEIVER_AUTH == 'required' else (anonymous, None, False)
    state.receiver_connected(known, ip, channel)
    return receivers.source_of(known['id']), None, 'A' in receivers.hello_flags(text)

RESENT_MEMORY = 50000      # stamped lines remembered per receiver to drop ones sent again after reconnecting

def resent(receiver_id, site, text):
    """True for a stamped line this receiver already delivered (it re-sends lines whose acknowledgement it missed)."""
    if site is None or not receiver_id: return False
    r = state.receivers.get(receiver_id)
    if r is None: return False
    seen = r.setdefault('seen', collections.OrderedDict())
    key = hash((site, text.strip()))
    if key in seen:
        state.metrics['resent_duplicates'] += 1
        return True
    seen[key] = None
    if len(seen) > RESENT_MEMORY: seen.popitem(last=False)
    return False

def site_time(site, receiver_id=None):
    """(received_at, extra fields) for a line, from the site's time stamp when it is believable."""
    arrived = utcnow()
    if site is None: return arrived, None
    delay = time.time() - site
    r = state.receivers.get(receiver_id) if receiver_id else None
    if not -SITE_CLOCK_AHEAD <= delay <= SITE_MAX_AGE:
        state.metrics['site_time_rejected'] += 1
        if r: r['site_time_rejected'] = r.get('site_time_rejected', 0) + 1
        return arrived, {'site_time_rejected': True}
    state.metrics['site_stamped'] += 1
    if r: r['delay_s'] = round(delay, 1)
    extra = {'arrived_at': arrived, 'site_delay_s': round(delay, 1)}
    if delay > RELAY_MAX_AGE: extra['late'] = True
    return datetime.fromtimestamp(site, timezone.utc).isoformat(), extra

async def handle_tcp(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    peer = writer.get_extra_info('peername')
    ip, port = peer[0], peer[1]
    if ALLOW and not any(ipaddress.ip_address(ip) in net for net in ALLOW):
        state.metrics['rejected_sources'] += 1
        writer.close()
        await writer.wait_closed()
        return
    state.metrics['tcp_connections'] += 1
    receiver_id = None
    try:
        intro = await introduce(reader, ip, port, 'tcp')
        if not intro: return
        source, line, ack = intro
        receiver_id = receivers.receiver_of(source)
        # Acknowledgements: a receiver keeps each line until the main app says it has it, because a TCP send that
        # "succeeds" may still be lost when the main app goes away (no reset reaches the receiver).
        received = acked = idle = 0
        last_ack = time.monotonic()
        async def acknowledge():
            nonlocal acked, last_ack
            if received > acked:
                writer.write(receivers.ack_line(received))
                await asyncio.wait_for(writer.drain(), 10)
                acked, last_ack = received, time.monotonic()
        while True:
            if line is None:
                try:
                    line = await asyncio.wait_for(reader.readline(), timeout=1 if ack else 120)
                except asyncio.TimeoutError:
                    if ack:
                        idle += 1
                        await acknowledge()
                        if idle < 120: continue
                    break
                except ValueError:
                    state.metrics['socket_errors'] += 1
                    break
                if not line: break
                idle = 0
            text, line = line.decode('ascii', errors='replace'), None
            if not state.enabled:
                received += 1           # dropped on purpose while receiving is stopped, but acknowledged
                continue
            site, text = receivers.split_tag(text)
            if resent(receiver_id, site, text):
                received += 1           # sent again after a lost acknowledgement: already have it
                continue
            at, extra = site_time(site, receiver_id)
            for raw in SENTENCE.findall(text) or [text]:
                try:
                    item = (raw[:8192], source, at, extra)
                    # Lines kept during an outage arrive in a burst: wait for room (TCP slows the receiver down).
                    if extra and extra.get('late'): await asyncio.wait_for(state.queue.put(item), 30)
                    else: state.queue.put_nowait(item)
                    arrived = extra['arrived_at'] if extra and 'arrived_at' in extra else at
                    state.metrics['tcp_sentences'] += 1
                    state.metrics['last_received'] = arrived
                    if receiver_id:
                        r = state.receivers[receiver_id]
                        r['sentences'] += 1
                        r['last_received'] = arrived
                except (asyncio.QueueFull, asyncio.TimeoutError):
                    state.metrics['queue_dropped'] += 1
            received += 1
            if ack and (received - acked >= 200 or time.monotonic() - last_ack >= 1): await acknowledge()
    except (ConnectionError, asyncio.TimeoutError, OSError):
        pass
    finally:
        state.metrics['tcp_connections'] -= 1
        if receiver_id: state.receiver_disconnected(receiver_id, 'tcp')
        writer.close()
        await writer.wait_closed()

async def handle_avr(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    """ADS-B AVR input: relayed (not stored) to AVR_OUT_PORT when the CRC is correct."""
    ip, port = writer.get_extra_info('peername')[:2]
    if ALLOW and not any(ipaddress.ip_address(ip) in net for net in ALLOW):
        state.metrics['rejected_sources'] += 1
        writer.close()
        await writer.wait_closed()
        return
    receiver_id = None
    try:
        intro = await introduce(reader, ip, port, 'avr')
        if not intro: return
        source, line, _ = intro
        receiver_id = receivers.receiver_of(source)
        while True:
            if line is None:
                try: line = await asyncio.wait_for(reader.readline(), timeout=120)
                except (asyncio.TimeoutError, ValueError): break
                if not line: break
            text, line = line.decode('ascii', errors='replace'), None
            if not state.enabled: continue
            out = avr_line(text)
            if out:
                state.metrics['avr_frames'] += 1
                state.avr_relay.send_lines([out])
            elif text.strip(): state.metrics['avr_rejected'] += 1
    finally:
        if receiver_id: state.receiver_disconnected(receiver_id, 'avr')
        writer.close()
        with contextlib.suppress(Exception): await writer.wait_closed()

state = Runtime()

@asynccontextmanager
async def lifespan(app):
    global state
    if len(TOKEN) < 24: raise RuntimeError('APP_TOKEN must contain at least 24 characters. Run scripts/setup.py.')
    state = Runtime()
    state.store = Store(os.getenv('DATABASE_URL', f'sqlite:///{DATA / "nmea.db"}'))
    state.retention = {**RETENTION_DEFAULT, **await asyncio.to_thread(state.store.get_setting, 'retention', {})}
    if RETENTION_MAX_HOURS: state.retention['hours'] = min(state.retention['hours'], RETENTION_MAX_HOURS)
    for job in await asyncio.to_thread(state.store.load_jobs):
        if job['status'] in ('running','queued','uploading'):
            job.update(status='interrupted', error='サーバ再起動により中断。再アップロードしてください。')
            await asyncio.to_thread(state.store.save_job, job)
        state.jobs[job['id']] = job
    loop = asyncio.get_running_loop()
    state.transport, _ = await loop.create_datagram_endpoint(lambda: UDP(state), local_addr=('0.0.0.0', UDP_PORT))
    state.tcp_server = await asyncio.start_server(handle_tcp, host='0.0.0.0', port=TCP_PORT, limit=16384)
    state.relay = RawRelay(RAW_OUT_PORT, udp=RAW_OUT_UDP, allow=RAW_OUT_ALLOW)
    await state.relay.start()
    state.avr_relay = RawRelay(AVR_OUT_PORT, udp=AVR_OUT_UDP, allow=RAW_OUT_ALLOW)
    await state.avr_relay.start()
    if AVR_IN_PORT: state.avr_server = await asyncio.start_server(handle_avr, host='0.0.0.0', port=AVR_IN_PORT, limit=16384)
    if DDS_DOMAIN:
        state.dds = DdsPublisher(int(DDS_DOMAIN), DDS_SOURCE, DDS_AIS_STALE, DDS_ADSB_STALE)
        await asyncio.to_thread(state.dds.start)
    dds_sweep = asyncio.create_task(dds_loop())
    worker = asyncio.create_task(state.consume())
    state.monitor = SystemMonitor(state.store, system_reading, WATCHDOG_URL, sample_s=SYSTEM_SAMPLE_SECONDS,
                                  history_hours=SYSTEM_HISTORY_HOURS)
    monitor = asyncio.create_task(state.monitor.run())
    retention = asyncio.create_task(retention_loop())
    try: yield
    finally:
        for task in (retention, monitor, dds_sweep): task.cancel()
        with contextlib.suppress(asyncio.CancelledError): await retention
        with contextlib.suppress(asyncio.CancelledError): await monitor
        with contextlib.suppress(asyncio.CancelledError): await dds_sweep
        state.transport.close()
        await state.relay.stop()
        if state.avr_server: state.avr_server.close()
        await state.avr_relay.stop()
        state.tcp_server.close()
        await state.tcp_server.wait_closed()
        for task in list(state.tasks): task.cancel()
        await asyncio.gather(*state.tasks, return_exceptions=True)
        with contextlib.suppress(asyncio.TimeoutError): await asyncio.wait_for(state.queue.join(), 10)
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError): await worker
        if state.dds: state.dds.close()
        state.store.engine.dispose()

def system_reading():
    """The counters and gauges the system screen samples (see app.system)."""
    m, raw, avr = state.metrics, (state.relay.metrics if state.relay else {}), (state.avr_relay.metrics if state.avr_relay else {})
    return {'c': {'udp_datagrams': m['datagrams'], 'tcp_sentences': m['tcp_sentences'], 'avr_frames': m['avr_frames'],
                  'stored': m['stored'], 'raw_out': raw.get('raw_out_sentences', 0), 'avr_out': avr.get('raw_out_sentences', 0),
                  'queue_dropped': m['queue_dropped'], 'db_errors': m['db_errors'],
                  'raw_out_dropped': raw.get('raw_out_dropped', 0) + avr.get('raw_out_dropped', 0),
                  'receiver_rejected': m['receiver_rejected'], 'rejected_sources': m['rejected_sources'],
                  'late_not_relayed': m['late_not_relayed'], 'site_time_rejected': m['site_time_rejected'],
                  'dds_out': state.dds.metrics['dds_samples'] if state.dds else 0},
            'r': {rid: r['sentences'] for rid, r in state.receivers.items()},
            'live': {rid: any(r['connections'].values()) for rid, r in state.receivers.items()},
            'g': {'tcp_connections': m['tcp_connections'], 'raw_clients': raw.get('raw_out_clients', 0),
                  'avr_clients': avr.get('raw_out_clients', 0), 'browsers': len(state.clients),
                  'queue': state.queue.qsize()}}

async def purge_expired():
    """Delete history older than the retention period when automatic deletion is enabled."""
    settings = state.retention
    if not settings['auto_delete'] and not MAX_EVENTS: return None
    async with state.reset_lock:
        if state.maintenance: return None
        result = {'events_deleted': 0, 'alerts_deleted': 0}
        if settings['auto_delete']:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=settings['hours'])
            result = await asyncio.to_thread(state.store.purge, cutoff)
        if MAX_EVENTS:
            trimmed = await asyncio.to_thread(state.store.trim, MAX_EVENTS)
            result = {k: result[k] + trimmed[k] for k in result}
            if trimmed['events_deleted']: log.info('Event cap %s removed %s oldest events', MAX_EVENTS, trimmed['events_deleted'])
    state.retention_last = {'run_at':datetime.now(timezone.utc).isoformat(), **result}
    if result['events_deleted']: log.info('Retention purge removed %s events', result['events_deleted'])
    return result

async def dds_loop():
    """Dispose the DDS vessels and aircraft no longer heard; retry joining the domain if it failed."""
    while True:
        await asyncio.sleep(10)
        if not state.dds: continue
        try:
            if not state.dds.running: await asyncio.to_thread(state.dds.start)
            state.dds.sweep()
        except Exception: log.exception('DDS sweep failed')

async def retention_loop():
    while True:
        try: await purge_expired()
        except Exception: log.exception('Retention purge failed')
        await asyncio.sleep(RETENTION_INTERVAL)

app = FastAPI(title='NMEA Observatory', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

def sign(payload): return hmac.new(TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()

def signed_session(name, ver):
    payload = f'{int(time.time()) + 12*3600}:{name}:{ver}:{secrets.token_hex(12)}'
    return payload + ':' + sign(payload)

def account_map():
    """Accounts with hashes, re-read at most every 5 s (the CLI may change them from another process)."""
    at, cached = state.account_cache
    if time.monotonic() - at > 5:
        cached = {a['name']: a for a in state.store.accounts(with_hashes=True)}
        state.account_cache = (time.monotonic(), cached)
    return cached

def forget_accounts(): state.account_cache = (0.0, {})

def session_of(cookie):
    """{'name', 'role'} of a valid session cookie, else None. A changed password, role or state ends it."""
    try:
        exp, name, ver, nonce, signature = cookie.split(':')
        if int(exp) <= time.time() or not hmac.compare_digest(signature, sign(f'{exp}:{name}:{ver}:{nonce}')): return None
    except (ValueError, AttributeError): return None
    if name == accounts.TOKEN_USER: return {'name': name, 'role': 'admin'} if TOKEN_LOGIN == 'on' else None
    account = account_map().get(name)
    if not account or account['disabled'] or accounts.version(account) != ver: return None
    return {'name': name, 'role': account['role']}

def authorized(cookie): return session_of(cookie) is not None

def guest_may(method, path): return PUBLIC_VIEW == 'on' and method in ('GET', 'HEAD') and path in PUBLIC_READS

def guest_rows(rows):
    """What a visitor may see of these rows: the simulated ones, without the watchlist's names."""
    return [{k: v for k, v in row.items() if k != 'watch_alerts'} for row in rows if row.get('simulated') is True]

def needs_admin(method, path):
    if method in ('GET', 'HEAD'): return path.startswith(ADMIN_READS)
    return not path.startswith(USER_WRITES)

def system_event(kind, subject, message):
    if state.monitor: state.monitor.event(kind, subject, message)

def origin_ok(headers):
    origin = headers.get('origin')
    if not origin: return True
    return urlparse(origin).netloc == headers.get('host')

class DeleteRequest(BaseModel):
    confirm: str
    expected_total: int = Field(ge=0)

class RetentionSettings(BaseModel):
    hours: float = Field(ge=0.1, le=24*3650)
    auto_delete: bool

class WatchVessel(BaseModel):
    mmsi: str | None = Field(default=None,pattern=r'^[1-9][0-9]{8}$')
    imo: str | None = Field(default=None,pattern=r'^[1-9][0-9]{6}$')
    name: str = Field(min_length=1,max_length=120)
    notes: str = Field(default='',max_length=500)

    @model_validator(mode='after')
    def requires_identifier(self):
        if not self.mmsi and not self.imo: raise ValueError('MMSIまたはIMO番号が必要です')
        return self

@app.middleware('http')
async def access(request, call_next):
    if request.url.path.startswith('/api/') and request.url.path != '/api/login':
        session = session_of(request.cookies.get('session'))
        if not session and guest_may(request.method, request.url.path): session = GUEST
        if not session: return JSONResponse({'detail':'ログインが必要です'}, 401)
        if needs_admin(request.method, request.url.path) and session['role'] != 'admin':
            return JSONResponse({'detail':'管理者のみの操作です'}, 403)
        request.state.session = session
    if request.method not in ('GET','HEAD','OPTIONS') and not origin_ok(request.headers):
        return JSONResponse({'detail':'Origin mismatch'},403)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'same-origin'
    if request.url.path.startswith('/api/'): response.headers['Cache-Control'] = 'no-store'
    return response

@app.get('/')
async def index(): return FileResponse(Path(__file__).parent/'static/index.html')

@app.get('/health')
async def health():
    return {'status':'ok', 'udp_port':UDP_PORT, 'tcp_port':TCP_PORT}

@app.get('/ready')
async def ready():
    try:
        await asyncio.to_thread(state.store.recent, 1)
        if state.transport.is_closing() or not state.tcp_server.is_serving(): raise RuntimeError('receiver closed')
    except Exception: raise HTTPException(503,'not ready')
    return {'status':'ok'}

@app.post('/api/login')
async def login(request: Request):
    """{'name', 'password'} for an account, or {'token'} (the setup token, as an administrator) while TOKEN_LOGIN=on."""
    ip = request.client.host if request.client else '?'
    now = time.time()
    failures = [t for t in state.login_failures.get(ip, []) if now - t < LOGIN_WINDOW]
    if len(failures) >= LOGIN_FAILURES:
        raise HTTPException(429, f'ログインの失敗が続いたため、{LOGIN_WINDOW/60:.0f}分間受け付けません')
    data = await request.json()
    name = str(data.get('name') or '').strip()
    session = None
    if name:
        account = await asyncio.to_thread(state.store.account, name)
        if account and not account['disabled'] and await asyncio.to_thread(
                accounts.verify_password, account['password_hash'], str(data.get('password') or '')):
            session, role = signed_session(name, accounts.version(account)), account['role']
    elif TOKEN_LOGIN == 'on' and hmac.compare_digest(str(data.get('token','')), TOKEN):
        session, role = signed_session(accounts.TOKEN_USER, '-'), 'admin'
    if not session:
        state.login_failures[ip] = failures + [now]
        system_event('login_failed', name or 'アクセストークン', f'ログインに失敗しました（{ip}）')
        await asyncio.sleep(0.3)
        if not name and TOKEN_LOGIN == 'off': raise HTTPException(401, 'アクセストークンでのログインは止めています。アカウントでログインしてください')
        raise HTTPException(401, 'アカウント名またはパスワードが違います' if name else 'トークンが違います')
    state.login_failures.pop(ip, None)
    response = JSONResponse({'ok':True, 'name':name or accounts.TOKEN_USER, 'role':role})
    response.set_cookie('session', session, httponly=True, secure=SECURE, samesite='strict', max_age=43200)
    return response

@app.get('/api/me')
async def me(request: Request):
    s = request.state.session
    if s is GUEST: return {**s, 'role_label': '閲覧のみ', 'setup_token': False, 'public_view': True}
    return {**s, 'public_view': PUBLIC_VIEW == 'on', 'role_label': accounts.ROLE_LABEL[s['role']], 'token_login': TOKEN_LOGIN == 'on',
            'setup_token': s['name'] == accounts.TOKEN_USER}

class PasswordChange(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)

@app.post('/api/me/password')
async def change_password(request: Request, payload: PasswordChange):
    name = request.state.session['name']
    account = await asyncio.to_thread(state.store.account, name)
    if not account: raise HTTPException(400, 'アクセストークンでのログインにはパスワードがありません')
    if not await asyncio.to_thread(accounts.verify_password, account['password_hash'], payload.current):
        raise HTTPException(400, '今のパスワードが違います')
    try: accounts.check_password(payload.new)
    except ValueError as e: raise HTTPException(422, str(e))
    await asyncio.to_thread(state.store.set_account, name, password_hash=accounts.hash_password(payload.new))
    forget_accounts()
    system_event('account_changed', name, 'パスワードを変更しました')
    updated = await asyncio.to_thread(state.store.account, name)
    response = JSONResponse({'ok':True})
    response.set_cookie('session', signed_session(name, accounts.version(updated)), httponly=True, secure=SECURE,
                        samesite='strict', max_age=43200)
    return response

class AccountIn(BaseModel):
    name: str = Field(max_length=32)
    role: str = Field(pattern='^(admin|user)$')
    password: str = Field(max_length=200)

class AccountChange(BaseModel):
    role: str | None = Field(None, pattern='^(admin|user)$')
    password: str | None = Field(None, max_length=200)
    disabled: bool | None = None

@app.get('/api/accounts')
async def account_list(): return {'accounts': await asyncio.to_thread(state.store.accounts), 'token_login': TOKEN_LOGIN == 'on'}

@app.post('/api/accounts', status_code=201)
async def account_create(request: Request, payload: AccountIn):
    try: accounts.check_name(payload.name); accounts.check_password(payload.password)
    except ValueError as e: raise HTTPException(422, str(e))
    if await asyncio.to_thread(state.store.account, payload.name): raise HTTPException(409, 'そのアカウント名は使われています')
    await asyncio.to_thread(state.store.set_account, payload.name, payload.role, accounts.hash_password(payload.password))
    forget_accounts()
    system_event('account_changed', payload.name, f"{accounts.ROLE_LABEL[payload.role]}として作成しました（{request.state.session['name']}）")
    return await asyncio.to_thread(state.store.account_public, payload.name)

def keeps_an_admin(name, role=None, disabled=None, delete=False):
    """Without the setup token, one enabled administrator account must remain."""
    if TOKEN_LOGIN == 'on': return True
    admins = [a for a in state.store.accounts() if a['role'] == 'admin' and not a['disabled']]
    if [a['name'] for a in admins] != [name]: return True
    return not (delete or role == 'user' or disabled)

@app.put('/api/accounts/{name}')
async def account_change(request: Request, name: str, payload: AccountChange):
    if not await asyncio.to_thread(state.store.account, name): raise HTTPException(404, 'アカウントがありません')
    if name == request.state.session['name'] and (payload.role == 'user' or payload.disabled):
        raise HTTPException(400, '自分自身を利用者にしたり停止したりはできません')
    if not await asyncio.to_thread(keeps_an_admin, name, payload.role, payload.disabled):
        raise HTTPException(400, '最後の管理者です。先に別の管理者を作ってください')
    if payload.password is not None:
        try: accounts.check_password(payload.password)
        except ValueError as e: raise HTTPException(422, str(e))
    await asyncio.to_thread(state.store.set_account, name, payload.role,
                            accounts.hash_password(payload.password) if payload.password else None, payload.disabled)
    forget_accounts()
    changes = [w for w, on in [(f'役割を{accounts.ROLE_LABEL.get(payload.role, "")}に', payload.role),
                                ('パスワードを再設定', payload.password), ('停止' if payload.disabled else '再開', payload.disabled is not None)] if on]
    system_event('account_changed', name, '、'.join(changes) + f"しました（{request.state.session['name']}）")
    return await asyncio.to_thread(state.store.account_public, name)

@app.delete('/api/accounts/{name}')
async def account_delete(request: Request, name: str):
    if name == request.state.session['name']: raise HTTPException(400, '自分自身は削除できません')
    if not await asyncio.to_thread(keeps_an_admin, name, delete=True):
        raise HTTPException(400, '最後の管理者です。先に別の管理者を作ってください')
    if not await asyncio.to_thread(state.store.delete_account, name): raise HTTPException(404, 'アカウントがありません')
    forget_accounts()
    system_event('account_changed', name, f"削除しました（{request.state.session['name']}）")
    return {'ok': True}

class ReceiverIn(BaseModel):
    id: str = Field(max_length=32)
    name: str = Field('', max_length=120)
    kind: str = Field('real', pattern='^(real|simulated)$')

@app.post('/api/receivers', status_code=201)
async def receiver_register(request: Request, payload: ReceiverIn):
    """Register a receiver (or issue a new token for it): the token is shown only in this answer."""
    if not receivers.ID_RE.fullmatch(payload.id): raise HTTPException(422, '受信部IDは英数字・-・_ の32文字以内です')
    token = secrets.token_urlsafe(32)
    await asyncio.to_thread(state.store.set_receiver, payload.id, payload.name or payload.id, payload.kind, receivers.token_hash(token))
    system_event('receiver_registered', payload.id, f"受信部を登録し、トークンを発行しました（{request.state.session['name']}）")
    return {'id': payload.id, 'token': token}

@app.delete('/api/receivers/{receiver_id}')
async def receiver_remove(request: Request, receiver_id: str):
    if not await asyncio.to_thread(state.store.delete_receiver, receiver_id): raise HTTPException(404, '登録されていません')
    system_event('receiver_removed', receiver_id, f"受信部の登録を削除しました（{request.state.session['name']}）")
    return {'ok': True}

@app.post('/api/logout')
async def logout():
    response = JSONResponse({'ok':True}); response.delete_cookie('session'); return response

async def guest_stats():
    """The counters a visitor's screen shows, read from the database at most every 2 s for all visitors together."""
    async with state.guest_stats_lock:
        at, body = state.guest_stats
        if body is None or time.monotonic() - at > 2:
            full = await all_stats()
            body = {k: full[k] for k in ('total', 'statuses', 'types', 'queue_size', 'udp_enabled', 'udp_port', 'tcp_port',
                                         'ais_pending', 'ais_expired', 'ais_duplicates', 'adsb_duplicates')}
            body['runtime'] = {k: full['runtime'][k] for k in ('datagrams', 'tcp_connections', 'queue_dropped', 'db_errors', 'ws_dropped')}
            state.guest_stats = (time.monotonic(), body)
        return body

@app.get('/api/stats')
async def stats(request: Request):
    return await (guest_stats() if request.state.session is GUEST else all_stats())

async def all_stats():
    state.decoder.expire()
    return {**await asyncio.to_thread(state.store.stats), 'runtime':dict(state.metrics),
            'queue_size':state.queue.qsize(), 'udp_enabled':state.enabled, 'udp_port':UDP_PORT,
            'maintenance':state.maintenance,
            'tcp_port':TCP_PORT,
            'raw_out':{'tcp_port':state.relay.port if state.relay else None,
                       'udp_destinations':[f'{h}:{p}' for h,p in RAW_OUT_UDP],
                       **(state.relay.metrics if state.relay else {})},
            'avr_out':{'tcp_port':state.avr_relay.port if state.avr_relay else None,
                       'input_port':AVR_IN_PORT, 'udp_destinations':[f'{h}:{p}' for h,p in AVR_OUT_UDP],
                       **(state.avr_relay.metrics if state.avr_relay else {})},
            'ais_pending':len(state.decoder.groups), 'ais_expired':state.decoder.expired,
            'ais_duplicates':state.ais_dedup.flagged, 'adsb_duplicates':state.adsb_dedup.flagged,
            'receiver_auth':RECEIVER_AUTH}

@app.get('/api/receivers')
async def receiver_list():
    """Registered receivers (no tokens) with what is known about them since the main app started."""
    rows = []
    for r in await asyncio.to_thread(state.store.receivers):
        live = state.receivers.get(r['id'], {})
        rows.append({**r, 'connected': any(live.get('connections', {}).values()),
                     'connections': live.get('connections', {}), 'address': live.get('address'),
                     'connected_at': live.get('connected_at'), 'last_received': live.get('last_received'),
                     'sentences': live.get('sentences', 0), 'delay_s': live.get('delay_s'),
                     'site_time_rejected': live.get('site_time_rejected', 0)})
    return {'receiver_auth': RECEIVER_AUTH, 'receivers': rows}

@app.get('/system')
async def system_page(): return FileResponse(Path(__file__).parent/'static/system.html')

@app.get('/api/system')
async def system_status():
    """Everything the system screen draws now: parts, connections, rates per minute, DB, containers."""
    mon = state.monitor
    reading = system_reading()
    registered = await asyncio.to_thread(state.store.receivers)
    receivers_now = []
    for r in registered:
        live = state.receivers.get(r['id'], {})
        receivers_now.append({**r, 'connected': any(live.get('connections', {}).values()),
                              'connections': live.get('connections', {}), 'address': live.get('address'),
                              'last_received': live.get('last_received'), 'sentences': live.get('sentences', 0),
                              'delay_s': live.get('delay_s'), 'site_time_rejected': live.get('site_time_rejected', 0)})
    db = await asyncio.to_thread(state.store.db_size)
    return {'now': utcnow(), 'started_at': state.started_at, 'rates': mon.current_rates() if mon else None,
            'counters': reading['c'], 'gauges': reading['g'], 'receivers': receivers_now,
            'receiver_auth': RECEIVER_AUTH, 'last_received': state.metrics['last_received'],
            'inputs': {'udp_port': UDP_PORT, 'udp_enabled': state.enabled and RECEIVER_AUTH != 'required',
                       'tcp_port': TCP_PORT, 'avr_port': AVR_IN_PORT},
            'outputs': {'raw': {'port': state.relay.port if state.relay else None,
                                'clients': state.relay.addresses() if state.relay else []},
                        'avr': {'port': state.avr_relay.port if state.avr_relay else None,
                                'clients': state.avr_relay.addresses() if state.avr_relay else []},
                        'dds': state.dds.status() if state.dds else {'domain': None, 'running': False}},
            'db': {**db, 'retention_hours': state.retention['hours'], 'auto_delete': state.retention['auto_delete'],
                   'last_purge': state.retention_last, 'errors': state.metrics['db_errors']},
            'maintenance': state.maintenance,
            'watchdog': {'configured': bool(WATCHDOG_URL), 'error': mon.watchdog_error if mon else None,
                         'last_check': (mon.watchdog or {}).get('last_check') if mon else None,
                         'docker_error': (mon.watchdog or {}).get('docker_error') if mon else None,
                         'disk': (mon.watchdog or {}).get('disk') if mon else None,
                         'containers': (mon.watchdog or {}).get('containers', []) if mon else []}}

@app.get('/api/system/history')
async def system_history(hours: float=Query(72, gt=0, le=720)):
    """Per-minute samples as rates (averaged down to at most 720 points) and the failure history."""
    return {'hours': hours, 'samples': await asyncio.to_thread(state.monitor.history, hours),
            'events': await asyncio.to_thread(state.monitor.events, hours)}

@app.post('/api/udp/{action}')
async def udp_control(action: str):
    if action not in ('start','stop'): raise HTTPException(400,'start / stop')
    if state.maintenance and action == 'start': raise HTTPException(409,'データ削除中は受信を再開できません')
    state.enabled = action == 'start'
    if not state.enabled: state.decoder.groups.clear()
    return {'enabled':state.enabled}

@app.delete('/api/data')
async def delete_data(payload: DeleteRequest):
    if payload.confirm != '全件削除': raise HTTPException(400,'確認文字列が一致しません')
    async with state.reset_lock:
        if state.maintenance: raise HTTPException(409,'データ削除中です')
        if any(j['status'] in ('uploading','queued','running') for j in state.jobs.values()) or any(not task.done() for task in state.tasks):
            raise HTTPException(409,'ファイル解析中です。完了または停止後に再試行してください')
        state.maintenance = True
        state.enabled = False
        try:
            await asyncio.wait_for(state.queue.join(), timeout=30)
            current = await asyncio.to_thread(state.store.stats)
            if current['total'] != payload.expected_total:
                raise HTTPException(409,'件数が変わりました。更新してから再確認してください')
            result = await asyncio.to_thread(state.store.clear)
            state.jobs.clear()
            state.decoder = Decoder()
            for q in list(state.clients):
                if q.full(): q.get_nowait()
                with contextlib.suppress(asyncio.QueueFull): q.put_nowait({'type':'reset'})
            return {**result, 'receiving':False, 'source_files_kept':True}
        finally:
            state.maintenance = False

@app.get('/api/retention')
async def get_retention(): return {**state.retention, 'last':state.retention_last, **retention_limits()}

def retention_limits():
    return {'max_hours': RETENTION_MAX_HOURS or None, 'max_events': MAX_EVENTS or None}

@app.put('/api/retention')
async def put_retention(payload: RetentionSettings):
    settings = payload.model_dump()
    if RETENTION_MAX_HOURS and settings['hours'] > RETENTION_MAX_HOURS:
        raise HTTPException(422, f'保存期間の上限は{RETENTION_MAX_HOURS:g}時間です')
    await asyncio.to_thread(state.store.set_setting, 'retention', settings)
    state.retention = settings
    # Apply a shortened period right away instead of waiting for the next cycle.
    try: await purge_expired()
    except Exception: log.exception('Retention purge failed')
    return {**state.retention, 'last':state.retention_last, **retention_limits()}

@app.get('/api/events')
async def events(request: Request, limit: int=Query(200,ge=1,le=2000), before:int|None=None, source:str|None=None,
                 kind:str|None=None, mmsi:str|None=None, after:int|None=None,
                 icao:str|None=Query(None,pattern=r'^[0-9A-F]{6}$')):
    if request.state.session is GUEST:
        sources = [receivers.source_of(r['id']) for r in await asyncio.to_thread(state.store.receivers) if r['kind'] == 'simulated']
        if source: sources = [s for s in sources if s == source]
        return guest_rows(await asyncio.to_thread(state.store.recent, min(limit, 500), before, None, kind, mmsi, after, icao, sources))
    return await asyncio.to_thread(state.store.recent, limit, before, source, kind, mmsi, after, icao)

@app.get('/api/watchlist')
async def watchlist(): return await asyncio.to_thread(state.store.watchlist)

async def save_watch(item, watch_id=None):
    try: result=await asyncio.to_thread(state.store.watch_save,item.model_dump(),watch_id)
    except WatchConflict as exc:
        return JSONResponse({'detail':'MMSIまたはIMO番号が登録済みです','existing':exc.records},status_code=409)
    except IntegrityError:
        return JSONResponse({'detail':'MMSIまたはIMO番号が登録済みです','existing':await asyncio.to_thread(state.store.watchlist)},status_code=409)
    if result is None: raise HTTPException(404,'登録対象が見つかりません')
    return result

@app.post('/api/watchlist',status_code=201)
async def add_watch(item:WatchVessel): return await save_watch(item)

@app.put('/api/watchlist/{watch_id}')
async def edit_watch(watch_id:int,item:WatchVessel): return await save_watch(item,watch_id)

@app.delete('/api/watchlist/{watch_id}')
async def delete_watch(watch_id:int):
    if not await asyncio.to_thread(state.store.watch_delete,watch_id): raise HTTPException(404,'登録対象が見つかりません')
    return {'deleted':True}

@app.get('/api/identities/{mmsi}')
async def identity(mmsi:str):
    if len(mmsi)!=9 or not mmsi.isdigit(): raise HTTPException(422,'MMSIの形式が不正です')
    return await asyncio.to_thread(state.store.identity,mmsi) or {'mmsi':mmsi,'imo':None,'shipname':None}

@app.get('/api/watch-alerts')
async def watch_alerts(limit:int=Query(100,ge=1,le=500)):
    return await asyncio.to_thread(state.store.recent_alerts,limit)

@app.get('/api/vessels/{mmsi}/position')
async def vessel_position(mmsi:str):
    if len(mmsi)!=9 or not mmsi.isdigit(): raise HTTPException(422,'MMSIの形式が不正です')
    row=await asyncio.to_thread(state.store.latest_position,mmsi)
    if row is None: raise HTTPException(404,'この船舶の位置情報はまだ受信していません')
    return row

@app.get('/api/jobs')
async def jobs(): return sorted(state.jobs.values(), key=lambda j:j['created_at'], reverse=True)[:100]

@app.post('/api/jobs/{job_id}/cancel')
async def cancel_job(job_id: str):
    job = state.jobs.get(job_id)
    if not job: raise HTTPException(404,'Job not found')
    if job['status'] in ('queued','running'): job['cancel'] = True
    return job

async def import_file(job, path):
    decoder = Decoder(ttl=3600)
    batch = []
    job['status'] = 'running'
    try:
        with path.open('rb') as f:
            while True:
                if job.get('cancel'): break
                line = await asyncio.to_thread(f.readline, 8193)
                if not line: break
                job['bytes_read'] += len(line)
                job['lines'] += 1
                if len(line) > 8192:
                    # Reject an oversized record, consume its remainder with a bounded buffer.
                    while not line.endswith(b'\n'):
                        line = await asyncio.to_thread(f.readline, 8193)
                        job['bytes_read'] += len(line)
                        if not line: break
                    rows = [decoder.parse('行の長さが8192バイトを超えています', 'file:'+job['id'])]
                else:
                    text = line.decode('utf-8-sig',errors='replace').strip()
                    if not text: continue
                    rows = [decoder.parse(raw, 'file:'+job['id']) for raw in (SENTENCE.findall(text) or [text])]
                for row in rows:
                    row['filename'] = job['filename']
                    row['line_number'] = job['lines']
                    job[row['status']] = job.get(row['status'],0)+1
                    batch.append(row)
                if len(batch) >= 200:
                    state.publish(await asyncio.to_thread(state.store.add, batch)); batch=[]
                    await asyncio.to_thread(state.store.save_job, dict(job))
                    await asyncio.sleep(0)
            if batch: state.publish(await asyncio.to_thread(state.store.add,batch))
        job['status'] = 'cancelled' if job.get('cancel') else 'completed'
        job['incomplete_ais_groups'] = len(decoder.groups) + decoder.expired
    except asyncio.CancelledError:
        job.update(status='interrupted',error='サーバ停止により中断')
        raise
    except Exception as exc:
        log.exception('Import failed'); job.update(status='failed',error=str(exc)[:240])
    finally:
        await asyncio.to_thread(state.store.save_job, dict(job))

@app.post('/api/files')
async def upload(request: Request, filename: str=Query('input.log',max_length=200)):
    if state.maintenance: raise HTTPException(409,'データ削除中はアップロードできません')
    if int(request.headers.get('content-length','0')) > MAX_FILE: raise HTTPException(413,'ファイル上限超過')
    if sum(j['status'] in ('running','queued','uploading') for j in state.jobs.values()) >= 2:
        raise HTTPException(429,'同時インポートは2件までです')
    job_id = uuid4().hex
    job = dict(id=job_id,filename=Path(filename.replace('\\','/')).name,created_at=utcnow(),
               status='uploading',size=0,bytes_read=0,lines=0,ok=0,error=0,pending=0,unsupported=0)
    state.jobs[job_id] = job
    path = DATA / (job_id+'.log')
    try:
        with path.open('wb') as f:
            async for chunk in request.stream():
                job['size'] += len(chunk)
                if job['size'] > MAX_FILE: raise HTTPException(413,'ファイル上限超過')
                await asyncio.to_thread(f.write,chunk)
    except BaseException:
        path.unlink(missing_ok=True); state.jobs.pop(job_id,None); raise
    def digest():
        with path.open('rb') as f: return hashlib.file_digest(f, 'sha256').hexdigest()
    job['sha256'] = await asyncio.to_thread(digest)
    job['status'] = 'queued'
    await asyncio.to_thread(state.store.save_job, dict(job))
    task = asyncio.create_task(import_file(job,path)); state.tasks.add(task); task.add_done_callback(state.tasks.discard)
    return JSONResponse(job,status_code=202)

@app.get('/api/export/{fmt}')
async def export(fmt:str, source:str|None=None, mmsi:str|None=None,
                 icao:str|None=Query(None,pattern=r'^[0-9A-F]{6}$')):
    if fmt not in ('jsonl','geojson','nmea'): raise HTTPException(400,'jsonl / geojson / nmea')
    # Freeze an ID upper boundary so export terminates during continuous ingest.
    latest = await asyncio.to_thread(state.store.recent,1)
    upper = latest[0]['id'] if latest else 0
    async def stream():
        after=0; first=True
        if fmt == 'geojson': yield '{"type":"FeatureCollection","features":['
        while after < upper:
            rows = await asyncio.to_thread(state.store.recent,1000,None,source,None,mmsi,after,icao)
            if not rows: break
            for row in rows:
                after=row['id']
                if after > upper: break
                if fmt == 'nmea':
                    # Received text unchanged, invalid lines left out (same rule as the live relay).
                    line=raw_line(row)
                    if line: yield line
                elif fmt == 'jsonl': yield json.dumps(row,ensure_ascii=False)+'\n'
                elif row['latitude'] is not None and row['longitude'] is not None:
                    obj={'type':'Feature','geometry':{'type':'Point','coordinates':[row['longitude'],row['latitude']]},
                         'properties':{k:v for k,v in row.items() if k not in ('latitude','longitude')}}
                    yield ('' if first else ',')+json.dumps(obj,ensure_ascii=False); first=False
            await asyncio.sleep(0)
        if fmt == 'geojson': yield ']}'
    media={'jsonl':'application/x-ndjson','geojson':'application/geo+json','nmea':'text/plain; charset=us-ascii'}[fmt]
    return StreamingResponse(stream(), media_type=media,
        headers={'Content-Disposition':f'attachment; filename="nmea-export.{fmt}"'})

@app.websocket('/ws')
async def ws(socket: WebSocket):
    guest = not session_of(socket.cookies.get('session'))
    if (guest and PUBLIC_VIEW != 'on') or not origin_ok(socket.headers):
        await socket.close(code=1008); return
    if guest and state.guests >= PUBLIC_VIEW_MAX:
        await socket.close(code=1013); return
    state.guests += guest
    q=asyncio.Queue(maxsize=32); state.clients.add(q)
    try:
        await socket.accept()
        await socket.send_json({'type':'hello'})
        while guest or session_of(socket.cookies.get('session')):
            try: msg=await asyncio.wait_for(q.get(),15)
            except asyncio.TimeoutError: msg={'type':'heartbeat'}
            if guest and msg['type'] == 'events':
                msg = {'type':'events', 'rows':guest_rows(msg['rows']), 'alerts':[]}
                if not msg['rows']: continue
            await asyncio.wait_for(socket.send_json(msg),10)
    except (WebSocketDisconnect, RuntimeError, asyncio.TimeoutError): pass
    finally:
        state.clients.discard(q); state.guests -= guest
        with contextlib.suppress(Exception): await socket.close()

app.mount('/static', StaticFiles(directory=Path(__file__).parent/'static'), name='static')
