"""System screen: what is running, what is connected, how much flows, how big the database is, what failed.

Every SAMPLE_SECONDS the monitor reads the main app's counters; once a minute it stores one sample (kept for
SYSTEM_HISTORY_HOURS, 72 by default, like the received history) so the screen can show three days of trends.
Connection changes and failures noticed here go to the system_events table. The watchdog (deploy/watchdog) is
asked for the containers' state and resource use when WATCHDOG_URL is set; its restart records are merged in.
"""
import asyncio
import collections
import json
import logging
import time
import urllib.request
from datetime import datetime, timedelta, timezone

log = logging.getLogger('nmea.system')

# Counters that only grow while the main app runs (a smaller value means the main app restarted).
COUNTERS = ('udp_datagrams', 'tcp_sentences', 'avr_frames', 'stored', 'raw_out', 'avr_out',
            'queue_dropped', 'db_errors', 'raw_out_dropped', 'receiver_rejected', 'rejected_sources',
            'late_not_relayed', 'site_time_rejected', 'dds_out')
# Problems worth an entry in the failure history when they grow.
PROBLEMS = {'db_errors': 'DBへの書き込みに失敗しました', 'queue_dropped': '受信待ちがあふれ、受信データを捨てました',
            'raw_out_dropped': '10120の受け手が遅く、出力を捨てました', 'receiver_rejected': '受信部の名乗りを拒否しました',
            'late_not_relayed': '回線断の間に受信部が溜めていた受信データが届きました（保存のみ、10120には出しません）',
            'site_time_rejected': '受信部の時刻がずれているため、現地の受信時刻を使いませんでした（時刻同期を確認してください）'}


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def rates(older, newer):
    """Per-minute rates of the counters between two samples; None when the main app restarted in between."""
    seconds = (datetime.fromisoformat(newer['at']) - datetime.fromisoformat(older['at'])).total_seconds()
    if seconds <= 0: return None
    out = {}
    for key in COUNTERS:
        delta = newer['c'].get(key, 0) - older['c'].get(key, 0)
        if delta < 0: return None
        out[key] = round(delta * 60 / seconds, 2)
    out['receivers'] = {}
    for rid, n in newer.get('r', {}).items():
        delta = n - older.get('r', {}).get(rid, 0)
        out['receivers'][rid] = round(max(delta, 0) * 60 / seconds, 2)
    return out


def history(samples, points=720):
    """Rates and gauges per sample, averaged into at most `points` buckets (one per 6 minutes over 3 days)."""
    rows = []
    for older, newer in zip(samples, samples[1:]):
        r = rates(older, newer)
        rows.append({'at': newer['at'], 'restart': r is None, 'rates': r or {}, 'db_bytes': newer.get('db_bytes'),
                     'g': newer.get('g', {})})
    if len(rows) <= points: return rows
    size = -(-len(rows) // points)
    out = []
    for i in range(0, len(rows), size):
        chunk = rows[i:i + size]
        valid = [r for r in chunk if not r['restart']]
        avg = {key: round(sum(r['rates'][key] for r in valid) / len(valid), 2) for key in COUNTERS} if valid else {}
        out.append({'at': chunk[-1]['at'], 'restart': len(valid) < len(chunk), 'rates': avg,
                    'db_bytes': chunk[-1]['db_bytes'], 'g': chunk[-1]['g']})
    return out


class SystemMonitor:
    def __init__(self, store, read, watchdog_url='', sample_s=10.0, store_s=60.0, history_hours=72.0,
                 events_days=30.0, clock=time.monotonic, wall=utcnow):
        self.store, self.read, self.watchdog_url = store, read, watchdog_url.rstrip('/')
        self.sample_s, self.store_s, self.clock, self.wall = sample_s, store_s, clock, wall
        self.history_hours, self.events_days = history_hours, events_days
        self.recent = collections.deque(maxlen=max(2, int(60 / sample_s) + 1))   # about the last minute
        self.watchdog = None            # last /status of the watchdog
        self.watchdog_error = None
        self.db = None
        self.last_stored = None
        self.started_at = utcnow()
        self.connected = {}             # receiver id -> connected at the last sample

    def event(self, kind, subject, message):
        try: self.store.add_system_event(utcnow(), kind, subject, message)
        except Exception: log.exception('Cannot record a system event')

    def fetch_watchdog(self):
        if not self.watchdog_url: return
        try:
            with urllib.request.urlopen(self.watchdog_url + '/status', timeout=3) as resp:
                status = json.load(resp)
            if self.watchdog_error is not None:
                self.event('watchdog_reachable', '監視役', '監視役に接続できました')
            self.watchdog, self.watchdog_error = status, None
        except Exception as e:
            if self.watchdog_error is None:
                self.event('watchdog_unreachable', '監視役', f'監視役に接続できません: {e}')
            self.watchdog, self.watchdog_error = None, str(e)

    def sample(self):
        """One reading; stores it when a minute has passed since the last stored sample."""
        snap = self.read()
        snap['at'] = self.wall()
        previous = self.recent[-1] if self.recent else None
        self.recent.append(snap)
        if previous:
            for key, message in PROBLEMS.items():
                grew = snap['c'].get(key, 0) - previous['c'].get(key, 0)
                if grew > 0: self.event(key, '本体', f'{message}（{grew}件）')
        for rid, live in snap.get('live', {}).items():
            was = self.connected.get(rid)
            if was is not None and was != live:
                self.event('receiver_connected' if live else 'receiver_disconnected', rid,
                           '受信部が接続しました' if live else '受信部の接続が切れました')
            self.connected[rid] = live
        now = self.clock()
        if self.last_stored is None or now - self.last_stored >= self.store_s - 0.5:
            self.last_stored = now
            try:
                self.db = self.store.db_size()
                self.store.add_sample(snap['at'], {'c': snap['c'], 'r': snap.get('r', {}), 'g': snap.get('g', {}),
                                                   'db_bytes': self.db['bytes']})
                at = datetime.now(timezone.utc)
                self.store.purge_system((at - timedelta(hours=self.history_hours)).isoformat(),
                                        (at - timedelta(days=self.events_days)).isoformat())
            except Exception:
                log.exception('Cannot store a system sample')

    def current_rates(self):
        if len(self.recent) < 2: return None
        return rates(self.recent[0], self.recent[-1])

    def history(self, hours):
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        return history(self.store.samples_since(since))

    def events(self, hours):
        """The main app's records and the watchdog's, newest first."""
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        rows = [{'at': e['at'], 'kind': e['kind'], 'subject': e['subject'], 'message': e['message'], 'by': '本体'}
                for e in self.store.system_events_since(since)]
        for e in (self.watchdog or {}).get('events', []):
            if e.get('time', '') >= since[:19]:
                rows.append({'at': e['time'], 'kind': e['kind'], 'subject': e['container'], 'message': e['message'],
                             'by': '監視役'})
        return sorted(rows, key=lambda e: e['at'], reverse=True)[:500]

    async def run(self):
        self.event('started', '本体', '本体が起動しました')
        while True:
            try:
                await asyncio.to_thread(self.fetch_watchdog)
                await asyncio.to_thread(self.sample)
            except Exception:
                log.exception('System sample failed')
            await asyncio.sleep(self.sample_s)
