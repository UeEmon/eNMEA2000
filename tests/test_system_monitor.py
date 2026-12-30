"""app/system.py: samples for the system screen, rates, three days of history, failure records."""
import json
import threading
import http.server
from datetime import datetime, timedelta, timezone
from app.store import Store
from app.system import SystemMonitor, history, rates


def at(minutes):
    return (datetime(2026, 12, 30, tzinfo=timezone.utc) + timedelta(minutes=minutes)).isoformat()


def sample(minutes, tcp, stored=0, receivers=None):
    return {'at': at(minutes), 'c': {'tcp_sentences': tcp, 'stored': stored}, 'r': receivers or {}, 'g': {}}


def test_rates_per_minute_and_restarts():
    r = rates(sample(0, 100, 50, {'a': 10}), sample(2, 700, 350, {'a': 70}))
    assert r['tcp_sentences'] == 300 and r['stored'] == 150 and r['receivers'] == {'a': 30}
    assert rates(sample(0, 100), sample(1, 5)) is None          # counters went back: the main app restarted


def test_history_buckets_to_at_most_the_points():
    samples = [sample(i, i * 60) for i in range(101)]
    assert len(history(samples)) == 100 and history(samples)[0]['rates']['tcp_sentences'] == 60
    short = history(samples, points=10)
    assert len(short) == 10 and all(row['rates']['tcp_sentences'] == 60 for row in short)
    samples[50] = sample(50, 0)                                  # a restart in the middle
    flagged = history(samples, points=10)
    assert sum(row['restart'] for row in flagged) == 1


def test_monitor_stores_samples_and_records_changes(tmp_path):
    store = Store(f'sqlite:///{tmp_path}/s.db')
    now = [0.0]
    reading = {'c': {'tcp_sentences': 0, 'db_errors': 0}, 'r': {'site-1': 0}, 'live': {'site-1': True}, 'g': {'queue': 0}}
    base = datetime.now(timezone.utc)
    mon = SystemMonitor(store, lambda: json.loads(json.dumps(reading)), clock=lambda: now[0],
                        wall=lambda: (base + timedelta(seconds=now[0])).isoformat(timespec='seconds'))
    mon.sample()
    now[0] = 10
    reading['c'].update(tcp_sentences=60, db_errors=2)
    reading['r']['site-1'] = 60
    reading['live']['site-1'] = False
    mon.sample()
    assert mon.current_rates()['tcp_sentences'] > 0
    assert len(store.samples_since(at(-10_000))) == 1             # one stored sample per minute
    now[0] = 61
    mon.sample()
    assert len(store.samples_since(at(-10_000))) == 2 and mon.db['rows'] == 0
    kinds = [e['kind'] for e in mon.events(24)]
    assert 'db_errors' in kinds and 'receiver_disconnected' in kinds
    assert 'DBへの書き込みに失敗しました（2件）' in [e['message'] for e in mon.events(24)]


def test_old_samples_are_purged(tmp_path):
    store = Store(f'sqlite:///{tmp_path}/p.db')
    old = (datetime.now(timezone.utc) - timedelta(hours=80)).isoformat()
    store.add_sample(old, {'c': {}})
    store.add_system_event(old, 'x', 'y', 'z')
    mon = SystemMonitor(store, lambda: {'c': {}, 'g': {}}, history_hours=72)
    mon.sample()
    assert [s['at'] for s in store.samples_since(old)] != [old]
    assert store.system_events_since(old)                        # failure records are kept 30 days


def test_watchdog_status_and_its_records_are_merged(tmp_path):
    body = {'last_check': 'x', 'containers': [{'name': 'nmea-observatory/app', 'state': 'running'}],
            'events': [{'time': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'kind': 'restarted',
                        'container': 'enmea-adsb/receiver', 'message': '再起動しました'}]}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a): pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    store = Store(f'sqlite:///{tmp_path}/w.db')
    try:
        mon = SystemMonitor(store, lambda: {'c': {}, 'g': {}}, f'http://127.0.0.1:{server.server_port}/')
        mon.watchdog_error = 'not yet'                           # e.g. the main app started before the watchdog
        mon.fetch_watchdog()
        assert 'watchdog_reachable' in [e['kind'] for e in mon.events(1)]
        assert mon.watchdog['containers'][0]['name'] == 'nmea-observatory/app'
        merged = [e for e in mon.events(1) if e['by'] == '監視役']
        assert merged[0]['subject'] == 'enmea-adsb/receiver' and merged[0]['kind'] == 'restarted'
    finally:
        server.shutdown()
        server.server_close()
    mon.fetch_watchdog()
    mon.fetch_watchdog()
    assert mon.watchdog is None and mon.watchdog_error
    assert [e['kind'] for e in mon.events(1)].count('watchdog_unreachable') == 1   # recorded once, not every 10 s
