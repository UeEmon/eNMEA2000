# eNMEA2000's simulated radio paths as SCA (Software Communications Architecture) components on REDHAWK.
# Build from the repository root:  docker build -f sca/Dockerfile -t enmea-sca:local .
# REDHAWK 4.0.4 is source-only (Rocky 9); it is built here for the host's architecture (x86_64 or aarch64).
# The first build compiles the REDHAWK core framework (about 15 minutes on 8 cores); later builds reuse the layers.
ARG RH_COMMIT=6eadb5c28e940af7f2fd2e295e6114ca5ca8f8a0

# ---- REDHAWK core framework RPMs (upstream rck9.deps.Dockerfile + build-rpms.sh, without x86_64-only names) ----
FROM rockylinux/rockylinux:9 AS redhawk-build
ARG RH_COMMIT
ENV JACORB_HOME=/usr/share/java/jacorb JAVA_HOME=/usr/lib/jvm/java-21-openjdk JAVA_VERSION=21 \
    OSSIEHOME=/usr/local/redhawk/core SDRROOT=/var/redhawk/sdr PKG_CONFIG_PATH=/usr/local/share/pkgconfig \
    LD_LIBRARY_PATH=/usr/local/redhawk/core/lib64:/usr/local/redhawk/core/lib:/usr/local/lib64 \
    PATH=/usr/lib/jvm/java-21-openjdk/bin:/usr/share/java/jacorb/bin:/usr/local/redhawk/core/bin:$PATH \
    PYTHONPATH=/usr/local/redhawk/core/lib64/python:/usr/local/redhawk/core/lib/python USER=builder
RUN dnf install -y epel-release && dnf config-manager --set-enabled crb && \
    dnf install -y pip omniORB-devel omniORB-servers omniORB-utils omniORBpy-devel python3-omniORB libtool \
      cppunit-devel gcc-c++ diffutils file boost boost-devel boost-filesystem boost-system boost-serialization \
      boost-regex boost-thread boost-date-time expat-devel xsd git cmake libapreq2-devel zip sqlite-devel \
      libuuid-devel libcurl-devel jsoncpp-devel apr-devel apr-util-devel python3-pyyaml procps-ng \
      python3-jinja2 python3-qt5-devel fftw-devel python3-scipy rpm-build uhd-devel createrepo_c sudo \
      java-21-openjdk-devel unzip && \
    pip3 install psutil xmlrunner lxml nose && dnf clean all
RUN curl -fsSL -o /tmp/jacorb.zip https://www.jacorb.org/releases/3.9/jacorb-3.9-binary.zip && \
    unzip -q /tmp/jacorb.zip -d /usr/share/java && ln -sf jacorb-3.9 /usr/share/java/jacorb && \
    ln -sf jacorb-3.9.jar /usr/share/java/jacorb/lib/jacorb.jar && \
    ln -sf jacorb-omgapi-3.9.jar /usr/share/java/jacorb/lib/jacorb-omgapi.jar && \
    ln -sf jacorb-services-3.9.jar /usr/share/java/jacorb/lib/jacorb-services.jar && rm -f /tmp/jacorb.zip
RUN git clone https://github.com/RedhawkSDR/core-framework.git /src && git -C /src checkout -q "$RH_COMMIT" && \
    SRC=/src RPMOUT=/rpms /src/build-rpms.sh && \
    find /rpms -name '*.rpm' ! -name '*.src.rpm' ! -name '*debug*' -exec cp {} /tmp/ \; && \
    rm -rf /rpms && mkdir /rpms && mv /tmp/*.rpm /rpms/ && createrepo_c /rpms

# ---- AIS-catcher (the same pinned version as ais/receiver), reading CU8 I/Q from stdin ----
FROM rockylinux/rockylinux:9 AS ais-catcher
ARG AIS_CATCHER_COMMIT=8833c64b3da0c42e9a724b9bd13eaab2fffadcca
RUN dnf install -y gcc-c++ make cmake && dnf clean all && \
    curl -fL --retry 3 https://github.com/jvde-github/AIS-catcher/archive/${AIS_CATCHER_COMMIT}.tar.gz -o /s.tgz && \
    mkdir /s && tar -xzf /s.tgz --strip-components=1 -C /s && \
    cmake -S /s -B /b -DRTLSDR=OFF -DAIRSPY=OFF -DAIRSPYHF=OFF -DHACKRF=OFF -DHYDRASDR=OFF -DSDRPLAY=OFF \
      -DSOXR=OFF -DSAMPLERATE=OFF -DZMQ=OFF -DPSQL=OFF -DSQLITE=OFF -DOPENSSL=OFF -DZLIB=OFF -DNMEA2000=OFF \
      -DWEBVIEWER=OFF && cmake --build /b --parallel 2

# ---- runtime: Domain Manager, Device Manager + GPP, BulkIO, and the eNMEA2000 components and waveforms ----
FROM rockylinux/rockylinux:9
ENV OSSIEHOME=/usr/local/redhawk/core SDRROOT=/var/redhawk/sdr \
    LD_LIBRARY_PATH=/usr/local/redhawk/core/lib64:/usr/local/redhawk/core/lib:/usr/local/lib64 \
    PATH=/usr/local/redhawk/core/bin:$PATH \
    PYTHONPATH=/usr/local/redhawk/core/lib64/python:/usr/local/redhawk/core/lib/python PYTHONDONTWRITEBYTECODE=1
COPY --from=redhawk-build /rpms /rpms
RUN dnf install -y epel-release && dnf config-manager --set-enabled crb && \
    printf '[redhawk-local]\nname=REDHAWK\nbaseurl=file:///rpms\nenabled=1\ngpgcheck=0\n' > /etc/yum.repos.d/redhawk.repo && \
    dnf install -y redhawk redhawk-sdrroot-dom-mgr redhawk-sdrroot-dom-profile redhawk-sdrroot-dev-mgr \
      bulkioInterfaces GPP omniORB-servers omniORB-utils python3-numpy libstdc++ && \
    dnf clean all && rm -rf /rpms /etc/yum.repos.d/redhawk.repo
COPY --from=ais-catcher /b/AIS-catcher /usr/local/bin/AIS-catcher
# The upstream profiles list x86 processors only; allow this machine's too.
RUN arch=$(uname -m) && for f in $SDRROOT/dom/mgr/DomainManager.spd.xml $SDRROOT/dev/mgr/DeviceManager.spd.xml \
      $SDRROOT/dev/devices/GPP/GPP.spd.xml $SDRROOT/dom/mgr/rh/ComponentHost/ComponentHost.spd.xml; do \
      grep -q "processor name=\"$arch\"" $f || \
      sed -i "0,/<processor name=\"x86_64\"\/>/s//<processor name=\"x86_64\"\/>\n\t\t<processor name=\"$arch\"\/>/" $f; done
COPY sca/components/ /tmp/components/
COPY ais/tx/modulator.py /tmp/ais-modulator.py
COPY adsb/adsb /tmp/adsb
RUN for d in /tmp/components/enmea.*; do n=${d##*.}; t=$SDRROOT/dom/components/enmea/$n; mkdir -p $t; \
      cp -R $d/. $t/; chmod +x $t/python/$n.py; done && \
    cp /tmp/ais-modulator.py $SDRROOT/dom/components/enmea/AisModulator/python/modulator.py && \
    for n in AdsbModulator AdsbDemodulator; do cp -R /tmp/adsb $SDRROOT/dom/components/enmea/$n/python/adsb; \
      rm -rf $SDRROOT/dom/components/enmea/$n/python/adsb/static; done && rm -rf /tmp/components /tmp/adsb /tmp/ais-modulator.py
COPY sca/waveforms/ /var/redhawk/sdr/dom/waveforms/
COPY sca/boot.sh sca/control.py /opt/enmea-sca/
RUN chmod +x /opt/enmea-sca/boot.sh
HEALTHCHECK --interval=15s --timeout=10s --start-period=60s --retries=8 \
  CMD bash -lc 'python3 -W ignore /opt/enmea-sca/control.py ready'
CMD ["/opt/enmea-sca/boot.sh"]
