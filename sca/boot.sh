#!/bin/bash -l
# Entry point of the SCA (REDHAWK) container: CORBA naming service, the Domain Manager and one Device Manager
# with a GPP (General Purpose Processor) that runs the components. The waveforms (applications) are created
# and released by control.py (on/off); nothing is transmitted, everything stays inside Docker.
set -u
DOMAIN="${RH_DOMAIN:-ENMEA}"
NODE="DevMgr_enmea"
cat > /etc/omniORB.cfg <<CFG
InitRef = NameService=corbaname::127.0.0.1:2809
supportBootstrapAgent = 1
endPoint = giop:tcp:127.0.0.1:
CFG
rm -f /tmp/omninames-*
omniNames -start -always -logdir /tmp > /tmp/omniNames.log 2>&1 &
for _ in $(seq 30); do nameclt list >/dev/null 2>&1 && break; sleep 1; done
# The node describes this container (CPUs, memory), so it is made at each start.
cd "$SDRROOT/dev/devices/GPP/cpp"
rm -rf "$SDRROOT/dev/nodes/$NODE"
./gpp_setup --gppcfg --inplace --silent >/dev/null 2>&1
./gpp_setup --nodecfg --domainname="$DOMAIN" --nodename="$NODE" --silent >/dev/null 2>&1
# Inside a container the GPP's busy thresholds misread the limits (it reports MAX_FILES exceeded with 16 files
# open) and refuse every component: keep the thresholds off; Docker's cpus/mem_limit cap the container instead.
sed -i 's#<simpleref refid="ignore" value="False"/>#<simpleref refid="ignore" value="True"/>#' \
  "$SDRROOT/dev/nodes/$NODE/DeviceManager.dcd.xml"
sed -i "s#<name>.*</name>#<name>$DOMAIN</name>#" "$SDRROOT/dom/domain/DomainManager.dmd.xml"
cd /
nodeBooter -D --domainname "$DOMAIN" > /tmp/DomainManager.log 2>&1 &
dom=$!
for _ in $(seq 60); do nameclt list "$DOMAIN" >/dev/null 2>&1 && break; sleep 1; done
nodeBooter -d "/nodes/$NODE/DeviceManager.dcd.xml" > /tmp/DeviceManager.log 2>&1 &
dev=$!
trap 'python3 -W ignore /opt/enmea-sca/control.py off >/dev/null 2>&1; kill $dev $dom 2>/dev/null; wait' TERM INT
wait -n $dom $dev
echo "REDHAWK stopped" >&2
exit 1
