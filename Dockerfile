# WITH_DDS=1: the DDS output to SIN-ORCAS (app/dds.py, docs/icd-sin-orcas.md I-3) needs Eclipse Cyclone DDS.
# Linux arm64 (Docker Desktop on Apple Silicon) has no cyclonedds wheel, so the C library is built from source on
# every CPU (with the DDS Security plugins, OpenSSL) and the Python binding against it. 0 (default): not included.
ARG WITH_DDS=0
ARG CYCLONEDDS_VERSION=11.1.1

FROM python:3.12-slim AS dds-1
ARG CYCLONEDDS_VERSION
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential cmake git libssl-dev \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch "${CYCLONEDDS_VERSION}" https://github.com/eclipse-cyclonedds/cyclonedds /src/cyclonedds \
    && cmake -S /src/cyclonedds -B /src/build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/cyclonedds \
       -DBUILD_EXAMPLES=OFF -DBUILD_TESTING=OFF -DBUILD_IDLC=ON -DENABLE_SECURITY=ON -DENABLE_SSL=ON \
    && cmake --build /src/build --parallel \
    && cmake --install /src/build
RUN CYCLONEDDS_HOME=/opt/cyclonedds pip wheel --no-cache-dir --no-deps --no-binary cyclonedds \
       --wheel-dir /wheels "cyclonedds==${CYCLONEDDS_VERSION}"

# WITH_DDS=0: an empty stage (nothing to copy)
FROM python:3.12-slim AS dds-0
RUN mkdir -p /opt/cyclonedds /wheels

FROM dds-${WITH_DDS} AS dds

FROM node:22-bookworm-slim AS cesium-assets
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY requirements.lock.txt .
COPY --from=dds /opt/cyclonedds /opt/cyclonedds
COPY --from=dds /wheels /wheels
ENV CYCLONEDDS_HOME=/opt/cyclonedds LD_LIBRARY_PATH=/opt/cyclonedds/lib
RUN pip install --no-cache-dir -r requirements.lock.txt \
    && if ls /wheels/*.whl >/dev/null 2>&1; then pip install --no-cache-dir /wheels/*.whl; fi && rm -rf /wheels \
    && useradd --uid 10001 --create-home nmea && mkdir /data && chown nmea:nmea /data
COPY --chown=nmea:nmea app ./app
COPY --from=cesium-assets --chown=nmea:nmea /web/node_modules/cesium/Build/Cesium ./app/static/cesium
COPY --from=cesium-assets --chown=nmea:nmea /web/node_modules/cesium/LICENSE.md ./app/static/cesium/LICENSE.md
COPY --chown=nmea:nmea scripts ./scripts
COPY --chown=nmea:nmea samples ./samples
COPY --from=cesium-assets --chown=nmea:nmea /web/node_modules/milsymbol/dist/milsymbol.js ./app/static/milsymbol.js
COPY --from=cesium-assets --chown=nmea:nmea /web/node_modules/milsymbol/LICENSE ./app/static/milsymbol-LICENSE.txt
COPY --chown=nmea:nmea web/symbology.js ./app/static/symbology.js
USER nmea
EXPOSE 80/tcp 10110/udp 10111/tcp 10115/tcp 10120/tcp 10121/tcp 12410-12411/udp
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:80/ready', timeout=3)"
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "80", "--workers", "1", "--no-access-log"]
