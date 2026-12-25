<p align="center"><img src="web/public/icon.svg" width="76" alt=""></p>
<h1 align="center">Showhow</h1>
<p align="center">Record a task once. Get a step-by-step guide, marked-up screenshots and a captioned video.<br>Everything runs on your own hardware.</p>
<p align="center"><a href="https://chartmann1590.github.io/showhow/">Website</a> · <a href="https://chartmann1590.github.io/showhow/#video">One-minute video</a> · <a href="#quick-start">Quick start</a></p>

![A finished guide: video with captions on the left, written steps on the right](docs/images/guide.png)

Showhow records your screen while you do something: build a slide deck, file an invoice, fix a printer. A vision model running on **your** server watches the recording, works out each step and writes a clean standard operating procedure. You edit anything you like, then share a PDF, a captioned video or a link.

## Contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [Documentation](#documentation)
- [Good to know](#good-to-know)
- [Privacy and terms](#privacy-and-terms)
- [License](#license)

## What it does

- **Records from the browser or a desktop app.** Whole screen, one window or a dragged area, with optional narration.
- **Finds the steps.** The desktop app logs where you click. In the browser, Showhow follows the mouse pointer in the video itself.
- **Writes the guide.** Title, summary, prerequisites, numbered steps, expected results. Every screenshot has the right control circled.
- **Captions the video.** Captions say what is happening and sit *below* the picture, so they never cover it.
- **Exports** PDF, captioned MP4, original MP4, SRT and Markdown, or a share link you can switch off.
- **Signs people in** with built-in accounts or single sign-on through any OpenID Connect provider (Authentik, Entra, Google, Keycloak, Okta).
- **Installs as an app** (PWA) with push notifications when a guide is ready.
- **Emails when a guide is ready**, sent through your own Google account. [No mail server needed](docs/email.md).
- **Looks after its own storage.** Clears leftovers, warns admins early, and [copies guides to Google Drive](docs/storage.md) through your own account.
- **Doesn't lose recordings.** They are saved as you go and recovered after a crash. Errors reach your own admins, not us.
- **Stays private.** No cloud AI, no telemetry. Guides are visible only to their owner, not even to admins.

| Desktop app | PDF export |
| --- | --- |
| ![The desktop app](docs/images/desktop.png) | ![Pages from an exported PDF](docs/images/pdf.png) |

## Quick start

You need [Ollama](https://ollama.com) with a GPU that has 6 GB of memory or more.

```bash
ollama pull qwen3-vl:4b-instruct   # watches the recording
ollama pull qwen3:8b               # writes the guide

git clone https://github.com/chartmann1590/showhow && cd showhow
docker compose up -d --build
```

Open <http://localhost:8080> and create the first account, which becomes the admin. To use it from other computers, put it behind HTTPS: browsers only allow screen recording on secure pages. See [Deployment](docs/deployment.md).

**Desktop apps** for Windows and macOS are on the [releases page](https://github.com/chartmann1590/showhow/releases), and your own server can host them on its *Desktop app* page.

## Documentation

| | |
| --- | --- |
| [Using Showhow](docs/using.md) | Recording well, editing, exporting, sharing |
| [Deployment](docs/deployment.md) | Docker, bare metal or Proxmox, HTTPS, updates, backups |
| [Configuration](docs/configuration.md) | Every setting, choosing models |
| [Single sign-on](docs/sso.md) | Authentik, Entra, Google and others |
| [Email](docs/email.md) | Send notifications through a Google account |
| [Storage and backups](docs/storage.md) | Free space, alerts, copies in Google Drive, restoring |
| [Desktop app](docs/desktop.md) | Installing, permissions, privacy, building |
| [How it works](docs/architecture.md) | The pipeline, data model and security design |
| [API](docs/api.md) | Automate uploads and exports |
| [Contributing](CONTRIBUTING.md) | Development setup and tests |

## Good to know

- **Speed.** On a GTX 1660 Ti, expect about 20 seconds per step plus about a minute of writing. A newer GPU is much faster.
- **Check before you share.** The models are good, not perfect. Read the guide through, and look for private details in the screenshots.
- **Unsigned apps.** The installers aren't signed with paid certificates yet, so Windows and macOS show a warning the first time. [What to do](docs/desktop.md#first-launch).

## Privacy and terms

Recordings stay on hardware you choose, with no telemetry and no cloud AI. Every installation shows its [privacy policy](PRIVACY.md) at `/privacy` and its [terms of use](TERMS.md) at `/terms`. They describe how the software works by default. If you run Showhow for other people, you are the operator: check that they fit your setup and local law, and edit those two files before building if they don't.

## License

[MIT](LICENSE). The bundled Onest typeface is under the [SIL Open Font License](server/showhow/assets/fonts/OFL.txt).
