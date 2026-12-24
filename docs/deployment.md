# Deployment

**Contents:** [Docker](#docker) · [Debian, Ubuntu or a Proxmox container](#debian-ubuntu-or-a-proxmox-container) · [HTTPS](#https) · [Host the desktop apps](#host-the-desktop-apps) · [Back up](#back-up) · [Troubleshooting](#troubleshooting)

Showhow is one Python service with a SQLite database. It needs about 150 MB of memory when idle and up to about 1 GB while it encodes video. The AI models run in Ollama, on the same machine or another one.

## Docker

```bash
cp deploy/showhow.env.example .env    # set SHOWHOW_PUBLIC_URL and the AI addresses
docker compose up -d --build
```

Data lives in the `showhow-data` volume. If Ollama runs on the Docker host, use `http://host.docker.internal:11434` as its address, not `localhost`. Make it listen on an address containers can reach (`OLLAMA_HOST=0.0.0.0`) and keep port 11434 closed to the internet.

## Debian, Ubuntu or a Proxmox container

An unprivileged Debian 13 container with 2 to 4 cores, 2.5 GB of memory and 20 GB of disk is plenty.

```bash
git clone https://github.com/chartmann1590/showhow && cd showhow
(cd web && npm ci && npm run build)   # needs Node 22+, on any machine
sudo bash deploy/install.sh           # installs to /opt/showhow, run again to update
sudo nano /etc/showhow/showhow.env
sudo systemctl restart showhow
```

The service runs as its own user in a systemd sandbox and can only write to `/var/lib/showhow`.

Manage accounts from the command line:

```bash
sudo -u showhow bash -c 'set -a; . /etc/showhow/showhow.env; /opt/showhow/.venv/bin/showhow create-user ada@example.com --name Ada --admin'
sudo -u showhow bash -c 'set -a; . /etc/showhow/showhow.env; /opt/showhow/.venv/bin/showhow reset-password ada@example.com'
```

> Create the first account before you put the server on the internet. Whoever signs up first becomes the admin.

## HTTPS

Browsers only allow screen recording, installing the app and notifications on secure pages. Any reverse proxy works. Forward to port 8080 and pass the `Host`, `X-Forwarded-For` and `X-Forwarded-Proto` headers. List the proxy's address in `SHOWHOW_TRUSTED_PROXIES`.

- **Cloudflare Tunnel**: point a public hostname at `http://<server>:8080`. Uploads are sent in 8 MB pieces, well under Cloudflare's request limit.
- **Tailscale**: `tailscale serve --bg 8080` gives a private HTTPS address on your tailnet.
- **Caddy**: `guides.example.com { reverse_proxy 127.0.0.1:8080 }`

If people reach the server on more than one address, list the extra ones in `SHOWHOW_EXTRA_ORIGINS` so single sign-on returns to the right place.

## Host the desktop apps

Copy the installers from the [releases page](https://github.com/chartmann1590/showhow/releases) to `/var/lib/showhow/downloads`, keeping their names. The *Desktop app* page offers the newest version of each.

## Back up

The easiest way is **Settings → Storage**, which [copies every guide to Google Drive](storage.md) and can bring them back.

To do it yourself, copy `/var/lib/showhow`. For a consistent database copy while running:

```bash
sqlite3 /var/lib/showhow/showhow.db ".backup '/backup/showhow.db'"
```

`showhow.db` also holds the notification keys and the SSO client secret, so protect backups accordingly.

## Troubleshooting

- **Settings → System** shows whether each model is reachable, plus free disk space. **Settings → Storage** shows what uses it.
- `journalctl -u showhow -f` (or `docker compose logs -f`) shows each job and any AI errors.
- *The AI server didn't answer properly*: usually the GPU is out of memory because another service is using it. Showhow retries four times. Choose **Try again** when the GPU is free.
