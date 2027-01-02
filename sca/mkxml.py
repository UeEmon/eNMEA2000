"""Write SPD/SCD/PRF for the eNMEA2000 SCA components."""
import os, sys, uuid
NS = 'enmea'
COMPS = {
 'AisModulator': dict(desc='AIS NMEA in (TCP) -> GMSK CU8 I/Q out (BulkIO dataOctet), software only',
   uses=[('iq_out','dataOctet')], provides=[],
   props=[('nmea_port','ulong','10113'),('amplitude','double','0.65'),('noise','double','0.0'),('sample_rate','ulong','288000')]),
 'AisDemodulator': dict(desc='CU8 I/Q in (BulkIO dataOctet) -> AIS-catcher -> NMEA over UDP',
   uses=[], provides=[('iq_in','dataOctet')],
   props=[('udp_host','string','receiver-router'),('udp_port','ulong','10112'),('sample_rate','ulong','288000')]),
 'AdsbModulator': dict(desc='AVR in (TCP client) -> 1090 MHz PPM CU8 I/Q out (BulkIO dataOctet), software only',
   uses=[('iq_out','dataOctet')], provides=[],
   props=[('avr_host','string','simulator'),('avr_port','ulong','30002'),('amplitude','double','0.6'),('noise','double','0.0')]),
 'AdsbDemodulator': dict(desc='CU8 I/Q in (BulkIO dataOctet) -> Mode S frames -> AVR over UDP',
   uses=[], provides=[('iq_in','dataOctet')],
   props=[('udp_host','string','receiver-router'),('udp_port','ulong','10116')]),
}
def uid(name): return 'DCE:' + str(uuid.uuid5(uuid.NAMESPACE_URL, f'enmea.{name}'))
root = sys.argv[1]
for name, c in COMPS.items():
    full = f'{NS}.{name}'; d = os.path.join(root, full); os.makedirs(d, exist_ok=True)
    spd = f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE softpkg PUBLIC "-//JTRS//DTD SCA V2.2.2 SPD//EN" "softpkg.dtd">
<softpkg id="{uid(name)}" name="{full}" type="2.0.0" version="1.0.0">
  <title></title>
  <author><name>eNMEA2000</name></author>
  <description>{c['desc']}</description>
  <propertyfile type="PRF"><localfile name="{name}.prf.xml"/></propertyfile>
  <descriptor><localfile name="{name}.scd.xml"/></descriptor>
  <implementation id="python">
    <description>python implementation</description>
    <code type="Executable"><localfile name="python"/><entrypoint>python/{name}.py</entrypoint></code>
    <programminglanguage name="Python"/>
    <humanlanguage name="EN"/>
    <os name="Linux"/>
  </implementation>
</softpkg>
'''
    ports = ''.join(f'\n      <provides repid="IDL:BULKIO/{t}:1.0" providesname="{p}"><porttype type="data"/></provides>' for p,t in c['provides']) + \
            ''.join(f'\n      <uses repid="IDL:BULKIO/{t}:1.0" usesname="{p}"><porttype type="data"/></uses>' for p,t in c['uses'])
    scd = f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE softwarecomponent PUBLIC "-//JTRS//DTD SCA V2.2.2 SCD//EN" "softwarecomponent.dtd">
<softwarecomponent>
  <corbaversion>2.2</corbaversion>
  <componentrepid repid="IDL:CF/Resource:1.0"/>
  <componenttype>resource</componenttype>
  <componentfeatures>
    <supportsinterface repid="IDL:CF/Resource:1.0" supportsname="Resource"/>
    <supportsinterface repid="IDL:CF/LifeCycle:1.0" supportsname="LifeCycle"/>
    <supportsinterface repid="IDL:CF/PortSet:1.0" supportsname="PortSet"/>
    <supportsinterface repid="IDL:CF/TestableObject:1.0" supportsname="TestableObject"/>
    <supportsinterface repid="IDL:CF/PropertySet:1.0" supportsname="PropertySet"/>
    <ports>{ports}
    </ports>
  </componentfeatures>
  <interfaces>
    <interface name="Resource" repid="IDL:CF/Resource:1.0">
      <inheritsinterface repid="IDL:CF/LifeCycle:1.0"/><inheritsinterface repid="IDL:CF/PortSet:1.0"/>
      <inheritsinterface repid="IDL:CF/TestableObject:1.0"/><inheritsinterface repid="IDL:CF/PropertySet:1.0"/>
    </interface>
    <interface name="LifeCycle" repid="IDL:CF/LifeCycle:1.0"/>
    <interface name="PortSet" repid="IDL:CF/PortSet:1.0"/>
    <interface name="TestableObject" repid="IDL:CF/TestableObject:1.0"/>
    <interface name="PropertySet" repid="IDL:CF/PropertySet:1.0"/>
    {''.join(f'<interface name="{t}" repid="IDL:BULKIO/{t}:1.0"><inheritsinterface repid="IDL:BULKIO/ProvidesPortStatisticsProvider:1.0"/><inheritsinterface repid="IDL:BULKIO/updateSRI:1.0"/></interface>' for t in sorted({t for _,t in c['provides']+c['uses']}))}
    <interface name="ProvidesPortStatisticsProvider" repid="IDL:BULKIO/ProvidesPortStatisticsProvider:1.0"/>
    <interface name="updateSRI" repid="IDL:BULKIO/updateSRI:1.0"/>
  </interfaces>
</softwarecomponent>
'''
    props = ''.join(f'''
  <simple id="{p}" mode="readwrite" name="{p}" type="{t}"><value>{v}</value><kind kindtype="property"/><action type="external"/></simple>''' for p,t,v in c['props'])
    prf = f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE properties PUBLIC "-//JTRS//DTD SCA V2.2.2 PRF//EN" "properties.dtd">
<properties>{props}
</properties>
'''
    for ext, txt in (('spd', spd), ('scd', scd), ('prf', prf)):
        open(os.path.join(d, f'{name}.{ext}.xml'), 'w').write(txt)
print('ok')
