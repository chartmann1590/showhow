#!/usr/bin/env bash
# Install or update Showhow on Debian 13 / Ubuntu 24.04+. Run as root from the repository root.
# Needs a built web app in web/dist (see docs/deployment.md).
set -euo pipefail
cd "$(dirname "$0")/.."
[ "$(id -u)" = 0 ] || { echo "Run this as root."; exit 1; }
[ -f web/dist/index.html ] || { echo "web/dist is missing. Build it first: cd web && npm ci && npm run build"; exit 1; }

export DEBIAN_FRONTEND=noninteractive
if ! command -v ffmpeg >/dev/null || ! command -v tesseract >/dev/null || ! python3 -c 'import ensurepip' 2>/dev/null || ! ldconfig -p | grep -q libpangoft2; then
  apt-get update -qq
  apt-get install -y -qq ffmpeg tesseract-ocr python3-venv libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-noto-color-emoji
fi
id showhow >/dev/null 2>&1 || useradd --system --home /var/lib/showhow --shell /usr/sbin/nologin showhow
install -d -o showhow -g showhow -m 750 /var/lib/showhow
install -d -m 755 /opt/showhow /opt/showhow/web /etc/showhow
[ -f /etc/showhow/showhow.env ] || install -m 640 -g showhow deploy/showhow.env.example /etc/showhow/showhow.env

[ -x /opt/showhow/.venv/bin/python ] || python3 -m venv /opt/showhow/.venv
/opt/showhow/.venv/bin/pip install -q --disable-pip-version-check --upgrade ./server
rm -rf /opt/showhow/web/dist.new
cp -r web/dist /opt/showhow/web/dist.new
rm -rf /opt/showhow/web/dist
mv /opt/showhow/web/dist.new /opt/showhow/web/dist

install -m 644 deploy/showhow.service /etc/systemd/system/showhow.service
install -m 644 deploy/showhow-youtube.service deploy/showhow-youtube.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q showhow
# YouTube changes often, and an old fetcher stops working.
systemctl enable -q --now showhow-youtube.timer
systemctl restart showhow
for _ in $(seq 20); do
  curl -fsS "http://127.0.0.1:$(. /etc/showhow/showhow.env; echo "${SHOWHOW_PORT:-8080}")/api/health" >/dev/null 2>&1 && { echo "Showhow is running."; exit 0; }
  sleep 1
done
journalctl -u showhow -n 30 --no-pager
exit 1
