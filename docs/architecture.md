# How it works

**Contents:** [The pipeline](#the-pipeline) · [Data](#data) · [Security](#security)

```mermaid
flowchart LR
  B[Browser recorder] -->|chunks| S
  D[Desktop app] -->|video + clicks| S
  S[Showhow server<br>FastAPI, SQLite] --> P[Pipeline]
  P --> F[ffmpeg]
  P --> W[whisper.cpp]
  P --> V[Vision model<br>Ollama]
  P --> T[Text model<br>Ollama]
  P --> G[Guide]
  G --> E[PDF, MP4, SRT, Markdown, link]
```

| Folder | Contents |
| --- | --- |
| `server/showhow` | API, sign-in, pipeline, exports (Python) |
| `web` | Web app and PWA (React, TypeScript, Vite) |
| `desktop` | Windows and macOS app (Electron) |
| `deploy` | Installer, systemd unit, example settings |

## The pipeline

Recordings are processed one at a time by a worker thread in `pipeline.py`. A job interrupted by a restart starts over.

1. **Prepare.** The upload is converted to a constant-rate H.264 MP4, cropped to the chosen area, then deleted. Screen capture sends no frames while nothing moves, so the last picture is held until the time the recorder says it stopped.
2. **Listen.** If there's audible sound, whisper.cpp transcribes it with timings.
3. **Find moments.** Small greyscale frames are compared with the last *settled* frame, so slow changes such as typing add up. Clicks from the desktop app are exact. Without them, the pointer is tracked: when only the pointer moves, two small blobs change, where it was and where it is. Its position when the screen changes shows what was clicked.
4. **Look.** For each moment the vision model gets one composed picture: a close-up before with the click circled, a close-up after, and the whole screen after. Vision models rescale their input to about a megapixel, so one sheet is twice as fast as two screenshots and keeps small labels readable.
5. **Write.** The text model writes the overview, then merges and polishes steps in batches. It must say which notes each step came from. Unknown or repeated numbers are ignored and skipped notes are put back, so it can't invent or silently lose a step. Timings, screenshots and highlights always come from the recording.
6. **Caption.** Captions are written as VTT and SRT and rendered into a bar added below the video.

All model output is requested as JSON against a schema.

## Data

`showhow.db` holds accounts, sessions, guides and settings. Each recording has a folder with the MP4s, captions and `shots/`. Highlights are stored as positions and drawn on top, so they can be removed. Saves carry a revision number, so two open tabs can't overwrite each other.

## Security

- Passwords are hashed with Argon2id. Session tokens are random and stored only as hashes, in `HttpOnly`, `SameSite=Lax`, `Secure` cookies.
- Sign-in and pairing attempts are rate limited. Cross-site writes are refused by checking `Origin`.
- Desktop pairing follows the device authorization pattern (RFC 8628): the app never handles a password, each code works once and expires in ten minutes. The desktop token is encrypted with the system keychain.
- SSO uses PKCE, state and nonce, and verifies the ID token's signature, issuer and audience.
- Uploads must be real WebM, MP4 or MOV files. The container format is pinned, so a crafted playlist can't make ffmpeg read other files.
- Guides belong to one person. Requests for someone else's return *not found*, for admins too. A share link exposes one guide and only the screenshots it still uses.
- Push messages are only sent to known browser push services.
- A strict Content Security Policy blocks inline and third-party scripts. Guide text is never treated as HTML.

Report vulnerabilities as described in [SECURITY.md](../SECURITY.md).
