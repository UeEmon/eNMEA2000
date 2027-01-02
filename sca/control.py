"""Turn eNMEA2000's simulated radio paths on and off as SCA applications (waveforms) of the REDHAWK domain.
  python3 control.py on  [ais|adsb]   create and start the waveform(s)
  python3 control.py off [ais|adsb]   stop and release them (the components' processes end)
  python3 control.py status           applications and their components
  python3 control.py ready            exit 0 once the domain has a device manager (healthcheck)
Where the data comes from and goes to is set by environment variables (see compose / README)."""
import os
import sys
import warnings

warnings.filterwarnings('ignore')
from ossie.utils import redhawk  # noqa: E402
from ossie.cf import CF  # noqa: E402
from omniORB import any as oany  # noqa: E402

DOMAIN = os.environ.get('RH_DOMAIN', 'ENMEA')
WAVEFORMS = {
    'ais': ('/waveforms/enmea_ais_sim/enmea_ais_sim.sad.xml', {
        'udp_host': os.environ.get('AIS_ROUTER_HOST', 'receiver-router'),
        'udp_port': int(os.environ.get('AIS_ROUTER_PORT', '10112'))}),
    'adsb': ('/waveforms/enmea_adsb_sim/enmea_adsb_sim.sad.xml', {
        'udp_host': os.environ.get('ADSB_ROUTER_HOST', 'receiver-router'),
        'udp_port': int(os.environ.get('ADSB_ROUTER_PORT', '10116'))}),
}
ASSEMBLY = {'adsb': {'avr_host': os.environ.get('ADSB_SIMULATOR_HOST', 'simulator'),
                     'avr_port': int(os.environ.get('ADSB_SIMULATOR_PORT', '30002'))}}


def config(values):
    """initConfiguration for createApplication: strings as strings, numbers as CORBA unsigned long."""
    from omniORB import CORBA
    return [CF.DataType(key, CORBA.Any(CORBA.TC_ulong, value) if isinstance(value, int) else oany.to_any(value))
            for key, value in values.items()]


def main(argv):
    action = argv[1] if len(argv) > 1 else 'status'
    names = [argv[2]] if len(argv) > 2 else list(WAVEFORMS)
    if any(n not in WAVEFORMS for n in names):
        sys.exit('usage: control.py on|off|status|ready [ais|adsb]')
    dom = redhawk.attach(DOMAIN)
    if action == 'ready':
        sys.exit(0 if dom.devMgrs and any(m.devs for m in dom.devMgrs) else 1)
    apps = {a.name: a for a in dom.apps}
    if action == 'on':
        for n in names:
            if n in apps:
                print(f'{n}: already on')
                continue
            sad, props = WAVEFORMS[n]
            app = dom.createApplication(sad, n, config({**props, **ASSEMBLY.get(n, {})}))
            app.start()
            print(f'{n}: on ({", ".join(c.name for c in app.comps)})')
    elif action == 'off':
        for n in names:
            if n in apps:
                apps[n].stop()
                apps[n].releaseObject()
                print(f'{n}: off')
    elif action == 'status':
        for n in names:
            print(f'{n}: ' + (f'on ({", ".join(c.name for c in apps[n].comps)})' if n in apps else 'off'))
    else:
        sys.exit('usage: control.py on|off|status|ready [ais|adsb]')


if __name__ == '__main__':
    main(sys.argv)
