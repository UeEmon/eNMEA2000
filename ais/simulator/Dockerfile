FROM node:22-bookworm-slim AS cesium-assets
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY ais/simulator/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10002 -m sim && mkdir /data && chown sim:sim /data
COPY --chown=sim:sim ais/simulator/server.py ./server.py
COPY --chown=sim:sim ais/simulator/ais_suite.py ais/simulator/ais-all-types.log ./
COPY --chown=sim:sim ais/simulator/static ./static
COPY --from=cesium-assets --chown=sim:sim /web/node_modules/cesium/Build/Cesium ./static/cesium
COPY --from=cesium-assets --chown=sim:sim /web/node_modules/cesium/LICENSE.md ./static/cesium/LICENSE.md
COPY --from=cesium-assets --chown=sim:sim /web/node_modules/milsymbol/dist/milsymbol.js ./static/milsymbol.js
COPY --from=cesium-assets --chown=sim:sim /web/node_modules/milsymbol/LICENSE ./static/milsymbol-LICENSE.txt
COPY --chown=sim:sim web/symbology.js ./static/symbology.js
USER sim
EXPOSE 8090
HEALTHCHECK --interval=15s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/health', timeout=2)"
CMD ["python","-m","uvicorn","server:app","--host","0.0.0.0","--port","8090","--workers","1"]
