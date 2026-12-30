"""deploy/watchdog/watchdog.py: restarts unhealthy containers with a growing delay and a limit per hour."""
import importlib.util
import json
import socket
import threading
import urllib.request
from pathlib import Path

spec = importlib.util.spec_from_file_location('watchdog', Path(__file__).resolve().parents[1] / 'deploy/watchdog/watchdog.py')
watchdog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watchdog)


def container(service, status, state='running', project='nmea-observatory', cid=None):
    return {'Id': cid or (service * 12)[:64], 'State': state, 'Status': status, 'Image': 'x',
            'Labels': {'com.docker.compose.project': project, 'com.docker.compose.service': service}}


class FakeDocker:
    def __init__(self, containers):
        self.list, self.restarted, self.fail = containers, [], False

    def containers(self, projects):
        return [c for c in self.list if c['Labels']['com.docker.compose.project'] in projects]

    def stats(self, cid):
        return {'cpu_stats': {'cpu_usage': {'total_usage': 300}, 'system_cpu_usage': 2000, 'online_cpus': 2},
                'precpu_stats': {'cpu_usage': {'total_usage': 100}, 'system_cpu_usage': 1000},
                'memory_stats': {'usage': 50_000, 'limit': 1_000_000, 'stats': {'inactive_file': 10_000}},
                'networks': {'eth0': {'rx_bytes': 7, 'tx_bytes': 9}, 'eth1': {'rx_bytes': 1, 'tx_bytes': 1}}}

    def restart(self, cid):
        if self.fail:
            raise RuntimeError('boom')
        self.restarted.append(cid)


def make(containers, tmp_path=None, **kw):
    now = [1000.0]
    notes = []
    docker = FakeDocker(containers)
    dog = watchdog.Watchdog(docker, ['nmea-observatory', 'enmea-ops'], clock=lambda: now[0], notify=notes.append,
                            events_path=(tmp_path / 'events.jsonl') if tmp_path else None, **kw)
    return dog, docker, now, notes


def test_health_is_read_from_the_status_text():
    assert watchdog.health_of(container('app', 'Up 3 minutes (healthy)')) == 'healthy'
    assert watchdog.health_of(container('app', 'Up 3 minutes (unhealthy)')) == 'unhealthy'
    assert watchdog.health_of(container('app', 'Up 2 seconds (health: starting)')) == 'starting'
    assert watchdog.health_of(container('app', 'Up 3 minutes')) == 'none'
    assert watchdog.health_of(container('app', 'Exited (1) 2 minutes ago', state='exited')) == 'none'


def test_only_unhealthy_containers_are_restarted():
    dog, docker, _, notes = make([container('app', 'Up (unhealthy)', cid='a' * 64),
                                  container('db', 'Up (healthy)', cid='b' * 64),
                                  container('web', 'Up 1 minute', cid='c' * 64),
                                  container('x', 'Exited (0)', state='exited', cid='d' * 64)])
    dog.check()
    assert docker.restarted == ['a' * 64]
    assert notes and 'nmea-observatory/app' in notes[0]
    assert {s['name']: s['restarts_in_window'] for s in dog.status()['containers']}['nmea-observatory/app'] == 1


def test_restarts_back_off_and_stop_at_the_limit(tmp_path):
    dog, docker, now, notes = make([container('app', 'Up (unhealthy)')], tmp_path,
                                   max_restarts=3, window_s=3600, backoff_s=60)
    dog.check()                     # 1st restart at once
    now[0] += 30
    dog.check()                     # too soon
    assert len(docker.restarted) == 1
    now[0] += 31
    dog.check()                     # 2nd after 60 s
    now[0] += 100
    dog.check()                     # 3rd needs 120 s
    assert len(docker.restarted) == 2
    now[0] += 21
    dog.check()
    assert len(docker.restarted) == 3
    now[0] += 1000
    dog.check()                     # limit reached: give up
    dog.check()
    assert len(docker.restarted) == 3
    status = dog.status()
    assert status['containers'][0]['given_up'] is True
    kinds = [e['kind'] for e in status['events']]
    assert kinds.count('restarted') == 3 and kinds.count('gave_up') == 1
    assert len((tmp_path / 'events.jsonl').read_text().splitlines()) == 4


def test_a_given_up_container_is_watched_again_once_healthy():
    c = container('app', 'Up (unhealthy)')
    dog, docker, now, _ = make([c], max_restarts=1, window_s=3600, backoff_s=60)
    dog.check()
    now[0] += 100
    dog.check()
    assert dog.status()['containers'][0]['given_up']
    c['Status'] = 'Up (healthy)'
    dog.check()
    assert not dog.status()['containers'][0]['given_up']
    assert dog.status()['events'][-1]['kind'] == 'recovered'
    now[0] += 3601                   # the old restarts leave the window
    c['Status'] = 'Up (unhealthy)'
    dog.check()
    assert len(docker.restarted) == 2


def test_failed_restarts_are_recorded_and_backed_off():
    dog, docker, now, _ = make([container('app', 'Up (unhealthy)')])
    docker.fail = True
    dog.check()
    dog.check()
    events = [e['kind'] for e in dog.status()['events']]
    assert events == ['restart_failed']


def test_other_projects_and_the_watchdog_itself_are_left_alone():
    dog, docker, _, _ = make([container('app', 'Up (unhealthy)', project='sin-orcas', cid='s' * 64),
                              container('watchdog', 'Up (unhealthy)', project='enmea-ops', cid='w' * 64)])
    dog.check()
    assert docker.restarted == []
    assert [c['name'] for c in dog.status()['containers']] == ['enmea-ops/watchdog']    # listed, not restarted


def test_docker_errors_are_reported_without_stopping():
    class Broken:
        def containers(self, projects):
            raise ConnectionRefusedError('no socket')
    dog = watchdog.Watchdog(Broken(), ['nmea-observatory'])
    dog.check()
    assert 'no socket' in dog.status()['docker_error']


def test_events_survive_a_restart_of_the_watchdog(tmp_path):
    dog, _, _, _ = make([container('app', 'Up (unhealthy)')], tmp_path)
    dog.check()
    again, _, _, _ = make([], tmp_path)
    assert [e['kind'] for e in again.status()['events']] == ['restarted']


def test_status_api():
    dog, _, _, _ = make([container('db', 'Up (healthy)')])
    dog.check()
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    server = watchdog.serve(dog, port)
    try:
        body = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/status', timeout=5))
        assert body['containers'][0]['name'] == 'nmea-observatory/db'
        assert json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=5)) == {'ok': True}
    finally:
        server.shutdown()
        server.server_close()


def test_resource_use_and_disk_are_reported(tmp_path):
    dog, _, _, _ = make([container('app', 'Up (healthy)'), container('db', 'Exited (0)', state='exited')], tmp_path)
    dog.check()
    dog.read_usage()
    by_name = {c['name']: c for c in dog.status()['containers']}
    usage = by_name['nmea-observatory/app']['usage']
    assert usage['cpu_percent'] == 40.0 and usage['memory_bytes'] == 40_000 and usage['memory_limit'] == 1_000_000
    assert usage['net_rx_bytes'] == 8 and usage['net_tx_bytes'] == 10
    assert by_name['nmea-observatory/db']['usage'] is None                     # not running: not read
    tmp_path.joinpath('x').write_text('x')                                      # the data directory exists
    disk = dog.status()['disk']
    assert disk['total_bytes'] >= disk['free_bytes'] > 0
