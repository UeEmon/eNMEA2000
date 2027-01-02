import os, sys, uuid
def uid(n): return 'DCE:' + str(uuid.uuid5(uuid.NAMESPACE_URL, 'enmea.wave.' + n))
def sad(name, mod, dem, desc):
    comps = ''
    for i, c in enumerate((mod, dem), 1):
        comps += f'''
    <componentplacement>
      <componentfileref refid="{c}_spd"/>
      <componentinstantiation id="{c}_1" startorder="{i - 1}">
        <usagename>{c}_1</usagename>
        <findcomponent><namingservice name="{c}_1"/></findcomponent>
      </componentinstantiation>
    </componentplacement>'''
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE softwareassembly PUBLIC "-//JTRS//DTD SCA V2.2.2 SAD//EN" "softwareassembly.dtd">
<softwareassembly id="{uid(name)}" name="{name}">
  <description>{desc}</description>
  <componentfiles>
    <componentfile id="{mod}_spd" type="SPD"><localfile name="/components/enmea/{mod}/{mod}.spd.xml"/></componentfile>
    <componentfile id="{dem}_spd" type="SPD"><localfile name="/components/enmea/{dem}/{dem}.spd.xml"/></componentfile>
  </componentfiles>
  <partitioning>{comps}
  </partitioning>
  <assemblycontroller><componentinstantiationref refid="{mod}_1"/></assemblycontroller>
  <connections>
    <connectinterface id="iq">
      <usesport><usesidentifier>iq_out</usesidentifier><componentinstantiationref refid="{mod}_1"/></usesport>
      <providesport><providesidentifier>iq_in</providesidentifier><componentinstantiationref refid="{dem}_1"/></providesport>
    </connectinterface>
  </connections>
  <externalproperties>
    {''.join(f'<property comprefid="{c}_1" propid="{p}" externalpropid="{p}"/>' for c, p in ((dem, 'udp_host'), (dem, 'udp_port')))}
  </externalproperties>
</softwareassembly>
'''
root = sys.argv[1]
for name, mod, dem, desc in (('enmea_ais_sim', 'AisModulator', 'AisDemodulator', 'Simulated AIS radio: NMEA -> GMSK I/Q -> AIS-catcher -> NMEA (UDP)'),
                             ('enmea_adsb_sim', 'AdsbModulator', 'AdsbDemodulator', 'Simulated ADS-B radio: AVR -> 1090 MHz PPM I/Q -> demodulator -> AVR (UDP)')):
    d = os.path.join(root, name); os.makedirs(d, exist_ok=True)
    open(os.path.join(d, name + '.sad.xml'), 'w').write(sad(name, mod, dem, desc))
print('ok')
