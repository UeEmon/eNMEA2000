"""Run through Compose exec stdin, using each service's own token and HTTP API."""
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request


def rtl_tcp_source(value):
    """AIS_RTL_TCP=host:port selects a real rtl_tcp receiver instead of the modulator."""
    if not value:
        return dict(host='host.docker.internal', port=1235, sample_rate=288000)
    host, sep, port = value.rpartition(':')
    if not sep or not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError('AIS_RTL_TCP must be host:port')
    return dict(host=host, port=int(port), sample_rate=1536000)


DEFAULT_MAIN_PORT = 10111
# MAIN_TCP_PORT: the main app's TCP NMEA input as published on the host (TCP_HOST_PORT in .env).
MAIN = {'enabled': True, 'protocol': 'tcp', 'host': 'host.docker.internal',
        'port': int(os.environ.get('MAIN_TCP_PORT') or DEFAULT_MAIN_PORT)}


def destinations(existing, extra=''):
    """Main app first, then destinations already saved (e.g. iPads added in the UI), then AIS_OUTPUTS."""
    key = lambda d: (d['protocol'], d['host'], d['port'])
    result, seen = [dict(MAIN)], {key(MAIN)}
    # After the main port moved, the entry for the old default would only fail to connect.
    stale = ('tcp', 'host.docker.internal', DEFAULT_MAIN_PORT)
    for d in existing:
        if key(d) == stale and MAIN['port'] != DEFAULT_MAIN_PORT:
            continue
        if key(d) not in seen:
            result.append(d)
            seen.add(key(d))
    for item in filter(None, (v.strip() for v in extra.split(','))):
        protocol, sep, rest = item.partition('://')
        host, _, port = rest.rpartition(':')
        if not sep or protocol not in ('tcp', 'udp') or not host or not port.isdigit() \
                or not 0 < int(port) < 65536:
            raise ValueError('AIS_OUTPUTS must be tcp://host:port or udp://host:port, comma-separated')
        d = {'enabled': True, 'protocol': protocol, 'host': host, 'port': int(port)}
        if key(d) not in seen:
            result.append(d)
            seen.add(key(d))
    if len(result) > 16:
        raise ValueError('Maximum 16 destinations')
    return result


def adsb_source(value):
    """ADSB_RTL_TCP=host:port selects a real rtl_tcp receiver instead of the ADS-B送信模擬部."""
    if not value:
        return dict(host='tx', port=1236)
    host, sep, port = value.rpartition(':')
    if not sep or not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError('ADSB_RTL_TCP must be host:port')
    return dict(host=host, port=int(port))


def adsb_destinations(existing, extra=''):
    """$PADSB and AVR to the main app first, then saved destinations, then ADSB_OUTPUTS ($PADSB)."""
    key = lambda d: (d.get('format', 'padsb'), d['protocol'], d['host'], d['port'])
    main = [dict(MAIN, format='padsb'),
            {'enabled': True, 'protocol': 'tcp', 'host': 'host.docker.internal', 'port': 10115, 'format': 'avr'}]
    result, seen = list(main), {key(d) for d in main}
    stale = ('padsb', 'tcp', 'host.docker.internal', DEFAULT_MAIN_PORT)
    for d in existing:
        if key(d) == stale and MAIN['port'] != DEFAULT_MAIN_PORT:
            continue
        if key(d) not in seen:
            result.append(d)
            seen.add(key(d))
    for d in destinations([], extra)[1:]:
        d['format'] = 'padsb'
        if key(d) not in seen:
            result.append(d)
            seen.add(key(d))
    if len(result) > 16:
        raise ValueError('Maximum 16 destinations')
    return result


def configure(stage):
    port = {'main': 80, 'emulator': 8090, 'emulator-start': 8090, 'receiver': 8002,
            'transmitter-config': 80, 'transmitter-start': 80,
            'adsb-receiver': 8002, 'adsb-transmitter-start': 8080, 'adsb-transmitter-stop': 8080,
            'adsb-transmitter-source': 8080}[stage]
    headers = {'Content-Type': 'application/json'}
    if stage in ('receiver', 'adsb-receiver'):
        headers['X-SDR-Token'] = os.environ['SDR_TOKEN']
    elif 'transmitter-' in stage:
        headers['X-SDR-TX-Token'] = os.environ['SDR_TX_TOKEN']
    client = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def api(path, data=None):
        request = urllib.request.Request(
            f'http://127.0.0.1:{port}/api/{path}', headers=headers,
            data=None if data is None else json.dumps(data).encode())
        with client.open(request, timeout=20) as response:
            return json.load(response)

    if stage == 'main':
        # The session cookie is Secure-only behind HTTPS (deploy/), so pass it back by hand over local HTTP.
        login = urllib.request.Request(f'http://127.0.0.1:{port}/api/login', headers=headers,
                                       data=json.dumps({'token': os.environ['APP_TOKEN']}).encode())
        with urllib.request.urlopen(login, timeout=20) as response:
            cookie = response.headers.get('Set-Cookie', '').split(';', 1)[0]
        headers['Cookie'] = cookie
        api('udp/start', {})
    elif stage == 'emulator':
        api('output', {'protocol': 'tcp', 'host': 'host.docker.internal', 'port': 10113})
    elif stage == 'emulator-start':
        # Start the NMEA simulator with the settings saved on its screen, unless it already runs.
        status = api('status')
        if not status.get('active'):
            api('start', status['config'])
    elif stage == 'transmitter-config':
        api('config', {'amplitude': 0.65, 'noise': 0, 'offset': 0, 'corrupt': False})
    elif stage == 'receiver':
        config = api('config')
        config['input'].update(kind='rtltcp', ppm=0, gain='auto', format='CU8',
                               **rtl_tcp_source(os.environ.get('AIS_RTL_TCP', '')))
        config['destinations'] = destinations(config.get('destinations', []),
                                              os.environ.get('AIS_OUTPUTS', ''))
        api('config', config)
        api('start', {})
        deadline = time.monotonic() + 30
        while not api('status')['destinations'][0]['connected']:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"SDR receiver could not connect to main TCP:{MAIN['port']}")
            time.sleep(0.25)
    elif stage == 'transmitter-start':
        deadline = time.monotonic() + 30
        while api('status')['client'] is None:
            if time.monotonic() >= deadline:
                raise RuntimeError('SDR receiver could not connect to modulator RTL-TCP:1235')
            time.sleep(0.25)
        api('start', {})
    elif stage == 'adsb-receiver':
        config = api('config')
        config['input'].update(kind='rtltcp', **adsb_source(os.environ.get('ADSB_RTL_TCP', '')))
        config['destinations'] = adsb_destinations(config.get('destinations', []),
                                                   os.environ.get('ADSB_OUTPUTS', ''))
        api('config', config)
        api('start', {})
        deadline = time.monotonic() + 30
        while not api('status')['destinations'][0]['connected']:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"ADS-B receiver could not connect to main TCP:{MAIN['port']}")
            time.sleep(0.25)
    elif stage == 'adsb-transmitter-source':
        # Read AVR from another simulator, e.g. one in the cloud through the SSH tunnel (ADSB_TX_SOURCE=host:port).
        host, _, port = os.environ['ADSB_TX_SOURCE'].rpartition(':')
        config = api('config')
        if (config['source_host'], config['source_port']) != (host, int(port)):
            api('config', dict(config, source_host=host, source_port=int(port)))
    elif stage == 'adsb-transmitter-start':
        api('start', {})
    elif stage == 'adsb-transmitter-stop':
        api('stop', {})
    print(f'Configured: {stage}')


if __name__ == '__main__':
    try:
        configure(sys.argv[1])
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        # Do not print HTTP response bodies or environment tokens.
        print(f'SDR chain configuration failed ({sys.argv[1]}): {type(error).__name__}',
              file=sys.stderr)
        sys.exit(1)
