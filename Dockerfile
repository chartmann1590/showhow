FROM node:22-slim AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
COPY PRIVACY.md TERMS.md /
RUN npm run build

FROM python:3.13-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg tesseract-ocr libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-noto-core fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --create-home --uid 10001 showhow \
    && install -d -o showhow -g showhow /data
COPY server /tmp/server
RUN pip install --no-cache-dir /tmp/server && rm -r /tmp/server
COPY --from=web /web/dist /app/web
ENV SHOWHOW_DATA_DIR=/data SHOWHOW_WEB_DIR=/app/web PYTHONUNBUFFERED=1
USER showhow
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/api/health', timeout=4)"
CMD ["sh", "-c", "exec showhow serve --host 0.0.0.0 --port 8080 --trust-proxy \"${SHOWHOW_TRUSTED_PROXIES:-127.0.0.1}\""]
